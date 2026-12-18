//! Realistic test inputs, built in code so the repo doesn't carry megabytes of fixtures.
//!
//! The current forecast is Open-Meteo's daily output for Galena Summit (490:ID:SNTL, 8,790 ft) on the evening
//! of Thu Dec 17, 2026, spread over hours: uniform precipitation and a diurnal temperature curve through each
//! day's max and min. The verification history is synthetic but shaped like what early lead-1 grading found
//! at Galena: GFS and HRRR running wet, GEM ~40% dry, ICON accurate, everyone else in between.
#![allow(dead_code)]

use serde_json::{json, Map, Value};
use snow_engine::time::{date_string, parse_date, DAY, HOUR};

pub const BUILT: &str = "2026-12-18T05:30:00Z"; // 10:30 PM MST Thursday
pub const MST: i64 = -7;

const N: f64 = f64::NAN;

/// (model, daily precip mm, daily max °F, daily min °F) for local Dec 17-23. NaN = model doesn't reach.
pub type ModelWeek = (&'static str, [f64; 7], [f64; 7], [f64; 7]);

pub fn galena_daily() -> Vec<ModelWeek> {
    vec![
        (
            "gfs_seamless",
            [0.0, 13.10, 32.97, 7.70, 13.90, 0.0, 0.0],
            [20.5, 27.8, 29.1, 29.5, 23.2, 5.1, 6.5],
            [6.9, 14.8, 26.4, 22.2, -15.5, -19.2, -19.3],
        ),
        (
            "ecmwf_ifs025",
            [0.30, 4.50, 16.80, 4.50, 9.30, 1.10, 1.00],
            [22.3, 28.4, 28.9, 33.2, 24.7, 4.9, 10.1],
            [4.0, 9.8, 26.1, 25.6, 2.4, -7.1, -5.8],
        ),
        (
            "ecmwf_aifs025_single",
            [0.40, 2.50, 16.00, 6.60, 9.60, 3.20, 3.90],
            [16.8, 26.9, 28.4, 31.8, 26.8, 4.6, 16.3],
            [13.5, 13.5, 26.6, 26.8, 3.3, -3.5, -3.6],
        ),
        (
            "icon_seamless",
            [0.0, 11.90, 33.40, 1.00, 12.60, 1.80, 0.0],
            [20.1, 28.6, 31.6, 33.9, 28.7, 6.9, -2.5],
            [8.8, 13.7, 27.2, 28.7, -0.5, -3.5, -13.0],
        ),
        (
            "gem_seamless",
            [0.0, 4.10, 13.50, 14.10, 9.23, 1.50, 0.0],
            [21.0, 20.6, 30.3, 31.1, 26.3, 8.7, 10.0],
            [5.0, 10.8, 17.7, 26.3, 0.0, -3.1, -9.9],
        ),
        ("ncep_hrrr_conus", [0.0, 13.10, N, N, N, N, N], [20.5, 27.8, N, N, N, N, N], [6.9, 14.8, N, N, N, N, N]),
        (
            "ncep_rrfs_conus",
            [0.0, 3.90, 12.40, 2.80, N, N, N],
            [19.4, 28.3, 30.1, 30.0, N, N, N],
            [5.6, 12.2, 25.3, 24.0, N, N, N],
        ),
        (
            "ncep_nbm_conus",
            [0.0, 7.30, 16.70, 3.60, 4.80, 0.0, 0.0],
            [18.3, 28.3, 29.6, 29.6, 25.0, 5.3, 6.4],
            [11.7, 16.3, 25.9, 25.0, 4.9, -4.2, -6.2],
        ),
    ]
}

/// Daily wind for Dec 17-23 at Galena Summit: (sustained mph, gust mph, direction from). The Fri-Sat storm
/// brings a southwest wind; it turns northwest and eases behind the front. Each model gets a small offset.
const WIND: [(f64, f64, f64); 7] = [
    (6.0, 12.0, 200.0),
    (14.0, 28.0, 220.0),
    (20.0, 38.0, 230.0),
    (12.0, 24.0, 260.0),
    (10.0, 22.0, 300.0),
    (8.0, 15.0, 320.0),
    (5.0, 10.0, 340.0),
];

/// Temperature at a local hour of a day with this max and min (peak 3 PM, low 3 AM).
fn diurnal(hour: i64, tmax: f64, tmin: f64) -> f64 {
    let mid = (tmax + tmin) / 2.0;
    let amp = (tmax - tmin) / 2.0;
    mid + amp * ((2.0 * std::f64::consts::PI * (hour as f64 - 15.0)) / 24.0).cos()
}

fn round(x: f64, d: i32) -> f64 {
    let f = 10f64.powi(d);
    (x * f).round() / f
}

/// Hourly arrays in GMT from `start_utc` for `hours`, given a function from local day number to
/// Option<(precip in/day, tmax, tmin)>. `reach` is the last local instant (epoch s) the model covers.
fn hourly_arrays(
    start_utc: i64,
    hours: i64,
    day_vals: impl Fn(i64) -> Option<(f64, f64, f64)>,
    reach: Option<i64>,
) -> (Vec<Value>, Vec<Value>) {
    let off = MST * HOUR;
    let mut p = Vec::new();
    let mut t = Vec::new();
    for i in 0..hours {
        let stamp = start_utc + i * HOUR;
        let beyond = reach.is_some_and(|r| stamp > r);
        let pday = (stamp - HOUR + off).div_euclid(DAY);
        let tday = (stamp + off).div_euclid(DAY);
        let lhour = (stamp + off).rem_euclid(DAY) / HOUR;
        p.push(match (beyond, day_vals(pday)) {
            (false, Some((pr, _, _))) if pr.is_finite() => json!(round(pr / 24.0, 4)),
            _ => Value::Null,
        });
        t.push(match (beyond, day_vals(tday)) {
            (false, Some((_, x, n))) if x.is_finite() => json!(round(diurnal(lhour, x, n), 1)),
            _ => Value::Null,
        });
    }
    (p, t)
}

/// Open-Meteo-shaped forecast response for Galena Summit (past_days=1, forecast_days=8, GMT).
pub fn galena_forecast() -> Value {
    let start = parse_date("2026-12-17").unwrap() * DAY;
    let first_local = parse_date("2026-12-17").unwrap();
    let hours = 9 * 24;
    let mut hourly = Map::new();
    hourly.insert(
        "time".into(),
        Value::Array(
            (0..hours).map(|i| json!(date_string((start + i * HOUR) / DAY) + &format!("T{:02}:00", i % 24))).collect(),
        ),
    );
    let reach = |id: &str| match id {
        "ncep_hrrr_conus" => Some((parse_date("2026-12-19").unwrap() * DAY) - MST * HOUR), // local midnight
        "ncep_rrfs_conus" => Some((parse_date("2026-12-20").unwrap() * DAY + 12 * HOUR) - MST * HOUR),
        _ => None,
    };
    for (id, p, x, n) in galena_daily() {
        let vals = |day: i64| {
            let i = (day - first_local).clamp(0, 6) as usize;
            // Days outside Dec 17-23 repeat the nearest day's temperatures and are dry.
            let pr = if day < first_local || day > first_local + 6 { 0.0 } else { p[i] / 25.4 };
            Some((pr, x[i], n[i]))
        };
        let (pa, ta) = hourly_arrays(start, hours, vals, reach(id));
        hourly.insert(format!("precipitation_{id}"), Value::Array(pa));
        hourly.insert(format!("temperature_2m_{id}"), Value::Array(ta));
        // Wind: same reach as the model's temperature. AIFS has no gusts, like the real API.
        let k = id.len() as f64 % 5.0 - 2.0;
        let (ws, wg, wd): (Vec<Value>, Vec<Value>, Vec<Value>) = (0..hours)
            .map(|i| {
                let stamp = start + i * HOUR;
                let day = (stamp + MST * HOUR).div_euclid(DAY);
                let i7 = (day - first_local).clamp(0, 6) as usize;
                if reach(id).is_some_and(|r| stamp > r) {
                    return (Value::Null, Value::Null, Value::Null);
                }
                let (w, g, d) = WIND[i7];
                let gust = if id == "ecmwf_aifs025_single" { Value::Null } else { json!(g + k) };
                (json!(w + k), gust, json!((d + 5.0 * k).rem_euclid(360.0)))
            })
            .fold((vec![], vec![], vec![]), |mut a, (x, y, z)| {
                a.0.push(x);
                a.1.push(y);
                a.2.push(z);
                a
            });
        hourly.insert(format!("wind_speed_10m_{id}"), Value::Array(ws));
        hourly.insert(format!("wind_gusts_10m_{id}"), Value::Array(wg));
        hourly.insert(format!("wind_direction_10m_{id}"), Value::Array(wd));
    }
    json!({"latitude": 43.87, "longitude": -114.71, "elevation": 2679.0, "utc_offset_seconds": 0, "timezone": "GMT", "hourly": Value::Object(hourly)})
}

/// Tiny deterministic RNG (LCG) so the synthetic history is the same on every run.
pub struct Rng(u64);
impl Rng {
    pub fn new(seed: u64) -> Self {
        Rng(seed)
    }
    pub fn next(&mut self) -> f64 {
        self.0 = self.0.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        ((self.0 >> 33) as f64) / (1u64 << 31) as f64
    }
}

/// (model, precip bias, relative noise at lead 1, temperature bias °F, first day with history, max lead)
fn model_traits() -> Vec<(&'static str, f64, f64, f64, &'static str, u8)> {
    vec![
        ("ncep_hrrr_conus", 1.25, 0.30, 1.0, "2026-10-01", 2),
        ("ncep_rrfs_conus", 1.05, 0.35, 0.0, "2026-11-03", 3),
        ("ncep_nbm_conus", 1.10, 0.22, 0.5, "2026-10-01", 5),
        ("ecmwf_ifs025", 0.95, 0.28, -0.5, "2026-10-01", 5),
        ("ecmwf_aifs025_single", 0.90, 0.30, 0.0, "2026-10-01", 5),
        ("gfs_seamless", 1.30, 0.35, 2.0, "2026-10-01", 5),
        ("icon_seamless", 1.00, 0.12, 1.0, "2026-10-01", 5),
        ("gem_seamless", 0.59, 0.15, -1.0, "2026-10-01", 5),
    ]
}

/// Synthetic truth for local days `from..=to`: (precip in, tmax, tmin).
pub fn truth(from: i64, to: i64) -> Vec<(i64, f64, f64, f64)> {
    let mut rng = Rng::new(7);
    (from..=to)
        .map(|d| {
            let wet = rng.next() < 0.4;
            let amount = if wet { 0.08 + 0.6 * rng.next() * rng.next() * 2.0 } else { 0.0 };
            let tmax = 38.0 - 0.2 * (d - from) as f64 + 6.0 * (rng.next() - 0.5);
            (d, round(amount, 1), round(tmax, 0), round(tmax - 14.0, 0))
        })
        .collect()
}

/// Previous Runs-shaped response (GMT) and matching SNOTEL observations for the 60 days before Dec 17.
pub fn galena_history() -> (Value, Value) {
    let first = parse_date("2026-10-18").unwrap();
    let last = parse_date("2026-12-16").unwrap();
    let days = truth(first, last);
    let start = first * DAY; // 00:00 UTC on the first day; the pipeline asks one day either side
    let hours = (last - first + 2) * 24;
    let mut hourly = Map::new();
    hourly.insert(
        "time".into(),
        Value::Array(
            (0..hours).map(|i| json!(date_string((start + i * HOUR) / DAY) + &format!("T{:02}:00", i % 24))).collect(),
        ),
    );
    let mut rng = Rng::new(42);
    for (id, bias, noise, tbias, since, max_lead) in model_traits() {
        let since = parse_date(since).unwrap();
        for lead in 1..=5u8 {
            let mut per_day = std::collections::BTreeMap::new();
            for &(d, p, x, n) in &days {
                let e = noise * (1.0 + 0.25 * (lead as f64 - 1.0)) * (2.0 * rng.next() - 1.0);
                let fp = if p > 0.0 {
                    p * bias * (1.0 + e)
                } else if rng.next() < 0.1 {
                    0.08 * bias
                } else {
                    0.0
                };
                per_day.insert(d, (fp.max(0.0), x + tbias, n + tbias));
            }
            let vals = |day: i64| if lead > max_lead || day < since { None } else { per_day.get(&day).copied() };
            let (pa, ta) = hourly_arrays(start, hours, vals, None);
            // gfs_seamless copies HRRR at lead 1 in the US, like the live API.
            let (pa, ta) = if id == "gfs_seamless" && lead == 1 {
                let h = hourly.get("precipitation_previous_day1_ncep_hrrr_conus").cloned().unwrap();
                let t = hourly.get("temperature_2m_previous_day1_ncep_hrrr_conus").cloned().unwrap();
                (h.as_array().unwrap().clone(), t.as_array().unwrap().clone())
            } else {
                (pa, ta)
            };
            hourly.insert(format!("precipitation_previous_day{lead}_{id}"), Value::Array(pa));
            if lead == 1 {
                hourly.insert(format!("temperature_2m_previous_day1_{id}"), Value::Array(ta));
            }
        }
    }
    // SNOTEL: PREC is the accumulation at the start of each day.
    let mut acc = 3.0;
    let mut prec = Map::new();
    let mut tmax = Map::new();
    let mut tmin = Map::new();
    for &(d, p, x, n) in &days {
        prec.insert(date_string(d), json!(round(acc, 1)));
        acc += p;
        tmax.insert(date_string(d), json!(x));
        tmin.insert(date_string(d), json!(n));
    }
    prec.insert(date_string(last + 1), json!(round(acc, 1)));
    let hist = json!({"utc_offset_seconds": 0, "hourly": Value::Object(hourly)});
    (hist, json!({"prec": prec, "tmax": tmax, "tmin": tmin}))
}

/// A whole CLI input: Galena Summit with history, Bogus Basin with a forecast only, and a station whose
/// Open-Meteo request failed.
pub fn build_input() -> Value {
    let (hist, obs) = galena_history();
    let mut bogus = galena_forecast();
    // Bogus Basin (6,370 ft) runs warmer: shift every temperature up 8°F.
    for (k, v) in bogus["hourly"].as_object_mut().unwrap().iter_mut() {
        if k.starts_with("temperature_2m") {
            for x in v.as_array_mut().unwrap() {
                if let Some(f) = x.as_f64() {
                    *x = json!(f + 8.0);
                }
            }
        }
    }
    json!({
        "built": BUILT,
        "window_days": 60,
        "stations": [
            {"t": "490:ID:SNTL", "name": "Galena Summit", "offset_h": MST, "forecast": galena_forecast(), "history": hist, "obs": obs, "recent": 2.0},
            {"t": "978:ID:SNTL", "name": "Bogus Basin", "offset_h": MST, "forecast": bogus},
            {"t": "999:ID:SNTL", "name": "Broken", "offset_h": MST, "forecast": {"error": true, "reason": "Daily API request limit exceeded"}}
        ]
    })
}
