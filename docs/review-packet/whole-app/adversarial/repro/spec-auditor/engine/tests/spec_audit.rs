//! Spec audit: each test encodes one claim from docs/review-packet/whole-app/specs.md (C*, F*) and the
//! README / DECISIONS / PRODUCT line it cites. A failing test here is a reproduction of a contradiction;
//! a passing one is a claim that held up. Tests prefixed `contradiction_` are expected to FAIL at
//! 46ea64769de440d5acfa8d96f2eb5a0cffb4925b.

use std::collections::BTreeMap;

use serde_json::{json, Value};
use snow_engine::blend::{blend, blend_wind, weighted_percentile, Context};
use snow_engine::calls::{calls, Call, DayInput};
use snow_engine::daily::{circular_mean, DayAgg, WindAgg};
use snow_engine::eval::walk_forward;
use snow_engine::hourly::{Hourly, Series};
use snow_engine::model::{prior, MODELS};
use snow_engine::obs::ObsDay;
use snow_engine::publish::{build, BuildInput};
use snow_engine::slr::{snow_fraction, snow_ratio};
use snow_engine::time::{date_string, parse_date, parse_utc, DAY, HOUR};
use snow_engine::verify::History;
use snow_engine::weights::{Config, Params};

const MST: i64 = -7 * HOUR;

fn flat(n: usize, p: f64, t: f64) -> Series {
    Series { p: vec![Some(p); n], t: vec![Some(t); n], ..Default::default() }
}

fn windy(n: usize, p: f64, t: f64, ws: f64, wg: f64, wd: f64) -> Series {
    Series { ws: vec![Some(ws); n], wg: vec![Some(wg); n], wd: vec![Some(wd); n], ..flat(n, p, t) }
}

/// 9 days from local midnight Dec 17 MST (07:00 UTC). Index 24 is the instant Dec 18 00:00 MST.
fn hourly(models: Vec<(&str, Series)>) -> Hourly {
    Hourly { t0: parse_utc("2026-12-17T07:00").unwrap(), m: models.into_iter().map(|(k, s)| (k.into(), s)).collect() }
}

fn now() -> i64 {
    parse_utc("2026-12-18T05:30").unwrap() // 10:30 PM MST Thu Dec 17: lead 0 = Dec 17, lead 1 = Dec 18
}

fn ctx() -> Context {
    Context { offset: MST, ..Default::default() }
}

fn even_params(ids: &[&str]) -> Params {
    let mut p = Params::priors();
    for w in p.w.iter_mut() {
        w.clear();
        for id in ids {
            w.insert(id.to_string(), 1.0 / ids.len() as f64);
        }
    }
    p
}

// ---------------------------------------------------------------- C1 / C2: snow ratio and rain/snow split

#[test]
fn c1_ratio_is_8_near_freezing_and_caps_at_13_when_cold() {
    // README.md:70-71 "8:1 near freezing, up to 13:1 when cold"
    for t in [32.0, 33.0, 34.0, 34.9] {
        assert_eq!(snow_ratio(t), 8.0, "{t}");
    }
    assert_eq!(snow_ratio(12.0), 13.0);
    assert_eq!(snow_ratio(-20.0), 13.0);
    assert!(snow_ratio(20.0) > 8.0 && snow_ratio(20.0) < 13.0);
}

#[test]
fn c1_all_rain_above_35f() {
    // README.md:71 "rain above 35°F"
    for t in [35.1, 36.0, 50.0] {
        assert_eq!(snow_fraction(t), 0.0, "{t}");
    }
}

#[test]
fn contradiction_c1_readme_implies_snow_not_rain_up_to_35f() {
    // README.md:70-71 / ForecastPanel.tsx:365-366 say "8:1 near freezing ... rain above 35°F": read plainly,
    // precipitation at 33-35°F is snow. The code (slr.rs:6, slr.rs:29-31) rains part of it from 32°F up and is
    // all rain AT 35°F, not only above it.
    assert_eq!(snow_fraction(34.0), 1.0, "at 34°F the code makes {:.0}% rain", 100.0 * (1.0 - snow_fraction(34.0)));
    assert!(snow_fraction(35.0) > 0.0, "at exactly 35°F the code is already all rain");
}

// ---------------------------------------------------------------- C12: lead-time defaults

#[test]
fn c12_priors_favor_short_range_us_models_days_0_1_and_ecmwf_aifs_from_day_3() {
    // README.md:76-77 "short-range US models for days 0-1, ECMWF and AIFS from day 3"
    let ranked = |lead: i64| {
        let mut v: Vec<(&str, f64)> = MODELS.iter().map(|m| (m.id, prior(m.id, lead))).collect();
        v.sort_by(|a, b| b.1.total_cmp(&a.1));
        v.into_iter().map(|x| x.0).collect::<Vec<_>>()
    };
    for lead in [0, 1] {
        let top3: Vec<_> = ranked(lead)[..3].to_vec();
        for id in ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus"] {
            assert!(top3.contains(&id), "lead {lead}: {top3:?}");
        }
    }
    for lead in 3..=6 {
        let top2: Vec<_> = ranked(lead)[..2].to_vec();
        assert!(top2.contains(&"ecmwf_ifs025") && top2.contains(&"ecmwf_aifs025_single"), "lead {lead}: {top2:?}");
    }
    // No history at all: weights are exactly the normalized hand priors.
    let p = Params::priors();
    let s: f64 = p.w[0].values().sum();
    assert!((s - 1.0).abs() < 0.01);
}

// ---------------------------------------------------------------- C14 / C15 / F18: blend, range, "not used"

#[test]
fn c14_blend_is_weighted_mean_and_range_is_weighted_20_80() {
    // README.md:79. Three models, flat over the week, weights 0.5 / 0.3 / 0.2.
    let h = hourly(vec![
        ("ecmwf_ifs025", flat(216, 0.01, 24.0)),  // 2.4" a day at 10:1
        ("gfs_seamless", flat(216, 0.02, 24.0)),  // 4.8"
        ("icon_seamless", flat(216, 0.04, 24.0)), // 9.6"
    ]);
    let mut p = Params::priors();
    for w in p.w.iter_mut() {
        w.clear();
        w.insert("ecmwf_ifs025".into(), 0.5);
        w.insert("gfs_seamless".into(), 0.3);
        w.insert("icon_seamless".into(), 0.2);
    }
    let d = &blend(&h, &p, &ctx(), now(), &[]).days[2];
    let mean = 0.5 * 2.4 + 0.3 * 4.8 + 0.2 * 9.6;
    assert!((d.snow.unwrap() - mean).abs() < 0.051, "{:?} vs {mean}", d.snow);
    let items = [(2.4, 0.5), (4.8, 0.3), (9.6, 0.2)];
    let lo = weighted_percentile(&items, 0.2).unwrap();
    let hi = weighted_percentile(&items, 0.8).unwrap();
    assert!((d.lo.unwrap() - lo).abs() < 0.051 && (d.hi.unwrap() - hi).abs() < 0.051, "{d:?}");
    let sum: f64 = d.w.values().sum();
    assert!((sum - 1.0).abs() < 0.002);
}

#[test]
fn c15_f18_model_that_does_not_cover_a_day_gets_no_weight_and_others_renormalize() {
    // README.md:80-82. HRRR stops after 48 hours (end of Dec 18 local).
    let mut hrrr = flat(216, 0.05, 20.0);
    for v in hrrr.p.iter_mut().skip(49) {
        *v = None;
    }
    let h = hourly(vec![("ncep_hrrr_conus", hrrr), ("ecmwf_ifs025", flat(216, 0.01, 20.0))]);
    let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
    let fri = &b.days[2];
    assert!(!fri.w.contains_key("ncep_hrrr_conus"));
    assert_eq!(fri.w.get("ecmwf_ifs025"), Some(&1.0));
    assert!(!fri.m.contains_key("ncep_hrrr_conus"));
    assert!(b.days[1].w.contains_key("ncep_hrrr_conus"));
}

#[test]
fn suspicion_c14_low_weight_model_drags_the_80th_percentile() {
    // README.md:79 "the range is the models' weighted 20th-80th percentile". With midpoint interpolation
    // (blend.rs:144-171), a model holding 10% of the weight moves the 80th percentile to 70% of its value. A
    // CDF-inversion weighted percentile would give 0 here (90% of the weight is at 0). Documents behaviour.
    let p80 = weighted_percentile(&[(0.0, 0.9), (10.0, 0.1)], 0.8).unwrap();
    assert!((p80 - 7.0).abs() < 1e-9, "{p80}");
}

// ---------------------------------------------------------------- C16: GFS while it copies HRRR

#[test]
fn suspicion_c16_gfs_dropped_for_a_whole_day_it_only_partly_copies() {
    // README.md:80-81 "GFS while it copies HRRR gets no weight". HRRR ends mid-morning on Sat Dec 19 local;
    // GFS equals HRRR up to there and is its own model after. HRRR doesn't cover Saturday (so it isn't used, and
    // there's no double vote), yet hourly.rs:92-103 nulls GFS for the whole day: Saturday loses both.
    let n = 216;
    let hrrr_end = 24 * 2 + 10; // last stamp: Dec 19 10:00 MST
    let mut hrrr = flat(n, 0.03, 22.0);
    let mut gfs = flat(n, 0.03, 22.0);
    for i in 0..n {
        if i > hrrr_end {
            hrrr.p[i] = None;
            hrrr.t[i] = None;
            gfs.p[i] = Some(0.06); // GFS's own forecast after HRRR's range
        }
    }
    let mut h = hourly(vec![("ncep_hrrr_conus", hrrr), ("gfs_seamless", gfs), ("ecmwf_ifs025", flat(n, 0.0, 22.0))]);
    h.drop_duplicate_days(MST);
    let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
    let sat = &b.days[2];
    assert_eq!(sat.date, "2026-12-19");
    assert!(!sat.w.contains_key("ncep_hrrr_conus"));
    assert!(sat.w.contains_key("gfs_seamless"), "GFS isn't used on Saturday although HRRR isn't either: {:?}", sat.w);
}

// ---------------------------------------------------------------- C20 / C21 / C22: wind

#[test]
fn c20_circular_mean_350_and_10_is_north() {
    // README.md:84-85
    assert_eq!(circular_mean(&[(350.0, 1.0), (10.0, 1.0)]), Some(0.0));
    let a = WindAgg { mean: 10.0, max: 12.0, gust: Some(20.0), dir: Some(350.0) };
    let b = WindAgg { mean: 10.0, max: 12.0, gust: Some(20.0), dir: Some(10.0) };
    assert_eq!(blend_wind(&[(a, 0.5), (b, 0.5)]).unwrap().dir, Some(0.0));
}

#[test]
fn contradiction_c21_wind_uses_a_model_the_snow_blend_does_not_use() {
    // DECISIONS.md:138-139 "Blend each day's peak sustained wind, peak gust, and prevailing direction with the
    // same weights as the snow." HRRR covers 19 precip hours of Fri Dec 18 (not enough: "not used" for snow) but
    // 20 hourly winds (enough for daily_wind's 18-hour rule). blend.rs:279-283 adds it to the wind blend anyway.
    let n = 216;
    let mut hrrr = windy(n, 0.02, 24.0, 40.0, 60.0, 270.0);
    for i in 44..n {
        hrrr.p[i] = None;
        hrrr.t[i] = None;
        hrrr.ws[i] = None;
        hrrr.wg[i] = None;
        hrrr.wd[i] = None;
    }
    let h = hourly(vec![("ncep_hrrr_conus", hrrr), ("ecmwf_ifs025", windy(n, 0.02, 24.0, 5.0, 10.0, 180.0))]);
    let fri = &blend(&h, &Params::priors(), &ctx(), now(), &[]).days[1];
    assert_eq!(fri.date, "2026-12-18");
    assert!(!fri.w.contains_key("ncep_hrrr_conus"), "precondition: HRRR not used for snow");
    let w = fri.wind.unwrap();
    assert_eq!((w.max, w.gust), (5.0, Some(10.0)), "wind blended with a model the snow doesn't use: {w:?}");
    assert!(!fri.tags.contains(&"Wind loading".to_string()), "badge fires from the unused model's wind");
}

#[test]
fn contradiction_c22_wind_threshold_is_applied_after_rounding() {
    // DECISIONS.md:139-140 "a peak sustained wind of at least 15 mph". blend.rs:82 rounds the blended peak to a
    // whole mph before calls.rs:337 compares it, so a 14.6 mph blend fires the badge.
    let n = 216;
    let h = hourly(vec![
        ("ecmwf_ifs025", windy(n, 0.02, 24.0, 14.0, 20.0, 240.0)),
        ("gfs_seamless", windy(n, 0.02, 24.0, 15.2, 20.0, 240.0)),
    ]);
    let d = &blend(&h, &even_params(&["ecmwf_ifs025", "gfs_seamless"]), &ctx(), now(), &[]).days[1];
    assert!(d.snow.unwrap() >= 2.0);
    assert!(
        !d.tags.contains(&"Wind loading".to_string()),
        "blended peak 14.6 mph (shown {:?}) fired the badge",
        d.wind
    );
}

#[test]
fn c22_wind_loading_snow_and_wind_thresholds_inclusive() {
    let day = |snow: f64, w: f64, g: f64| DayInput {
        snow: Some(snow),
        precip: Some(snow / 10.0),
        rain: Some(0.0),
        tmax: Some(25.0),
        tmin: Some(10.0),
        ratio: Some(11.0),
        wind_max: Some(w),
        gust: Some(g),
        ..Default::default()
    };
    let tag = |d: &[DayInput], i: usize| calls(d, None, None)[i].tags.contains(&"Wind loading".to_string());
    assert!(tag(&[day(2.0, 15.0, 0.0)], 0));
    assert!(tag(&[day(2.0, 0.0, 30.0)], 0));
    assert!(!tag(&[day(1.99, 20.0, 40.0)], 0));
    assert!(!tag(&[day(3.0, 14.9, 29.9)], 0));
    // Day before: yesterday's forecast snow counts from day 1 on.
    assert!(tag(&[day(3.0, 0.0, 0.0), day(0.0, 16.0, 0.0)], 1));
}

#[test]
fn contradiction_c22_today_ignores_yesterdays_snow() {
    // DECISIONS.md:139 "at least 2" of new snow that day or the day before". For today (lead 0) calls.rs:84
    // sets the day-before snow to 0, even when SNOTEL saw 0.6" of water at 18°F yesterday and the sensor gained
    // 7" over 3 days. (Interim ruling Q8: UNDECIDED, not to be fixed in the loops.)
    let today = DayInput {
        snow: Some(0.2),
        precip: Some(0.02),
        rain: Some(0.0),
        tmax: Some(20.0),
        tmin: Some(5.0),
        ratio: Some(12.0),
        wind_max: Some(25.0),
        gust: Some(45.0),
        ..Default::default()
    };
    let prev = ObsDay { precip: Some(0.6), tmax: Some(18.0), tmin: Some(5.0) };
    let v = &calls(&[today], Some(prev), Some(7.0))[0];
    assert!(v.tags.contains(&"Wind loading".to_string()), "{v:?}");
}

// ---------------------------------------------------------------- C17 / C18: ski calls

fn plain_day(snow: f64, tmax: f64, tmin: f64) -> DayInput {
    DayInput {
        snow: Some(snow),
        precip: Some(snow / 10.0),
        rain: Some(0.0),
        tmax: Some(tmax),
        tmin: Some(tmin),
        ratio: Some(11.0),
        ..Default::default()
    }
}

#[test]
fn contradiction_c17_calls_outside_the_documented_five() {
    // README.md:81-82 "Each day gets a plain call: Powder, Dense, Rain risk, Crust risk, Stayed cold."
    // (Interim ruling Q9: docs follow the code.)
    let five = [Call::Powder, Call::Dense, Call::RainRisk, Call::CrustRisk, Call::StayedCold];
    let c = calls(&[plain_day(1.5, 25.0, 10.0), plain_day(0.0, 25.0, 10.0)], None, None);
    for v in &c {
        assert!(five.contains(&v.call.unwrap()), "{:?}", v.call);
    }
}

#[test]
fn contradiction_c18_powder_on_a_day_with_under_4_inches() {
    // ForecastPanel.tsx:372 "Powder is 4" or more with highs at or below 31°F". calls.rs:371-372 also calls the
    // day after a 4" day Powder when its high is <= 30°F, whatever it gets itself.
    let c = calls(&[plain_day(5.0, 25.0, 10.0), plain_day(0.0, 25.0, 10.0)], None, None);
    assert_ne!(c[1].call, Some(Call::Powder), "a 0\" day is called Powder");
}

#[test]
fn c18_powder_boundaries_on_the_unrounded_values() {
    // Inclusive: >= 4.0" and <= 31.0°F.
    assert_eq!(calls(&[plain_day(4.0, 31.0, 10.0)], None, None)[0].call, Some(Call::Powder));
    assert_ne!(calls(&[plain_day(4.0, 31.4, 10.0)], None, None)[0].call, Some(Call::Powder));
    // 3.96" is displayed as 4" (inches(): one decimal under 10 => "4"") and 31.4°F as "31°", yet not Powder.
    assert_ne!(calls(&[plain_day(3.96, 25.0, 10.0)], None, None)[0].call, Some(Call::Powder));
}

// ---------------------------------------------------------------- C6 / C8: rolling 60-day verification window

/// Minimal BuildInput: one station whose ECMWF lead-1 history is 2.4" every day and whose gauge rises 1" a day,
/// so every day is wet. Returns (graded n at lead 1, graded from, graded to).
fn window_run(built: &str) -> (u32, String, String) {
    let now = parse_utc(built).unwrap();
    let today = (now + MST).div_euclid(DAY);
    let fc_start = (today - 1) * DAY;
    let fc_times: Vec<Value> =
        (0..216).map(|i| json!(snow_engine::time::utc_string(fc_start + i * HOUR).trim_end_matches('Z'))).collect();
    let h_start = (today - 63) * DAY;
    let h_n = 65 * 24;
    let h_times: Vec<Value> =
        (0..h_n).map(|i| json!(snow_engine::time::utc_string(h_start + i * HOUR).trim_end_matches('Z'))).collect();
    let prec: BTreeMap<String, f64> =
        (today - 70..=today).map(|d| (date_string(d), (d - today + 100) as f64)).collect();
    let input = json!({
        "built": built,
        "stations": [{
            "t": "1:ID:SNTL", "offset_h": -7,
            "forecast": {"utc_offset_seconds": 0, "hourly": {
                "time": fc_times,
                "precipitation_ecmwf_ifs025": vec![0.0; 216], "temperature_2m_ecmwf_ifs025": vec![20.0; 216]}},
            "history": {"utc_offset_seconds": 0, "hourly": {
                "time": h_times, "precipitation_previous_day1_ecmwf_ifs025": vec![0.1; h_n as usize]}},
            "obs": {"prec": prec}
        }]
    });
    let input: BuildInput = serde_json::from_value(input).unwrap();
    let (_, details) = build(&input).unwrap();
    let d = &details[0];
    let row = d.board.iter().find(|r| r.id == "ecmwf_ifs025").unwrap();
    let g = d.graded.clone().unwrap();
    (row.n, g.from, g.to)
}

#[test]
fn c6_window_is_the_60_local_days_before_today() {
    // README.md:73 "Over a rolling 60 days". Built 10:30 AM MST Fri Dec 18: today = Dec 18.
    let (n, from, to) = window_run("2026-12-18T17:30:00Z");
    assert_eq!(n, 60);
    assert_eq!((from.as_str(), to.as_str()), ("2026-10-19", "2026-12-17"));
    // Built at 02:00 UTC Dec 19 = 7 PM MST Dec 18: the local day, not the UTC day, sets the window.
    let (n, _, to) = window_run("2026-12-19T02:00:00Z");
    assert_eq!((n, to.as_str()), (60, "2026-12-17"));
    let _ = parse_date("2026-12-18");
}

// ---------------------------------------------------------------- C25: walk-forward uses only the past

#[test]
fn c25_walk_forward_point_for_a_day_ignores_that_day_and_later() {
    // README.md:89 "re-blends each past day using only what was known before it".
    let day = |p: f64| DayAgg { precip: Some(p), ..Default::default() };
    let hist: History = BTreeMap::from([(
        1,
        BTreeMap::from([
            ("gfs_seamless".to_string(), (0..30).map(|d| (d, day(0.8))).collect()),
            ("ecmwf_ifs025".to_string(), (0..30).map(|d| (d, day(0.5))).collect()),
        ]),
    )]);
    let obs = |late: f64| -> BTreeMap<i64, ObsDay> {
        (0..30).map(|d| (d, ObsDay { precip: Some(if d >= 20 { late } else { 0.5 }), ..Default::default() })).collect()
    };
    let cfg = Config { power: 2.0, ..Default::default() };
    let a = walk_forward(&obs(0.5), &hist, 0, 29, cfg);
    let b = walk_forward(&obs(0.8), &hist, 0, 29, cfg);
    // Days 0..=20 are blended before anything from day 20 on is known.
    for d in 0..=20 {
        assert_eq!(a[d].blend, b[d].blend, "day {d}");
    }
    assert_ne!(a[25].blend, b[25].blend);
}
