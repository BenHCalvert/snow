//! Spec audit, loop 2 (SA2-*). Each test encodes one documented claim (README, DECISIONS, the forecast panel's help
//! text) by its spec ID.

use snow_engine::blend::{blend, Context};
use snow_engine::calls::Call;
use snow_engine::hourly::{Hourly, Series};
use snow_engine::time::{parse_utc, HOUR};
use snow_engine::weights::Params;

const MST: i64 = -7 * HOUR;

fn flat(n: usize, p: f64, t: f64) -> Series {
    Series { p: vec![Some(p); n], t: vec![Some(t); n], ..Default::default() }
}

/// 9 days from local midnight Dec 17 MST (07:00 UTC). Index i is stamped t0 + i hours.
fn hourly(models: Vec<(&str, Series)>) -> Hourly {
    Hourly { t0: parse_utc("2026-12-17T07:00").unwrap(), m: models.into_iter().map(|(k, s)| (k.into(), s)).collect() }
}

fn now() -> i64 {
    parse_utc("2026-12-18T05:30").unwrap() // 10:30 PM MST Thu Dec 17: lead 0 = Dec 17, lead 2 = Dec 19
}

fn ctx() -> Context {
    Context { offset: MST, ..Default::default() }
}

/// HRRR's run ends partway through Sat Dec 19 local: 20 hourly temperatures (enough for a daily max/min, 18) but
/// 19 hourly precipitation values (not enough to cover the day, 20). That happens whenever HRRR's 48-hour run ends
/// between about 5 and 7 PM local. It's above freezing (36°F); ECMWF, the only model covering the day,
/// is snowing all day at 28°F.
fn hrrr_ends_on_day_2() -> Hourly {
    let n = 216;
    let mut hrrr = flat(n, 0.0, 36.0);
    for i in 68..n {
        hrrr.p[i] = None;
        hrrr.t[i] = None;
    }
    hourly(vec![("ncep_hrrr_conus", hrrr), ("ecmwf_ifs025", flat(n, 0.03, 28.0))])
}

#[test]
fn c15_c18_a_day_s_high_comes_only_from_models_used_that_day() {
    // README.md:81-82 "A model that doesn't cover a day ... gets no weight that day". README.md:83-84 / panel help
    // "Powder means 4" or more of new snow that day with a high at or below 31°F."
    let b = blend(&hrrr_ends_on_day_2(), &Params::priors(), &ctx(), now(), &[]);
    let sat = &b.days[2];
    assert_eq!(sat.date, "2026-12-19");
    assert!(!sat.w.contains_key("ncep_hrrr_conus"), "precondition: HRRR is 'not used' on Sat");
    assert_eq!(sat.w.get("ecmwf_ifs025"), Some(&1.0), "precondition: ECMWF has all the weight");
    assert!(sat.snow.unwrap() >= 4.0, "precondition: {:?}\" of snow", sat.snow);
    // The only model used this day forecasts a high of 28°F.
    assert_eq!(sat.tmax, Some(28.0), "Sat's high blends in HRRR, which gets no weight that day");
}

#[test]
fn c18_the_call_ignores_models_not_used_that_day() {
    // 6.5" at 28°F under ECMWF alone is Powder by the documented rule. Before SA2-1 was fixed, HRRR's 36°F pulled
    // the blended high to 31.3°F (shown as 31°) and the call was Dense.
    let b = blend(&hrrr_ends_on_day_2(), &Params::priors(), &ctx(), now(), &[]);
    let sat = &b.days[2];
    assert_eq!(
        sat.call,
        Some(Call::Powder),
        "Sat: {:?}\" at a shown high of {:?}°F is called {:?}",
        sat.snow,
        sat.tmax,
        sat.call
    );
}

#[test]
fn c15_a_day_s_low_comes_only_from_models_used_that_day() {
    // Same rule for the low, which drives "Crust risk" and the refreeze tags.
    let b = blend(&hrrr_ends_on_day_2(), &Params::priors(), &ctx(), now(), &[]);
    assert_eq!(b.days[2].tmin, Some(28.0), "Sat's low blends in HRRR, which gets no weight that day");
}

#[test]
fn c15_a_day_nobody_covers_still_has_a_high_and_low() {
    // The snow blend's fallback for the window's ends (no model covers the day: any model counts) applies to the
    // temperatures too, so the last partial day keeps its high and low.
    let n = 6 * 24 + 19; // the window ends 19 hours into Wed Dec 23 local: enough temperatures, not enough precipitation
    let b = blend(
        &hourly(vec![("ecmwf_ifs025", flat(n, 0.0, 20.0)), ("gfs_seamless", flat(n, 0.0, 30.0))]),
        &Params::priors(),
        &ctx(),
        now(),
        &[],
    );
    let last = b.days.iter().find(|d| d.date == "2026-12-23").unwrap();
    assert!(last.snow.is_none() && last.w.is_empty(), "precondition: no model covers the day");
    assert!(last.tmax.is_some_and(|t| (20.0..=30.0).contains(&t)), "{:?}", last.tmax);
    assert!(last.tmin.is_some());
}

// ---------------------------------------------------------------- C11: a station without a record of its own

/// Two stations. "1:ID:SNTL" has 60 wet days where ECMWF's next-day forecast matched the gauge and GFS's was 4x too
/// wet. "2:ID:SNTL" has no usable record of its own: `history2` is its Previous Runs response.
fn two_stations(history2: serde_json::Value) -> (snow_engine::publish::Index, Vec<snow_engine::publish::Detail>) {
    build(two_stations_input(history2))
}

fn build(input: serde_json::Value) -> (snow_engine::publish::Index, Vec<snow_engine::publish::Detail>) {
    let input: snow_engine::publish::BuildInput = serde_json::from_value(input).unwrap();
    snow_engine::publish::build(&input).unwrap()
}

fn two_stations_input(history2: serde_json::Value) -> serde_json::Value {
    use serde_json::{json, Value};
    use snow_engine::time::{date_string, utc_string, DAY};
    let built = "2026-12-18T17:30:00Z";
    let now = parse_utc(built).unwrap();
    let today = (now + MST).div_euclid(DAY);
    let stamp = |t: i64| json!(utc_string(t).trim_end_matches('Z'));
    let fc_times: Vec<Value> = (0..216).map(|i| stamp((today - 1) * DAY + i * HOUR)).collect();
    let forecast = json!({"utc_offset_seconds": 0, "hourly": {
        "time": fc_times,
        "precipitation_ecmwf_ifs025": vec![0.01; 216], "temperature_2m_ecmwf_ifs025": vec![20.0; 216],
        "precipitation_gfs_seamless": vec![0.03; 216], "temperature_2m_gfs_seamless": vec![20.0; 216]}});
    let h_n = 64 * 24;
    let h_times: Vec<Value> = (0..h_n).map(|i| stamp((today - 62) * DAY + i * HOUR)).collect();
    let history1 = json!({"utc_offset_seconds": 0, "hourly": {
        "time": h_times,
        "precipitation_previous_day1_ecmwf_ifs025": vec![1.0 / 24.0; h_n as usize],
        "precipitation_previous_day1_gfs_seamless": vec![4.0 / 24.0; h_n as usize]}});
    let prec: std::collections::BTreeMap<String, f64> =
        (today - 70..=today).map(|d| (date_string(d), (d - today + 100) as f64)).collect();
    json!({"built": built, "stations": [
        {"t": "1:ID:SNTL", "offset_h": -7, "forecast": forecast, "history": history1, "obs": {"prec": prec}},
        {"t": "2:ID:SNTL", "offset_h": -7, "forecast": forecast, "history": history2, "obs": {"prec": prec}}
    ]})
}

#[test]
fn c11_a_station_without_its_own_record_leans_on_the_regional_record_not_the_priors() {
    // README.md:76-77 "A station with a short record leans on the record of every Idaho station combined; with no
    // record anywhere, on lead-time defaults". This holds: station 2 gets the regional record's weights.
    let (_, details) = two_stations(serde_json::json!({"error": true, "reason": "unusable"}));
    let d2 = details.iter().find(|d| d.t == "2:ID:SNTL").unwrap();
    assert!(d2.graded.is_some() && d2.board.iter().all(|r| r.n == 0), "precondition: no record of its own");
    assert_ne!(d2.params, Params::priors());
    // GFS, 4x too wet across the region, drops well below its hand-set prior.
    assert!(d2.params.weight("gfs_seamless", 1) < Params::priors().weight("gfs_seamless", 1) / 2.0);
}

#[test]
fn c11_the_published_warning_names_the_weights_actually_used() {
    // The warning used to read "history unusable, using prior weights" even when, with regional pooling on
    // (DECISIONS #14), the station was weighted by the pooled record, as the test above shows (SA2-7).
    let (index, details) = two_stations(serde_json::json!({"error": true, "reason": "unusable"}));
    let d2 = details.iter().find(|d| d.t == "2:ID:SNTL").unwrap();
    assert_ne!(d2.params, Params::priors(), "precondition: weighted by the pooled record");
    let warning = &index.warnings["2:ID:SNTL"];
    assert!(warning.starts_with("history unusable, using the pooled record of every station: "), "{warning}");
    assert!(!warning.contains("prior weights"), "{warning}");
    assert!(!index.warnings.contains_key("1:ID:SNTL"), "station 1's history is fine");
}

#[test]
fn c11_with_no_record_anywhere_the_warning_names_the_prior_weights() {
    // Both stations' history is unusable: no record anywhere, so the hand-set lead-time priors, and the text says so.
    let unusable = serde_json::json!({"error": true, "reason": "unusable"});
    let mut input = two_stations_input(unusable.clone());
    input["stations"][0]["history"] = unusable;
    let (index, details) = build(input);
    assert!(details.iter().all(|d| d.params == Params::priors()), "precondition: prior weights");
    for t in ["1:ID:SNTL", "2:ID:SNTL"] {
        assert!(index.warnings[t].starts_with("history unusable, using prior weights: "), "{}", index.warnings[t]);
    }
}
