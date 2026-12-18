//! Snow from precipitation: rain/snow split and snow-to-liquid ratio (SLR) from temperature.
//!
//! Models forecast liquid-equivalent precipitation well enough to verify; snowfall depends on how fluffy the snow
//! is, which depends mostly on temperature. We use a temperature-based SLR applied hour by hour:
//!
//! * Snow fraction: all snow at or below 32°F, all rain at or above 35°F, linear in between.
//! * SLR: 8:1 at 32°F, rising 0.25 per °F colder, capped at 13:1 (reached at 12°F).
//!
//! Basis: SLR climatology shows ratios rising as temperature falls, with means near 12-14:1 in the interior West
//! (Baxter, Graves and Moore 2005, *Weather and Forecasting*; Alcott and Steenburgh 2010, *Weather and
//! Forecasting*, for a high Wasatch site). Kuchera-style schemes push higher (12:1 at 28°F and up to 20:1+ in
//! the cold). We stay deliberately below those means: SNOTEL depth sensors measure *settled* snow in a clearing,
//! a 9-25 km model grid point tends to smear precipitation onto a single site, and the prototype's 8-16:1
//! ratio turned GFS's 1.8" of water at Galena Summit (Dec 18-19, 2026) into ~20" of snow. The cap matters more
//! than the slope: a cold storm's ratio is the biggest source of inflated totals.

/// All snow at or below this temperature (°F).
pub const ALL_SNOW_F: f64 = 32.0;
/// All rain at or above this temperature (°F).
pub const ALL_RAIN_F: f64 = 35.0;
/// Ratio for wet snow near freezing.
pub const SLR_WARM: f64 = 8.0;
/// Highest ratio we ever use.
pub const SLR_CAP: f64 = 13.0;
/// Ratio gained per °F below freezing.
pub const SLR_SLOPE: f64 = 0.25;

/// Share of precipitation falling as snow at this temperature (°F).
pub fn snow_fraction(t_f: f64) -> f64 {
    ((ALL_RAIN_F - t_f) / (ALL_RAIN_F - ALL_SNOW_F)).clamp(0.0, 1.0)
}

/// Snow-to-liquid ratio at this temperature (°F).
pub fn snow_ratio(t_f: f64) -> f64 {
    (SLR_WARM + SLR_SLOPE * (ALL_SNOW_F - t_f)).clamp(SLR_WARM, SLR_CAP)
}

/// One hour of precipitation split into snow depth, the water in that snow, and rain (all inches).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Split {
    pub snow: f64,
    pub snow_water: f64,
    pub rain: f64,
}

pub fn split(precip_in: f64, t_f: f64) -> Split {
    let p = precip_in.max(0.0);
    let snow_water = p * snow_fraction(t_f);
    Split { snow: snow_water * snow_ratio(t_f), snow_water, rain: p - snow_water }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ratio_rises_as_it_gets_colder_and_is_capped() {
        assert_eq!(snow_ratio(34.0), 8.0);
        assert_eq!(snow_ratio(32.0), 8.0);
        assert_eq!(snow_ratio(24.0), 10.0);
        assert_eq!(snow_ratio(16.0), 12.0);
        assert_eq!(snow_ratio(12.0), 13.0);
        assert_eq!(snow_ratio(-10.0), 13.0);
    }

    #[test]
    fn rain_snow_split() {
        assert_eq!(snow_fraction(30.0), 1.0);
        assert_eq!(snow_fraction(36.0), 0.0);
        assert!((snow_fraction(33.5) - 0.5).abs() < 1e-9);
        let s = split(0.2, 33.5);
        assert!((s.rain - 0.1).abs() < 1e-9 && (s.snow - 0.8).abs() < 1e-9);
    }

    #[test]
    fn negative_precip_is_treated_as_none() {
        assert_eq!(split(-0.01, 20.0), Split { snow: 0.0, snow_water: 0.0, rain: 0.0 });
    }

    #[test]
    fn galena_summit_gfs_storm_is_not_inflated() {
        // GFS, Dec 18-19 2026: 1.81" of water with temperatures in the low to mid 20s. The prototype's 8-16:1 ratio
        // gave ~20". Open-Meteo's fixed 7:1 gives 12.4". Ours should land between, nearer the low end than 20".
        let water = 13.10 / 25.4 + 32.97 / 25.4;
        let snow = split(13.10 / 25.4, 21.0).snow + split(32.97 / 25.4, 27.5).snow;
        assert!(snow / water < 10.5, "effective ratio {}", snow / water);
        assert!((14.0..18.5).contains(&snow), "{snow}");
    }
}
