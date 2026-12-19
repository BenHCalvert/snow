"""Fetch model forecasts and verification data, then run the Rust engine to blend and score them.

    python3 pipeline/build_forecast.py [--out web/public/data] [--states ID] [--engine engine/target/release/snow-engine]

Runs after build_data.py (it reads stations.json from --out). For each station in FORECAST_STATES:

  1. current forecast: hourly precipitation, temperature, and 10 m wind from 8 models (Open-Meteo Forecast API)
  2. past forecasts by lead day for the last WINDOW_DAYS days (Open-Meteo Previous Runs API)
  3. observed daily precipitation and max/min temperature (NRCS AWDB, same API as build_data.py)

then `snow-engine build` grades every model against SNOTEL, weights and blends them, and writes
forecast.json + forecast/<id>_<state>.json.

Never fails the deploy. If Open-Meteo or the engine fails, it republishes the last good forecast (if under a
day old) marked stale, or writes forecast.json with status "unavailable". No upstream request runs past STEP_SECONDS,
so a slow or limiting upstream can't run the job into its timeout, and the whole step (engine included) stops itself
at HARD_SECONDS, or when told to stop (SIGTERM, SIGINT), and still falls back. `--ensure`, run by the workflow after
this step, does the same fallback if the step was killed before it wrote anything.

Budget for ~87 Idaho stations: the forecast is ~350 Open-Meteo calls a run (~2,800 a day at 8 runs). Verification
history (precipitation and temperature only; wind isn't verified yet) is about 21 calls per station, so it is fetched
at most once per UTC day and kept in --cache, which the Action restores between runs (~4,600 calls on a normal day).
The cache also keeps a ledger of the calls sent today, and runs stop at DAILY_CALLS_CAP. A run that can't trust the
ledger (none came back, or the one that did was written by a run too long ago, which is what a failing cache save
looks like) can't know today's spend, so it is cheap: it fetches no history (it grades with the newest history the
cache has, or prior weights), sends only the forecast (~350 calls, never more than COLD_RUN_CALLS_CAP), and the ledger
it leaves stops history fetches for the rest of the day and assumes today already spent all but what the rest of
today's scheduled runs need. A day of cache misses, pushes and manual runs included, then stays well under the free
tier's 10,000. A run that the cap would cut short republishes the last good forecast instead of a partial one. The
cache is a rate-limit memo, not state: delete it and the next runs rebuild the same thing from the rolling window.
"""
import argparse
import gzip
import json
import math
import pathlib
import shutil
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import openmeteo  # noqa: E402
from guards import clean_text, finite, loads, no_workflow_commands, scrub  # noqa: E402
from metrics import in_west, std_offset_hours, valid_triplet  # noqa: E402
from snotel_api import daily  # noqa: E402

ROOT = pathlib.Path(__file__).parent.parent
# Idaho first (see docs/DECISIONS.md #13). Add states here to expand.
FORECAST_STATES = ["ID"]
WINDOW_DAYS = 60
FORECAST_BATCH = 20  # ~4 calls per station (precip, temperature, 3 wind variables x 8 models)
HISTORY_BATCH = 5  # ~21 calls per station
MAX_STALE_HOURS = 24
STEP_SECONDS = 10 * 60  # no upstream request starts or runs past this; the job's limit is 45 min for every step
HARD_SECONDS = 14 * 60  # the whole step stops and falls back by then (deploy.yml stops it at 15 min, the step at 20)
ENGINE_SECONDS = (60, 600)  # the engine gets what is left of STEP_SECONDS, within these bounds (it takes ~3 s)
DAILY_CALLS_CAP = 8_000  # Open-Meteo calls per UTC day across runs; the free tier is 10,000
# A run that can't trust the ledger sends only the forecast (~350 calls); this caps it even with every retry.
COLD_RUN_CALLS_CAP = 1_200
# An earlier day's ledger means "nothing spent today" only if written this recently. Scheduled runs come a median 10 h
# apart and up to 26 h (GitHub drops and delays them), so this covers the longest gap seen; shorter, the day's first
# run would be cold on most days and verification history would never be refetched (review finding OR-2).
LEDGER_TRUSTED_HOURS = 30
CRON_EVERY_HOURS = 3  # deploy.yml "17 */3 * * *": scheduled runs left today, for what an untrusted run leaves them
HISTORY_TRIES_PER_DAY = 2  # stations whose history failed are retried once more that day, then use yesterday's


def log(msg):
    print(no_workflow_commands(msg), file=sys.stderr, flush=True)


def forecast_stations(stations, states):
    """Stations to forecast. Elevation is required: without it Open-Meteo would downscale to the wrong height.
    The triplet must be well formed (it becomes a file name) and the coordinates real."""
    return [s for s in stations if isinstance(s, dict) and s.get("st") in states and valid_triplet(s.get("t"))
            and in_west(s.get("lat"), s.get("lon")) and finite(s.get("elev")) and s["elev"] > 0]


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
        data = loads(gzip.decompress(p.read_bytes()))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data
    except Exception as e:
        log(f"history cache unreadable ({e}); refetching")
        return {}


def save_history_cache(cache, day, data):
    """Write today's history. Keeps the newest earlier day too: it stands in for stations whose fetch failed today."""
    cache.mkdir(parents=True, exist_ok=True)
    earlier = sorted(p for p in cache.glob("history-*.json.gz") if p.name < f"history-{day}.json.gz")
    for old in earlier[:-1]:
        old.unlink()
    (cache / f"history-{day}.json.gz").write_bytes(
        gzip.compress(json.dumps(data, separators=(",", ":"), allow_nan=False).encode()))


def previous_history_cache(cache, day):
    """The newest history saved before `day` ({} if none)."""
    files = sorted(p for p in cache.glob("history-*.json.gz") if p.name < f"history-{day}.json.gz")
    return load_history_cache(cache, files[-1].name[8:18]) if files else {}


def load_ledger(cache, now):
    """Open-Meteo calls already sent today, and how many times today's history fetch has run. None if this run can't
    know what today already spent: no readable ledger (the cache came back empty), or one from an earlier day that
    wasn't written in the last LEDGER_TRUSTED_HOURS. At the day's first run the ledger is the previous run's, often 10
    or more hours old because GitHub drops and delays scheduled runs. One older than that window means the workflow
    stopped for over a day, or the cache restore returned an old entry, so runs since then may have gone uncounted.
    Known limit (OR-2): while cache saves fail all day, every run restores yesterday's ledger, trusts it, and fetches
    the full history again (about 17,600 calls that day; DECISIONS #10)."""
    day = now.date().isoformat()
    try:
        d = json.loads((cache / "ledger.json").read_text())
        calls, tries = float(d["calls"]), int(d["history_tries"])
        if not math.isfinite(calls) or calls < 0 or tries < 0:
            raise ValueError("bad numbers")
    except Exception:
        return None
    if d.get("day") == day:
        return {"day": day, "calls": calls, "history_tries": tries}
    try:
        age = now - datetime.fromisoformat(d["saved"])  # raises for a missing or zoneless time
    except Exception:
        return None
    if not timedelta(0) <= age <= timedelta(hours=LEDGER_TRUSTED_HOURS):
        return None
    return {"day": day, "calls": 0.0, "history_tries": 0}


def save_ledger(cache, ledger, now):
    try:
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "ledger.json").write_text(json.dumps({**ledger, "saved": now.isoformat(timespec="seconds")}))
    except Exception as e:
        log(f"could not save the call ledger: {e}")


def runs_left_today(now):
    """This run plus the scheduled runs still to come before 00:00 UTC."""
    minutes_left = 24 * 60 - (now.hour * 60 + now.minute)
    return max(1, math.ceil(minutes_left / (CRON_EVERY_HOURS * 60)))


def forecast_weight(sts, models):
    """Open-Meteo calls the forecast fetch sends for `sts`, without retries."""
    return sum(openmeteo.query_weight(openmeteo.forecast_query(sts[i:i + FORECAST_BATCH], models))
               for i in range(0, len(sts), FORECAST_BATCH))


def fetch_obs(sts, start, end, time_left=lambda: math.inf):
    """{triplet: {"prec": {date: v}, "tmax": {...}, "tmin": {...}}} from NRCS. Missing stations are skipped, and
    so are the remaining batches once `time_left()` runs out."""
    out = {}
    for i in range(0, len(sts), 25):
        batch = [s["t"] for s in sts[i:i + 25]]
        left = time_left()
        if left <= 0:
            log("nrcs: out of time; skipping the remaining observation batches")
            break
        try:
            raw = daily(batch, ["PREC", "TMAX", "TMIN"], start, end, **({} if left == math.inf else {"seconds": left}))
        except Exception as e:
            log(f"nrcs: observations batch failed: {clean_text(e)}")
            continue
        for t, els in raw.items():
            out[t] = {k.lower(): {d: v[0] for d, v in els.get(k, {}).items() if finite(v[0])}
                      for k in ("PREC", "TMAX", "TMIN")}
    return out


def write_unavailable(out_dir, reason, now):
    (out_dir / "forecast.json").write_text(json.dumps({
        "status": "unavailable", "reason": clean_text(reason), "built": now.isoformat(timespec="minutes"),
        "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)"}))
    log(f"forecast unavailable: {reason}")


def publish_last_good(cache, out_dir, reason, now):
    """Copy the last good output, marked stale, if it's recent enough. Returns True if it did."""
    last = cache / "last-good"
    try:
        index = json.loads((last / "forecast.json").read_text())
        built = datetime.fromisoformat(index["built"].replace("Z", "+00:00"))
        age = now - built  # raises for a built time without a zone
    except Exception:
        return False
    if not timedelta(minutes=-10) <= age <= timedelta(hours=MAX_STALE_HOURS):
        return False  # too old, or dated in the future (then its age can't be trusted)
    index["status"] = "stale"
    index["staleReason"] = clean_text(reason)
    (out_dir / "forecast.json").write_text(json.dumps(index, separators=(",", ":")))
    if (last / "forecast").exists():
        shutil.copytree(last / "forecast", out_dir / "forecast", dirs_exist_ok=True)
    log(f"forecast: republished the {index['built']} build as stale ({reason})")
    return True


def save_last_good(cache, out_dir):
    """Copied aside first and then swapped in, so a step stopped part-way never leaves a half-copied last-good."""
    last, new = cache / "last-good", cache / "last-good.new"
    if new.exists():
        shutil.rmtree(new)
    new.mkdir(parents=True)
    shutil.copy(out_dir / "forecast.json", new / "forecast.json")
    shutil.copytree(out_dir / "forecast", new / "forecast")
    if last.exists():
        shutil.rmtree(last)
    new.rename(last)


def fallback(cache, out_dir, reason, now):
    """Last good forecast marked stale, else unavailable. Returns the status written."""
    try:
        if publish_last_good(cache, out_dir, reason, now):
            return "stale"
    except Exception as e:
        log(f"last good forecast unusable: {e}")
    write_unavailable(out_dir, reason, now)
    return "unavailable"


def built_sites(out_dir):
    """Number of stations in the engine's forecast.json (0 if it is missing or unreadable)."""
    try:
        sites = json.loads((out_dir / "forecast.json").read_text()).get("sites")
        return len(sites) if isinstance(sites, dict) else 0
    except Exception:
        return 0


def build(out_dir, states, engine, cache, now=None, fetch=None, seconds=STEP_SECONDS):
    """Returns the status written: "ok", "stale", or "unavailable". `fetch` overrides network calls in tests."""
    now = now or datetime.now(timezone.utc)
    out_dir.mkdir(parents=True, exist_ok=True)
    day = now.date().isoformat()
    ledger = load_ledger(cache, now)
    cold = ledger is None
    if cold:
        log("open-meteo: no call ledger this run can trust, so today's spend is unknown; sending only the forecast "
            f"(at most {COLD_RUN_CALLS_CAP} calls) and no history today")
        cap, ledger = COLD_RUN_CALLS_CAP, {"day": day, "calls": 0.0, "history_tries": HISTORY_TRIES_PER_DAY}
    else:
        cap = max(0.0, DAILY_CALLS_CAP - ledger["calls"])
    budget = openmeteo.Budget(per_minute=500, cap=cap, seconds=seconds)
    try:
        return _build(out_dir, states, engine, cache, now, fetch or {}, budget, ledger, cold)
    finally:
        ledger["calls"] += budget.total
        save_ledger(cache, ledger, now)


def _build(out_dir, states, engine, cache, now, fetch, budget, ledger, cold=False):
    try:
        models = engine_models(engine)
    except Exception as e:
        return fallback(cache, out_dir, f"engine not available: {e}", now)
    try:
        sts = forecast_stations(loads((out_dir / "stations.json").read_text()), states)
    except Exception as e:
        return fallback(cache, out_dir, f"no station list: {e}", now)
    if not sts:
        return fallback(cache, out_dir, f"no stations in {','.join(states)} to forecast", now)

    need = forecast_weight(sts, models)
    if cold:
        # Whatever today spent before this run is unknown: assume all of the daily cap but what this run and the rest
        # of today's scheduled runs need, so later runs that trust this ledger can't spend it a second time.
        ledger["calls"] = max(0.0, DAILY_CALLS_CAP - runs_left_today(now) * need)
    if budget.cap is not None and budget.cap - budget.total < need:
        # A forecast cut short by the cap would replace a complete last-good one; keep that instead.
        return fallback(cache, out_dir, f"Open-Meteo call cap for today reached ({budget.cap:.0f} calls left, "
                                        f"the forecast needs {need:.0f})", now)

    # 1. Current forecast.
    get_fc = fetch.get("forecast") or (lambda: openmeteo.fetch_batched(
        openmeteo.FORECAST_API, sts, lambda b: openmeteo.forecast_query(b, models), budget, FORECAST_BATCH, log=log))
    forecasts, failed = get_fc()
    forecasts = scrub(forecasts)
    log(f"open-meteo: forecasts for {len(forecasts)} of {len(sts)} stations")
    if not forecasts:
        return fallback(cache, out_dir, next(iter(failed.values()), "no forecasts"), now)
    if any(openmeteo.CAP_REACHED in str(why) for why in failed.values()):
        return fallback(cache, out_dir, f"Open-Meteo call cap for today reached after {len(forecasts)} of "
                                        f"{len(sts)} forecasts", now)

    # 2. Verification history: once per UTC day, then from the cache. Stations whose fetch failed are retried once
    # more that day; meanwhile (and after that) they use the previous day's history. A run that can't trust the
    # ledger fetches none (its ledger says the day's tries are used up).
    day = now.date().isoformat()
    history = load_history_cache(cache, day)
    missing = [s for s in sts if s["t"] not in history]
    if missing and ledger["history_tries"] < HISTORY_TRIES_PER_DAY:
        ledger["history_tries"] += 1
        start, end = history_window(now)
        get_hist = fetch.get("history") or (lambda: openmeteo.fetch_batched(
            openmeteo.PREVIOUS_RUNS_API, missing, lambda b: openmeteo.history_query(b, models, start, end),
            budget, HISTORY_BATCH, log=log))
        got, _ = get_hist()
        # A per-location error object is a failed station for this run: not cached, so it is retried and meanwhile
        # uses yesterday's history.
        got = {t: h for t, h in scrub(got).items() if isinstance(h, dict) and not h.get("error")}
        history.update(got)
        if got:
            save_history_cache(cache, day, history)
    elif missing:
        log(f"open-meteo: no history fetch for {len(missing)} stations this run (failed {HISTORY_TRIES_PER_DAY}x today, "
            "or today's spend is unknown)")
    still = [s["t"] for s in sts if s["t"] not in history]
    if still:
        # Yesterday's history is still a fine record of skill; better than priors alone.
        old = previous_history_cache(cache, day)
        history.update({t: old[t] for t in still if t in old})
    log(f"open-meteo: verification history for {len(history)} of {len(sts)} stations "
        f"(~{budget.total:.0f} calls this run, ~{ledger['calls'] + budget.total:.0f} today)")

    # 3. What SNOTEL observed over the same window.
    start = (now.date() - timedelta(days=WINDOW_DAYS + 2)).isoformat()
    obs = scrub((fetch.get("obs") or (lambda: fetch_obs(sts, start, now.date().isoformat(), budget.time_left)))())

    stations = [{
        "t": s["t"], "name": s["name"], "offset_h": std_offset_hours(s["st"], s["lat"], s["lon"]),
        "forecast": forecasts.get(s["t"]) or {"error": True, "reason": clean_text(failed.get(s["t"], "no forecast"))},
        "history": history.get(s["t"]), "obs": obs.get(s["t"]), "recent": s.get("dDepth3"),
    } for s in sts]
    cache.mkdir(parents=True, exist_ok=True)
    inp = cache / "engine-input.json"
    inp.write_text(json.dumps({"built": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "window_days": WINDOW_DAYS,
                               "stations": stations}, separators=(",", ":"), allow_nan=False))
    if (out_dir / "forecast").exists():
        shutil.rmtree(out_dir / "forecast")
    limit = round(max(ENGINE_SECONDS[0], min(ENGINE_SECONDS[1], budget.time_left())))
    try:
        res = subprocess.run([str(engine), "build", "--input", str(inp), "--out", str(out_dir)],
                             capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        return fallback(cache, out_dir, f"engine timed out after {limit} s", now)
    except OSError as e:
        return fallback(cache, out_dir, f"engine failed to start: {e}", now)
    finally:
        inp.unlink(missing_ok=True)
    log(res.stderr.strip())
    if res.returncode != 0:
        return fallback(cache, out_dir, f"engine failed: {res.stderr.strip()[-300:]}", now)
    n = built_sites(out_dir)
    if n == 0:
        # A build with no stations is a failure: never published as ok, never the 24-hour fallback.
        return fallback(cache, out_dir, f"engine built 0 of {len(sts)} stations", now)
    save_last_good(cache, out_dir)
    return "ok"


def ensure(cache, out_dir, now):
    """After the forecast step: if it left no readable forecast.json (it was killed before it could write one), write
    the fallback and return its status. None if forecast.json was already in place."""
    try:
        if json.loads((out_dir / "forecast.json").read_text()).get("status") in ("ok", "stale", "unavailable"):
            return None
    except Exception:
        pass
    out_dir.mkdir(parents=True, exist_ok=True)
    return fallback(cache, out_dir, "the forecast step did not finish", now)


class Stopped(BaseException):
    """The step was told to stop: its own HARD_SECONDS alarm, or SIGTERM/SIGINT from `timeout` or the runner. A
    BaseException, so no `except Exception` on the way up swallows it."""


def _stop(signum, frame):
    if signum == signal.SIGALRM:
        raise Stopped(f"the forecast step ran past its {HARD_SECONDS // 60}-minute limit")
    raise Stopped(f"the forecast step was stopped ({signal.Signals(signum).name})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=str(ROOT / "web" / "public" / "data"))
    p.add_argument("--states", default=",".join(FORECAST_STATES))
    p.add_argument("--engine", default=str(ROOT / "engine" / "target" / "release" / "snow-engine"))
    p.add_argument("--cache", default=str(ROOT / ".cache" / "forecast"))
    p.add_argument("--ensure", action="store_true",
                   help="only make sure forecast.json exists (the last good one, or unavailable); sends no request")
    a = p.parse_args()
    out, cache = pathlib.Path(a.out), pathlib.Path(a.cache)
    if a.ensure:
        try:
            status = ensure(cache, out, datetime.now(timezone.utc))
        except Exception as e:
            log(f"could not make sure a forecast is published: {type(e).__name__}: {e}")
            status = "missing"
        if status:
            print(f"::warning::The forecast step left no forecast.json; the forecast is {status}.")
        return
    handlers = {sig: signal.signal(sig, _stop) for sig in (signal.SIGALRM, signal.SIGTERM, signal.SIGINT)}
    signal.alarm(HARD_SECONDS)
    try:
        status = build(out, a.states.split(","), pathlib.Path(a.engine), cache)
    except (Exception, Stopped, KeyboardInterrupt) as e:  # never fail the deploy: still leave a forecast.json behind
        signal.alarm(0)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)  # the fallback takes a moment; let it finish
        why = str(e) if isinstance(e, Stopped) else f"forecast step error: {type(e).__name__}"
        log(why if isinstance(e, Stopped) else f"{why}: {e}")
        try:
            status = fallback(cache, out, why, datetime.now(timezone.utc))
        except Exception:
            status = "unavailable"
    finally:
        signal.alarm(0)
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
    if status != "ok":
        print(f"::warning::Forecast is {status}; the site deploys without a fresh forecast.")


if __name__ == "__main__":
    main()
