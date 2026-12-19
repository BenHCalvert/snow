"""Fetch current SNOTEL data for the West and write the static JSON the web app reads.

    python3 pipeline/build_data.py [--out web/public/data] [--states ID,OR]

Writes:
  stations.json         one record per station with current metrics (map + list)
  hubs.json             hub cities + drive times (copied from pipeline/)
  series/<id>_<st>.json this season, last season, and median SWE/depth by day of water year (charts)
  meta.json             build time and counts

NRCS data is checked on the way in: a station with a malformed triplet or coordinates outside the West is skipped
(and logged), non-numeric values, negative snow depth or SWE, and values dated after today are treated as missing, and
the JSON written is strict (no NaN or Infinity, which browsers can't parse). If NRCS fails, the step fails (so the
previous site stays live) and the error is logged with upstream text kept from starting a workflow command. A state with no stations, or a snapshot missing many of the
stations the hubs list, is flagged with a ::warning:: in the Actions log; the deploy still goes ahead.
"""
import argparse
import json
import pathlib
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from guards import clean_text, finite, no_workflow_commands  # noqa: E402
from metrics import (align_to_wy, change_over, in_west, is_stale, last_valid,  # noqa: E402
                     pct_of_median, std_offset_hours, valid_triplet, water_year, wy_start)
from snotel_api import WESTERN_STATES, daily, stations  # noqa: E402

ROOT = pathlib.Path(__file__).parent
BATCH = 25
NON_NEGATIVE = ("WTEQ", "SNWD")  # SWE and snow depth can't be below zero; a negative reading is a sensor fault
# Below these shares the log gets a warning: of the stations the hubs list (a big drop in what NRCS returned), and of
# published stations that reported in the last 2 days (some are always down, so this one is loose).
WARN_COVERAGE = 0.9
WARN_REPORTING = 0.5


def warn(msg):
    print(f"::warning::{msg}", flush=True)


def number(v):
    return v if finite(v) else None


def station_ok(s, states):
    """T5: triplet `<n>:<ST>:SNTL` (it becomes a file name), state requested, coordinates finite and in the West."""
    if not isinstance(s, dict):
        return False
    t = s.get("stationTriplet")
    return valid_triplet(t) and s.get("stateCode") in states and t.split(":")[1] == s["stateCode"] \
        and in_west(s.get("latitude"), s.get("longitude"))


def clean_values(d, latest):
    """{element: {date: (value, median)}} with non-numbers, and negative depth or SWE, as None. Dates after `latest`
    (ISO) are dropped: a reading from the future would show as current and never go stale."""
    out = {}
    for e, by_day in d.items():
        rows = {}
        for k, v in by_day.items():
            if not k <= latest:
                continue
            ok = isinstance(v, (list, tuple)) and len(v) == 2
            value, median = (number(v[0]), number(v[1])) if ok else (None, None)
            if e in NON_NEGATIVE and value is not None and value < 0:
                value = None
            rows[k] = (value, median)
        out[e] = rows
    return out


def fetch_stations(states):
    """Active SNTL stations for each state, validated and without duplicates."""
    sts, seen = [], set()
    for st in states:
        got = stations(st)
        if not got:
            warn(f"NRCS returned no stations for {st}; it is missing from this snapshot.")
        for s in got:
            if not station_ok(s, states):
                print(f"skipping station with bad metadata: {clean_text(json.dumps(s)[:300])}", file=sys.stderr)
            elif s["stationTriplet"] not in seen:
                seen.add(s["stationTriplet"])
                sts.append(s)
    return sts


def build(out_dir: pathlib.Path, states, now=None):
    now = now or datetime.now(timezone.utc)
    today = now.date()
    wy = water_year(today)
    start = wy_start(wy - 1).isoformat()  # last season + this season in one request
    states = list(dict.fromkeys(s.strip().upper() for s in states if s.strip()))
    sts = fetch_stations(states)
    print(f"{len(sts)} stations; fetching {start}..{today}", file=sys.stderr)

    batches = [[s["stationTriplet"] for s in sts[i:i + BATCH]] for i in range(0, len(sts), BATCH)]
    raw = {}
    failed = threading.Event()

    def fetch(batch):
        # Once a batch has failed the step fails anyway; batches not yet started send nothing to a struggling NRCS.
        if failed.is_set():
            raise RuntimeError("skipped: an earlier NRCS batch failed")
        try:
            return daily(batch, ["WTEQ", "SNWD", "TMAX", "TMIN"], start, today.isoformat(), median=True)
        except Exception:
            failed.set()
            raise

    with ThreadPoolExecutor(4) as ex:
        for part in ex.map(fetch, batches):
            raw.update(part)

    series_dir = out_dir / "series"
    series_dir.mkdir(parents=True, exist_ok=True)
    cur_days = (today - wy_start(wy)).days + 1
    prev_days = (wy_start(wy) - wy_start(wy - 1)).days
    records = []
    for s in sts:
        t = s["stationTriplet"]
        d = clean_values(raw.get(t, {}), today.isoformat())
        val = {e: {k: v[0] for k, v in d.get(e, {}).items()} for e in ("WTEQ", "SNWD", "TMAX", "TMIN")}
        med = {k: v[1] for k, v in d.get("WTEQ", {}).items()}
        swe_s = sorted(val["WTEQ"].items())
        dep_s = sorted(val["SNWD"].items())
        swe_dt, swe = last_valid(swe_s)
        dep_dt, dep = last_valid(dep_s)
        asof = max(filter(None, [swe_dt, dep_dt]), default=None)
        tx = [v for k, v in sorted(val["TMAX"].items())[-3:] if v is not None]
        tn = [v for k, v in sorted(val["TMIN"].items())[-3:] if v is not None]
        # Stations report in local standard time, so "days since the last report" counts from their own date.
        local_today = (now + timedelta(hours=std_offset_hours(s["stateCode"], s["latitude"], s["longitude"]))).date()
        records.append({
            "t": t, "name": str(s.get("name") or t), "st": s["stateCode"], "elev": int(number(s.get("elevation")) or 0),
            "lat": round(s["latitude"], 5), "lon": round(s["longitude"], 5),
            "depth": dep, "dDepth3": change_over(dep_s, 3), "dDepth7": change_over(dep_s, 7),
            "swe": swe, "dSwe7": change_over(swe_s, 7),
            "pctMed": pct_of_median(swe, med.get(swe_dt)) if swe_dt else None,
            "tmax3": max(tx) if tx else None, "tmin3": min(tn) if tn else None,
            "asof": asof, "stale": is_stale(asof, local_today),
        })
        # Median is a calendar-day statistic, so last season's dates give the full-year curve.
        series = {
            "t": t, "name": records[-1]["name"], "wy": wy,
            "cur": {"swe": align_to_wy(val["WTEQ"], wy, cur_days), "depth": align_to_wy(val["SNWD"], wy, cur_days)},
            "prev": {"swe": align_to_wy(val["WTEQ"], wy - 1, prev_days),
                     "depth": align_to_wy(val["SNWD"], wy - 1, prev_days)},
            "median": {"swe": align_to_wy(med, wy - 1, prev_days)},
        }
        num, st, _ = t.split(":")
        (series_dir / f"{num}_{st}.json").write_text(json.dumps(series, separators=(",", ":"), allow_nan=False))

    (out_dir / "stations.json").write_text(json.dumps(records, separators=(",", ":"), allow_nan=False))
    hubs = json.loads((ROOT / "hubs.json").read_text())
    drive = json.loads((ROOT / "data" / "drive_times.json").read_text())
    for h in hubs:
        h["drive"] = drive.get(h["id"], {})
    (out_dir / "hubs.json").write_text(json.dumps(hubs, separators=(",", ":")))
    reporting = sum(not r["stale"] for r in records)
    (out_dir / "meta.json").write_text(json.dumps({
        "built": now.isoformat(timespec="minutes"), "wy": wy, "stations": len(records), "reporting": reporting}))
    print(f"wrote {len(records)} stations to {out_dir}", file=sys.stderr)
    check_completeness(records, drive, states, reporting)


def check_completeness(records, drive, states, reporting):
    """Warn (never block: that is a product decision) when the snapshot looks much thinner than usual."""
    published = {r["t"] for r in records}
    wanted = {t for table in drive.values() for t in table if t.split(":")[1] in states}
    if wanted and len(wanted & published) < WARN_COVERAGE * len(wanted):
        warn(f"Only {len(wanted & published)} of the {len(wanted)} stations the hubs list are in this snapshot.")
    if records and reporting < WARN_REPORTING * len(records):
        warn(f"Only {reporting} of {len(records)} stations reported in the last 2 days; the rest show as stale.")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=str(ROOT.parent / "web" / "public" / "data"))
    p.add_argument("--states", default=",".join(WESTERN_STATES))
    a = p.parse_args()
    try:
        build(pathlib.Path(a.out), a.states.split(","))
    except Exception:  # fail the step; the traceback can carry upstream text, so keep it from running log commands
        print(no_workflow_commands(traceback.format_exc()), file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
