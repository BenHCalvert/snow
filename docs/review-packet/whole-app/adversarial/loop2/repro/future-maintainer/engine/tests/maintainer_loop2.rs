//! Future-maintainer review, loop 2. The pipeline -> engine input is an untyped JSON contract
//! (pipeline/build_forecast.py builds it with string keys; engine/src/publish.rs `StationInput` reads it with
//! every field but `t` and `offset_h` defaulted). A key renamed on one side is silently dropped.
//! This test states the contract the review expects and FAILS at 0e1bc12.

mod common;

use snow_engine::publish::{build, parse_input};

/// The pipeline renames `obs` (e.g. to `observed`). Today the build still succeeds, every station loses its
/// verification, and nothing in `failed` or the exit status says so.
#[test]
fn a_misspelled_station_key_is_not_silently_ignored() {
    if std::env::var("REVIEW_MUTATION_RUN").is_ok() {
        return; // the mutation scripts set this so this known failure doesn't mask their results
    }
    let mut input = common::build_input();
    let galena = input["stations"][0].as_object_mut().unwrap();
    let obs = galena.remove("obs").unwrap();
    galena.insert("observed".into(), obs);
    let parsed = parse_input(&input.to_string()).expect("input parses");
    let (index, _) = build(&parsed).expect("build runs");
    let flagged = index.failed.contains_key("490:ID:SNTL")
        || index.warnings.get("490:ID:SNTL").is_some_and(|w| w.contains("observed"));
    assert!(flagged, "unknown key `observed` was dropped without a trace; warnings: {:?}", index.warnings);
}
