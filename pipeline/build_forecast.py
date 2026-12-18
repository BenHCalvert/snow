"""Fetch model forecasts and verification data, then run the Rust engine to blend and score them.

    python3 pipeline/build_forecast.py [--out web/public/data] [--states ID] [--engine engine/target/release/snow-engine]

Runs after build_data.py (it reads stations.json from --out). For each station in FORECAST_STATES:

  1. current forecast: hourly precipitation, temperature, and 10 m wind from 8 models (Open-Meteo Forecast API)
  2. past forecasts by lead day for the last WINDOW_DAYS days (Open-Meteo Previous Runs API)
  3. observed daily precipitation and max/min temperature (NRCS AWDB, same API as build_data.py)

then `snow-engine build` grades every model against SNOTEL, weights and blends them, and writes
forecast.json + forecast/<id>_<state>.json.

Never fails the deploy. If Open-Meteo or the engine fails, it republishes the last good forecast (if under a
day old) marked stale, or writes forecast.json with status "unavailable".

Budget for ~87 Idaho stations: the forecast is ~350 Open-Meteo calls a run (~2,800 a day at 8 runs). Verification
history (precipitation and temperature only; wind isn't verified yet) is about 21 calls per station, so it is fetched
at most once per UTC day and kept in --cache, which the Action restores between runs. The cache is a rate-limit memo,
not state: delete it and the next run rebuilds the same thing from the rolling window.
"""
import argparse
import gzip
import json
import pathlib
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import openmeteo  # noqa: E402
from snotel_api import daily  # noqa: E402

ROOT = pathlib.Path(__file__).parent.parent
# Idaho first (see docs/DECISIONS.md #13). Add states here to expand.
FORECAST_STATES = ["ID"]
WINDOW_DAYS = 60
FORECAST_BATCH = 20  # ~4 calls per station (precip, temperature, 3 wind variables x 8 models)
HISTORY_BATCH = 5  # ~21 calls per station
MAX_STALE_HOURS = 24


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def std_offset_hours(state, lat, lon):
    """Standard-time UTC offset. SNOTEL reports in local standard time all year, so no daylight saving."""
    if state == "ID":
        return -8 if lat >= 45.5 else -7  # north of the Salmon River keeps Pacific time (approximate line)
    if state == "OR" and lon > -117.6 and lat < 44.6:
        return -7  # Malheur County is on Mountain time
    return -8 if state in ("WA", "OR", "CA", "NV") else -7


def forecast_stations(stations, states):
    """Stations to forecast. Elevation is required: without it Open-Meteo would downscale to the wrong height."""
    return [s for s in stations if s.get("st") in states and s.get("lat") is not None and s.get("lon") is not None
            and (s.get("elev") or 0) > 0]


def engine_models(engine):
    out = subprocess.run([str(engine), "models"], check=True, capture_output=True, text=True, timeout=60)
    return [m["id"] for m in json.loads(out.stdout)]


def history_window(now):
    """UTC dates to request so every graded local day (the WINDOW_DAYS before today) is fully covered."""
    today = now.date()
    return (today - timedelta(days=WINDOW_DAYS + 1)).isoformat(), today.isoformat()


def load_history_cache(cache, day):
    p = cache / f"history-{day}.json.gz"
    if not p.exists():
        return {}
    try:
        return json.loads(gzip.decompress(p.read_bytes()))
    except Exception as e:
        log(f"history cache unreadable ({e}); refetching")
        return {}


def save_history_cache(cache, day, data):
    cache.mkdir(parents=True, exist_ok=True)
    for old in cache.glob("history-*.json.gz"):
        if old.name != f"history-{day}.json.gz":
            old.unlink()
    (cache / f"history-{day}.json.gz").write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode()))


def latest_history_cache(cache):
    files = sorted(cache.glob("history-*.json.gz"))
    return load_history_cache(cache, files[-1].name[8:18]) if files else {}


def fetch_obs(sts, start, end):
    """{triplet: {"prec": {date: v}, "tmax": {...}, "tmin": {...}}} from NRCS. Missing stations are skipped."""
    out = {}
    for i in range(0, len(sts), 25):
        batch = [s["t"] for s in sts[i:i + 25]]
        try:
            raw = daily(batch, ["PREC", "TMAX", "TMIN"], start, end)
        except Exception as e:
            log(f"nrcs: observations batch failed: {e}")
            continue
        for t, els in raw.items():
            out[t] = {k.lower(): {d: v[0] for d, v in els.get(k, {}).items() if v[0] is not None}
                      for k in ("PREC", "TMAX", "TMIN")}
    return out


def write_unavailable(out_dir, reason, now):
    (out_dir / "forecast.json").write_text(json.dumps({
        "status": "unavailable", "reason": reason, "built": now.isoformat(timespec="minutes"),
        "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)"}))
    log(f"forecast unavailable: {reason}")


def publish_last_good(cache, out_dir, reason, now):
    """Copy the last good output, marked stale, if it's recent enough. Returns True if it did."""
    last = cache / "last-good"
    try:
        index = json.loads((last / "forecast.json").read_text())
        built = datetime.fromisoformat(index["built"].replace("Z", "+00:00"))
    except Exception:
        return False
    if now - built > timedelta(hours=MAX_STALE_HOURS):
        return False
    index["status"] = "stale"
    index["staleReason"] = reason
    (out_dir / "forecast.json").write_text(json.dumps(index, separators=(",", ":")))
    if (last / "forecast").exists():
        shutil.copytree(last / "forecast", out_dir / "forecast", dirs_exist_ok=True)
    log(f"forecast: republished the {index['built']} build as stale ({reason})")
    return True


def save_last_good(cache, out_dir):
    last = cache / "last-good"
    if last.exists():
        shutil.rmtree(last)
    last.mkdir(parents=True)
    shutil.copy(out_dir / "forecast.json", last / "forecast.json")
    shutil.copytree(out_dir / "forecast", last / "forecast")


def fallback(cache, out_dir, reason, now):
    """Last good forecast marked stale, else unavailable. Returns the status written."""
    if publish_last_good(cache, out_dir, reason, now):
        return "stale"
    write_unavailable(out_dir, reason, now)
    return "unavailable"


def build(out_dir, states, engine, cache, now=None, fetch=None):
    """Returns the status written: "ok", "stale", or "unavailable". `fetch` overrides network calls in tests."""
    now = now or datetime.now(timezone.utc)
    fetch = fetch or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        models = engine_models(engine)
    except Exception as e:
        write_unavailable(out_dir, f"engine not available: {e}", now)
        return "unavailable"

    sts = forecast_stations(json.loads((out_dir / "stations.json").read_text()), states)
    if not sts:
        write_unavailable(out_dir, f"no stations in {','.join(states)}", now)
        return "unavailable"
    budget = openmeteo.Budget(per_minute=500)

    # 1. Current forecast.
    get_fc = fetch.get("forecast") or (lambda: openmeteo.fetch_batched(
        openmeteo.FORECAST_API, sts, lambda b: openmeteo.forecast_query(b, models), budget, FORECAST_BATCH, log=log))
    forecasts, failed = get_fc()
    log(f"open-meteo: forecasts for {len(forecasts)} of {len(sts)} stations")
    if not forecasts:
        return fallback(cache, out_dir, next(iter(failed.values()), "no forecasts"), now)

    # 2. Verification history: once per UTC day, then from the cache.
    day = now.date().isoformat()
    history = load_history_cache(cache, day)
    missing = [s for s in sts if s["t"] not in history]
    if missing:
        start, end = history_window(now)
        get_hist = fetch.get("history") or (lambda: openmeteo.fetch_batched(
            openmeteo.PREVIOUS_RUNS_API, missing, lambda b: openmeteo.history_query(b, models, start, end),
            budget, HISTORY_BATCH, log=log))
        got, bad = get_hist()
        history.update(got)
        if got:
            save_history_cache(cache, day, history)
        if bad:
            # Yesterday's history is still a fine record of skill; better than priors alone.
            old = latest_history_cache(cache)
            history.update({t: old[t] for t in bad if t in old and t not in history})
    log(f"open-meteo: verification history for {len(history)} of {len(sts)} stations "
        f"(~{budget.total:.0f} calls this run)")

    # 3. What SNOTEL observed over the same window.
    start = (now.date() - timedelta(days=WINDOW_DAYS + 2)).isoformat()
    obs = (fetch.get("obs") or (lambda: fetch_obs(sts, start, now.date().isoformat())))()

    stations = [{
        "t": s["t"], "name": s["name"], "offset_h": std_offset_hours(s["st"], s["lat"], s["lon"]),
        "forecast": forecasts.get(s["t"]) or {"error": True, "reason": failed.get(s["t"], "no forecast")},
        "history": history.get(s["t"]), "obs": obs.get(s["t"]), "recent": s.get("dDepth3"),
    } for s in sts]
    cache.mkdir(parents=True, exist_ok=True)
    inp = cache / "engine-input.json"
    inp.write_text(json.dumps({"built": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "window_days": WINDOW_DAYS,
                               "stations": stations}, separators=(",", ":")))
    if (out_dir / "forecast").exists():
        shutil.rmtree(out_dir / "forecast")
    res = subprocess.run([str(engine), "build", "--input", str(inp), "--out", str(out_dir)],
                         capture_output=True, text=True, timeout=600)
    log(res.stderr.strip())
    inp.unlink(missing_ok=True)
    if res.returncode != 0:
        return fallback(cache, out_dir, f"engine failed: {res.stderr.strip()[-300:]}", now)
    save_last_good(cache, out_dir)
    return "ok"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=str(ROOT / "web" / "public" / "data"))
    p.add_argument("--states", default=",".join(FORECAST_STATES))
    p.add_argument("--engine", default=str(ROOT / "engine" / "target" / "release" / "snow-engine"))
    p.add_argument("--cache", default=str(ROOT / ".cache" / "forecast"))
    a = p.parse_args()
    status = build(pathlib.Path(a.out), a.states.split(","), pathlib.Path(a.engine), pathlib.Path(a.cache))
    if status != "ok":
        print(f"::warning::Forecast is {status}; the site deploys without a fresh forecast.")


if __name__ == "__main__":
    main()
