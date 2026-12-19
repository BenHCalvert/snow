"""Synthetic web/public/data for the upstream-call counting run (no network).

    python3 web/e2e/upstream/make_data.py

Every station in pipeline/data/drive_times.json gets a record placed near its closest hub, so the in-range counts
per hub and drive time match production. 490:ID:SNTL and 978:ID:SNTL get the engine test fixtures as forecasts.
"""
import json
import math
import pathlib
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[3]
OUT = ROOT / "web" / "public" / "data"
FIX = ROOT / "web" / "src" / "test" / "fixtures"

drive = json.loads((ROOT / "pipeline" / "data" / "drive_times.json").read_text())
hubs = json.loads((ROOT / "pipeline" / "hubs.json").read_text())
hub_at = {h["id"]: h for h in hubs}

trips = sorted({t for tab in drive.values() for t in tab})
stations = []
for i, t in enumerate(trips):
    best = min((tab[t], h) for h, tab in drive.items() if tab.get(t) is not None)
    h = hub_at[best[1]]
    ang = (i * 137.5) % 360
    r = best[0] * 0.45  # degrees, roughly
    stations.append({
        "t": t, "name": f"Site {t.split(':')[0]}", "st": t.split(":")[1], "elev": 7000,
        "lat": round(h["lat"] + r * math.sin(math.radians(ang)) * 0.7, 4),
        "lon": round(h["lon"] + r * math.cos(math.radians(ang)), 4),
        "depth": 30, "dDepth3": 2, "dDepth7": 4, "swe": 8, "dSwe7": 1, "pctMed": 90, "tmax3": 30, "tmin3": 10,
        "asof": "2026-12-18", "stale": False,
    })
for s in stations:
    if s["t"] == "490:ID:SNTL":
        s.update(lat=43.87, lon=-114.71, elev=8790, name="Galena Summit")

OUT.mkdir(parents=True, exist_ok=True)
(OUT / "stations.json").write_text(json.dumps(stations))
for h in hubs:
    h["drive"] = drive.get(h["id"], {})
(OUT / "hubs.json").write_text(json.dumps(hubs))
now = datetime.now(timezone.utc)
(OUT / "meta.json").write_text(json.dumps({"built": (now - timedelta(hours=1)).isoformat(timespec="minutes"),
                                           "wy": 2027, "stations": len(stations), "reporting": len(stations)}))
fc = json.loads((FIX / "forecast.json").read_text())
(OUT / "forecast.json").write_text(json.dumps(fc))
(OUT / "forecast").mkdir(exist_ok=True)
det = json.loads((FIX / "490_ID.json").read_text())
(OUT / "forecast" / "490_ID.json").write_text(json.dumps(det))
(OUT / "forecast" / "978_ID.json").write_text(json.dumps({**det, "t": "978:ID:SNTL"}))
print(f"wrote {len(stations)} stations, forecast sites {list(fc['sites'])}, detail built {det['built']}")
