//! What SNOTEL observed: daily precipitation from the accumulating gauge, and daily max/min temperature.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::time::{civil_from_days, parse_date};

/// A daily gauge change above this is treated as a bad reading, not weather.
pub const MAX_DAILY_PRECIP: f64 = 6.0;

/// Raw SNOTEL daily values as the pipeline fetched them: `PREC` (water-year accumulation at the start of the
/// day, inches), `TMAX` and `TMIN` (°F), each keyed by "YYYY-MM-DD".
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ObsInput {
    #[serde(default)]
    pub prec: BTreeMap<String, f64>,
    #[serde(default)]
    pub tmax: BTreeMap<String, f64>,
    #[serde(default)]
    pub tmin: BTreeMap<String, f64>,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct ObsDay {
    pub precip: Option<f64>,
    pub tmax: Option<f64>,
    pub tmin: Option<f64>,
}

fn by_day(m: &BTreeMap<String, f64>) -> BTreeMap<i64, f64> {
    m.iter().filter_map(|(k, v)| Some((parse_date(k)?, *v)).filter(|(_, v)| v.is_finite())).collect()
}

/// Observed precipitation for day `d` is `PREC(d + 1) - PREC(d)`: the gauge is read at the start of each day.
///
/// Gauge noise: the reading can drift down a tenth overnight (temperature, evaporation), so negative changes
/// count as zero. The accumulation resets on Oct 1, so Sep 30 has no value. Implausible jumps are dropped.
pub fn observed(input: &ObsInput) -> BTreeMap<i64, ObsDay> {
    let prec = by_day(&input.prec);
    let tmax = by_day(&input.tmax);
    let tmin = by_day(&input.tmin);
    let mut out: BTreeMap<i64, ObsDay> = BTreeMap::new();
    for (&d, &p) in &prec {
        let (_, m, day) = civil_from_days(d + 1);
        if m == 10 && day == 1 {
            continue;
        }
        if let Some(&next) = prec.get(&(d + 1)) {
            let delta = next - p;
            if delta <= MAX_DAILY_PRECIP {
                out.entry(d).or_default().precip = Some((delta.max(0.0) * 100.0).round() / 100.0);
            }
        }
    }
    // Temperatures beyond US records are a bad sensor, not weather: treated as missing.
    let plausible = |t: f64| (-80.0..=130.0).contains(&t);
    for (&d, &t) in tmax.iter().filter(|(_, t)| plausible(**t)) {
        out.entry(d).or_default().tmax = Some(t);
    }
    for (&d, &t) in tmin.iter().filter(|(_, t)| plausible(**t)) {
        out.entry(d).or_default().tmin = Some(t);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input(prec: &[(&str, f64)]) -> ObsInput {
        ObsInput { prec: prec.iter().map(|(k, v)| (k.to_string(), *v)).collect(), ..Default::default() }
    }

    #[test]
    fn precip_is_the_next_mornings_reading_minus_this_mornings() {
        let o =
            observed(&input(&[("2026-12-16", 10.0), ("2026-12-17", 10.4), ("2026-12-18", 10.3), ("2026-12-20", 11.0)]));
        let d = |s| o.get(&parse_date(s).unwrap()).and_then(|x| x.precip);
        assert_eq!(d("2026-12-16"), Some(0.4));
        assert_eq!(d("2026-12-17"), Some(0.0)); // gauge dropped a tenth: noise, not negative precip
        assert_eq!(d("2026-12-18"), None); // no reading on the 19th
        assert_eq!(d("2026-12-20"), None); // no next day yet
    }

    #[test]
    fn water_year_reset_and_bad_jumps_are_skipped() {
        let o =
            observed(&input(&[("2026-09-30", 40.0), ("2026-10-01", 0.0), ("2026-10-02", 0.2), ("2026-10-03", 30.0)]));
        assert_eq!(o.get(&parse_date("2026-09-30").unwrap()).and_then(|x| x.precip), None);
        assert_eq!(o[&parse_date("2026-10-01").unwrap()].precip, Some(0.2));
        assert_eq!(o.get(&parse_date("2026-10-02").unwrap()).and_then(|x| x.precip), None);
    }

    #[test]
    fn temperatures_pass_through() {
        let mut i = input(&[]);
        i.tmax.insert("2026-12-17".into(), 31.0);
        i.tmin.insert("2026-12-17".into(), 12.0);
        i.tmin.insert("garbage".into(), 1.0);
        let o = observed(&i);
        assert_eq!(o[&parse_date("2026-12-17").unwrap()], ObsDay { precip: None, tmax: Some(31.0), tmin: Some(12.0) });
        assert_eq!(o.len(), 1);
    }
}
