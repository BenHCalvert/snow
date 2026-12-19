//! Confused-client probes (adversarial review): the CLI and the functions behind the WASM exports called with
//! empty, partial, out-of-order, or repeated input. Each must fail cleanly or degrade, never panic.

mod common;

use std::process::Command;

use serde_json::json;
use snow_engine::blend::{blend, Context};
use snow_engine::hourly::{forecast_from_open_meteo, Hourly};
use snow_engine::model::MODELS;
use snow_engine::weights::Params;

fn bin() -> Command {
    Command::new(env!("CARGO_BIN_EXE_snow-engine"))
}

fn tmp(name: &str) -> std::path::PathBuf {
    let d = std::env::temp_dir().join(format!("snow-cc-{name}-{}", std::process::id()));
    std::fs::create_dir_all(&d).unwrap();
    d
}

/// The published inputs for Galena Summit, as the browser would hold them (SF6).
fn galena(tag: &str) -> (Hourly, Params, Context, i64) {
    let dir = tmp(&format!("galena-{tag}"));
    let input = dir.join("in.json");
    std::fs::write(&input, common::build_input().to_string()).unwrap();
    let out =
        bin().args(["build", "--input", input.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    assert!(out.status.success());
    let d: serde_json::Value =
        serde_json::from_slice(&std::fs::read(dir.join("forecast/490_ID.json")).unwrap()).unwrap();
    let h: Hourly = serde_json::from_value(d["hourly"].clone()).unwrap();
    let p: Params = serde_json::from_value(d["params"].clone()).unwrap();
    let c: Context = serde_json::from_value(d["ctx"].clone()).unwrap();
    std::fs::remove_dir_all(&dir).ok();
    (h, p, c, d["built"].as_i64().unwrap())
}

#[test]
fn cli_flag_without_value_reads_next_flag_as_a_path() {
    // `--input --out x`: the value of --input is taken to be "--out". It fails, but with a confusing message.
    let out = bin().args(["build", "--input", "--out", "x"]).output().unwrap();
    assert!(!out.status.success());
    let err = String::from_utf8_lossy(&out.stderr);
    assert!(err.contains("--out"), "{err}");
}

#[test]
fn cli_flags_in_any_order_and_duplicates_take_the_first() {
    let dir = tmp("order");
    let good = dir.join("good.json");
    let bad = dir.join("bad.json");
    std::fs::write(&good, json!({"built": "2026-12-19T00:00:00Z", "stations": []}).to_string()).unwrap();
    std::fs::write(&bad, "{").unwrap();
    let out = bin()
        .args([
            "build",
            "--out",
            dir.to_str().unwrap(),
            "--input",
            good.to_str().unwrap(),
            "--input",
            bad.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn cli_zero_stations_publishes_status_ok() {
    // Not a crash, but an empty build is labeled "ok": the page then tells every Idaho station it is
    // "next on the list" instead of saying the forecast is unavailable.
    let dir = tmp("empty");
    let input = dir.join("in.json");
    std::fs::write(&input, json!({"built": "2026-12-19T00:00:00Z", "stations": []}).to_string()).unwrap();
    let out =
        bin().args(["build", "--input", input.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    assert!(out.status.success());
    let index: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join("forecast.json")).unwrap()).unwrap();
    assert_eq!(index["status"], "ok");
    assert_eq!(index["sites"].as_object().unwrap().len(), 0);
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn cli_partial_and_truncated_input_fail_with_exit_1() {
    let dir = tmp("partial");
    for (i, body) in
        ["", "{", "{}", r#"{"built":"2026-12-19T00:00:00Z"}"#, r#"{"built":"nope","stations":[]}"#].iter().enumerate()
    {
        let f = dir.join(format!("{i}.json"));
        std::fs::write(&f, body).unwrap();
        let out =
            bin().args(["build", "--input", f.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
        assert_eq!(out.status.code(), Some(1), "input {body:?}");
        assert!(!dir.join("forecast.json").exists(), "input {body:?} wrote an index");
    }
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn cli_station_missing_required_field_fails_the_whole_build() {
    // One station without offset_h makes serde reject the whole input: not "never fatal" per station (T18).
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({"t": "123:ID:SNTL", "name": "No offset"}));
    let dir = tmp("nooffset");
    let f = dir.join("in.json");
    std::fs::write(&f, input.to_string()).unwrap();
    let out = bin().args(["build", "--input", f.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    assert_eq!(out.status.code(), Some(1));
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn cli_duplicate_station_is_consistent_between_index_and_detail() {
    let mut input = common::build_input();
    let first = input["stations"][0].clone();
    input["stations"].as_array_mut().unwrap().push(first);
    let dir = tmp("dup");
    let f = dir.join("in.json");
    std::fs::write(&f, input.to_string()).unwrap();
    let out = bin().args(["build", "--input", f.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    assert!(out.status.success());
    let index: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join("forecast.json")).unwrap()).unwrap();
    assert!(index["sites"]["490:ID:SNTL"].is_object());
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn blend_with_every_model_disabled_does_not_panic() {
    let (h, p, c, built) = galena("all");
    let all: Vec<String> = MODELS.iter().map(|m| m.id.to_string()).collect();
    let b = blend(&h, &p, &c, built, &all);
    assert!(b.used.is_empty());
    assert!(b.days.iter().all(|d| d.snow.is_none()));
    assert!(b.next72.is_none());
}

#[test]
fn blend_with_unknown_and_repeated_disabled_ids() {
    let (h, p, c, built) = galena("unknown");
    let off = vec!["nope".to_string(), "".to_string(), "ecmwf_ifs025".into(), "ecmwf_ifs025".into()];
    let b = blend(&h, &p, &c, built, &off);
    assert!(!b.used.contains(&"ecmwf_ifs025".to_string()));
    assert!(!b.used.is_empty());
}

#[test]
fn blend_with_empty_params_and_empty_hourly() {
    let (h, _, c, built) = galena("empty");
    let b = blend(&h, &Params::default(), &c, built, &[]);
    assert!(b.used.is_empty());
    let empty: Hourly = serde_json::from_value(json!({"t0": 0, "m": {}})).unwrap();
    let b = blend(&empty, &Params::default(), &c, built, &[]);
    assert!(b.days.iter().all(|d| d.snow.is_none()));
}

#[test]
fn blend_with_now_out_of_range() {
    // The WASM export floors `now_ms / 1000` into i64: NaN becomes 0, +-Infinity saturate.
    let (h, p, c, _) = galena("now");
    for now in [0_i64, i64::MAX / 2, i64::MIN / 2, -1] {
        let b = blend(&h, &p, &c, now, &[]);
        assert!(b.days.iter().all(|d| d.snow.is_none()), "now={now}");
    }
}

#[test]
fn from_open_meteo_partial_and_out_of_order() {
    let cases = [
        json!({}),
        json!({"hourly": {}}),
        json!({"hourly": {"time": []}}),
        json!({"hourly": {"time": [1, 2]}}),
        json!({"hourly": {"time": ["2026-12-19T00:00"], "precipitation_ecmwf_ifs025": "x"}}),
        json!({"error": true}),
        json!({"error": "true", "hourly": {"time": ["2026-12-19T00:00"]}}),
    ];
    for v in &cases {
        assert!(forecast_from_open_meteo(v, -25200).is_err(), "{v}");
    }
}

/// FINDING: two hourly stamps out of order make `(last - t0) / HOUR + 1` negative; `as usize` wraps it to a huge
/// length and `vec![None; n]` panics with "capacity overflow" (hourly.rs:135). In the CLI that aborts the whole
/// build (every station), in WASM it traps. Expected: a clean Err for that station.
#[test]
fn from_open_meteo_times_out_of_order_returns_err_not_panic() {
    let v = json!({"hourly": {
        "time": ["2026-12-19T05:00", "2026-12-19T00:00"],
        "precipitation_ecmwf_ifs025": [0.1, 0.2],
        "temperature_2m_ecmwf_ifs025": [20.0, 21.0],
    }});
    let r = std::panic::catch_unwind(|| forecast_from_open_meteo(&v, -25200).map(|h| h.len()));
    assert!(r.is_ok(), "forecast_from_open_meteo panicked on out-of-order times");
}

/// FINDING (same root cause, CLI): one station with out-of-order times takes down every other station's forecast.
#[test]
fn cli_one_station_with_out_of_order_times_fails_only_that_station() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "777:ID:SNTL", "name": "Out of order", "offset_h": -7,
        "forecast": {"hourly": {
            "time": ["2026-12-19T05:00", "2026-12-19T00:00"],
            "precipitation_ecmwf_ifs025": [0.1, 0.2],
            "temperature_2m_ecmwf_ifs025": [20.0, 21.0]
        }}
    }));
    let dir = tmp("ooo");
    let f = dir.join("in.json");
    std::fs::write(&f, input.to_string()).unwrap();
    let out = bin().args(["build", "--input", f.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    let ok = out.status.success() && dir.join("forecast/490_ID.json").exists();
    std::fs::remove_dir_all(&dir).ok();
    assert!(ok, "exit {:?}: {}", out.status.code(), String::from_utf8_lossy(&out.stderr));
}

/// Not a check: with CC_DUMP=<dir>, writes the fixtures the Playwright repro serves (engine output for the
/// test input, and an Open-Meteo response for Galena Summit).
#[test]
fn dump_fixtures_for_browser_repro() {
    let Ok(dir) = std::env::var("CC_DUMP") else { return };
    let dir = std::path::PathBuf::from(dir);
    std::fs::create_dir_all(&dir).unwrap();
    let input = dir.join("in.json");
    std::fs::write(&input, common::build_input().to_string()).unwrap();
    let out =
        bin().args(["build", "--input", input.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    assert!(out.status.success());
    std::fs::write(dir.join("om_galena.json"), common::galena_forecast().to_string()).unwrap();
}
