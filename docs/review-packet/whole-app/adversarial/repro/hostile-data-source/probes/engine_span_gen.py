import json, sys
years = int(sys.argv[1])
models = ["ecmwf_ifs025","ecmwf_aifs025_single","gfs_seamless","icon_seamless","gem_seamless","ncep_hrrr_conus","ncep_rrfs_conus","ncep_nbm_conus"]
times = ["2026-12-18T00:00", f"{2026+years}-12-18T00:00"]
hourly = {"time": times}
for m in models:
    for v in ["precipitation","temperature_2m","wind_speed_10m","wind_gusts_10m","wind_direction_10m"]:
        hourly[f"{v}_{m}"] = [0.1, 0.1] if v=="precipitation" else [20.0, 20.0]
st = {"t":"1:ID:SNTL","name":"x","offset_h":-7,"forecast":{"utc_offset_seconds":0,"hourly":hourly}}
json.dump({"built":"2026-12-18T05:30:00Z","window_days":60,"stations":[st]}, open(f"in{years}.json","w"))
