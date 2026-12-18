//! Hourly model output for one location, and the parser for Open-Meteo responses.
//!
//! Open-Meteo returns one JSON object per location with `hourly.time` and one array per variable and model,
//! keyed `<variable>_<model id>` (e.g. `precipitation_previous_day1_gfs_seamless`). Missing values are `null`,
//! and stay `None` here: a model that doesn't reach a given hour is *out of range*, never zero.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::model::{DUPLICATES, MODELS};
use crate::time::{interval_day, local_day, parse_utc, HOUR};

/// One model's hourly precipitation (inches, sum over the preceding hour), 2 m temperature (°F, instant), and
/// 10 m wind: sustained speed and gusts (mph) and the direction it blows from (degrees). Wind is optional.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Series {
    pub p: Vec<Option<f64>>,
    #[serde(default)]
    pub t: Vec<Option<f64>>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub ws: Vec<Option<f64>>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub wg: Vec<Option<f64>>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub wd: Vec<Option<f64>>,
}

impl Series {
    pub fn precip(&self, i: usize) -> Option<f64> {
        self.p.get(i).copied().flatten()
    }
    pub fn temp(&self, i: usize) -> Option<f64> {
        self.t.get(i).copied().flatten()
    }
    pub fn wind(&self, i: usize) -> Option<f64> {
        self.ws.get(i).copied().flatten()
    }
    pub fn gust(&self, i: usize) -> Option<f64> {
        self.wg.get(i).copied().flatten()
    }
    pub fn wind_dir(&self, i: usize) -> Option<f64> {
        self.wd.get(i).copied().flatten()
    }
    /// Temperature over the hour ending at `i`: the mean of its two ends when both exist.
    pub fn temp_over_hour(&self, i: usize) -> Option<f64> {
        match (i.checked_sub(1).and_then(|j| self.temp(j)), self.temp(i)) {
            (Some(a), Some(b)) => Some((a + b) / 2.0),
            (a, b) => b.or(a),
        }
    }
}

/// Hourly series for several models on a shared clock: value `i` is stamped `t0 + i` hours (epoch seconds).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Hourly {
    pub t0: i64,
    pub m: BTreeMap<String, Series>,
}

impl Hourly {
    pub fn len(&self) -> usize {
        self.m.values().map(|s| s.p.len().max(s.t.len())).max().unwrap_or(0)
    }
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
    pub fn stamp(&self, i: usize) -> i64 {
        self.t0 + i as i64 * HOUR
    }

    /// Null out a duplicate model on every local day where it matches the model it copies, hour for hour.
    /// Days where they differ (past HRRR's range) are kept.
    pub fn drop_duplicate_days(&mut self, offset_s: i64) {
        for (dup, of) in DUPLICATES {
            let (Some(a), Some(b)) = (self.m.get(*dup), self.m.get(*of)) else { continue };
            let n = a.p.len().min(b.p.len());
            // day -> (hours compared, all equal)
            let mut days: BTreeMap<i64, (u32, bool)> = BTreeMap::new();
            for i in 0..n {
                if let (Some(x), Some(y)) = (a.precip(i), b.precip(i)) {
                    let same_t = match (a.temp(i), b.temp(i)) {
                        (Some(s), Some(t)) => (s - t).abs() < 1e-6,
                        _ => true,
                    };
                    let e = days.entry(interval_day(self.stamp(i), offset_s)).or_insert((0, true));
                    e.0 += 1;
                    e.1 &= (x - y).abs() < 1e-6 && same_t;
                }
            }
            let dup_days: Vec<i64> =
                days.into_iter().filter(|(_, (n, same))| *n >= 6 && *same).map(|(d, _)| d).collect();
            if dup_days.is_empty() {
                continue;
            }
            let t0 = self.t0;
            let s = self.m.get_mut(*dup).unwrap();
            for i in 0..s.p.len() {
                if dup_days.contains(&interval_day(t0 + i as i64 * HOUR, offset_s)) {
                    s.p[i] = None;
                }
            }
            for v in [&mut s.t, &mut s.ws, &mut s.wg, &mut s.wd] {
                for (i, x) in v.iter_mut().enumerate() {
                    if dup_days.contains(&local_day(t0 + i as i64 * HOUR, offset_s)) {
                        *x = None;
                    }
                }
            }
        }
    }
}

/// Every `<variable>_<model>` array in an Open-Meteo hourly block, keyed by (variable, model id), on one clock.
pub struct Parsed {
    pub t0: i64,
    pub vars: BTreeMap<(String, String), Vec<Option<f64>>>,
}

pub fn parse_open_meteo(v: &Value) -> Result<Parsed, String> {
    if v.get("error").and_then(Value::as_bool) == Some(true) {
        return Err(format!("Open-Meteo error: {}", v.get("reason").and_then(Value::as_str).unwrap_or("unknown")));
    }
    let hourly = v.get("hourly").and_then(Value::as_object).ok_or("no hourly block")?;
    let offset = v.get("utc_offset_seconds").and_then(Value::as_i64).unwrap_or(0);
    let times: Vec<i64> = hourly
        .get("time")
        .and_then(Value::as_array)
        .ok_or("no hourly.time")?
        .iter()
        .map(|t| t.as_str().and_then(parse_utc).map(|e| e - offset).ok_or("bad time"))
        .collect::<Result<_, _>>()?;
    let t0 = *times.first().ok_or("empty hourly.time")?;
    let n = ((times.last().unwrap() - t0) / HOUR + 1) as usize;
    let mut vars = BTreeMap::new();
    for (key, arr) in hourly {
        let Some(model) = MODELS.iter().find(|m| key.ends_with(&format!("_{}", m.id))) else { continue };
        let var = key[..key.len() - model.id.len() - 1].to_string();
        let Some(arr) = arr.as_array() else { continue };
        let mut out = vec![None; n];
        for (t, x) in times.iter().zip(arr) {
            let i = ((t - t0) / HOUR) as usize;
            if let Some(slot) = out.get_mut(i) {
                *slot = x.as_f64().filter(|x| x.is_finite());
            }
        }
        vars.insert((var, model.id.to_string()), out);
    }
    if vars.is_empty() {
        return Err("no known model variables in response".into());
    }
    Ok(Parsed { t0, vars })
}

impl Parsed {
    /// Build an [`Hourly`] from one precipitation variable and one temperature variable (plus 10 m wind, when the
    /// variables are the current forecast's and the response has it).
    pub fn hourly(&self, precip_var: &str, temp_var: &str) -> Hourly {
        let mut m = BTreeMap::new();
        for model in MODELS {
            let p = self.vars.get(&(precip_var.to_string(), model.id.to_string()));
            let t = self.vars.get(&(temp_var.to_string(), model.id.to_string()));
            let Some(p) = p else { continue };
            if p.iter().all(Option::is_none) {
                continue;
            }
            let var =
                |name: &str| self.vars.get(&(name.to_string(), model.id.to_string())).cloned().unwrap_or_default();
            m.insert(
                model.id.to_string(),
                Series {
                    p: p.clone(),
                    t: t.cloned().unwrap_or_default(),
                    ws: if precip_var == "precipitation" { var("wind_speed_10m") } else { vec![] },
                    wg: if precip_var == "precipitation" { var("wind_gusts_10m") } else { vec![] },
                    wd: if precip_var == "precipitation" { var("wind_direction_10m") } else { vec![] },
                },
            );
        }
        Hourly { t0: self.t0, m }
    }
}

/// Current forecast (`precipitation`, `temperature_2m`) from an Open-Meteo response, with duplicates removed.
pub fn forecast_from_open_meteo(v: &Value, offset_s: i64) -> Result<Hourly, String> {
    let mut h = parse_open_meteo(v)?.hourly("precipitation", "temperature_2m");
    if h.m.is_empty() {
        return Err("no model returned precipitation".into());
    }
    h.drop_duplicate_days(offset_s);
    Ok(h)
}

/// Past forecasts by lead day from the Previous Runs API: `precipitation_previous_dayN` with
/// `temperature_2m_previous_dayN` where it was requested.
pub fn history_from_open_meteo(v: &Value, offset_s: i64, max_lead: u8) -> Result<BTreeMap<u8, Hourly>, String> {
    let parsed = parse_open_meteo(v)?;
    let mut out = BTreeMap::new();
    for lead in 1..=max_lead {
        let mut h =
            parsed.hourly(&format!("precipitation_previous_day{lead}"), &format!("temperature_2m_previous_day{lead}"));
        if h.m.is_empty() {
            continue;
        }
        h.drop_duplicate_days(offset_s);
        out.insert(lead, h);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn response() -> Value {
        json!({
            "utc_offset_seconds": 0,
            "hourly": {
                "time": ["2026-12-18T07:00", "2026-12-18T08:00", "2026-12-18T09:00"],
                "precipitation_gfs_seamless": [0.1, null, 0.2],
                "temperature_2m_gfs_seamless": [20.0, 21.0, 22.0],
                "wind_speed_10m_gfs_seamless": [12.0, null, 20.0],
                "wind_direction_10m_gfs_seamless": [225.0, 230.0, 240.0],
                "precipitation_ecmwf_aifs025_single": [0.0, 0.05, 0.1],
                "precipitation_previous_day1_gfs_seamless": [0.3, 0.3, 0.3],
                "precipitation_nam_conus": [9.0, 9.0, 9.0],
                "snowfall_ecmwf_ifs025": [1.0, 1.0, 1.0]
            }
        })
    }

    #[test]
    fn parses_suffixed_keys_and_keeps_nulls() {
        let h = parse_open_meteo(&response()).unwrap().hourly("precipitation", "temperature_2m");
        assert_eq!(h.t0, parse_utc("2026-12-18T07:00").unwrap());
        assert_eq!(h.m["gfs_seamless"].p, vec![Some(0.1), None, Some(0.2)]);
        assert_eq!(h.m["gfs_seamless"].temp(2), Some(22.0));
        assert_eq!(h.m["gfs_seamless"].ws, vec![Some(12.0), None, Some(20.0)]);
        assert_eq!(h.m["gfs_seamless"].wind_dir(0), Some(225.0));
        assert!(h.m["gfs_seamless"].wg.is_empty()); // no gusts in this response
                                                    // AIFS has precipitation but no temperature here: kept, with an empty temperature series.
        assert!(h.m["ecmwf_aifs025_single"].t.is_empty());
        // Unknown models (NAM) and variables we didn't ask for are ignored.
        assert_eq!(h.m.len(), 2);
    }

    #[test]
    fn model_ids_with_underscores_are_not_confused() {
        let p = parse_open_meteo(&response()).unwrap();
        assert!(p.vars.contains_key(&("precipitation_previous_day1".into(), "gfs_seamless".into())));
        assert!(p.vars.contains_key(&("precipitation".into(), "ecmwf_aifs025_single".into())));
    }

    #[test]
    fn local_time_responses_are_shifted_to_utc() {
        let mut r = response();
        r["utc_offset_seconds"] = json!(-25_200);
        let h = parse_open_meteo(&r).unwrap();
        assert_eq!(h.t0, parse_utc("2026-12-18T14:00").unwrap());
    }

    #[test]
    fn api_errors_are_reported() {
        let e = parse_open_meteo(&json!({"error": true, "reason": "Daily API request limit exceeded"})).err().unwrap();
        assert!(e.contains("limit exceeded"));
        assert!(parse_open_meteo(&json!({"hourly": {"time": []}})).is_err());
    }

    #[test]
    fn temperature_over_an_hour_averages_its_ends() {
        let s = Series { t: vec![Some(20.0), Some(24.0), None], ..Default::default() };
        assert_eq!(s.temp_over_hour(1), Some(22.0));
        assert_eq!(s.temp_over_hour(0), Some(20.0));
        assert_eq!(s.temp_over_hour(2), Some(24.0));
    }

    #[test]
    fn gfs_is_dropped_only_on_days_it_copies_hrrr() {
        let t0 = parse_utc("2026-12-18T08:00").unwrap(); // 1 AM MST, so 48 hours cover Dec 18 and 19
        let hrrr: Vec<_> = (0..48).map(|i| if i < 24 { Some(0.01 * i as f64) } else { None }).collect();
        let gfs: Vec<_> = (0..48).map(|i| Some(if i < 24 { 0.01 * i as f64 } else { 0.5 })).collect();
        let mut h = Hourly {
            t0,
            m: BTreeMap::from([
                ("ncep_hrrr_conus".into(), Series { p: hrrr, ..Default::default() }),
                (
                    "gfs_seamless".into(),
                    Series { p: gfs, t: vec![Some(20.0); 48], ws: vec![Some(10.0); 48], ..Default::default() },
                ),
            ]),
        };
        h.drop_duplicate_days(-7 * HOUR);
        let g = &h.m["gfs_seamless"];
        assert!(g.p[..23].iter().all(Option::is_none), "first local day matched HRRR");
        assert_eq!(g.precip(30), Some(0.5));
        assert_eq!(g.temp(30), Some(20.0));
        assert!(g.ws[..23].iter().all(Option::is_none), "wind is dropped with the rest of the day");
        assert_eq!(g.wind(30), Some(10.0));
    }
}
