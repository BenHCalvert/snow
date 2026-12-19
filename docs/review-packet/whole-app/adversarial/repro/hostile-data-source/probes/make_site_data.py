"""Build web data with build_data.py and a stubbed NRCS. argv[1]=out dir, argv[2]=mode (lat91|inf|good)."""
import json, pathlib, sys
from datetime import date, timedelta
repo = pathlib.Path("/workspace/snow/.claude/worktrees/agent-a13cbb63e49caa047")
sys.path.insert(0, str(repo / "pipeline"))
import build_data as bd
out, mode = pathlib.Path(sys.argv[1]), sys.argv[2]
drive = json.loads((repo / "pipeline/data/drive_times.json").read_text())["boise"]
near = sorted([t for t, h in drive.items() if h <= 4])[:8]
d1 = date.today().isoformat()
sts = [{"stationTriplet": t, "name": f"Station {t}", "stateCode": t.split(":")[1], "elevation": 7000,
        "latitude": 44.0 + i * 0.1, "longitude": -115.5 + i * 0.1} for i, t in enumerate(near)]
vals = {t: {"SNWD": {d1: (30.0 + i, None)}, "WTEQ": {d1: (8.0, 10.0)}} for i, t in enumerate(near)}
if mode == "lat91":
    sts[0]["latitude"] = 91.0
if mode == "inf":
    vals[near[0]]["SNWD"][d1] = (json.loads("1e999"), None)
bd.stations = lambda st: [s for s in sts if s["stateCode"] == st]
bd.daily = lambda batch, *a, **k: {t: vals[t] for t in batch if t in vals}
bd.build(out, sorted({s["stateCode"] for s in sts}))
