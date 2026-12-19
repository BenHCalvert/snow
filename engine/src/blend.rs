//! Blend several models into one forecast with a range, hour by hour and day by day.
//!
//! * Each hour, the blend is the weighted mean of the models that cover that hour's whole day, after each
//!   model's corrections. A model that doesn't cover a day (HRRR past ~2 days, RRFS's partial last day, GFS on
//!   days it only copies HRRR) gets no weight that day; the others are renormalized. It never counts as zero.
//!   Each day publishes these effective weights (`Day::w`).
//! * A day's snow is the sum of its blended hours. The range is the weighted 20th-80th percentile of the
//!   models' own daily totals, so it shows how much the models disagree.
//! * Temperatures are the weighted mean of the models' daily max and min, with the same weights as the snow: a
//!   model "not used" that day doesn't move the high or low (they feed the day's call).
//! * Wind: weighted mean of the models' daily mean and peak sustained speed and peak gust, and a prevailing
//!   direction from a circular mean weighted by blend weight times speed. Only the models the day's snow uses
//!   count (same weights as the snow), and the Wind loading thresholds see the values before rounding.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::calls::{calls, Call, DayInput, RAIN_IN};
use crate::daily::{circular_mean, daily, daily_wind, DayAgg, WindAgg, MIN_PRECIP_HOURS};
use crate::hourly::Hourly;
use crate::obs::ObsDay;
use crate::slr::split;
use crate::time::{date_string, interval_day, local_day, HOUR};
use crate::weights::{Params, LEADS};

/// The range shown with a forecast, daily and over 72 hours: the models' weighted 20th to 80th percentile (C14).
const RANGE: (f64, f64) = (0.2, 0.8);

/// Station facts the blend needs besides model output.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Context {
    /// Fixed standard-time offset from UTC, seconds (MST = -25200).
    pub offset: i64,
    /// What SNOTEL observed yesterday (local standard day before "now").
    #[serde(default)]
    pub prev: Option<ObsDay>,
    /// Snow depth gained at the sensor over the last 3 days, inches.
    #[serde(default)]
    pub recent: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Agreement {
    High,
    Medium,
    Low,
}

/// One model's numbers for one day, for the spread chart.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ModelDay {
    pub snow: f64,
    pub precip: f64,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub tmax: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub tmin: Option<f64>,
    /// Peak sustained wind and peak gust, mph.
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub wind: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub gust: Option<f64>,
}

/// Blended wind for a day: mph, and the direction it blows from in degrees.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct WindDay {
    pub mean: f64,
    pub max: f64,
    pub gust: Option<f64>,
    pub dir: Option<f64>,
}

impl WindDay {
    /// Whole mph and degrees, as published.
    fn rounded(self) -> WindDay {
        WindDay {
            mean: self.mean.round(),
            max: self.max.round(),
            gust: self.gust.map(f64::round),
            dir: self.dir.map(f64::round),
        }
    }
}

/// Weighted blend of models' daily wind, rounded to whole mph and degrees as published. `items` are (model's
/// day, blend weight); weights are renormalized over the models that have wind for the day, and over those with
/// gusts for the gust.
pub fn blend_wind(items: &[(WindAgg, f64)]) -> Option<WindDay> {
    blend_wind_exact(items).map(WindDay::rounded)
}

/// [`blend_wind`] before rounding. The Wind loading thresholds compare these values, so 14.6 mph is under 15.
fn blend_wind_exact(items: &[(WindAgg, f64)]) -> Option<WindDay> {
    let tw: f64 = items.iter().map(|x| x.1).sum();
    if tw <= 0.0 {
        return None;
    }
    let mean = items.iter().map(|(a, w)| a.mean * w).sum::<f64>() / tw;
    let max = items.iter().map(|(a, w)| a.max * w).sum::<f64>() / tw;
    let gust = weighted_mean(items.iter().filter_map(|(a, w)| a.gust.map(|g| (g, *w))));
    let dir = circular_mean(&items.iter().filter_map(|(a, w)| a.dir.map(|d| (d, w * a.mean))).collect::<Vec<_>>());
    Some(WindDay { mean, max, gust, dir })
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Day {
    pub date: String,
    pub lead: i64,
    /// Blended new snow, inches. `None` when no model covers the day.
    pub snow: Option<f64>,
    pub lo: Option<f64>,
    pub hi: Option<f64>,
    /// Blended liquid precipitation and the rain part of it, inches.
    pub precip: Option<f64>,
    pub rain: Option<f64>,
    pub tmax: Option<f64>,
    pub tmin: Option<f64>,
    /// Effective snow-to-liquid ratio of the day's snow.
    pub ratio: Option<f64>,
    pub agree: Option<Agreement>,
    pub call: Option<Call>,
    pub tags: Vec<String>,
    /// Blended wind.
    #[serde(default)]
    pub wind: Option<WindDay>,
    /// Each model that covers the whole day.
    pub m: BTreeMap<String, ModelDay>,
    /// Effective blend weight of each model used this day (sums to 1). Models absent here aren't used this day.
    #[serde(default)]
    pub w: BTreeMap<String, f64>,
}

/// New snow over a window starting at the next hour.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Window {
    /// Epoch seconds of the window start.
    pub from: i64,
    pub hours: u32,
    pub snow: f64,
    pub lo: f64,
    pub hi: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Blend {
    /// When this blend was made (epoch seconds).
    pub at: i64,
    pub days: Vec<Day>,
    pub next72: Option<Window>,
    /// Blended snow per hour (inches; value `i` is the hour ending at `h0 + i` hours), from the next whole hour on.
    pub h0: i64,
    pub hourly: Vec<Option<f64>>,
    /// Models that went into the blend.
    pub used: Vec<String>,
}

pub fn round1(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}
fn round2(x: f64) -> f64 {
    (x * 100.0).round() / 100.0
}

/// Weighted percentile (0-1) with linear interpolation between each value's weight midpoint.
pub fn weighted_percentile(items: &[(f64, f64)], q: f64) -> Option<f64> {
    let mut a: Vec<(f64, f64)> = items.iter().copied().filter(|(v, w)| v.is_finite() && *w > 0.0).collect();
    if a.is_empty() {
        return None;
    }
    a.sort_by(|x, y| x.0.total_cmp(&y.0));
    let total: f64 = a.iter().map(|x| x.1).sum();
    let mut cum = 0.0;
    let pos: Vec<f64> = a
        .iter()
        .map(|(_, w)| {
            let mid = (cum + w / 2.0) / total;
            cum += w;
            mid
        })
        .collect();
    if q <= pos[0] {
        return Some(a[0].0);
    }
    for i in 1..a.len() {
        if q <= pos[i] {
            let f = (q - pos[i - 1]) / (pos[i] - pos[i - 1]);
            return Some(a[i - 1].0 + f * (a[i].0 - a[i - 1].0));
        }
    }
    Some(a[a.len() - 1].0)
}

fn weighted_mean(items: impl Iterator<Item = (f64, f64)>) -> Option<f64> {
    let (s, w) = items.fold((0.0, 0.0), |(s, tw), (v, w)| (s + v * w, tw + w));
    (w > 0.0).then(|| s / w)
}

pub fn agreement(snow: f64, lo: f64, hi: f64) -> Agreement {
    let spread = hi - lo;
    if spread <= (0.4 * snow).max(1.0) {
        Agreement::High
    } else if spread > snow.max(3.0) {
        Agreement::Low
    } else {
        Agreement::Medium
    }
}

#[derive(Clone, Copy, Default)]
struct HourVal {
    snow: f64,
    snow_water: f64,
    precip: f64,
    rain: f64,
}

/// Blend a station's hourly forecast. `now` is epoch seconds; `disabled` lists model ids to leave out.
pub fn blend(h: &Hourly, p: &Params, ctx: &Context, now: i64, disabled: &[String]) -> Blend {
    let off = ctx.offset;
    let today = local_day(now, off);
    let lead_of_day = |day: i64| day - today;
    let n = h.len();
    let models: Vec<(&String, &crate::hourly::Series)> =
        h.m.iter()
            .filter(|(id, _)| !disabled.contains(id) && (0..LEADS as i64).any(|l| p.weight(id, l) > 0.0))
            .collect();

    // Each model's corrected hourly values.
    let per_model: Vec<Vec<Option<HourVal>>> = models
        .iter()
        .map(|(id, s)| {
            (0..n)
                .map(|i| {
                    let lead = lead_of_day(interval_day(h.stamp(i), off));
                    let a = p.adjust(id, lead);
                    let pr = s.precip(i)?.max(0.0) * a.k;
                    let t = s.temp_over_hour(i)? + a.dt;
                    let x = split(pr, t);
                    Some(HourVal { snow: x.snow, snow_water: x.snow_water, precip: pr, rain: x.rain })
                })
                .collect()
        })
        .collect();

    // Each model's own daily totals, with its corrections, and its daily wind.
    let model_days: Vec<BTreeMap<i64, DayAgg>> =
        models.iter().map(|(id, s)| daily(s, h.t0, off, |d| p.adjust(id, lead_of_day(d)))).collect();
    let model_wind: Vec<BTreeMap<i64, WindAgg>> = models.iter().map(|(_, s)| daily_wind(s, h.t0, off)).collect();
    // Does model k cover local day `day`? Hours of a day only blend the models that cover the whole day, so the
    // day's weights are honest. Days nobody covers fully (the ends of the window) fall back to any model.
    let covers = |k: usize, day: i64| model_days[k].get(&day).is_some_and(|d| d.snow.is_some());

    // Hourly blend.
    let blended: Vec<Option<HourVal>> = (0..n)
        .map(|i| {
            let day = interval_day(h.stamp(i), off);
            let lead = lead_of_day(day);
            let any_cover = (0..models.len()).any(|k| covers(k, day));
            let mut acc = HourVal::default();
            let mut tw = 0.0;
            for (k, ((id, _), vals)) in models.iter().zip(&per_model).enumerate() {
                let w = if !any_cover || covers(k, day) { p.weight(id, lead) } else { 0.0 };
                if let (Some(v), true) = (vals[i], w > 0.0) {
                    acc.snow += w * v.snow;
                    acc.snow_water += w * v.snow_water;
                    acc.precip += w * v.precip;
                    acc.rain += w * v.rain;
                    tw += w;
                }
            }
            (tw > 0.0).then(|| HourVal {
                snow: acc.snow / tw,
                snow_water: acc.snow_water / tw,
                precip: acc.precip / tw,
                rain: acc.rain / tw,
            })
        })
        .collect();

    let mut days = Vec::new();
    let mut inputs = Vec::new();
    for lead in 0..LEADS as i64 {
        let day = today + lead;
        let hours: Vec<HourVal> =
            (0..n).filter(|&i| interval_day(h.stamp(i), off) == day).filter_map(|i| blended[i]).collect();
        let covered = hours.len() as u32 >= MIN_PRECIP_HOURS;
        let sum = |f: fn(&HourVal) -> f64| covered.then(|| hours.iter().map(f).sum::<f64>());
        let (snow, snow_water, precip, rain) =
            (sum(|v| v.snow), sum(|v| v.snow_water), sum(|v| v.precip), sum(|v| v.rain));

        let mut m = BTreeMap::new();
        let mut snows = Vec::new();
        let (mut wet_w, mut all_w) = (0.0, 0.0);
        let mut tmaxes = Vec::new();
        let mut tmins = Vec::new();
        let mut winds = Vec::new();
        let mut used_w = BTreeMap::new();
        // Same rule as the hourly blend: only the models that cover the day, unless none does (the window's ends).
        let any_cover = (0..models.len()).any(|k| covers(k, day));
        for (k, ((id, _), md)) in models.iter().zip(&model_days).enumerate() {
            let w = p.weight(id, lead);
            let wind = model_wind[k].get(&day).copied();
            let Some(d) = md.get(&day) else { continue };
            // The high and low feed the day's call, so a model "not used" that day must not move them either.
            let used = !any_cover || covers(k, day);
            if let (true, Some(x), Some(n_)) = (used, d.tmax, d.tmin) {
                tmaxes.push((x, w));
                tmins.push((n_, w));
            }
            let (Some(s), Some(pr)) = (d.snow, d.precip) else { continue };
            if w > 0.0 {
                used_w.insert((*id).clone(), w);
                // Wind blends with the same weights as the snow: only models the snow uses this day.
                if let Some(a) = wind {
                    winds.push((a, w));
                }
            }
            snows.push((s, w));
            all_w += w;
            if d.rain.unwrap_or(0.0) >= RAIN_IN {
                wet_w += w;
            }
            m.insert(
                (*id).clone(),
                ModelDay {
                    snow: round1(s),
                    precip: round2(pr),
                    tmax: d.tmax.map(round1),
                    tmin: d.tmin.map(round1),
                    wind: wind.map(|a| a.max.round()),
                    gust: wind.and_then(|a| a.gust).map(f64::round),
                },
            );
        }
        let total_w: f64 = used_w.values().sum();
        let day_w: BTreeMap<String, f64> =
            used_w.into_iter().map(|(id, w)| (id, (w / total_w * 1000.0).round() / 1000.0)).collect();
        let wind = blend_wind_exact(&winds);
        let lo = weighted_percentile(&snows, RANGE.0);
        let hi = weighted_percentile(&snows, RANGE.1);
        // The blend is a weighted mean, so keep it inside its own range when the percentiles are tight.
        let (lo, hi) = match (snow, lo, hi) {
            (Some(s), Some(l), Some(u)) => (Some(l.min(s)), Some(u.max(s))),
            _ => (lo, hi),
        };
        let tmax = weighted_mean(tmaxes.into_iter());
        let tmin = weighted_mean(tmins.into_iter());
        let ratio = match (snow, snow_water) {
            (Some(s), Some(w)) if w > 0.02 => Some(s / w),
            _ => None,
        };
        inputs.push(DayInput {
            snow,
            precip,
            rain,
            rain_share: if all_w > 0.0 { wet_w / all_w } else { 0.0 },
            tmax,
            tmin,
            ratio,
            wind_max: wind.map(|w| w.max),
            gust: wind.and_then(|w| w.gust),
        });
        days.push(Day {
            date: date_string(day),
            lead,
            snow: snow.map(round1),
            lo: lo.map(round1),
            hi: hi.map(round1),
            precip: precip.map(round2),
            rain: rain.map(round2),
            tmax: tmax.map(f64::round),
            tmin: tmin.map(f64::round),
            ratio: ratio.map(round1),
            agree: match (snow, lo, hi) {
                (Some(s), Some(l), Some(u)) => Some(agreement(s, l, u)),
                _ => None,
            },
            call: None,
            tags: vec![],
            wind: wind.map(WindDay::rounded),
            m,
            w: day_w,
        });
    }
    for (d, v) in days.iter_mut().zip(calls(&inputs, ctx.prev, ctx.recent)) {
        d.call = v.call;
        d.tags = v.tags;
    }

    // From the next whole hour on: the 72-hour window and the hourly series the map ranks by.
    let first = (0..n).find(|&i| h.stamp(i) - HOUR >= now).unwrap_or(n);
    let h0 = h.t0 + first as i64 * HOUR;
    let hourly: Vec<Option<f64>> = blended[first..].iter().map(|v| v.map(|v| round2(v.snow))).collect();
    let next72 =
        window(&blended, &per_model, &models, p, first, 72, |i| lead_of_day(interval_day(h.stamp(i), off))).map(
            |(snow, lo, hi)| Window { from: h0 - HOUR, hours: 72, snow: round1(snow), lo: round1(lo), hi: round1(hi) },
        );

    Blend { at: now, days, next72, h0, hourly, used: models.iter().map(|(id, _)| (*id).clone()).collect() }
}

/// Blended total over `hours` hours from index `first`, with the models' 20th-80th percentile range.
fn window(
    blended: &[Option<HourVal>],
    per_model: &[Vec<Option<HourVal>>],
    models: &[(&String, &crate::hourly::Series)],
    p: &Params,
    first: usize,
    hours: usize,
    lead_at: impl Fn(usize) -> i64,
) -> Option<(f64, f64, f64)> {
    let end = (first + hours).min(blended.len());
    let have: Vec<f64> = blended[first..end].iter().flatten().map(|v| v.snow).collect();
    if have.len() * 10 < hours * 9 {
        return None;
    }
    let snow: f64 = have.iter().sum();
    let mut totals = Vec::new();
    for ((id, _), vals) in models.iter().zip(per_model) {
        let got: Vec<(f64, f64)> =
            (first..end).filter_map(|i| vals[i].map(|v| (v.snow, p.weight(id, lead_at(i))))).collect();
        if got.len() * 10 >= hours * 9 {
            let w = got.iter().map(|x| x.1).sum::<f64>() / got.len() as f64;
            totals.push((got.iter().map(|x| x.0).sum::<f64>(), w));
        }
    }
    let lo = weighted_percentile(&totals, RANGE.0).unwrap_or(snow).min(snow);
    let hi = weighted_percentile(&totals, RANGE.1).unwrap_or(snow).max(snow);
    Some((snow, lo, hi))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hourly::Series;
    use crate::time::parse_utc;

    const MST: i64 = -7 * HOUR;

    fn flat(n: usize, p: f64, t: f64) -> Series {
        Series { p: vec![Some(p); n], t: vec![Some(t); n], ..Default::default() }
    }

    /// 9 days of hours from local midnight Dec 17 (07:00 UTC), like a past_days=1 forecast_days=8 request.
    fn hourly(models: &[(&str, Series)]) -> Hourly {
        Hourly {
            t0: parse_utc("2026-12-17T07:00").unwrap(),
            m: models.iter().map(|(k, s)| (k.to_string(), s.clone())).collect(),
        }
    }

    fn now() -> i64 {
        parse_utc("2026-12-18T05:30").unwrap() // 10:30 PM MST Thursday Dec 17
    }

    fn ctx() -> Context {
        Context { offset: MST, ..Default::default() }
    }

    #[test]
    fn weighted_percentiles_interpolate() {
        let xs = [(0.0, 1.0), (10.0, 1.0)];
        assert_eq!(weighted_percentile(&xs, 0.5), Some(5.0));
        assert_eq!(weighted_percentile(&xs, 0.1), Some(0.0));
        assert_eq!(weighted_percentile(&xs, 0.9), Some(10.0));
        assert_eq!(weighted_percentile(&[(3.0, 2.0)], 0.2), Some(3.0));
        assert_eq!(weighted_percentile(&[(f64::NAN, 1.0)], 0.2), None);
        // Heavier weight pulls the percentile toward its value.
        let heavy = [(0.0, 3.0), (10.0, 1.0)];
        assert!(weighted_percentile(&heavy, 0.5).unwrap() < 5.0);
    }

    #[test]
    fn identical_models_blend_to_themselves() {
        // 0.02"/hr at 24°F: 0.48" of water a day at 10:1 = 4.8" a day.
        let h = hourly(&[("ecmwf_ifs025", flat(216, 0.02, 24.0)), ("gfs_seamless", flat(216, 0.02, 24.0))]);
        let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        assert_eq!(b.days.len(), 7);
        assert_eq!(b.days[0].date, "2026-12-17");
        let d = &b.days[1];
        assert_eq!((d.snow, d.lo, d.hi), (Some(4.8), Some(4.8), Some(4.8)));
        assert_eq!(d.agree, Some(Agreement::High));
        assert_eq!(d.ratio, Some(10.0));
        assert_eq!(d.call, Some(Call::Powder));
        assert_eq!(b.used, vec!["ecmwf_ifs025", "gfs_seamless"]);
    }

    #[test]
    fn short_models_drop_out_instead_of_counting_as_zero() {
        // HRRR is wet but only covers the first 48 hours; ECMWF is dry all week.
        let mut hrrr = flat(216, 0.05, 20.0);
        for v in hrrr.p.iter_mut().skip(48) {
            *v = None;
        }
        let h = hourly(&[("ncep_hrrr_conus", hrrr), ("ecmwf_ifs025", flat(216, 0.0, 20.0))]);
        let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        // Fri: only ECMWF covers it, so the blend is ECMWF's 0", not half of HRRR.
        assert_eq!(b.days[2].snow, Some(0.0));
        assert!(!b.days[2].m.contains_key("ncep_hrrr_conus"));
        // Thu: both cover it; HRRR's weight is higher at lead 0.
        assert!(b.days[0].snow.unwrap() > 6.0);
        assert_eq!(b.days[0].lo, Some(0.0));
        assert_eq!(b.days[0].agree, Some(Agreement::Low));
    }

    #[test]
    fn a_model_missing_for_a_day_gets_no_weight_that_day() {
        // GFS copies HRRR on the first two days (nulled), then has its own forecast.
        let mut gfs = flat(216, 0.03, 24.0);
        for i in 0..48 {
            gfs.p[i] = None;
            gfs.t[i] = None;
        }
        let mut rrfs = flat(216, 0.01, 24.0);
        for v in rrfs.p.iter_mut().skip(60) {
            *v = None; // partial third day (Sat), nothing after
        }
        let h = hourly(&[("gfs_seamless", gfs), ("ecmwf_ifs025", flat(216, 0.02, 24.0)), ("ncep_rrfs_conus", rrfs)]);
        let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        let sum = |d: &Day| d.w.values().sum::<f64>();
        // Thu: GFS isn't used; the others share all the weight.
        assert!(!b.days[0].w.contains_key("gfs_seamless"));
        assert!((sum(&b.days[0]) - 1.0).abs() < 0.002);
        assert!(b.days[0].snow.unwrap() < 4.8 && b.days[0].snow.unwrap() > 2.4);
        // Sat: RRFS covers only part of the day, so it's not used at all, not even for its hours.
        assert!(!b.days[2].w.contains_key("ncep_rrfs_conus"));
        let ec_gfs = |d: &Day| (d.w["ecmwf_ifs025"], d.w["gfs_seamless"]);
        let (we, wg) = ec_gfs(&b.days[2]);
        assert!((we + wg - 1.0).abs() < 0.002);
        let expected = we * 4.8 + wg * 7.2;
        assert!((b.days[2].snow.unwrap() - expected).abs() < 0.11, "{:?} vs {expected}", b.days[2].snow);
    }

    #[test]
    fn wind_blends_per_day_and_wraps_direction() {
        let windy = |speed: f64, gust: f64, dir: f64| Series {
            ws: vec![Some(speed); 216],
            wg: vec![Some(gust); 216],
            wd: vec![Some(dir); 216],
            ..flat(216, 0.02, 24.0)
        };
        let h = hourly(&[("ecmwf_ifs025", windy(10.0, 20.0, 350.0)), ("gfs_seamless", windy(10.0, 30.0, 10.0))]);
        let mut p = Params::priors();
        for w in p.w.iter_mut() {
            w.insert("ecmwf_ifs025".into(), 0.5);
            w.insert("gfs_seamless".into(), 0.5);
        }
        let d = &blend(&h, &p, &ctx(), now(), &[]).days[1];
        let w = d.wind.unwrap();
        assert_eq!((w.mean, w.max, w.gust, w.dir), (10.0, 10.0, Some(25.0), Some(0.0)));
        assert_eq!(d.m["gfs_seamless"].gust, Some(30.0));
        // A model without wind is left out of the wind blend, not counted as calm.
        let h = hourly(&[("ecmwf_ifs025", windy(20.0, 30.0, 225.0)), ("gfs_seamless", flat(216, 0.02, 24.0))]);
        assert_eq!(blend(&h, &p, &ctx(), now(), &[]).days[1].wind.unwrap().max, 20.0);
        // No wind at all: no wind, no wind-loading tag.
        let h = hourly(&[("ecmwf_ifs025", flat(216, 0.02, 24.0))]);
        let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        assert!(b.days[1].wind.is_none() && !b.days[1].tags.contains(&"Wind loading".to_string()));
    }

    #[test]
    fn snowy_windy_days_get_the_wind_loading_tag() {
        let s = Series {
            ws: vec![Some(18.0); 216],
            wg: vec![Some(35.0); 216],
            wd: vec![Some(240.0); 216],
            ..flat(216, 0.02, 24.0)
        };
        let b = blend(&hourly(&[("ecmwf_ifs025", s)]), &Params::priors(), &ctx(), now(), &[]);
        assert!(b.days[1].tags.contains(&"Wind loading".to_string()));
        assert_eq!(b.days[1].call, Some(Call::Powder)); // the snow call is unchanged
    }

    #[test]
    fn disabled_models_are_left_out() {
        let h = hourly(&[("ecmwf_ifs025", flat(216, 0.02, 24.0)), ("gfs_seamless", flat(216, 0.0, 24.0))]);
        let all = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        let ec = blend(&h, &Params::priors(), &ctx(), now(), &["gfs_seamless".into()]);
        assert!(all.days[3].snow.unwrap() < ec.days[3].snow.unwrap());
        assert_eq!(ec.days[3].snow, Some(4.8));
        assert_eq!(ec.used, vec!["ecmwf_ifs025"]);
    }

    #[test]
    fn a_model_with_no_temperature_is_out_of_range() {
        let mut no_t = flat(216, 0.1, 24.0);
        no_t.t.clear();
        let h = hourly(&[("gfs_seamless", no_t)]);
        let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        assert!(b.days.iter().all(|d| d.snow.is_none() && d.call.is_none()));
        assert!(b.next72.is_none());
    }

    #[test]
    fn next72_starts_at_the_next_hour() {
        let h = hourly(&[("ecmwf_ifs025", flat(216, 0.01, 24.0))]);
        let b = blend(&h, &Params::priors(), &ctx(), now(), &[]);
        let w = b.next72.unwrap();
        assert_eq!(w.from, parse_utc("2026-12-18T06:00").unwrap());
        assert_eq!(b.h0, parse_utc("2026-12-18T07:00").unwrap()); // the hour 06:00-07:00 UTC
        assert_eq!(w.snow, 7.2); // 72 hours × 0.01" × 10:1
        assert_eq!(b.hourly[0], Some(0.1));
    }

    #[test]
    fn bias_correction_and_temperature_offset_apply() {
        let h = hourly(&[("gfs_seamless", flat(216, 0.02, 33.5))]);
        let mut p = Params::priors();
        let raw = blend(&h, &p, &ctx(), now(), &[]);
        for k in p.k.iter_mut() {
            k.insert("gfs_seamless".into(), 0.75);
        }
        p.dt.insert("gfs_seamless".into(), -3.0);
        let adj = blend(&h, &p, &ctx(), now(), &[]);
        assert!(raw.days[1].rain.unwrap() > 0.2); // 33.5°F: half rain
        assert_eq!(adj.days[1].rain, Some(0.0)); // 30.5°F after the offset: all snow
        assert_eq!(adj.days[1].precip, Some(0.36)); // 0.48 × 0.75
    }

    #[test]
    fn the_range_reflects_model_disagreement() {
        let h = hourly(&[
            ("ecmwf_ifs025", flat(216, 0.01, 24.0)),
            ("ecmwf_aifs025_single", flat(216, 0.012, 24.0)),
            ("gfs_seamless", flat(216, 0.03, 24.0)),
            ("icon_seamless", flat(216, 0.028, 24.0)),
            ("gem_seamless", flat(216, 0.008, 24.0)),
        ]);
        let d = &blend(&h, &Params::priors(), &ctx(), now(), &[]).days[4];
        let (s, lo, hi) = (d.snow.unwrap(), d.lo.unwrap(), d.hi.unwrap());
        assert!(lo < s && s < hi, "{lo} {s} {hi}");
        assert!(lo >= 1.9 && hi <= 7.2);
        assert_eq!(d.m.len(), 5);
    }
}
