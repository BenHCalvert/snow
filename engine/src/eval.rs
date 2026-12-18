//! Does the blend beat the best single model? An honest, out-of-sample check.
//!
//! For each past day `d`, weights and bias factors are learned only from days *before* `d` (walk-forward), the
//! lead-1 forecasts for `d` are blended, and the result is graded like any model. All models and the blend are
//! then scored on the same station-days: those where the gauge or the blend saw more than [`WET`].

use std::collections::BTreeMap;

use serde::Serialize;

use crate::model::MODELS;
use crate::obs::ObsDay;
use crate::verify::{score, History, Skill, WET};
use crate::weights::{bias_factor, lead_weights_prior, lead_weights_with, Config};

/// One graded station-day at lead 1.
#[derive(Debug, Clone, PartialEq)]
pub struct Point {
    pub obs: f64,
    pub blend: f64,
    pub models: BTreeMap<String, f64>,
}

/// A station's graded record, ready for a walk-forward pass.
pub struct StationRecord<'a> {
    pub obs: &'a BTreeMap<i64, ObsDay>,
    pub hist: &'a History,
    /// First and last day (inclusive) of the station's window.
    pub start: i64,
    pub end: i64,
}

/// Lead-1 grading contributed by each single day: day -> model -> stats.
fn day_stats(r: &StationRecord) -> BTreeMap<i64, Skill> {
    let mut out: BTreeMap<i64, Skill> = BTreeMap::new();
    let Some(lead1) = r.hist.get(&1) else { return out };
    let only: History = BTreeMap::from([(1, lead1.clone())]);
    for d in r.start..=r.end {
        let s = score(r.obs, &only, |x| x == d);
        if s.values().any(|m| m.values().any(|st| st.n > 0 || st.t_n > 0)) {
            out.insert(d, s);
        }
    }
    out
}

fn add(into: &mut Skill, from: &Skill) {
    for (id, leads) in from {
        for (lead, st) in leads {
            into.entry(id.clone()).or_default().entry(*lead).or_default().merge(st);
        }
    }
}

/// Walk forward through every station's window together, blending each day's lead-1 forecasts with weights
/// learned only from earlier days. With `cfg.regional`, the regional record is pooled from earlier days too.
pub fn walk_forward_all(stations: &[StationRecord], cfg: Config) -> Vec<Vec<Point>> {
    let contrib: Vec<BTreeMap<i64, Skill>> = stations.iter().map(day_stats).collect();
    let (Some(first), Some(last)) = (stations.iter().map(|s| s.start).min(), stations.iter().map(|s| s.end).max())
    else {
        return vec![];
    };
    let mut own: Vec<Skill> = vec![Skill::new(); stations.len()];
    let mut region = Skill::new();
    let mut out: Vec<Vec<Point>> = vec![Vec::new(); stations.len()];
    for d in first..=last {
        let regional_w = cfg.regional.then(|| lead_weights_with(&region, 1, &cfg));
        for (i, r) in stations.iter().enumerate() {
            if d < r.start || d > r.end {
                continue;
            }
            let Some(o) = r.obs.get(&d).and_then(|o| o.precip) else { continue };
            let Some(lead1) = r.hist.get(&1) else { continue };
            let fcs: BTreeMap<String, f64> = lead1
                .iter()
                .filter_map(|(id, days)| days.get(&d).and_then(|x| x.precip).map(|p| (id.clone(), p)))
                .collect();
            if fcs.is_empty() {
                continue;
            }
            let w = match (&regional_w, cfg.pick_best) {
                (Some(rw), false) => lead_weights_prior(&own[i], 1, &cfg, rw),
                (Some(rw), true) => rw.clone(), // pick the regionally best model
                (None, _) => lead_weights_with(&own[i], 1, &cfg),
            };
            let (mut s, mut tw) = (0.0, 0.0);
            for (id, p) in &fcs {
                let wi = w.get(id).copied().unwrap_or(0.0);
                let k = if cfg.bias_correct && !cfg.pick_best { bias_factor(&own[i], id, 1) } else { 1.0 };
                s += wi * k * p;
                tw += wi;
            }
            if tw > 0.0 {
                out[i].push(Point { obs: o, blend: s / tw, models: fcs });
            }
        }
        for (i, c) in contrib.iter().enumerate() {
            if let Some(day) = c.get(&d) {
                add(&mut own[i], day);
                add(&mut region, day);
            }
        }
    }
    out
}

/// Walk forward through one station's window.
pub fn walk_forward(obs: &BTreeMap<i64, ObsDay>, hist: &History, start: i64, end: i64, cfg: Config) -> Vec<Point> {
    walk_forward_all(&[StationRecord { obs, hist, start, end }], cfg).pop().unwrap_or_default()
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ModelScore {
    pub id: String,
    pub n: u32,
    pub mae: f64,
    /// Share of the graded station-days this model had a forecast for.
    pub coverage: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct BlendScore {
    /// Station-days graded.
    pub n: u32,
    pub mae: f64,
    pub models: Vec<ModelScore>,
    /// Lowest-error model among those with at least 80% coverage.
    pub best: Option<String>,
    pub best_mae: Option<f64>,
    /// (best_mae - blend mae) / best_mae. Positive means the blend wins.
    pub gain: Option<f64>,
}

/// Tuning variants scored side by side (walk-forward, same station-days), so changes to the weighting are chosen
/// by evidence. "pick-best" is the honest single-model baseline: the lowest-error model *so far*, not in hindsight.
pub fn variants() -> Vec<(&'static str, Config)> {
    let d = Config::default();
    let pooled = Config { regional: true, bias_correct: false, ..d };
    vec![
        ("default", d),
        ("no-bias-correction", Config { bias_correct: false, ..d }),
        ("priors-only", Config { shrink: 1e12, ..d }),
        ("power-8-shrink-4", Config { power: 8.0, shrink: 4.0, bias_correct: false, ..d }),
        ("regional", Config { regional: true, ..d }),
        ("regional-no-bias", pooled),
        ("regional-no-bias-power-4", Config { power: 4.0, ..pooled }),
        ("regional-no-bias-power-8", Config { power: 8.0, ..pooled }),
        ("regional-no-bias-power-8-shrink-24", Config { power: 8.0, shrink: 24.0, ..pooled }),
        ("regional-no-bias-power-16", Config { power: 16.0, ..pooled }),
        ("pick-best-so-far", Config { pick_best: true, ..d }),
        ("pick-regional-best-so-far", Config { pick_best: true, regional: true, ..d }),
    ]
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct VariantScore {
    pub name: &'static str,
    pub n: u32,
    pub mae: f64,
}

/// Score one variant's points on the station-days where the gauge or the default blend was wet, so every
/// variant is graded on the same days.
pub fn score_variant(name: &'static str, points: &[Point], reference: &[Point]) -> Option<VariantScore> {
    let errs: Vec<f64> = points
        .iter()
        .zip(reference)
        .filter(|(_, r)| r.obs > WET || r.blend > WET)
        .map(|(p, _)| (p.blend - p.obs).abs())
        .collect();
    (!errs.is_empty()).then(|| VariantScore {
        name,
        n: errs.len() as u32,
        mae: r3(errs.iter().sum::<f64>() / errs.len() as f64),
    })
}

fn r3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

pub fn score_points(points: &[Point]) -> Option<BlendScore> {
    let wet: Vec<&Point> = points.iter().filter(|p| p.obs > WET || p.blend > WET).collect();
    if wet.is_empty() {
        return None;
    }
    let n = wet.len() as u32;
    let mae = wet.iter().map(|p| (p.blend - p.obs).abs()).sum::<f64>() / n as f64;
    let mut models: Vec<ModelScore> = MODELS
        .iter()
        .filter_map(|m| {
            let errs: Vec<f64> = wet.iter().filter_map(|p| p.models.get(m.id).map(|f| (f - p.obs).abs())).collect();
            (!errs.is_empty()).then(|| ModelScore {
                id: m.id.to_string(),
                n: errs.len() as u32,
                mae: r3(errs.iter().sum::<f64>() / errs.len() as f64),
                coverage: r3(errs.len() as f64 / n as f64),
            })
        })
        .collect();
    models.sort_by(|a, b| a.mae.total_cmp(&b.mae));
    let best = models.iter().find(|m| m.coverage >= 0.8);
    Some(BlendScore {
        n,
        mae: r3(mae),
        best: best.map(|m| m.id.clone()),
        best_mae: best.map(|m| m.mae),
        gain: best.filter(|m| m.mae > 0.0).map(|m| r3((m.mae - mae) / m.mae)),
        models,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::daily::DayAgg;

    fn day(p: f64) -> DayAgg {
        DayAgg { precip: Some(p), ..Default::default() }
    }

    #[test]
    fn walk_forward_learns_only_from_the_past() {
        // GFS is always 0.3" too wet; ECMWF is right. Early days use priors, later days lean on ECMWF.
        let obs: BTreeMap<i64, ObsDay> =
            (0..40).map(|d| (d, ObsDay { precip: Some(0.5), ..Default::default() })).collect();
        let hist: History = BTreeMap::from([(
            1,
            BTreeMap::from([
                ("gfs_seamless".to_string(), (0..40).map(|d| (d, day(0.8))).collect()),
                ("ecmwf_ifs025".to_string(), (0..40).map(|d| (d, day(0.5))).collect()),
            ]),
        )]);
        let pts = walk_forward(&obs, &hist, 0, 39, Config { bias_correct: false, ..Default::default() });
        assert_eq!(pts.len(), 40);
        let first_err = (pts[0].blend - 0.5).abs();
        let last_err = (pts[39].blend - 0.5).abs();
        assert!(first_err > 0.1, "day 0 has only priors: {first_err}");
        assert!(last_err < first_err / 2.0, "{last_err} vs {first_err}");
        let s = score_points(&pts).unwrap();
        assert_eq!(s.best.as_deref(), Some("ecmwf_ifs025"));
        assert_eq!(s.best_mae, Some(0.0));
        assert_eq!(s.gain, None); // can't beat a perfect model
        assert!(s.mae < 0.3);
    }

    #[test]
    fn blend_beats_two_models_with_opposite_errors() {
        let pts: Vec<Point> = (0..10)
            .map(|i| Point {
                obs: 0.5,
                blend: 0.5 + if i % 2 == 0 { 0.02 } else { -0.02 },
                models: BTreeMap::from([("gfs_seamless".into(), 0.7), ("gem_seamless".into(), 0.3)]),
            })
            .collect();
        let s = score_points(&pts).unwrap();
        assert_eq!(s.n, 10);
        assert!(s.gain.unwrap() > 0.8);
    }

    #[test]
    fn low_coverage_models_cannot_be_best() {
        let mut pts: Vec<Point> = (0..10)
            .map(|_| Point { obs: 0.5, blend: 0.6, models: BTreeMap::from([("gfs_seamless".into(), 0.7)]) })
            .collect();
        pts[0].models.insert("ncep_rrfs_conus".into(), 0.5);
        let s = score_points(&pts).unwrap();
        assert_eq!(s.best.as_deref(), Some("gfs_seamless"));
        assert_eq!(s.models[0].id, "ncep_rrfs_conus"); // listed, with its coverage, but not "best"
        assert!((s.models[0].coverage - 0.1).abs() < 1e-9);
    }

    #[test]
    fn dry_spells_have_nothing_to_grade() {
        let pts = vec![Point { obs: 0.0, blend: 0.01, models: BTreeMap::new() }];
        assert_eq!(score_points(&pts), None);
    }
}
