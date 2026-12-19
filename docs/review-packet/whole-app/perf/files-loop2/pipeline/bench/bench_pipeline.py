"""Perf review only: time build_data.py and build_forecast.py offline, on recorded/realistic upstream payloads.

    python3 pipeline/bench/bench_pipeline.py --stations STATIONS.json --daily DAILY25.json \
        --engine-input ENGINE_INPUT.json --engine engine/target/release/snow-engine --work DIR

STATIONS.json: one real NRCS /stations response (all SNTL). DAILY25.json: one real NRCS /data response for 25
stations (WTEQ,SNWD,TMAX,TMIN with medians, Oct 1 of last water year to today); every batch is answered with
this response re-keyed to the batch's triplets, so parse cost and output sizes are realistic. ENGINE_INPUT.json:
written by engine/tests/perf_bench.rs (SNOW_BENCH_OUT); its forecast/history/obs payloads stand in for
Open-Meteo and NRCS in build_forecast. No network.
"""
import argparse
import gzip
import json
import pathlib
import resource
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import build_data  # noqa: E402
import build_forecast  # noqa: E402
import openmeteo  # noqa: E402
import snotel_api  # noqa: E402

try:  # loop 2: the real client parses through guards.loads (non-finite numbers become None); loop 1 had json.loads
    from guards import loads as parse_body  # noqa: E402
except ImportError:
    parse_body = json.loads


def rss_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def sizes(paths):
    raw = sum(p.stat().st_size for p in paths)
    gz = sum(len(gzip.compress(p.read_bytes(), 6)) for p in paths)
    return raw, gz


def bench_data(a, out):
    all_st = json.loads(pathlib.Path(a.stations).read_text())
    template = json.loads(pathlib.Path(a.daily).read_text())
    calls = {"stations": 0, "data": 0}

    def fake_get_json(url, timeout=120, tries=4, seconds=None):
        if "/stations?" in url:
            calls["stations"] += 1
            st = url.split("stationTriplets=")[1].split("&")[0].split("%3A")[1]
            return [s for s in all_st if s["stateCode"] == st]
        calls["data"] += 1
        trip = url.split("stationTriplets=")[1].split("&")[0].replace("%3A", ":").split("%2C")
        body = []
        for i, t in enumerate(trip):
            rec = dict(template[i % len(template)])
            rec["stationTriplet"] = t
            body.append(rec)
        return parse_body(json.dumps(body).encode())  # include the parse cost of a real-sized body

    snotel_api.get_json = fake_get_json
    build_data.stations = snotel_api.stations
    build_data.daily = snotel_api.daily
    t = time.perf_counter()
    build_data.build(out, snotel_api.WESTERN_STATES)
    dt = time.perf_counter() - t
    print(f"build_data.build: {dt:.1f} s, NRCS calls {calls}, peak RSS {rss_mb():.0f} MB")
    for f in ("stations.json", "hubs.json", "meta.json"):
        raw, gz = sizes([out / f])
        print(f"  {f}: {raw} bytes, gzip {gz}")
    series = sorted((out / "series").glob("*.json"))
    raw, gz = sizes(series)
    biggest = max(series, key=lambda p: p.stat().st_size)
    print(f"  series: {len(series)} files, total {raw} bytes (gzip {gz}); largest {biggest.name} "
          f"{biggest.stat().st_size} bytes (gzip {len(gzip.compress(biggest.read_bytes(), 6))})")


def bench_budget():
    """Minimum wall time the client-side rate budget adds to a cache-miss run, with zero network latency."""
    clock = [0.0]
    b = openmeteo.Budget(per_minute=500, clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    models = ["m"] * 8
    st = [{"lat": 44.0, "lon": -115.0, "elev": 2500}] * 87
    reqs = [openmeteo.forecast_query(st[i:i + 20], models) for i in range(0, 87, 20)]
    reqs += [openmeteo.history_query(st[i:i + 5], models, "2026-10-17", "2026-12-17") for i in range(0, 87, 5)]
    for q in reqs:
        b.wait_for(openmeteo.query_weight(q))
    fc = sum(openmeteo.query_weight(q) for q in reqs[:5])
    print(f"budget: {len(reqs)} requests, weight {b.total:.0f} (forecast {fc:.0f}, history {b.total - fc:.0f}); "
          f"budget waits alone {clock[0]:.0f} s")


def bench_forecast(a, out):
    inp = json.loads(pathlib.Path(a.engine_input).read_text())["stations"]
    ids = [s for s in json.loads((out / "stations.json").read_text()) if s["st"] == "ID" and (s.get("elev") or 0) > 0]
    n = min(len(ids), len(inp))
    fc = {ids[i]["t"]: inp[i]["forecast"] for i in range(n)}
    hist = {ids[i]["t"]: inp[i]["history"] for i in range(n)}
    obs = {ids[i]["t"]: inp[i]["obs"] for i in range(n)}
    cache = pathlib.Path(a.work) / "cache"
    for run in ("cache miss", "cache hit"):
        t = time.perf_counter()
        status = build_forecast.build(out, ["ID"], pathlib.Path(a.engine), cache, fetch={
            "forecast": lambda: (fc, {}), "history": lambda: (hist, {}), "obs": lambda: obs})
        dt = time.perf_counter() - t
        print(f"build_forecast.build ({run}): {status}, {dt:.1f} s, peak RSS (python) {rss_mb():.0f} MB")
    gz = list(cache.glob("history-*.json.gz"))
    lg = list((cache / "last-good").rglob("*.json"))
    print(f"  history cache: {gz[0].stat().st_size} bytes; last-good: {len(lg)} files, "
          f"{sum(p.stat().st_size for p in lg)} bytes")
    raw, gzs = sizes([out / "forecast.json"])
    print(f"  forecast.json: {raw} bytes, gzip {gzs}")
    det = sorted((out / "forecast").glob("*.json"))
    raw, gzs = sizes(det)
    print(f"  forecast details: {len(det)} files, total {raw} bytes (gzip {gzs}), "
          f"avg gzip {gzs // max(1, len(det))}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--stations", required=True)
    p.add_argument("--daily", required=True)
    p.add_argument("--engine-input", required=True)
    p.add_argument("--engine", required=True)
    p.add_argument("--work", required=True)
    a = p.parse_args()
    out = pathlib.Path(a.work) / "data"
    bench_budget()
    bench_data(a, out)
    bench_forecast(a, out)


if __name__ == "__main__":
    main()
