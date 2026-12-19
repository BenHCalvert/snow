//! Contract tests added by the future-maintainer review. They pin numbers and shapes that another language
//! duplicates, so a change on this side fails here and points at the copy that must change with it.

mod common;

use snow_engine::blend::{blend, Context};
use snow_engine::hourly::{Hourly, Series};
use snow_engine::publish::{build, BuildInput};
use snow_engine::time::{parse_utc, HOUR};
use snow_engine::weights::Params;

/// One model, 9 days of light snow at 20°F, with `missing` hours blanked inside the next-72-hour window.
fn next72_with_missing(missing: usize) -> Option<f64> {
    let t0 = parse_utc("2026-12-17T07:00").unwrap();
    let n = 216;
    let mut p = vec![Some(0.01); n];
    // `now` = t0, so the window is indices 1..=72. Blank hours well inside it.
    for slot in p.iter_mut().skip(10).take(missing) {
        *slot = None;
    }
    let s = Series { p, t: vec![Some(20.0); n], ..Default::default() };
    let h = Hourly { t0, m: [("ecmwf_ifs025".to_string(), s)].into_iter().collect() };
    let ctx = Context { offset: -7 * HOUR, prev: None, recent: None };
    blend(&h, &Params::priors(), &ctx, t0, &[]).next72.map(|w| w.snow)
}

/// web/src/forecast.ts `next72` copies this rule as `have >= 65`. If this changes, change that too.
#[test]
fn next72_needs_65_of_72_hours_like_the_web_ranking() {
    assert!(next72_with_missing(7).is_some(), "65 of 72 hours must still give a total");
    assert!(next72_with_missing(8).is_none(), "64 of 72 hours must give no total");
}

/// The map index carries each station's hourly blend so web/src/forecast.ts `next72` can re-sum it from the
/// page's clock; `s[i]` is the hour ending at `h0 + i` hours. It must be the detail's series, unshifted. (The
/// synthetic Galena input spreads snow evenly over each day, so totals alone don't notice a one-hour shift.)
#[test]
fn index_hourly_series_is_the_blend_series() {
    let input: BuildInput = serde_json::from_value(common::build_input()).unwrap();
    let (index, details) = build(&input).unwrap();
    for d in &details {
        let site = &index.sites[&d.t];
        assert_eq!(site.h0, d.blend.h0);
        assert_eq!(site.s, d.blend.hourly, "{}", d.t);
        let w = d.blend.next72.unwrap();
        assert_eq!(w.from, site.h0 - HOUR);
        let sum: f64 = site.s.iter().take(72).flatten().sum();
        assert!((sum - w.snow).abs() <= 0.1, "{} sum {sum} vs next72 {}", d.t, w.snow);
    }
}
