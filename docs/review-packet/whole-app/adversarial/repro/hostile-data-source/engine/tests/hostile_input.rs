//! Adversarial review (hostile data source): what one malformed Open-Meteo response or station record does to
//! the engine. Each test states the behavior the spec requires (specs.md T5, T9, T18, F12, F40); a failing test
//! is a confirmed finding.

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

/// Same as above, through the CLI the Action runs: the good stations must still be written.
#[test]
fn cli_survives_one_hostile_station() {
    let dir = std::env::temp_dir().join(format!("snow-engine-hostile-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "1:ID:SNTL", "name": "Hostile", "offset_h": -7,
        "forecast": response(&["2026-12-18T07:00", "2026-12-18T05:00"]),
    }));
    let path = dir.join("in.json");
    std::fs::write(&path, input.to_string()).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_snow-engine"))
        .args(["build", "--input", path.to_str().unwrap(), "--out", dir.to_str().unwrap()])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    std::fs::remove_dir_all(&dir).ok();
    assert!(out.status.success(), "exit {:?}: {}", out.status.code(), stderr.lines().next().unwrap_or(""));
}

/// T18: Python's json module reads `1e999` (valid JSON) as inf and writes it back as the bare token `Infinity`,
/// which serde_json rejects, so one station's number fails the parse of the whole input.
#[test]
fn cli_survives_a_non_finite_number_in_one_station() {
    let dir = std::env::temp_dir().join(format!("snow-engine-inf-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "2:ID:SNTL", "name": "Hostile", "offset_h": -7, "forecast": response(&["2026-12-18T07:00"]),
    }));
    // What `json.dumps` writes for float('inf') coming from an upstream `1e999`.
    let text = input.to_string().replacen(
        "\"precipitation_gfs_seamless\":[0.1]",
        "\"precipitation_gfs_seamless\":[Infinity]",
        1,
    );
    assert!(text.contains("Infinity"));
    let path = dir.join("in.json");
    std::fs::write(&path, text).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_snow-engine"))
        .args(["build", "--input", path.to_str().unwrap(), "--out", dir.to_str().unwrap()])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    std::fs::remove_dir_all(&dir).ok();
    assert!(out.status.success(), "whole build failed: {}", stderr.lines().next().unwrap_or(""));
}

/// T18: a 200-deep nested array anywhere in one station's raw Open-Meteo response (valid JSON, and Python's
/// json module reads it) trips serde_json's recursion limit for the whole input file.
#[test]
fn cli_survives_deep_nesting_in_one_station() {
    let dir = std::env::temp_dir().join(format!("snow-engine-deep-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "3:ID:SNTL", "name": "Hostile", "offset_h": -7, "forecast": {"x": "NEST"},
    }));
    let nest = format!("{}{}", "[".repeat(200), "]".repeat(200));
    let text = input.to_string().replacen("\"NEST\"", &nest, 1);
    let path = dir.join("in.json");
    std::fs::write(&path, text).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_snow-engine"))
        .args(["build", "--input", path.to_str().unwrap(), "--out", dir.to_str().unwrap()])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    std::fs::remove_dir_all(&dir).ok();
    assert!(out.status.success(), "whole build failed: {}", stderr.lines().next().unwrap_or(""));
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

/// Finite but impossible values (here 40" of water per hour from one model, every hour) are accepted and
/// published as an `ok` forecast, which also becomes the 24-hour last-good fallback.
#[test]
fn implausible_precipitation_is_published_as_truth() {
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
    let f3 = index.sites["978:ID:SNTL"].f3.unwrap_or(0.0);
    assert!(f3 < 600.0, "published 72-hour snow forecast {f3} inches with status {}", index.status);
}
