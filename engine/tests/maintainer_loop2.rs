//! Future-maintainer review, loop 2 (M-1, M-7, M-9). The pipeline -> engine input is a JSON contract with string
//! keys on the Python side (pipeline/build_forecast.py) and serde structs here, where unknown keys are accepted.
//! A key renamed on one side must not be dropped without a trace; pipeline/tests/test_engine_contract.py checks the
//! pipeline's side against these structs. The rest pins bounds that no other test reached.

mod common;

use serde_json::json;
use snow_engine::obs::{observed, ObsInput};
use snow_engine::publish::{build, keys_of, parse_input, valid_triplet, BuildInput, StationInput, MAX_WINDOW_DAYS};

fn build_from(input: &serde_json::Value) -> snow_engine::publish::Index {
    build(&parse_input(&input.to_string()).expect("input parses")).expect("build runs").0
}

/// M-1: the pipeline renames `obs` (e.g. to `observed`). The build still succeeds, but the station's warning says
/// which key was ignored and that its history had nothing to be graded against.
#[test]
fn a_misspelled_station_key_is_named_in_the_warnings() {
    let mut input = common::build_input();
    let galena = input["stations"][0].as_object_mut().unwrap();
    let obs = galena.remove("obs").unwrap();
    galena.insert("observed".into(), obs);
    let index = build_from(&input);
    let w = &index.warnings["490:ID:SNTL"];
    assert!(w.contains("ignored input keys the engine doesn't read: observed"), "{w}");
    assert!(w.contains("no observations to grade its history against"), "{w}");
    assert!(index.sites.contains_key("490:ID:SNTL"), "still built, on fallback weights");
}

#[test]
fn a_misspelled_observation_key_is_named_in_the_warnings() {
    let mut input = common::build_input();
    let obs = input["stations"][0]["obs"].as_object_mut().unwrap();
    let prec = obs.remove("prec").unwrap();
    obs.insert("precip".into(), prec);
    let w = &build_from(&input).warnings["490:ID:SNTL"];
    assert!(w.contains("ignored input keys the engine doesn't read: obs.precip"), "{w}");
}

#[test]
fn history_without_observations_is_a_warning_not_silence() {
    let mut input = common::build_input();
    input["stations"][0].as_object_mut().unwrap().remove("obs");
    let w = &build_from(&input).warnings["490:ID:SNTL"];
    assert!(w.starts_with("no observations to grade its history against, using "), "{w}");
}

#[test]
fn the_pipelines_keys_raise_no_warning() {
    // common::build_input sends the keys pipeline/build_forecast.py sends; Galena has history and observations.
    let parsed = parse_input(&common::build_input().to_string()).unwrap();
    assert!(parsed.ignored_keys.is_empty() && parsed.ignored_station_keys.is_empty());
    assert!(build(&parsed).unwrap().0.warnings.is_empty());
}

#[test]
fn unknown_top_level_keys_are_kept_for_the_cli_to_print() {
    let mut input = common::build_input();
    input["window"] = json!(30); // meant window_days: the build would silently use the default 60
    let parsed = parse_input(&input.to_string()).unwrap();
    assert_eq!(parsed.ignored_keys, vec!["window".to_string()]);
    assert_eq!(parsed.window_days, 60);
}

/// The key lists come from serde, so they follow renames and new fields. These are the keys the pipeline sends.
#[test]
fn input_keys_are_the_struct_fields() {
    assert_eq!(keys_of::<BuildInput>(), ["built", "window_days", "bias_correct", "stations"]);
    assert_eq!(keys_of::<StationInput>(), ["t", "name", "offset_h", "forecast", "history", "obs", "recent"]);
    assert_eq!(keys_of::<ObsInput>(), ["prec", "tmax", "tmin"]);
}

/// M-7, T5: pipeline/metrics.py TRIPLET allows 1 to 10 ASCII digits, like this.
#[test]
fn triplet_ids_are_1_to_10_ascii_digits() {
    assert!(valid_triplet("1234567890:ID:SNTL"));
    assert!(!valid_triplet("12345678901:ID:SNTL"));
    assert!(!valid_triplet("\u{661}\u{662}:ID:SNTL"));
    assert!(!valid_triplet("12:\u{130}D:SNTL"));
}

/// M-9, T18: the verification window is 1 to 366 days.
#[test]
fn window_days_is_bounded_at_a_year() {
    assert_eq!(MAX_WINDOW_DAYS, 366);
    let mut input = common::build_input();
    input["window_days"] = json!(367);
    let err = build(&parse_input(&input.to_string()).unwrap()).unwrap_err();
    assert_eq!(err, "window_days must be 1 to 366");
    input["window_days"] = json!(366);
    assert!(build(&parse_input(&input.to_string()).unwrap()).is_ok());
}

/// M-9, T9: a forecast axis longer than 18 days fails that station (the pipeline asks for 9).
#[test]
fn a_forecast_longer_than_18_days_fails_the_station() {
    let mut input = common::build_input();
    let galena = input["stations"][0].clone();
    for (t, days) in [("1:ID:SNTL", 18), ("2:ID:SNTL", 19)] {
        let mut s = galena.clone();
        s["t"] = json!(t);
        let n = days * 24;
        let start = snow_engine::time::parse_utc("2026-12-17T00:00").unwrap();
        let times: Vec<String> =
            (0..n).map(|i| snow_engine::time::utc_string(start + i as i64 * 3600)[..16].to_string()).collect();
        s["forecast"] = json!({"utc_offset_seconds": 0, "hourly": {
            "time": times, "precipitation_gfs_seamless": vec![0.0; n], "temperature_2m_gfs_seamless": vec![20.0; n]}});
        input["stations"].as_array_mut().unwrap().push(s);
    }
    let index = build_from(&input);
    assert!(index.sites.contains_key("1:ID:SNTL"), "{:?}", index.failed.get("1:ID:SNTL"));
    assert_eq!(index.failed["2:ID:SNTL"], "hourly.time has 456 entries, more than 432");
}

/// M-9, ruling M7: observed temperatures beyond US records (-80 to 130 °F) are a bad sensor, treated as missing.
#[test]
fn observed_temperatures_beyond_us_records_are_missing() {
    let day = |v: f64| [("2026-12-10".to_string(), v)].into_iter().collect();
    let o = |tmax: f64, tmin: f64| {
        let d = observed(&ObsInput { prec: Default::default(), tmax: day(tmax), tmin: day(tmin) });
        d.values().next().map(|d| (d.tmax, d.tmin)).unwrap_or_default()
    };
    assert_eq!(o(130.0, -80.0), (Some(130.0), Some(-80.0)));
    assert_eq!(o(131.0, -81.0), (None, None));
}
