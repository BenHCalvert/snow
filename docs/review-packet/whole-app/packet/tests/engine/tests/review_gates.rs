//! Review-packet gates (docs/review-packet/whole-app/packet/gates.md). Each test names the spec items it enforces
//! (docs/review-packet/whole-app/specs.md). A gate that fails against the current code is a finding: it is kept as
//! is and reported FAILING, never weakened to pass.

mod common;

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::process::Command;

use serde_json::{json, Value};
use snow_engine::calls::Call;
use snow_engine::hourly::{parse_open_meteo, Parsed};
use snow_engine::model::{prior, MODELS};
use snow_engine::publish::{build, detail_file, BuildInput};
use snow_engine::slr::{snow_fraction, snow_ratio, split};
use snow_engine::weights::Config;

/// A minimal, well-formed Open-Meteo forecast for one model with the given time stamps.
fn om(times: &[&str]) -> Value {
    let n = times.len();
    json!({
        "utc_offset_seconds": 0,
        "hourly": {
            "time": times,
            "precipitation_gfs_seamless": vec![0.01; n],
            "temperature_2m_gfs_seamless": vec![20.0; n],
        }
    })
}

/// Runs `f`, turning a panic into `Err("panicked: ...")` so a gate reports a finding instead of aborting the suite.
fn no_panic<T>(f: impl FnOnce() -> T) -> Result<T, String> {
    let prev = std::panic::take_hook();
    std::panic::set_hook(Box::new(|_| {}));
    let r = catch_unwind(AssertUnwindSafe(f));
    std::panic::set_hook(prev);
    r.map_err(|e| {
        let msg = e
            .downcast_ref::<String>()
            .cloned()
            .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
            .unwrap_or_default();
        format!("panicked: {msg}")
    })
}

// ---------------------------------------------------------------------------------------------------------------
// G-E1  T9, F12: an Open-Meteo time axis that runs backwards is rejected cleanly (no panic, no huge allocation).
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_t9_out_of_order_time_axis_fails_cleanly() {
    // T9 Validate: "`hourly.time` strictly increasing". One stamp an hour early, and one a day early.
    let cases = [
        ["2026-12-18T07:00", "2026-12-18T08:00", "2026-12-18T06:00"],
        ["2026-12-18T07:00", "2026-12-18T08:00", "2026-12-17T00:00"],
    ];
    let mut bad = Vec::new();
    for times in cases {
        let v = om(&times);
        let r = no_panic(|| parse_open_meteo(&v).map(|p: Parsed| p.vars.values().map(Vec::len).max().unwrap_or(0)));
        if !matches!(r, Ok(Err(_))) {
            bad.push(format!("{times:?} -> {r:?}"));
        }
    }
    assert!(bad.is_empty(), "expected a clean Err for a backwards time axis: {bad:#?}");
}

// ---------------------------------------------------------------------------------------------------------------
// G-E2  T9, F12: the time axis is bounded. T9: "Time axis length <= forecast 9 days x 24 h (history 62 days x 24 h)
// plus slack". Two years of hours is far past any slack, and must be refused rather than allocated.
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_t9_time_axis_length_is_bounded() {
    let v = om(&["2026-12-18T00:00", "2028-12-18T00:00"]);
    let r = no_panic(|| parse_open_meteo(&v).map(|p| p.vars.values().map(Vec::len).max().unwrap_or(0)));
    assert!(matches!(r, Ok(Err(_))), "a 2-year hourly axis (17,500+ slots per variable) was accepted: {r:?}");
}

// ---------------------------------------------------------------------------------------------------------------
// G-E3  T18, F40: one hostile station fails alone; the others still build and the build itself succeeds.
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_t18_one_hostile_station_cannot_abort_the_build() {
    let mut input = common::build_input();
    input["stations"].as_array_mut().unwrap().push(json!({
        "t": "666:ID:SNTL", "name": "Hostile", "offset_h": -7,
        "forecast": om(&["2026-12-18T07:00", "2026-12-18T08:00", "2026-12-17T00:00"]),
    }));
    let parsed: BuildInput = serde_json::from_value(input).unwrap();
    let r = no_panic(|| build(&parsed).map(|(index, _)| (index.sites.len(), index.failed.contains_key("666:ID:SNTL"))));
    match r {
        Ok(Ok((sites, hostile_failed))) => {
            assert!(sites >= 2, "good stations should still publish");
            assert!(hostile_failed, "the hostile station should be listed in failed");
        }
        other => panic!("build must isolate a bad station, got {other:?}"),
    }
}

// ---------------------------------------------------------------------------------------------------------------
// G-E4  T5, R7: a detail file name built from a triplet is a bare file name. T5: "triplet only used in file names
// after validation".
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_t5_detail_file_names_cannot_traverse() {
    assert_eq!(detail_file("490:ID:SNTL"), "490_ID.json");
    for hostile in ["../../escape:ID:SNTL", "a/b:ID:SNTL", "..:..:SNTL", "x:ID/../..:SNTL"] {
        let f = detail_file(hostile);
        assert!(
            !f.contains('/') && !f.contains('\\') && !f.split(['/', '\\']).any(|c| c == ".."),
            "{hostile:?} -> {f:?} is not a bare file name"
        );
    }
}

// ---------------------------------------------------------------------------------------------------------------
// G-E5  T5, R7, W9: the CLI never writes outside DIR/forecast/ and DIR/forecast.json, whatever the triplet says.
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_t5_cli_writes_only_inside_out_dir() {
    let base = std::env::temp_dir().join(format!("snow-gate-t5-{}", std::process::id()));
    let out = base.join("a").join("b");
    std::fs::create_dir_all(&out).unwrap();
    let mut input = common::build_input();
    let galena = input["stations"][0].clone();
    let mut hostile = galena.clone();
    hostile["t"] = json!("../../escape:ID:SNTL");
    input["stations"] = json!([galena, hostile]);
    let inp = base.join("in.json");
    std::fs::write(&inp, input.to_string()).unwrap();
    let res = Command::new(env!("CARGO_BIN_EXE_snow-engine"))
        .args(["build", "--input", inp.to_str().unwrap(), "--out", out.to_str().unwrap()])
        .output()
        .unwrap();
    let escaped = base.join("a").join("escape_ID.json");
    let leaked = escaped.exists();
    std::fs::remove_dir_all(&base).ok();
    assert!(res.status.success() || !leaked, "{}", String::from_utf8_lossy(&res.stderr));
    assert!(!leaked, "the engine wrote {} outside the output directory", escaped.display());
}

// ---------------------------------------------------------------------------------------------------------------
// G-E6  C1, C2: the snow ratio and rain/snow split match the README ("8:1 near freezing, up to 13:1 when cold, rain
// above 35°F") and the code doc (all snow <= 32°F, all rain >= 35°F, linear between).
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_c1_c2_snow_ratio_and_split() {
    assert_eq!(snow_ratio(32.0), 8.0, "8:1 near freezing");
    assert_eq!(snow_ratio(-20.0), 13.0, "capped at 13:1");
    assert!((10.0..13.0).contains(&snow_ratio(20.0)), "rises as it gets colder");
    assert_eq!(snow_fraction(32.0), 1.0);
    assert_eq!(snow_fraction(35.0), 0.0);
    assert_eq!(snow_fraction(40.0), 0.0, "rain above 35°F");
    assert!((snow_fraction(33.5) - 0.5).abs() < 1e-9, "linear in between");
    let s = split(1.0, 40.0);
    assert_eq!((s.snow, s.rain), (0.0, 1.0));
}

// ---------------------------------------------------------------------------------------------------------------
// G-E7  C3, C12: the eight named models, and lead-time priors as documented (short-range US models lead days 0-1,
// ECMWF and AIFS lead from day 3).
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_c3_c12_models_and_priors() {
    let mut labels: Vec<&str> = MODELS.iter().map(|m| m.label).collect();
    labels.sort();
    assert_eq!(labels, ["AIFS", "ECMWF", "GEM", "GFS", "HRRR", "ICON", "NBM", "RRFS"]);
    let ranked = |lead: i64| {
        let mut ids: Vec<&str> = MODELS.iter().map(|m| m.id).collect();
        ids.sort_by(|a, b| prior(b, lead).total_cmp(&prior(a, lead)));
        ids
    };
    for lead in [0, 1] {
        let top3 = &ranked(lead)[..3];
        for id in top3 {
            assert!(
                ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus"].contains(id),
                "lead {lead}: {id} in top 3 {top3:?}"
            );
        }
    }
    for lead in [3, 4, 6] {
        let mut top2 = ranked(lead)[..2].to_vec();
        top2.sort();
        assert_eq!(top2, ["ecmwf_aifs025_single", "ecmwf_ifs025"], "lead {lead}");
    }
}

// ---------------------------------------------------------------------------------------------------------------
// G-E8  C13: bias correction is off by default, in the config and when the build input omits it.
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_c13_bias_correction_off_by_default() {
    assert!(!Config::default().bias_correct);
    let input: BuildInput = serde_json::from_value(json!({"built": "2026-12-18T05:30:00Z", "stations": []})).unwrap();
    assert!(!input.bias_correct);
    assert_eq!(input.window_days, 60, "C6: rolling 60 days");
}

// ---------------------------------------------------------------------------------------------------------------
// G-E9  F19: a model whose values are all missing is left out entirely (no zero-snow vote).
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_f19_all_null_model_is_excluded() {
    let v = json!({
        "utc_offset_seconds": 0,
        "hourly": {
            "time": ["2026-12-18T07:00", "2026-12-18T08:00"],
            "precipitation_gfs_seamless": [0.1, 0.1],
            "temperature_2m_gfs_seamless": [20.0, 20.0],
            "precipitation_icon_seamless": [null, null],
            "temperature_2m_icon_seamless": [20.0, 20.0],
        }
    });
    let h = parse_open_meteo(&v).unwrap().hourly("precipitation", "temperature_2m");
    assert!(h.m.contains_key("gfs_seamless"));
    assert!(!h.m.contains_key("icon_seamless"), "an all-null model must not enter the blend");
}

// ---------------------------------------------------------------------------------------------------------------
// G-E10  C17 (Q9 ruling "Docs follow the code"): every ski call the engine can emit is named in the README.
// ---------------------------------------------------------------------------------------------------------------
#[test]
fn gate_c17_readme_lists_every_call() {
    let readme = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../README.md")).unwrap();
    let all = [
        Call::RainRisk,
        Call::Powder,
        Call::Dense,
        Call::CrustRisk,
        Call::StayedCold,
        Call::LightSnow,
        Call::NoNewSnow,
    ];
    // Exhaustive match: adding a Call variant breaks the build here until this list (and the README) cover it.
    for c in all {
        match c {
            Call::RainRisk
            | Call::Powder
            | Call::Dense
            | Call::CrustRisk
            | Call::StayedCold
            | Call::LightSnow
            | Call::NoNewSnow => {}
        }
    }
    let missing: Vec<String> = all
        .iter()
        .map(|c| serde_json::to_value(c).unwrap().as_str().unwrap().to_string())
        .filter(|name| !readme.contains(name.as_str()))
        .collect();
    assert!(missing.is_empty(), "README.md does not name these calls the engine emits: {missing:?}");
}
