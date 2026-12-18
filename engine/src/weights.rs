//! Turn verification stats into blend weights and corrections, shrinking toward a prior when the sample is small.
//!
//! Weight for model m at a lead day:
//!
//! ```text
//! skill_m  = 1 / (MAE_m + 0.05)^16                   inverse error on wet days, sharpened (see below)
//! S_m      = skill_m / Σ skill × Σ P (graded models) skill share, scaled to the graded models' prior mass
//! α_m      = n_m / (n_m + 12)                        trust in the record: 0 with no days, 0.71 at 30
//! w_m      = (1 - α_m) P_m + α_m S_m                 then normalized to sum to 1
//! ```
//!
//! Partial pooling: the prior P is the *regional* record (every station pooled, itself shrunk toward hand-set
//! lead-time priors), so a station with a short record leans on what has worked across Idaho. With no history
//! anywhere, the weights are exactly the hand-set priors. A model with no record at one lead borrows its nearest
//! lead's record; one with no record at all keeps its prior share.
//!
//! The defaults were chosen by walk-forward evidence on 87 Idaho stations (see `eval::variants` and
//! docs/DECISIONS.md #14): model errors at a gauge are highly correlated, so flat weights barely beat the average
//! model, and sharper, pooled weights do better. A power of 16 puts about half of tomorrow's weight on the best
//! model and a quarter on the next.
//!
//! Corrections:
//!
//! * Precipitation bias (optional, off by default because it raised the walk-forward error): multiply by
//!   `bias^(-β)` with `β = 0.5 n / (n + 15)`, so at most half of a consistent bias is removed, capped to 0.75-1.33.
//! * Temperature: shift by the shrunk mean max/min bias, capped to ±3°F. It feeds the rain/snow split.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::daily::Adjust;
use crate::model::{prior, MODELS};
use crate::verify::{Skill, Stat};

/// Forecast lead days we blend: 0 (today) through 6.
pub const LEADS: usize = 7;
/// Graded lead days available from the Previous Runs API. Lead 0 borrows lead 1's record, lead 6 borrows 5's.
pub const MAX_GRADED_LEAD: u8 = 5;

const EPS: f64 = 0.05;
const POWER: f64 = 16.0;
const SHRINK: f64 = 12.0;
const BIAS_SHRINK: f64 = 15.0;
const BIAS_MIN_DAYS: u32 = 5;
const K_MIN: f64 = 0.75;
const K_MAX: f64 = 1.33;
const TEMP_SHRINK: f64 = 10.0;
const DT_MAX: f64 = 3.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Config {
    /// Apply the capped multiplicative precipitation bias correction.
    pub bias_correct: bool,
    /// Skill = 1 / (MAE + eps)^power. Higher powers favor the best models more.
    pub power: f64,
    pub eps: f64,
    /// Graded days at which a station's record and the priors count equally.
    pub shrink: f64,
    /// Baseline for evaluation only: all weight on the model with the lowest error so far.
    pub pick_best: bool,
    /// Shrink each station toward the regional record (all stations pooled) instead of the hand-set priors.
    pub regional: bool,
}

impl Default for Config {
    fn default() -> Self {
        Config { bias_correct: false, power: POWER, eps: EPS, shrink: SHRINK, pick_best: false, regional: true }
    }
}

/// Everything the blend needs besides the forecast itself. Published per station so the browser can re-blend.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Params {
    /// Normalized weights by lead day (index 0-6), by model id.
    pub w: Vec<BTreeMap<String, f64>>,
    /// Precipitation multiplier by lead day, by model id (absent = 1).
    pub k: Vec<BTreeMap<String, f64>>,
    /// Temperature offset by model id, °F (absent = 0).
    pub dt: BTreeMap<String, f64>,
}

fn round3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

pub fn graded_lead(lead: usize) -> u8 {
    (lead as u8).clamp(1, MAX_GRADED_LEAD)
}

/// A model's record at a lead day, or at the nearest lead it has one (GFS has no next-day record of its own because
/// it copies HRRR then, so its day-2 record stands in rather than leaving it on a hand-set prior).
fn stat<'a>(skill: &'a Skill, id: &str, lead: u8) -> Option<&'a Stat> {
    let m = skill.get(id)?;
    (0..MAX_GRADED_LEAD).find_map(|d| {
        [lead.checked_sub(d), lead.checked_add(d)]
            .into_iter()
            .flatten()
            .filter(|l| (1..=MAX_GRADED_LEAD).contains(l))
            .find_map(|l| m.get(&l).filter(|s| s.n > 0))
    })
}

/// Weights for one lead day, over every model in the table, with the default tuning.
pub fn lead_weights(skill: &Skill, lead: usize) -> BTreeMap<String, f64> {
    lead_weights_with(skill, lead, &Config::default())
}

/// Weights shrunk toward the hand-set lead-time priors.
pub fn lead_weights_with(skill: &Skill, lead: usize, cfg: &Config) -> BTreeMap<String, f64> {
    let p: BTreeMap<String, f64> = MODELS.iter().map(|m| (m.id.to_string(), prior(m.id, lead as i64))).collect();
    lead_weights_prior(skill, lead, cfg, &p)
}

/// Weights shrunk toward any prior (e.g. the regional record's weights). Models missing from `p` get none.
pub fn lead_weights_prior(
    skill: &Skill,
    lead: usize,
    cfg: &Config,
    p: &BTreeMap<String, f64>,
) -> BTreeMap<String, f64> {
    let g = graded_lead(lead);
    let p: BTreeMap<&str, f64> = MODELS.iter().map(|m| (m.id, p.get(m.id).copied().unwrap_or(0.0))).collect();
    let graded: Vec<(&str, &Stat)> = MODELS.iter().filter_map(|m| stat(skill, m.id, g).map(|s| (m.id, s))).collect();
    if cfg.pick_best {
        let best =
            graded.iter().filter(|(_, s)| s.n >= 5).min_by(|a, b| a.1.mae().unwrap().total_cmp(&b.1.mae().unwrap()));
        if let Some((id, _)) = best {
            return p.keys().map(|k| (k.to_string(), if k == id { 1.0 } else { 0.0 })).collect();
        }
    }
    let skill_of = |s: &Stat| 1.0 / (s.mae().unwrap() + cfg.eps).powf(cfg.power);
    let skill_sum: f64 = graded.iter().map(|(_, s)| skill_of(s)).sum();
    let prior_mass: f64 = graded.iter().map(|(id, _)| p[id]).sum();
    let mut w: BTreeMap<String, f64> = p.iter().map(|(id, &v)| (id.to_string(), v)).collect();
    for (id, s) in &graded {
        let share = skill_of(s) / skill_sum * prior_mass;
        let a = s.n as f64 / (s.n as f64 + cfg.shrink);
        w.insert(id.to_string(), (1.0 - a) * p[id] + a * share);
    }
    let total: f64 = w.values().sum();
    w.into_iter().map(|(id, v)| (id, round3(v / total))).collect()
}

/// Precipitation multiplier for one model at one lead day.
pub fn bias_factor(skill: &Skill, id: &str, lead: usize) -> f64 {
    let Some(s) = stat(skill, id, graded_lead(lead)) else { return 1.0 };
    let Some(bias) = s.bias() else { return 1.0 };
    if s.n < BIAS_MIN_DAYS || s.sum_obs < 0.5 {
        return 1.0;
    }
    let beta = 0.5 * s.n as f64 / (s.n as f64 + BIAS_SHRINK);
    round3(bias.clamp(0.5, 2.0).powf(-beta).clamp(K_MIN, K_MAX))
}

/// Temperature offset for one model, from its lead-1 record.
pub fn temp_offset(skill: &Skill, id: &str) -> f64 {
    let Some(s) = skill.get(id).and_then(|m| m.get(&1)) else { return 0.0 };
    let Some((bx, bn)) = s.temp_bias() else { return 0.0 };
    if s.t_n < BIAS_MIN_DAYS {
        return 0.0;
    }
    let shrink = s.t_n as f64 / (s.t_n as f64 + TEMP_SHRINK);
    (-(bx + bn) / 2.0 * shrink * 10.0).round().clamp(-DT_MAX * 10.0, DT_MAX * 10.0) / 10.0
}

impl Params {
    pub fn from_skill(skill: &Skill, cfg: Config) -> Params {
        let w = (0..LEADS).map(|l| lead_weights_with(skill, l, &cfg)).collect();
        let k = (0..LEADS)
            .map(|l| {
                MODELS
                    .iter()
                    .filter(|_| cfg.bias_correct)
                    .map(|m| (m.id.to_string(), bias_factor(skill, m.id, l)))
                    .filter(|(_, k)| *k != 1.0)
                    .collect()
            })
            .collect();
        let dt =
            MODELS.iter().map(|m| (m.id.to_string(), temp_offset(skill, m.id))).filter(|(_, d)| *d != 0.0).collect();
        Params { w, k, dt }
    }

    /// Weights from a station's record, shrunk toward the regional record's weights when `regional` is given and
    /// the config pools (partial pooling), or toward the hand-set priors otherwise.
    pub fn from_skill_with(skill: &Skill, cfg: Config, regional: Option<&Skill>) -> Params {
        let mut p = Params::from_skill(skill, cfg);
        if let Some(r) = regional.filter(|_| cfg.regional) {
            p.w = (0..LEADS).map(|l| lead_weights_prior(skill, l, &cfg, &lead_weights_with(r, l, &cfg))).collect();
        }
        p
    }

    /// Prior weights only: what a station with no verification history gets.
    pub fn priors() -> Params {
        Params::from_skill(&Skill::new(), Config::default())
    }

    fn lead_index(&self, lead: i64, len: usize) -> Option<usize> {
        (len > 0 && lead >= 0).then(|| (lead as usize).min(len - 1))
    }

    pub fn weight(&self, id: &str, lead: i64) -> f64 {
        self.lead_index(lead, self.w.len()).and_then(|i| self.w[i].get(id).copied()).unwrap_or(0.0)
    }

    pub fn adjust(&self, id: &str, lead: i64) -> Adjust {
        let k = self.lead_index(lead, self.k.len()).and_then(|i| self.k[i].get(id).copied()).unwrap_or(1.0);
        Adjust { k, dt: self.dt.get(id).copied().unwrap_or(0.0) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn stat(n: u32, mae: f64, bias: f64) -> Stat {
        let sum_obs = 0.4 * n as f64;
        Stat { n, abs_err: mae * n as f64, sum_fc: bias * sum_obs, sum_obs, ..Default::default() }
    }

    fn skill(rows: &[(&str, u8, Stat)]) -> Skill {
        let mut s = Skill::new();
        for (id, lead, st) in rows {
            s.entry(id.to_string()).or_default().insert(*lead, *st);
        }
        s
    }

    #[test]
    fn no_history_means_normalized_priors() {
        let p = Params::priors();
        assert_eq!(p.w.len(), LEADS);
        let sum: f64 = p.w[0].values().sum();
        assert!((sum - 1.0).abs() < 0.01);
        assert!(p.weight("ncep_nbm_conus", 0) > p.weight("gfs_seamless", 0));
        assert!(p.weight("ecmwf_ifs025", 5) > p.weight("ncep_hrrr_conus", 5));
        assert!(p.k.iter().all(BTreeMap::is_empty) && p.dt.is_empty());
    }

    #[test]
    fn lower_error_earns_weight_and_a_big_sample_moves_further_from_the_prior() {
        let lead_weights = |s: &Skill, l| lead_weights_with(s, l, &Config { power: 2.0, ..Default::default() });
        // GEM and GFS share a prior at lead 3+; GEM's errors are half of GFS's.
        let small = skill(&[("gem_seamless", 3, stat(4, 0.10, 1.0)), ("gfs_seamless", 3, stat(4, 0.20, 1.0))]);
        let big = skill(&[("gem_seamless", 3, stat(40, 0.10, 1.0)), ("gfs_seamless", 3, stat(40, 0.20, 1.0))]);
        let ratio = |s: &Skill| lead_weights(s, 3)["gem_seamless"] / lead_weights(s, 3)["gfs_seamless"];
        assert!(ratio(&small) > 1.1);
        assert!(ratio(&big) > ratio(&small) + 0.3);
        assert!(ratio(&big) < 2.8); // never all the way to the raw inverse-error ratio (2.8)
                                    // The default power is much sharper.
        let sharp = super::lead_weights(&big, 3);
        assert!(sharp["gem_seamless"] / sharp["gfs_seamless"] > 5.0);
    }

    #[test]
    fn stations_shrink_toward_the_regional_record_when_pooled() {
        // Region-wide, AIFS is clearly best at lead 1. A station with a short, noisy record leans toward that.
        let region = skill(&[
            ("ecmwf_aifs025_single", 1, stat(3000, 0.23, 0.8)),
            ("ncep_hrrr_conus", 1, stat(3000, 0.30, 1.06)),
        ]);
        let station =
            skill(&[("ecmwf_aifs025_single", 1, stat(3, 0.30, 1.0)), ("ncep_hrrr_conus", 1, stat(3, 0.28, 1.0))]);
        let cfg = Config { power: 8.0, ..Default::default() };
        let pooled = Params::from_skill_with(&station, cfg, Some(&region));
        let alone = Params::from_skill_with(&station, Config { regional: false, ..cfg }, Some(&region));
        assert!(pooled.weight("ecmwf_aifs025_single", 1) > pooled.weight("ncep_hrrr_conus", 1));
        assert!(alone.weight("ecmwf_aifs025_single", 1) < alone.weight("ncep_hrrr_conus", 1));
        assert_eq!(Params::from_skill_with(&station, cfg, None), Params::from_skill(&station, cfg));
    }

    #[test]
    fn a_model_without_a_record_at_a_lead_borrows_its_nearest_one() {
        // GFS has no next-day record (it copies HRRR then) but a poor day-2 record: it shouldn't keep its prior.
        let s = skill(&[
            ("gfs_seamless", 2, stat(40, 0.35, 1.0)),
            ("ecmwf_ifs025", 1, stat(40, 0.20, 1.0)),
            ("icon_seamless", 1, stat(40, 0.22, 1.0)),
        ]);
        let w = lead_weights(&s, 1);
        assert!(w["gfs_seamless"] < Params::priors().weight("gfs_seamless", 1) / 2.0, "{w:?}");
    }

    #[test]
    fn a_lone_graded_model_has_nothing_to_beat() {
        let s = skill(&[("gem_seamless", 3, stat(40, 0.05, 1.0))]);
        assert_eq!(lead_weights(&s, 3), Params::priors().w[3]);
    }

    #[test]
    fn ungraded_models_keep_their_prior_share() {
        let s = skill(&[("gem_seamless", 3, stat(40, 0.10, 1.0)), ("gfs_seamless", 3, stat(40, 0.20, 1.0))]);
        let w = lead_weights(&s, 3);
        let p = Params::priors();
        assert!((w["ecmwf_ifs025"] - p.weight("ecmwf_ifs025", 3)).abs() < 0.002);
    }

    #[test]
    fn leads_without_their_own_record_borrow_the_nearest() {
        let s = skill(&[("gem_seamless", 1, stat(40, 0.05, 1.0)), ("gfs_seamless", 1, stat(40, 0.30, 1.0))]);
        assert!(lead_weights(&s, 0)["gem_seamless"] > lead_weights(&s, 0)["gfs_seamless"]);
        let s = skill(&[("gem_seamless", 5, stat(40, 0.05, 1.0)), ("gfs_seamless", 5, stat(40, 0.30, 1.0))]);
        assert_eq!(lead_weights(&s, 6), lead_weights(&s, 5));
        assert!(lead_weights(&s, 6)["gem_seamless"] > Params::priors().weight("gem_seamless", 6));
    }

    #[test]
    fn bias_factor_corrects_half_at_most_and_is_capped() {
        // GFS 38% wet at Galena with a month of wet days: trim, but not all the way.
        let s = skill(&[("gfs_seamless", 1, stat(30, 0.2, 1.38)), ("gem_seamless", 1, stat(30, 0.2, 0.59))]);
        let k = bias_factor(&s, "gfs_seamless", 1);
        assert!(k < 1.0 && k > 1.0 / 1.38, "{k}");
        let k = bias_factor(&s, "gem_seamless", 1);
        assert!(k > 1.0 && k < 1.33, "{k}");
        let s = skill(&[("gfs_seamless", 1, stat(4, 0.2, 1.8))]);
        assert_eq!(bias_factor(&s, "gfs_seamless", 1), 1.0); // too few days
        let extreme = skill(&[("gfs_seamless", 1, stat(500, 0.2, 0.2))]);
        assert_eq!(bias_factor(&extreme, "gfs_seamless", 1), K_MAX);
    }

    #[test]
    fn bias_correction_is_optional_and_off_by_default() {
        let s = skill(&[("gfs_seamless", 1, stat(30, 0.2, 1.38))]);
        assert_eq!(Params::from_skill(&s, Config::default()).adjust("gfs_seamless", 1).k, 1.0);
        let on = Params::from_skill(&s, Config { bias_correct: true, ..Default::default() });
        assert!(on.adjust("gfs_seamless", 1).k < 1.0);
    }

    #[test]
    fn temperature_offset_is_shrunk_and_capped() {
        let mut st = Stat::default();
        for _ in 0..10 {
            st.add_temp((34.0, 20.0), (30.0, 18.0)); // 4° warm highs, 2° warm lows
        }
        let s = skill(&[("icon_seamless", 1, st)]);
        assert_eq!(temp_offset(&s, "icon_seamless"), -1.5);
        let mut hot = Stat::default();
        for _ in 0..100 {
            hot.add_temp((50.0, 40.0), (30.0, 20.0));
        }
        assert_eq!(temp_offset(&skill(&[("icon_seamless", 1, hot)]), "icon_seamless"), -3.0);
    }

    #[test]
    fn lookups_clamp_lead_and_default_safely() {
        let p = Params::priors();
        assert_eq!(p.weight("ecmwf_ifs025", 20), p.weight("ecmwf_ifs025", 6));
        assert_eq!(p.weight("nam_conus", 1), 0.0);
        assert_eq!(Params::default().weight("ecmwf_ifs025", 1), 0.0);
        assert_eq!(Params::default().adjust("ecmwf_ifs025", 1), Adjust::default());
    }
}
