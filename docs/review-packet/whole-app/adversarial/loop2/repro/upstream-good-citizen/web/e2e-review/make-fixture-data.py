"""Synthetic web/public/data for upstream-loop2.cjs (review only): every station in the committed drive-time tables,
placed near a hub, plus the engine's test fixtures as the published forecast (built > 6 h ago)."""
import json, pathlib, random, shutil
root = pathlib.Path(__file__).resolve().parents[2]
out = root / "web/public/data"; (out / "forecast").mkdir(parents=True, exist_ok=True); (out / "series").mkdir(exist_ok=True)
hubs = json.load(open(root / "pipeline/hubs.json")); drive = json.load(open(root / "pipeline/data/drive_times.json"))
random.seed(1); pos = {}
for h in hubs:
    for t in drive.get(h["id"], {}):
        pos.setdefault(t, (h["lat"] + random.uniform(-1.5, 1.5), h["lon"] + random.uniform(-1.5, 1.5)))
recs = [{"t": t, "name": f"Site {t}", "st": t.split(":")[1], "elev": 7000, "lat": round(a, 5), "lon": round(b, 5),
         "depth": 30, "dDepth3": 1, "dDepth7": 2, "swe": 8, "dSwe7": 1, "pctMed": 90, "tmax3": 30, "tmin3": 10,
         "asof": "2026-12-18", "stale": False} for t, (a, b) in pos.items()]
json.dump(recs, open(out / "stations.json", "w"))
for h in hubs:
    h["drive"] = drive.get(h["id"], {})
json.dump(hubs, open(out / "hubs.json", "w"))
json.dump({"built": "2026-12-19T03:17+00:00", "wy": 2027, "stations": len(recs), "reporting": len(recs)}, open(out / "meta.json", "w"))
shutil.copy(root / "web/src/test/fixtures/forecast.json", out / "forecast.json")
shutil.copy(root / "web/src/test/fixtures/490_ID.json", out / "forecast/490_ID.json")
