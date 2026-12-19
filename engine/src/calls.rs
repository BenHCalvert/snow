//! Plain-language ski-quality calls per forecast day. These describe snow quality at the sensor's elevation;
//! they are never an avalanche rating (see docs/DECISIONS.md #8).
//!
//! The "Wind loading" tag is weather context only (docs/DECISIONS.md #15): new snow plus strong wind usually
//! means drifting on lee slopes. The UI shows it beside a pointer to the avalanche center, never as a rating.

use serde::{Deserialize, Serialize};

use crate::obs::ObsDay;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Call {
    #[serde(rename = "Rain risk")]
    RainRisk,
    Powder,
    Dense,
    #[serde(rename = "Crust risk")]
    CrustRisk,
    #[serde(rename = "Stayed cold")]
    StayedCold,
    #[serde(rename = "Light snow")]
    LightSnow,
    #[serde(rename = "No new snow")]
    NoNewSnow,
}

/// Rain this heavy (inches of water) makes it a rain day.
pub const RAIN_IN: f64 = 0.10;
pub const POWDER_IN: f64 = 4.0;
pub const POWDER_MAX_F: f64 = 31.0;
pub const DENSE_IN: f64 = 2.0;
/// Below this snow ratio the new snow is heavy (about 27°F and warmer with our ratio curve).
pub const DENSE_RATIO: f64 = 9.5;
/// A high at or above this, followed by a refreeze, makes a crust likely.
pub const WARM_DAY_F: f64 = 36.0;
pub const COLD_MAX_F: f64 = 28.0;
/// Wind loading needs at least this much new snow that day or the day before (inches) to move...
pub const WIND_SNOW_IN: f64 = 2.0;
/// ...and a peak hourly sustained wind of at least this (mph, 10 m)...
pub const WIND_SUSTAINED_MPH: f64 = 15.0;
/// ...or gusts of at least this (mph). Model 10 m wind under-reads ridgetops, so these are deliberately modest.
pub const WIND_GUST_MPH: f64 = 30.0;

/// The blended numbers a call needs for one day.
#[derive(Debug, Clone, Copy, Default)]
pub struct DayInput {
    pub snow: Option<f64>,
    pub precip: Option<f64>,
    pub rain: Option<f64>,
    /// Share of blend weight on models that rain at least [`RAIN_IN`] that day.
    pub rain_share: f64,
    pub tmax: Option<f64>,
    pub tmin: Option<f64>,
    pub ratio: Option<f64>,
    /// Peak hourly sustained wind and peak gust, mph.
    pub wind_max: Option<f64>,
    pub gust: Option<f64>,
}

/// New snow (today or yesterday) plus strong wind: likely drifting on lee slopes. Context, not a rating.
pub fn wind_loading(snow: f64, prev_snow: f64, wind_max: Option<f64>, gust: Option<f64>) -> bool {
    (snow >= WIND_SNOW_IN || prev_snow >= WIND_SNOW_IN)
        && (wind_max.is_some_and(|w| w >= WIND_SUSTAINED_MPH) || gust.is_some_and(|g| g >= WIND_GUST_MPH))
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Verdict {
    pub call: Option<Call>,
    pub tags: Vec<String>,
}

/// Calls for consecutive days starting today. `prev` is what SNOTEL observed yesterday, and `recent` is the
/// sensor's 3-day depth gain, so today's calls know about a warm day or a storm that already happened.
pub fn calls(days: &[DayInput], prev: Option<ObsDay>, recent: Option<f64>) -> Vec<Verdict> {
    let mut out = Vec::with_capacity(days.len());
    for (i, d) in days.iter().enumerate() {
        let (prev_tmax, prev_rain, prev_snow) = if i == 0 {
            let p = prev.unwrap_or_default();
            // We only know yesterday's total precipitation; count it as rain if it was above freezing.
            let rain = match (p.precip, p.tmax) {
                (Some(x), Some(t)) if t > 34.0 => x,
                _ => 0.0,
            };
            (p.tmax, rain, 0.0)
        } else {
            let p = &days[i - 1];
            (p.tmax, p.rain.unwrap_or(0.0), p.snow.unwrap_or(0.0))
        };
        let prev2_snow = if i >= 2 { days[i - 2].snow.unwrap_or(0.0) } else { 0.0 };
        let Some(snow) = d.snow else {
            out.push(Verdict { call: None, tags: vec![] });
            continue;
        };
        let le = |t: Option<f64>, x: f64| t.is_some_and(|t| t <= x);
        let rain = d.rain.unwrap_or(0.0) >= RAIN_IN || (d.rain_share >= 0.4 && d.precip.unwrap_or(0.0) >= RAIN_IN);
        // As the panel explains it: 4" or more of new snow that day, with a high at or below 31°F.
        let powder = !rain && snow >= POWDER_IN && le(d.tmax, POWDER_MAX_F);
        let dense = !rain
            && !powder
            && snow >= DENSE_IN
            && (d.tmax.is_some_and(|t| t > POWDER_MAX_F) || d.ratio.is_some_and(|r| r < DENSE_RATIO));
        let crust = !rain
            && snow < 3.0
            && le(d.tmin, 30.0)
            && (prev_tmax.is_some_and(|t| t >= WARM_DAY_F) || prev_rain >= RAIN_IN);
        let recent_snow = prev_snow + prev2_snow + if i < 2 { recent.unwrap_or(0.0).max(0.0) } else { 0.0 };
        let cold = !rain && snow < 1.0 && le(d.tmax, COLD_MAX_F) && recent_snow >= 3.0;

        let mut tags = Vec::new();
        for (on, tag) in
            [(rain, "Rain risk"), (powder, "Powder"), (dense, "Dense"), (crust, "Crust risk"), (cold, "Stayed cold")]
        {
            if on {
                tags.push(tag.to_string());
            }
        }
        if wind_loading(snow, prev_snow, d.wind_max, d.gust) {
            tags.push("Wind loading".to_string());
        }
        if let (Some(px), Some(tn)) = (prev_tmax, d.tmin) {
            if px >= 34.0 {
                tags.push(
                    if tn <= 22.0 {
                        "Solid refreeze"
                    } else if tn <= 28.0 {
                        "Weak refreeze"
                    } else {
                        "No refreeze"
                    }
                    .to_string(),
                );
            }
        }
        let call = if rain {
            Call::RainRisk
        } else if powder {
            Call::Powder
        } else if dense {
            Call::Dense
        } else if crust {
            Call::CrustRisk
        } else if cold {
            Call::StayedCold
        } else if snow >= 1.0 {
            Call::LightSnow
        } else {
            Call::NoNewSnow
        };
        out.push(Verdict { call: Some(call), tags });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn day(snow: f64, tmax: f64, tmin: f64) -> DayInput {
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

    fn call_of(days: &[DayInput]) -> Vec<Option<Call>> {
        calls(days, None, None).into_iter().map(|v| v.call).collect()
    }

    #[test]
    fn galena_summit_storm_reads_as_powder() {
        // Fri: 4" at 28°F, Sat: 9" at 29°F, Sun: a trace at 30°F, Mon: dry and 20°F.
        let c = call_of(&[day(4.5, 28.0, 15.0), day(9.0, 29.0, 26.0), day(0.5, 30.0, 22.0), day(0.0, 20.0, 2.0)]);
        assert_eq!(c[0], Some(Call::Powder));
        assert_eq!(c[1], Some(Call::Powder));
        // The morning after gets only a trace, so it isn't Powder: the panel says Powder is 4" or more.
        assert_eq!(c[2], Some(Call::NoNewSnow));
        assert_eq!(c[3], Some(Call::StayedCold));
    }

    #[test]
    fn warm_snow_is_dense_and_rain_wins() {
        let mut warm = day(3.0, 33.0, 28.0);
        warm.ratio = Some(8.5);
        assert_eq!(call_of(&[warm])[0], Some(Call::Dense));
        let mut wet = day(1.0, 38.0, 31.0);
        wet.rain = Some(0.3);
        assert_eq!(call_of(&[wet])[0], Some(Call::RainRisk));
        // Mostly-snow day where many models rain counts as rain risk too.
        let mut split = day(2.0, 34.0, 30.0);
        split.rain = Some(0.05);
        split.precip = Some(0.4);
        split.rain_share = 0.5;
        assert_eq!(call_of(&[split])[0], Some(Call::RainRisk));
    }

    #[test]
    fn warm_day_then_refreeze_is_crust_risk() {
        let c = calls(&[day(0.0, 40.0, 25.0), day(0.0, 30.0, 18.0)], None, None);
        assert_eq!(c[1].call, Some(Call::CrustRisk));
        assert!(c[1].tags.contains(&"Solid refreeze".to_string()));
        // Today's crust can come from what SNOTEL saw yesterday.
        let prev = ObsDay { precip: Some(0.0), tmax: Some(41.0), tmin: Some(30.0) };
        let c = calls(&[day(0.0, 30.0, 24.0)], Some(prev), None);
        assert_eq!(c[0].call, Some(Call::CrustRisk));
        assert!(c[0].tags.contains(&"Weak refreeze".to_string()));
    }

    #[test]
    fn recent_snow_at_the_sensor_counts_for_stayed_cold() {
        assert_eq!(call_of(&[day(0.0, 22.0, 5.0)])[0], Some(Call::NoNewSnow));
        assert_eq!(calls(&[day(0.0, 22.0, 5.0)], None, Some(6.0))[0].call, Some(Call::StayedCold));
    }

    #[test]
    fn wind_loading_needs_new_snow_and_strong_wind() {
        let windy = |snow: f64, w: f64, g: f64| DayInput { wind_max: Some(w), gust: Some(g), ..day(snow, 28.0, 15.0) };
        let tagged =
            |days: &[DayInput], i: usize| calls(days, None, None)[i].tags.contains(&"Wind loading".to_string());
        assert!(tagged(&[windy(6.0, 18.0, 28.0)], 0)); // snow and sustained wind
        assert!(tagged(&[windy(3.0, 10.0, 32.0)], 0)); // snow and gusts
        assert!(!tagged(&[windy(6.0, 10.0, 20.0)], 0)); // snow, light wind
        assert!(!tagged(&[windy(0.5, 25.0, 45.0)], 0)); // wind, nothing to move
                                                        // Yesterday's storm, today's wind.
        assert!(tagged(&[windy(5.0, 5.0, 10.0), windy(0.0, 20.0, 35.0)], 1));
        // It's context beside the call, not the call.
        assert_eq!(calls(&[windy(6.0, 18.0, 28.0)], None, None)[0].call, Some(Call::Powder));
        assert!(!tagged(&[DayInput { wind_max: None, gust: None, ..day(6.0, 28.0, 15.0) }], 0));
    }

    /// The thresholds written inline above, pinned on both sides so a slip shows up here (M-10).
    #[test]
    fn inline_thresholds_hold_at_their_edges() {
        let has = |v: &Verdict, tag: &str| v.tags.iter().any(|t| t == tag);
        // Yesterday's observed precipitation counts as rain only above 34°F.
        let obs = |tmax: f64| Some(ObsDay { precip: Some(0.2), tmax: Some(tmax), tmin: Some(25.0) });
        assert_eq!(calls(&[day(0.0, 30.0, 25.0)], obs(34.5), None)[0].call, Some(Call::CrustRisk));
        assert_eq!(calls(&[day(0.0, 30.0, 25.0)], obs(34.0), None)[0].call, Some(Call::NoNewSnow));
        // A day is rain risk when models with 40% of the weight or more rain.
        let split =
            |share: f64| DayInput { rain: Some(0.05), precip: Some(0.4), rain_share: share, ..day(2.0, 34.0, 30.0) };
        assert_eq!(call_of(&[split(0.4)])[0], Some(Call::RainRisk));
        assert_eq!(call_of(&[split(0.39)])[0], Some(Call::Dense));
        // Crust risk: under 3" of new snow and a low at or below 30°F after a warm day.
        let after_warm = |d: DayInput| call_of(&[day(0.0, 40.0, 25.0), d])[1];
        assert_eq!(after_warm(day(2.9, 30.0, 18.0)), Some(Call::CrustRisk));
        assert_eq!(after_warm(day(3.0, 30.0, 18.0)), Some(Call::LightSnow));
        assert_eq!(after_warm(day(0.0, 30.0, 30.0)), Some(Call::CrustRisk));
        assert_eq!(after_warm(day(0.0, 30.0, 30.5)), Some(Call::NoNewSnow));
        // Stayed cold: under 1" today after 3" or more at the sensor.
        let cold = |snow: f64, recent: f64| calls(&[day(snow, 22.0, 5.0)], None, Some(recent))[0].call;
        assert_eq!(cold(0.0, 3.0), Some(Call::StayedCold));
        assert_eq!(cold(0.0, 2.9), Some(Call::NoNewSnow));
        assert_eq!(cold(0.9, 6.0), Some(Call::StayedCold));
        assert_eq!(cold(1.0, 6.0), Some(Call::LightSnow));
        // Refreeze tags follow a high of 34°F or more: solid at or below 22°F, weak at or below 28°F.
        let refreeze =
            |prev_tmax: f64, tmin: f64| calls(&[day(0.0, prev_tmax, 25.0), day(0.0, 30.0, tmin)], None, None);
        assert!(has(&refreeze(34.0, 18.0)[1], "Solid refreeze"));
        assert!(refreeze(33.9, 18.0)[1].tags.iter().all(|t| !t.contains("refreeze")));
        assert!(has(&refreeze(34.0, 22.0)[1], "Solid refreeze"));
        assert!(has(&refreeze(34.0, 22.5)[1], "Weak refreeze"));
        assert!(has(&refreeze(34.0, 28.0)[1], "Weak refreeze"));
        assert!(has(&refreeze(34.0, 28.5)[1], "No refreeze"));
    }

    #[test]
    fn out_of_range_days_get_no_call() {
        let c = calls(&[DayInput::default()], None, None);
        assert_eq!(c[0], Verdict { call: None, tags: vec![] });
    }

    #[test]
    fn calls_serialize_as_plain_words() {
        assert_eq!(serde_json::to_string(&Call::CrustRisk).unwrap(), "\"Crust risk\"");
    }
}
