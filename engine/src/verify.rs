//! Grade past forecasts against what SNOTEL measured: per station, per model, per lead day.

use std::collections::BTreeMap;

use serde::Serialize;

use crate::daily::{daily, Adjust, DayAgg};
use crate::hourly::Hourly;
use crate::obs::ObsDay;

/// Days count toward precipitation skill only when the gauge or the forecast saw more than this (inches).
/// Otherwise a dry month would make every model look perfect.
pub const WET: f64 = 0.05;

/// Past forecasts as daily totals: lead day -> model -> local day -> totals.
pub type History = BTreeMap<u8, BTreeMap<String, BTreeMap<i64, DayAgg>>>;

pub fn history_days(h: &BTreeMap<u8, Hourly>, offset_s: i64) -> History {
    h.iter()
        .map(|(&lead, hourly)| {
            let models =
                hourly.m.iter().map(|(id, s)| (id.clone(), daily(s, hourly.t0, offset_s, |_| Adjust::default())));
            (lead, models.collect())
        })
        .collect()
}

/// Running error sums for one model at one lead day.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize)]
pub struct Stat {
    /// Wet days graded.
    pub n: u32,
    pub abs_err: f64,
    pub sum_fc: f64,
    pub sum_obs: f64,
    /// Days with both max and min temperature graded.
    pub t_n: u32,
    pub tmax_err: f64,
    pub tmin_err: f64,
}

impl Stat {
    pub fn add_precip(&mut self, fc: f64, obs: f64) {
        if fc > WET || obs > WET {
            self.n += 1;
            self.abs_err += (fc - obs).abs();
            self.sum_fc += fc;
            self.sum_obs += obs;
        }
    }
    pub fn add_temp(&mut self, fc: (f64, f64), obs: (f64, f64)) {
        self.t_n += 1;
        self.tmax_err += fc.0 - obs.0;
        self.tmin_err += fc.1 - obs.1;
    }
    pub fn merge(&mut self, o: &Stat) {
        self.n += o.n;
        self.abs_err += o.abs_err;
        self.sum_fc += o.sum_fc;
        self.sum_obs += o.sum_obs;
        self.t_n += o.t_n;
        self.tmax_err += o.tmax_err;
        self.tmin_err += o.tmin_err;
    }
    /// Mean absolute error on wet days, inches.
    pub fn mae(&self) -> Option<f64> {
        (self.n > 0).then(|| self.abs_err / self.n as f64)
    }
    /// Forecast total / observed total on wet days. 1.25 = 25% too wet.
    pub fn bias(&self) -> Option<f64> {
        (self.n > 0 && self.sum_obs > 0.1).then(|| self.sum_fc / self.sum_obs)
    }
    /// Mean forecast-minus-observed daily max and min, °F.
    pub fn temp_bias(&self) -> Option<(f64, f64)> {
        (self.t_n > 0).then(|| (self.tmax_err / self.t_n as f64, self.tmin_err / self.t_n as f64))
    }
}

/// model id -> lead day -> stats.
pub type Skill = BTreeMap<String, BTreeMap<u8, Stat>>;

/// Grade every past forecast for days that pass `keep` (the rolling window, or "before day d" when
/// walking forward).
pub fn score(obs: &BTreeMap<i64, ObsDay>, hist: &History, keep: impl Fn(i64) -> bool) -> Skill {
    let mut skill = Skill::new();
    for (&lead, models) in hist {
        for (id, days) in models {
            let st = skill.entry(id.clone()).or_default().entry(lead).or_default();
            for (&day, f) in days {
                if !keep(day) {
                    continue;
                }
                let Some(o) = obs.get(&day) else { continue };
                if let (Some(fc), Some(ob)) = (f.precip, o.precip) {
                    st.add_precip(fc, ob);
                }
                if let (Some(fx), Some(fn_), Some(ox), Some(on)) = (f.tmax, f.tmin, o.tmax, o.tmin) {
                    st.add_temp((fx, fn_), (ox, on));
                }
            }
        }
    }
    skill
}

#[cfg(test)]
mod tests {
    use super::*;

    fn obs(days: &[(i64, f64)]) -> BTreeMap<i64, ObsDay> {
        days.iter().map(|&(d, p)| (d, ObsDay { precip: Some(p), tmax: Some(30.0), tmin: Some(10.0) })).collect()
    }

    fn hist(model: &str, lead: u8, days: &[(i64, f64)]) -> History {
        let m = days
            .iter()
            .map(|&(d, p)| (d, DayAgg { precip: Some(p), tmax: Some(32.0), tmin: Some(9.0), ..Default::default() }))
            .collect();
        BTreeMap::from([(lead, BTreeMap::from([(model.to_string(), m)]))])
    }

    #[test]
    fn grades_only_wet_days() {
        let o = obs(&[(1, 0.0), (2, 0.5), (3, 0.0), (4, 1.0)]);
        let h = hist("gfs_seamless", 1, &[(1, 0.0), (2, 0.7), (3, 0.2), (4, 1.0)]);
        let s = score(&o, &h, |_| true)["gfs_seamless"][&1];
        assert_eq!(s.n, 3); // day 1 was dry in both
        assert!((s.mae().unwrap() - 0.4 / 3.0).abs() < 1e-9);
        assert!((s.bias().unwrap() - 1.9 / 1.5).abs() < 1e-9);
        assert_eq!(s.t_n, 4);
        assert_eq!(s.temp_bias(), Some((2.0, -1.0)));
    }

    #[test]
    fn respects_the_window() {
        let o = obs(&[(1, 0.5), (2, 0.5)]);
        let h = hist("gfs_seamless", 2, &[(1, 0.0), (2, 0.5)]);
        let s = score(&o, &h, |d| d >= 2)["gfs_seamless"][&2];
        assert_eq!((s.n, s.mae()), (1, Some(0.0)));
    }

    #[test]
    fn missing_values_are_not_graded() {
        let o = BTreeMap::from([(1, ObsDay { precip: None, tmax: Some(20.0), tmin: None })]);
        let h = hist("gfs_seamless", 1, &[(1, 0.5)]);
        let s = score(&o, &h, |_| true)["gfs_seamless"][&1];
        assert_eq!((s.n, s.t_n), (0, 0));
        assert_eq!(s.mae(), None);
        assert_eq!(s.bias(), None);
    }

    #[test]
    fn bias_needs_real_observed_precip() {
        let mut s = Stat::default();
        s.add_precip(0.3, 0.0);
        assert_eq!(s.bias(), None); // all forecast, no observed: ratio is meaningless
        assert_eq!(s.mae(), Some(0.3));
    }
}
