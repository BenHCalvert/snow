//! Hostile data source (review findings H1, M1, M3, M7; specs T5, T9, T18, F12, F40): one malformed Open-Meteo
//! response or station record fails only that station, never the build, and never allocates without bound.

mod common;

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::process::Command;

use serde_json::{json, Value};
use snow_engine::hourly::parse_open_meteo;
use snow_engine::publish::{build, detail_file, BuildInput};

/// A minimal one-model forecast response with the given `hourly.time` values.
fn response(times: &[&str]) -> Value {
    let n = times.len();
    json!({
        "utc_offset_seconds": 0,
        "hourly": {
            "time": times,
            "precipitation_gfs_seamless": vec![0.1; n],
            "temperature_2m_gfs_seamless": vec![20.0; n],
        }
    })
}

/// T9/F12: "Station fails cleanly; no crash, no huge allocation". Two timestamps out of order.
#[test]
fn reversed_time_axis_is_an_error_not_a_panic() {
    let v = response(&["2026-12-18T07:00", "2026-12-18T05:00"]);
    let r = catch_unwind(AssertUnwindSafe(|| parse_open_meteo(&v).map(|p| p.t0)));
    assert!(r.is_ok(), "parse_open_meteo panicked on an out-of-order time axis");
    assert!(r.unwrap().is_err(), "out-of-order time axis should be rejected");
}

/// T9 bound: "Time axis length <= forecast 9 days x 24 h (history 62 days x 24 h) plus slack".
/// Two timestamps 100 years apart: the parser allocates one slot per hour of the *span*, not per entry.
#[test]
fn time_axis_allocation_is_bounded() {
    let v = response(&["1926-12-18T07:00", "2026-12-18T07:00"]);
    let r = parse_open_meteo(&v);
    let len = r.as_ref().map(|p| p.vars.values().map(Vec::len).max().unwrap_or(0)).unwrap_or(0);
    assert!(
        len <= 62 * 24 + 48,
        "2 timestamps produced {len} hourly slots per variable (x16 bytes x up to 40 variables per station)"
    );
}

/// T18/F40: "nothing in one station's data can abort the whole build"; "Only that station fails".
#[test]
fn one_hostile_station_does_not_abort_the_build() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "1:ID:SNTL", "name": "Hostile", "offset_h": -7,
        "forecast": response(&["2026-12-18T07:00", "2026-12-18T05:00"]),
    }));
    let input: BuildInput = serde_json::from_value(input).unwrap();
    let r = catch_unwind(AssertUnwindSafe(|| build(&input)));
    assert!(r.is_ok(), "one station's out-of-order time axis panicked the whole build");
    let (index, details) = r.unwrap().unwrap();
    assert!(index.failed.contains_key("1:ID:SNTL"));
    assert!(details.iter().any(|d| d.t == "490:ID:SNTL"), "good stations still publish");
}

/// Runs the CLI on `text` as its input file. Returns whether it succeeded, its stderr, the written index (or
/// null), and whether Galena's detail file was written.
fn run_cli(tag: &str, text: &str) -> (bool, String, Value, bool) {
    let dir = std::env::temp_dir().join(format!("snow-engine-{tag}-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("in.json");
    std::fs::write(&path, text).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_snow-engine"))
        .args(["build", "--input", path.to_str().unwrap(), "--out", dir.to_str().unwrap()])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    let index = std::fs::read(dir.join("forecast.json"))
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or(Value::Null);
    let galena = dir.join("forecast/490_ID.json").exists();
    std::fs::remove_dir_all(&dir).ok();
    (out.status.success(), stderr, index, galena)
}

/// Same as above, through the CLI the Action runs: the good stations must still be written.
#[test]
fn cli_survives_one_hostile_station() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "1:ID:SNTL", "name": "Hostile", "offset_h": -7,
        "forecast": response(&["2026-12-18T07:00", "2026-12-18T05:00"]),
    }));
    let (ok, stderr, index, galena) = run_cli("hostile", &input.to_string());
    assert!(ok, "{}", stderr.lines().next().unwrap_or(""));
    assert!(galena && index["failed"]["1:ID:SNTL"].is_string(), "{index}");
}

/// T18: Python's json module reads `1e999` (valid JSON) as inf and writes it back as the bare token `Infinity`
/// (and NaN as `NaN`). Those hours are missing; the rest of the input still parses.
#[test]
fn cli_survives_a_non_finite_number_in_one_station() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "2:ID:SNTL", "name": "Hostile", "offset_h": -7,
        "forecast": response(&["2026-12-18T07:00", "2026-12-18T08:00"]),
    }));
    // What `json.dumps` writes for float('inf') coming from an upstream `1e999`, and for NaN.
    let text = input.to_string().replacen(
        "\"precipitation_gfs_seamless\":[0.1,0.1]",
        "\"precipitation_gfs_seamless\":[Infinity,NaN]",
        1,
    );
    assert!(text.contains("Infinity"));
    let (ok, stderr, index, galena) = run_cli("inf", &text);
    assert!(ok, "whole build failed: {}", stderr.lines().next().unwrap_or(""));
    assert!(galena && index["sites"]["490:ID:SNTL"].is_object(), "{index}");
}

/// T18: a 200-deep nested array anywhere in one station's raw Open-Meteo response (valid JSON, and Python's
/// json module reads it) must not trip serde_json's recursion limit for the whole input file.
#[test]
fn cli_survives_deep_nesting_in_one_station() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "3:ID:SNTL", "name": "Hostile", "offset_h": -7, "forecast": {"x": "NEST"},
    }));
    let nest = format!("{}{}", "[".repeat(200), "]".repeat(200));
    let text = input.to_string().replacen("\"NEST\"", &nest, 1);
    let (ok, stderr, index, galena) = run_cli("deep", &text);
    assert!(ok, "whole build failed: {}", stderr.lines().next().unwrap_or(""));
    assert!(galena && index["failed"]["3:ID:SNTL"].is_string(), "{index}");
}

/// T5 / W9: "triplet only used in file names after validation". Detail files are written to
/// `out/forecast/<detail_file(t)>`.
#[test]
fn detail_file_names_stay_inside_the_forecast_dir() {
    for t in ["../../../pipeline/data/drive:times:SNTL", "/etc/x:ID:SNTL", "a/b:ID:SNTL"] {
        let f = detail_file(t);
        assert!(!f.contains('/') && !f.contains(".."), "{t} -> {f}");
    }
}

/// M7 (ruling: physically impossible hourly values are missing). 40" of water per hour from every model, every
/// hour, is not a forecast: the station has no usable precipitation, so it fails instead of publishing as `ok`.
#[test]
fn implausible_precipitation_is_not_published_as_truth() {
    let mut input = common::build_input();
    let st = &mut input["stations"][1]["forecast"]["hourly"]; // Bogus Basin, no history: equal-ish prior weights
    for (k, v) in st.as_object_mut().unwrap().iter_mut() {
        if k.starts_with("precipitation_") {
            for x in v.as_array_mut().unwrap() {
                if x.is_number() {
                    *x = json!(40.0);
                }
            }
        }
    }
    let input: BuildInput = serde_json::from_value(input).unwrap();
    let (index, _) = build(&input).unwrap();
    let f3 = index.sites.get("978:ID:SNTL").and_then(|s| s.f3);
    assert!(f3.into_iter().all(|f| f < 600.0), "published 72-hour snow forecast {f3:?} inches");
    assert!(index.failed.contains_key("978:ID:SNTL"));
    assert!(index.sites.contains_key("490:ID:SNTL"), "the other station still publishes");
}

/// M7 bounds, inclusive: precipitation 0-12 in, temperature -80 to 130 °F, wind and gusts 0-250 mph. Outside them
/// the hour is missing; inside them nothing changes.
#[test]
fn impossible_hourly_values_are_missing_for_that_hour() {
    let v = json!({
        "utc_offset_seconds": 0,
        "hourly": {
            "time": ["2026-12-18T07:00", "2026-12-18T08:00", "2026-12-18T09:00"],
            "precipitation_gfs_seamless": [12.0, 12.01, -0.01],
            "temperature_2m_gfs_seamless": [-80.0, 130.0, 130.5],
            "wind_speed_10m_gfs_seamless": [250.0, 251.0, -1.0],
            "wind_gusts_10m_gfs_seamless": [0.0, 300.0, 40.0],
        }
    });
    let h = parse_open_meteo(&v).unwrap().hourly("precipitation", "temperature_2m");
    let s = &h.m["gfs_seamless"];
    assert_eq!(s.p, vec![Some(12.0), None, None]);
    assert_eq!(s.t, vec![Some(-80.0), Some(130.0), None]);
    assert_eq!(s.ws, vec![Some(250.0), None, None]);
    assert_eq!(s.wg, vec![Some(0.0), None, Some(40.0)]);
}

/// T11 / M4 (engine side): an upstream error reason is cut before it reaches the published `failed` list.
#[test]
fn upstream_error_text_is_bounded() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "4:ID:SNTL", "name": "Hostile", "offset_h": -7,
        "forecast": {"error": true, "reason": "x".repeat(1_000_000)},
    }));
    let input: BuildInput = serde_json::from_value(input).unwrap();
    let (index, _) = build(&input).unwrap();
    let reason = &index.failed["4:ID:SNTL"];
    assert!(reason.len() <= 250, "{} characters", reason.len());
}

/// T5: a station whose triplet isn't `<digits>:<XX>:SNTL` is listed as failed and never written.
#[test]
fn invalid_triplets_fail_only_that_station() {
    let mut input = common::build_input();
    let galena = input["stations"][0].clone();
    for t in ["../../escape:ID:SNTL", "490:ID:SNTL:x", "490:id:SNTL", "490:ID:COOP", ":ID:SNTL"] {
        let mut s = galena.clone();
        s["t"] = json!(t);
        input["stations"].as_array_mut().unwrap().push(s);
    }
    let input: BuildInput = serde_json::from_value(input).unwrap();
    let (index, details) = build(&input).unwrap();
    for t in ["../../escape:ID:SNTL", "490:ID:SNTL:x", "490:id:SNTL", "490:ID:COOP", ":ID:SNTL"] {
        assert!(index.failed.contains_key(t), "{t}");
        assert!(!index.sites.contains_key(t), "{t}");
    }
    assert!(details.iter().all(|d| d.t == "490:ID:SNTL" || d.t == "978:ID:SNTL"));
}
