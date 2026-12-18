//! Build the published JSON for a set of stations: the map index (`forecast.json`) and one detail file per
//! station. This is what the CLI runs in the scheduled job.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::blend::{blend, round1, Blend, Context};
use crate::eval::{score_points, score_variant, variants, walk_forward, BlendScore, Point, VariantScore};
use crate::hourly::{forecast_from_open_meteo, history_from_open_meteo, Hourly};
use crate::model::{Model, MODELS};
use crate::obs::{observed, ObsInput};
use crate::time::{date_string, local_day, parse_utc, utc_string, HOUR};
use crate::verify::{history_days, score, Skill, Stat};
use crate::weights::{graded_lead, Config, Params, MAX_GRADED_LEAD};

pub const ATTRIBUTION: &str = "Weather data by Open-Meteo.com (CC BY 4.0); observations from USDA NRCS SNOTEL";

fn default_window() -> i64 {
    60
}
fn yes() -> bool {
    true
}

#[derive(Debug, Clone, Deserialize)]
pub struct StationInput {
    /// SNOTEL triplet, e.g. "490:ID:SNTL".
    pub t: String,
    #[serde(default)]
    pub name: String,
    /// Standard-time UTC offset in hours (MST = -7).
    pub offset_h: i64,
    /// Open-Meteo forecast response (GMT, `precipitation` and `temperature_2m` for each model).
    #[serde(default)]
    pub forecast: Option<Value>,
    /// Open-Meteo Previous Runs response (`precipitation_previous_dayN`, `temperature_2m_previous_day1`).
    #[serde(default)]
    pub history: Option<Value>,
    #[serde(default)]
    pub obs: Option<ObsInput>,
    /// 3-day depth change at the sensor, inches.
    #[serde(default)]
    pub recent: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct BuildInput {
    /// Build time, ISO UTC.
    pub built: String,
    #[serde(default = "default_window")]
    pub window_days: i64,
    #[serde(default = "yes")]
    pub bias_correct: bool,
    pub stations: Vec<StationInput>,
}

/// One row of a station's model leaderboard.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BoardRow {
    pub id: String,
    /// Wet days graded at lead 1 (tomorrow's forecast).
    pub n: u32,
    pub mae: Option<f64>,
    /// Forecast / observed precipitation on wet days. 1.2 = 20% wet.
    pub bias: Option<f64>,
    pub tmax_bias: Option<f64>,
    pub tmin_bias: Option<f64>,
    /// Lead 3 record, for "who's good further out".
    pub n3: u32,
    pub mae3: Option<f64>,
    /// Blend weight for tomorrow and for day 3.
    pub w1: f64,
    pub w3: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Graded {
    pub from: String,
    pub to: String,
    /// Days where the gauge reported.
    pub days: u32,
}

/// Everything the detail view needs, including the inputs, so the browser can re-blend.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Detail {
    pub t: String,
    pub name: String,
    pub built: i64,
    pub ctx: Context,
    pub params: Params,
    pub hourly: Hourly,
    pub blend: Blend,
    pub board: Vec<BoardRow>,
    pub graded: Option<Graded>,
}

/// What the map needs per station.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct IndexSite {
    /// Next 72 hours from build time, with range.
    pub f3: Option<f64>,
    pub lo3: Option<f64>,
    pub hi3: Option<f64>,
    /// Hourly blended snow from `h0`, so the page can sum the next 72 hours from *its* clock.
    pub h0: i64,
    pub s: Vec<Option<f64>>,
    /// Highest-weighted model for tomorrow.
    pub top: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct PooledRow {
    pub id: String,
    pub n: u32,
    pub mae: Option<f64>,
    pub bias: Option<f64>,
    pub n3: u32,
    pub mae3: Option<f64>,
    /// Stations where this model has the top weight for tomorrow.
    pub top_at: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SkillSummary {
    pub stations: u32,
    pub models: Vec<PooledRow>,
    pub blend: Option<BlendScore>,
    /// Walk-forward next-day MAE of weighting variants on the same station-days (how the defaults were chosen).
    pub tuning: Vec<VariantScore>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Index {
    pub status: &'static str,
    pub built: String,
    pub attribution: &'static str,
    pub models: &'static [Model],
    pub window: Option<Graded>,
    pub skill: SkillSummary,
    pub sites: BTreeMap<String, IndexSite>,
    /// Stations we couldn't build, with the reason.
    pub failed: BTreeMap<String, String>,
    /// Stations built with a caveat (e.g. prior weights only), with the reason.
    pub warnings: BTreeMap<String, String>,
}

fn r3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

struct StationResult {
    detail: Detail,
    skill: Skill,
    points: Vec<Point>,
    /// A non-fatal problem, e.g. unusable verification history (the station falls back to prior weights).
    warning: Option<String>,
    /// Each tuning variant's walk-forward points, aligned with `points`' days.
    variant_points: Vec<Vec<Point>>,
}

fn build_station(s: &StationInput, now: i64, window_days: i64, cfg: Config) -> Result<StationResult, String> {
    let off = s.offset_h * HOUR;
    let fc = s.forecast.as_ref().ok_or("no forecast")?;
    let hourly = forecast_from_open_meteo(fc, off)?;
    let today = local_day(now, off);
    let (start, end) = (today - window_days, today - 1);

    let obs = s.obs.as_ref().map(observed).unwrap_or_default();
    let (hist, warning) = match s.history.as_ref().map(|h| history_from_open_meteo(h, off, MAX_GRADED_LEAD)) {
        Some(Ok(h)) => (history_days(&h, off), None),
        Some(Err(e)) => (Default::default(), Some(format!("history unusable, using prior weights: {e}"))),
        None => (Default::default(), None),
    };
    let skill = score(&obs, &hist, |d| d >= start && d <= end);
    let params = Params::from_skill(&skill, cfg);
    let points = walk_forward(&obs, &hist, start, end, cfg);
    let variant_points = variants().into_iter().map(|(_, v)| walk_forward(&obs, &hist, start, end, v)).collect();
    let ctx = Context { offset: off, prev: obs.get(&(today - 1)).copied(), recent: s.recent };
    let b = blend(&hourly, &params, &ctx, now, &[]);

    let stat = |id: &str, lead: u8| skill.get(id).and_then(|m| m.get(&lead)).copied().unwrap_or_default();
    let mut board: Vec<BoardRow> = MODELS
        .iter()
        .filter(|m| hourly.m.contains_key(m.id) || stat(m.id, 1).n > 0)
        .map(|m| {
            let s1 = stat(m.id, 1);
            let s3 = stat(m.id, 3);
            BoardRow {
                id: m.id.to_string(),
                n: s1.n,
                mae: s1.mae().map(r3),
                bias: s1.bias().map(r3),
                tmax_bias: s1.temp_bias().map(|t| round1(t.0)),
                tmin_bias: s1.temp_bias().map(|t| round1(t.1)),
                n3: s3.n,
                mae3: s3.mae().map(r3),
                w1: params.weight(m.id, 1),
                w3: params.weight(m.id, 3),
            }
        })
        .collect();
    board.sort_by(|a, b| b.w1.total_cmp(&a.w1));
    let graded_days = (start..=end).filter(|d| obs.get(d).and_then(|o| o.precip).is_some()).count() as u32;
    let graded =
        (graded_days > 0).then(|| Graded { from: date_string(start), to: date_string(end), days: graded_days });

    Ok(StationResult {
        detail: Detail {
            t: s.t.clone(),
            name: s.name.clone(),
            built: now,
            ctx,
            params,
            hourly,
            blend: b,
            board,
            graded,
        },
        skill,
        points,
        warning,
        variant_points,
    })
}

/// Build the index and every station's detail. Stations that fail are listed in `failed`, never fatal.
pub fn build(input: &BuildInput) -> Result<(Index, Vec<Detail>), String> {
    let now = parse_utc(&input.built).ok_or("bad built time")?;
    let cfg = Config { bias_correct: input.bias_correct, ..Default::default() };
    let n_variants = variants().len();
    let mut variant_points: Vec<Vec<Point>> = vec![Vec::new(); n_variants];
    let mut details = Vec::new();
    let mut failed = BTreeMap::new();
    let mut warnings = BTreeMap::new();
    let mut pooled: BTreeMap<String, (Stat, Stat, u32)> = BTreeMap::new();
    let mut points = Vec::new();
    let mut window: Option<Graded> = None;
    for s in &input.stations {
        match build_station(s, now, input.window_days, cfg) {
            Ok(r) => {
                for (id, leads) in &r.skill {
                    let e = pooled.entry(id.clone()).or_default();
                    e.0.merge(&leads.get(&1).copied().unwrap_or_default());
                    e.1.merge(&leads.get(&graded_lead(3)).copied().unwrap_or_default());
                }
                if let Some(top) = r.detail.board.first().filter(|row| row.n > 0) {
                    pooled.entry(top.id.clone()).or_default().2 += 1;
                }
                points.extend(r.points);
                for (all, v) in variant_points.iter_mut().zip(r.variant_points) {
                    all.extend(v);
                }
                if let Some(w) = r.warning {
                    warnings.insert(s.t.clone(), w);
                }
                if window.is_none() {
                    window = r.detail.graded.clone();
                }
                details.push(r.detail);
            }
            Err(e) => {
                failed.insert(s.t.clone(), e);
            }
        }
    }
    let sites = details
        .iter()
        .map(|d| {
            let w = d.blend.next72;
            (
                d.t.clone(),
                IndexSite {
                    f3: w.map(|w| w.snow),
                    lo3: w.map(|w| w.lo),
                    hi3: w.map(|w| w.hi),
                    h0: d.blend.h0,
                    s: d.blend.hourly.clone(),
                    top: d.board.first().map(|r| r.id.clone()),
                },
            )
        })
        .collect();
    let mut models: Vec<PooledRow> = pooled
        .into_iter()
        .filter(|(_, (s1, s3, _))| s1.n > 0 || s3.n > 0)
        .map(|(id, (s1, s3, top_at))| PooledRow {
            id,
            n: s1.n,
            mae: s1.mae().map(r3),
            bias: s1.bias().map(r3),
            n3: s3.n,
            mae3: s3.mae().map(r3),
            top_at,
        })
        .collect();
    models.sort_by(|a, b| a.mae.unwrap_or(f64::MAX).total_cmp(&b.mae.unwrap_or(f64::MAX)));
    let index = Index {
        status: "ok",
        built: utc_string(now),
        attribution: ATTRIBUTION,
        models: MODELS,
        window,
        skill: SkillSummary {
            stations: details.len() as u32,
            models,
            blend: score_points(&points),
            tuning: variants()
                .iter()
                .zip(&variant_points)
                .filter_map(|((name, _), pts)| score_variant(name, pts, &variant_points[0]))
                .collect(),
        },
        sites,
        failed,
        warnings,
    };
    Ok((index, details))
}

/// File name for a station's detail: "490_ID.json", like the season series files.
pub fn detail_file(triplet: &str) -> String {
    let mut parts = triplet.split(':');
    format!("{}_{}.json", parts.next().unwrap_or(""), parts.next().unwrap_or(""))
}
