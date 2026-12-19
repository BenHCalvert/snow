#!/usr/bin/env python3
"""Stand-in for `snow-engine` in the pipeline tests (no Rust build needed).

Behaviour is chosen by environment variables:
  FAKE_ENGINE_MODE   ok (default) | exit1 | hang | models_fail | models_hang | sigkill | zero (builds no station)
  FAKE_ENGINE_CAPTURE  if set, `build` copies its --input file to this path before doing anything else
"""
import json
import os
import pathlib
import signal
import sys
import time

MODELS = ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus", "ecmwf_ifs025", "ecmwf_aifs025_single",
          "gfs_seamless", "icon_seamless", "gem_seamless"]  # same 8 ids as `snow-engine models`


def arg(name):
    a = sys.argv
    return a[a.index(name) + 1]


def main():
    mode = os.environ.get("FAKE_ENGINE_MODE", "ok")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "models":
        if mode == "models_fail":
            print("boom", file=sys.stderr)
            return 1
        if mode == "models_hang":
            time.sleep(3600)
        print(json.dumps([{"id": m} for m in MODELS]))
        return 0
    if cmd != "build":
        return 2
    inp = pathlib.Path(arg("--input"))
    cap = os.environ.get("FAKE_ENGINE_CAPTURE")
    if cap:
        pathlib.Path(cap).write_text(inp.read_text())
    if mode == "exit1":
        print("engine exploded", file=sys.stderr)
        return 1
    if mode == "hang":
        time.sleep(3600)
    if mode == "sigkill":
        os.kill(os.getpid(), signal.SIGKILL)
    data = json.loads(inp.read_text())
    out = pathlib.Path(arg("--out"))
    (out / "forecast").mkdir(parents=True, exist_ok=True)
    sites, failed = {}, {}
    for s in data["stations"]:
        if s["forecast"].get("error") or mode == "zero":
            failed[s["t"]] = s["forecast"].get("reason", "no forecast")
            continue
        a, b, _ = s["t"].split(":")
        (out / "forecast" / f"{a}_{b}.json").write_text(json.dumps({"t": s["t"]}))
        sites[s["t"]] = {"h0": 0, "s": []}
    (out / "forecast.json").write_text(json.dumps({"status": "ok", "built": data["built"], "sites": sites,
                                                   "failed": failed}))
    print(f"fake engine: {len(sites)} built, {len(failed)} failed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
