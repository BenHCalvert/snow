//! Hourly model output -> local-day totals (precipitation, snow, rain) and temperature max/min.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::hourly::Series;
use crate::slr::split;
use crate::time::{interval_day, local_day, HOUR};

/// A day needs this many of its 24 hourly precipitation values to count. Fewer means the model doesn't cover
/// the day (HRRR past ~48 h, RRFS's last partial day), so the day is out of range rather than dry.
pub const MIN_PRECIP_HOURS: u32 = 20;
/// Same for temperature max/min.
pub const MIN_TEMP_HOURS: u32 = 18;

/// Corrections applied to one model before splitting precipitation into snow and rain.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Adjust {
    /// Precipitation multiplier (bias correction; 1 = none).
    pub k: f64,
    /// Temperature offset, °F (0 = none).
    pub dt: f64,
}

impl Default for Adjust {
    fn default() -> Self {
        Adjust { k: 1.0, dt: 0.0 }
    }
}

/// One model's day. `None` means the model doesn't cover that part of the day.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct DayAgg {
    pub precip: Option<f64>,
    pub snow: Option<f64>,
    pub rain: Option<f64>,
    /// Water content of the snow part, for the day's effective snow ratio.
    pub snow_water: Option<f64>,
    pub tmax: Option<f64>,
    pub tmin: Option<f64>,
}

#[derive(Default)]
struct Acc {
    hours: u32,
    snow_hours: u32,
    precip: f64,
    snow: f64,
    snow_water: f64,
    rain: f64,
    temps: u32,
    tmax: f64,
    tmin: f64,
}

/// Aggregate one model's hourly series into local days. `adjust` returns the correction for a local day.
pub fn daily(s: &Series, t0: i64, offset_s: i64, adjust: impl Fn(i64) -> Adjust) -> BTreeMap<i64, DayAgg> {
    let mut acc: BTreeMap<i64, Acc> = BTreeMap::new();
    for i in 0..s.p.len() {
        let end = t0 + i as i64 * HOUR;
        let Some(p) = s.precip(i) else { continue };
        let day = interval_day(end, offset_s);
        let a = adjust(day);
        let e = acc.entry(day).or_default();
        let p = p.max(0.0) * a.k;
        e.hours += 1;
        e.precip += p;
        if let Some(t) = s.temp_over_hour(i) {
            let x = split(p, t + a.dt);
            e.snow_hours += 1;
            e.snow += x.snow;
            e.snow_water += x.snow_water;
            e.rain += x.rain;
        }
    }
    for i in 0..s.t.len() {
        let Some(t) = s.temp(i) else { continue };
        let day = local_day(t0 + i as i64 * HOUR, offset_s);
        let t = t + adjust(day).dt;
        let e = acc.entry(day).or_default();
        if e.temps == 0 {
            e.tmax = t;
            e.tmin = t;
        } else {
            e.tmax = e.tmax.max(t);
            e.tmin = e.tmin.min(t);
        }
        e.temps += 1;
    }
    acc.into_iter()
        .map(|(day, a)| {
            let wet = a.hours >= MIN_PRECIP_HOURS;
            let snowy = wet && a.snow_hours >= MIN_PRECIP_HOURS;
            let warm = a.temps >= MIN_TEMP_HOURS;
            (
                day,
                DayAgg {
                    precip: wet.then_some(a.precip),
                    snow: snowy.then_some(a.snow),
                    rain: snowy.then_some(a.rain),
                    snow_water: snowy.then_some(a.snow_water),
                    tmax: warm.then_some(a.tmax),
                    tmin: warm.then_some(a.tmin),
                },
            )
        })
        .collect()
}

/// One model's wind for one local day (mph; direction in degrees the wind blows *from*).
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct WindAgg {
    pub mean: f64,
    pub max: f64,
    pub gust: Option<f64>,
    /// Speed-weighted prevailing direction; `None` when the wind went every which way or was calm.
    pub dir: Option<f64>,
}

/// Weighted circular mean of directions in degrees, as `(direction, weight)`. Averaging unit vectors avoids the
/// wrap-around trap: 350° and 10° average to 0°, not 180°. `None` if the vectors cancel out (or no weight).
pub fn circular_mean(items: &[(f64, f64)]) -> Option<f64> {
    let (mut x, mut y, mut tw) = (0.0, 0.0, 0.0);
    for &(deg, w) in items {
        if !deg.is_finite() || w <= 0.0 {
            continue;
        }
        let r = deg.to_radians();
        x += w * r.cos();
        y += w * r.sin();
        tw += w;
    }
    // A resultant under 10% of the total weight means no prevailing direction.
    if tw <= 0.0 || (x * x + y * y).sqrt() < 0.1 * tw {
        return None;
    }
    let d = y.atan2(x).to_degrees().rem_euclid(360.0);
    Some(if (d - 360.0).abs() < 1e-9 { 0.0 } else { d })
}

/// Aggregate one model's hourly wind into local days: mean and max sustained speed, max gust, and the
/// speed-weighted prevailing direction. A day needs [`MIN_TEMP_HOURS`] hourly speeds to count (out of range
/// otherwise, never calm).
pub fn daily_wind(s: &Series, t0: i64, offset_s: i64) -> BTreeMap<i64, WindAgg> {
    #[derive(Default)]
    struct W {
        n: u32,
        sum: f64,
        max: f64,
        gn: u32,
        gust: f64,
        dirs: Vec<(f64, f64)>,
    }
    let mut acc: BTreeMap<i64, W> = BTreeMap::new();
    for i in 0..s.ws.len().max(s.wg.len()) {
        let day = local_day(t0 + i as i64 * HOUR, offset_s);
        let e = acc.entry(day).or_default();
        if let Some(v) = s.wind(i).filter(|v| v.is_finite() && *v >= 0.0) {
            e.n += 1;
            e.sum += v;
            e.max = e.max.max(v);
            if let Some(d) = s.wind_dir(i) {
                e.dirs.push((d, v));
            }
        }
        if let Some(g) = s.gust(i).filter(|g| g.is_finite() && *g >= 0.0) {
            e.gn += 1;
            e.gust = e.gust.max(g);
        }
    }
    acc.into_iter()
        .filter(|(_, w)| w.n >= MIN_TEMP_HOURS)
        .map(|(day, w)| {
            let agg = WindAgg {
                mean: w.sum / w.n as f64,
                max: w.max,
                gust: (w.gn >= MIN_TEMP_HOURS).then_some(w.gust),
                dir: circular_mean(&w.dirs),
            };
            (day, agg)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::time::{parse_date, parse_utc};

    const MST: i64 = -7 * HOUR;

    /// 72 hours starting at local midnight Dec 18 (07:00 UTC), so stamp 0 closes the hour before midnight.
    fn series(p: impl Fn(usize) -> Option<f64>, t: impl Fn(usize) -> Option<f64>) -> (Series, i64) {
        let t0 = parse_utc("2026-12-18T07:00").unwrap();
        (Series { p: (0..72).map(&p).collect(), t: (0..72).map(&t).collect(), ..Default::default() }, t0)
    }

    #[test]
    fn sums_precip_by_local_day_with_midnight_convention() {
        let (s, t0) = series(|_| Some(0.01), |_| Some(20.0));
        let d = daily(&s, t0, MST, |_| Adjust::default());
        let dec18 = parse_date("2026-12-18").unwrap();
        // Stamp 0 (local midnight) belongs to Dec 17, which has only that hour: out of range.
        assert_eq!(d[&(dec18 - 1)].precip, None);
        assert!((d[&dec18].precip.unwrap() - 0.24).abs() < 1e-9);
        // Dec 20 has stamps 49..=71 only (23 hours), still enough.
        assert!((d[&(dec18 + 2)].precip.unwrap() - 0.23).abs() < 1e-9);
        assert_eq!(d[&dec18].tmax, Some(20.0));
    }

    #[test]
    fn missing_hours_make_the_day_out_of_range_not_dry() {
        let (s, t0) = series(|i| (i < 30).then_some(0.0), |_| Some(25.0));
        let d = daily(&s, t0, MST, |_| Adjust::default());
        let dec19 = parse_date("2026-12-19").unwrap();
        assert_eq!(d[&(dec19 - 1)].precip, Some(0.0)); // a real dry day
        assert_eq!(d[&dec19].precip, None); // only 6 hours: model ran out
        assert_eq!(d[&dec19].snow, None);
        assert!(d[&dec19].tmax.is_some()); // temperature still covers the day
    }

    #[test]
    fn snow_and_rain_follow_hourly_temperature() {
        // Dec 18: 0.1"/hr for 10 hours at 20°F, then 0.1"/hr for 10 hours at 40°F.
        let (s, t0) = series(
            |i| Some(if (1..=20).contains(&i) { 0.1 } else { 0.0 }),
            |i| Some(if i <= 10 { 20.0 } else { 40.0 }),
        );
        let d = daily(&s, t0, MST, |_| Adjust::default())[&parse_date("2026-12-18").unwrap()];
        assert!((d.precip.unwrap() - 2.0).abs() < 1e-9);
        // Hour 11 straddles 20°F and 40°F (mean 30°F, all snow at 8.5:1).
        assert!((d.snow_water.unwrap() - 1.1).abs() < 1e-9);
        assert!((d.rain.unwrap() - 0.9).abs() < 1e-9);
        assert!((d.snow.unwrap() - (1.0 * 11.0 + 0.1 * 8.5)).abs() < 1e-9);
        assert_eq!((d.tmax, d.tmin), (Some(40.0), Some(20.0)));
    }

    #[test]
    fn circular_mean_wraps_around_north() {
        assert_eq!(circular_mean(&[(350.0, 1.0), (10.0, 1.0)]), Some(0.0));
        let d = circular_mean(&[(350.0, 1.0), (20.0, 1.0)]).unwrap();
        assert!((d - 5.0).abs() < 1e-9, "{d}");
        let sw = circular_mean(&[(200.0, 3.0), (250.0, 1.0)]).unwrap();
        assert!(sw > 200.0 && sw < 225.0, "heavier weight pulls toward 200: {sw}");
        assert_eq!(circular_mean(&[(90.0, 1.0), (270.0, 1.0)]), None); // opposite winds cancel
        assert_eq!(circular_mean(&[]), None);
        assert_eq!(circular_mean(&[(90.0, 0.0)]), None);
    }

    #[test]
    fn daily_wind_takes_mean_max_gust_and_speed_weighted_direction() {
        let t0 = parse_utc("2026-12-18T07:00").unwrap(); // local midnight
        let s = Series {
            // 12 calm hours from the north, then 12 windy hours from the southwest.
            ws: (0..48).map(|i| Some(if i % 24 < 12 { 2.0 } else { 20.0 })).collect(),
            wg: (0..48).map(|i| Some(if i % 24 < 12 { 5.0 } else { 35.0 })).collect(),
            wd: (0..48).map(|i| Some(if i % 24 < 12 { 0.0 } else { 225.0 })).collect(),
            ..Default::default()
        };
        let d = daily_wind(&s, t0, MST)[&parse_date("2026-12-18").unwrap()];
        assert!((d.mean - 11.0).abs() < 1e-9);
        assert_eq!((d.max, d.gust), (20.0, Some(35.0)));
        let dir = d.dir.unwrap();
        assert!(dir > 200.0 && dir < 235.0, "the strong southwest wind prevails: {dir}");
    }

    #[test]
    fn short_or_missing_wind_is_out_of_range() {
        let t0 = parse_utc("2026-12-18T07:00").unwrap();
        let s = Series { ws: (0..10).map(|_| Some(10.0)).collect(), ..Default::default() };
        assert!(daily_wind(&s, t0, MST).is_empty());
        let no_gust = Series { ws: vec![Some(10.0); 24], wg: vec![None; 24], ..Default::default() };
        assert_eq!(daily_wind(&no_gust, t0, MST)[&parse_date("2026-12-18").unwrap()].gust, None);
    }

    #[test]
    fn adjustments_scale_precip_and_shift_temperature() {
        let (s, t0) = series(|_| Some(0.1), |_| Some(33.5));
        let a = Adjust { k: 0.5, dt: -3.0 };
        let d = daily(&s, t0, MST, |_| a)[&parse_date("2026-12-18").unwrap()];
        assert!((d.precip.unwrap() - 1.2).abs() < 1e-9);
        assert_eq!(d.rain, Some(0.0)); // 30.5°F after the shift: all snow
        assert_eq!(d.tmax, Some(30.5));
    }
}
