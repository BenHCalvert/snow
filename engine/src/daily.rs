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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::time::{parse_date, parse_utc};

    const MST: i64 = -7 * HOUR;

    /// 72 hours starting at local midnight Dec 18 (07:00 UTC), so stamp 0 closes the hour before midnight.
    fn series(p: impl Fn(usize) -> Option<f64>, t: impl Fn(usize) -> Option<f64>) -> (Series, i64) {
        let t0 = parse_utc("2026-12-18T07:00").unwrap();
        (Series { p: (0..72).map(&p).collect(), t: (0..72).map(&t).collect() }, t0)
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
    fn adjustments_scale_precip_and_shift_temperature() {
        let (s, t0) = series(|_| Some(0.1), |_| Some(33.5));
        let a = Adjust { k: 0.5, dt: -3.0 };
        let d = daily(&s, t0, MST, |_| a)[&parse_date("2026-12-18").unwrap()];
        assert!((d.precip.unwrap() - 1.2).abs() < 1e-9);
        assert_eq!(d.rain, Some(0.0)); // 30.5°F after the shift: all snow
        assert_eq!(d.tmax, Some(30.5));
    }
}
