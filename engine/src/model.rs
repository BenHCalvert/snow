//! The weather models we blend, and how much we trust each one before any verification.

use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct Model {
    /// Open-Meteo model id; response keys are suffixed with it (`precipitation_ecmwf_ifs025`).
    pub id: &'static str,
    /// Short label for the UI.
    pub label: &'static str,
    /// What it is, in plain words.
    pub about: &'static str,
    /// Prior weights for lead days 0-1, 2, and 3+.
    #[serde(skip)]
    pub prior: [f64; 3],
}

/// Ordered roughly from short-range to global. Priors encode the usual lead-time story: the 3 km US models and
/// the NWS blend lead the first two days, ECMWF (physics and AI) leads from day 3, then GFS, ICON, and GEM.
pub const MODELS: &[Model] = &[
    Model {
        id: "ncep_hrrr_conus",
        label: "HRRR",
        about: "NOAA 3 km, hourly runs, ~2 days out",
        prior: [1.3, 0.9, 0.6],
    },
    Model {
        id: "ncep_rrfs_conus",
        label: "RRFS",
        about: "NOAA 3 km, replaced the NAM in Nov 2026, ~3 days out",
        prior: [1.1, 0.9, 0.6],
    },
    Model {
        id: "ncep_nbm_conus",
        label: "NBM",
        about: "National Blend of Models, NOAA's calibrated blend",
        prior: [1.4, 1.2, 1.0],
    },
    Model { id: "ecmwf_ifs025", label: "ECMWF", about: "European Centre physics model (IFS)", prior: [1.0, 1.3, 1.4] },
    Model {
        id: "ecmwf_aifs025_single",
        label: "AIFS",
        about: "European Centre machine-learning model",
        prior: [0.9, 1.2, 1.3],
    },
    Model { id: "gfs_seamless", label: "GFS", about: "NOAA global model", prior: [0.8, 0.9, 0.9] },
    Model { id: "icon_seamless", label: "ICON", about: "German Weather Service global model", prior: [0.8, 0.9, 0.9] },
    Model { id: "gem_seamless", label: "GEM", about: "Environment Canada model", prior: [0.8, 0.9, 0.85] },
];

/// Open-Meteo's `gfs_seamless` uses HRRR for the first ~2 days over the US. On those days the two series are
/// identical, so counting both would double HRRR's vote. See [`crate::hourly::Hourly::drop_duplicate_days`].
pub const DUPLICATES: &[(&str, &str)] = &[("gfs_seamless", "ncep_hrrr_conus")];

pub fn find(id: &str) -> Option<&'static Model> {
    MODELS.iter().find(|m| m.id == id)
}

/// Prior weight of a model at a lead day (0 = today).
pub fn prior(id: &str, lead: i64) -> f64 {
    let bucket = match lead {
        i64::MIN..=1 => 0,
        2 => 1,
        _ => 2,
    };
    find(id).map_or(0.0, |m| m.prior[bucket])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_range_models_lead_early_and_ecmwf_leads_later() {
        let top = |lead| MODELS.iter().max_by(|a, b| prior(a.id, lead).total_cmp(&prior(b.id, lead))).unwrap().id;
        assert_eq!(top(0), "ncep_nbm_conus");
        assert!(prior("ncep_hrrr_conus", 1) > prior("ecmwf_ifs025", 1));
        assert_eq!(top(4), "ecmwf_ifs025");
        assert!(prior("ecmwf_aifs025_single", 5) > prior("gfs_seamless", 5));
        assert!(prior("gfs_seamless", 5) > prior("gem_seamless", 5));
    }

    #[test]
    fn unknown_models_get_no_weight() {
        assert_eq!(prior("nam_conus", 0), 0.0);
        assert!(find("nam_conus").is_none());
    }

    #[test]
    fn ids_are_unique() {
        let mut ids: Vec<_> = MODELS.iter().map(|m| m.id).collect();
        ids.sort();
        ids.dedup();
        assert_eq!(ids.len(), MODELS.len());
    }
}
