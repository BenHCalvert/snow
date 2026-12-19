//! Build the published JSON for a set of stations: the map index (`forecast.json`) and one detail file per
//! station. This is what the CLI runs in the scheduled job.

use std::collections::BTreeMap;
use std::panic::{catch_unwind, AssertUnwindSafe};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::blend::{blend, round1, Blend, Context};
use crate::eval::{
    score_points, score_variant, variants, walk_forward_all, BlendScore, Point, StationRecord, VariantScore,
};
use crate::hourly::{forecast_from_open_meteo, history_from_open_meteo, Hourly};
use crate::input::sanitize_json;
use crate::model::{Model, MODELS};
use crate::obs::{observed, ObsDay, ObsInput};
use crate::time::{date_string, local_day, parse_utc, utc_string, HOUR};
use crate::verify::{history_days, score, History, Skill};
use crate::weights::{graded_lead, Config, Params, MAX_GRADED_LEAD};

pub const ATTRIBUTION: &str = "Weather data by Open-Meteo.com (CC BY 4.0); observations from USDA NRCS SNOTEL";

fn default_window() -> i64 {
    60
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
    /// Turn on the capped precipitation bias correction (off by default; see docs/DECISIONS.md #14).
    #[serde(default)]
    pub bias_correct: bool,
    pub stations: Vec<StationInput>,
    /// Stations that [`parse_input`] couldn't read, with the reason. They are listed in `failed`.
    #[serde(skip)]
    pub rejected: BTreeMap<String, String>,
    /// Top-level input keys the engine doesn't read, found by [`parse_input`]. Unknown keys are still accepted, but a
    /// renamed or misspelled key would otherwise be dropped without a trace; the CLI prints these.
    #[serde(skip)]
    pub ignored_keys: Vec<String>,
    /// The same for each station (`obs.<key>` inside its observations); [`build`] lists them in `warnings`.
    #[serde(skip)]
    pub ignored_station_keys: BTreeMap<String, Vec<String>>,
}

/// The longest verification window accepted, in days.
pub const MAX_WINDOW_DAYS: i64 = 366;
/// A station's standard-time UTC offset must be within this many hours.
const MAX_OFFSET_H: i64 = 18;
/// Keys in `failed` for stations without a usable triplet are cut to this length.
const MAX_KEY_CHARS: usize = 64;

/// Read the CLI's input file. Each station is read on its own, so one malformed station (a missing field, a
/// wrong type) is listed in `failed` instead of failing the whole build. Before parsing, the bare `NaN` /
/// `Infinity` tokens Python's `json` module writes become `null`, and values nested deeper than anything the
/// engine reads are replaced by `null` (see [`sanitize_json`]). Keys the engine doesn't read are kept in
/// `ignored_keys` and `ignored_station_keys` (M-1).
pub fn parse_input(raw: &str) -> Result<BuildInput, String> {
    let mut v: Value = serde_json::from_str(&sanitize_json(raw)).map_err(|e| e.to_string())?;
    let stations = match v.get_mut("stations").map(Value::take) {
        Some(Value::Array(a)) => a,
        _ => return Err("missing field `stations`".into()),
    };
    v["stations"] = Value::Array(vec![]);
    let ignored = unknown_keys(&v, keys_of::<BuildInput>(), "");
    let mut input: BuildInput = serde_json::from_value(v).map_err(|e| e.to_string())?;
    input.ignored_keys = ignored;
    for (i, s) in stations.into_iter().enumerate() {
        let key = s
            .get("t")
            .and_then(Value::as_str)
            .map(|t| t.chars().take(MAX_KEY_CHARS).collect())
            .unwrap_or_else(|| format!("stations[{i}]"));
        let mut ignored = unknown_keys(&s, keys_of::<StationInput>(), "");
        if let Some(obs) = s.get("obs") {
            ignored.extend(unknown_keys(obs, keys_of::<ObsInput>(), "obs."));
        }
        match serde_json::from_value::<StationInput>(s) {
            Ok(st) => {
                if !ignored.is_empty() {
                    input.ignored_station_keys.insert(st.t.clone(), ignored);
                }
                input.stations.push(st);
            }
            Err(e) => {
                input.rejected.insert(key, format!("bad station input: {e}"));
            }
        }
    }
    Ok(input)
}

/// At most this many unknown keys are named per object, each cut to this many characters.
const MAX_IGNORED_KEYS: usize = 10;
const MAX_IGNORED_KEY_CHARS: usize = 40;

/// The keys of object `v` that aren't in `known`, each prefixed with `at`.
fn unknown_keys(v: &Value, known: &[&str], at: &str) -> Vec<String> {
    let Some(obj) = v.as_object() else { return vec![] };
    obj.keys()
        .filter(|k| !known.contains(&k.as_str()))
        .take(MAX_IGNORED_KEYS)
        .map(|k| format!("{at}{}", k.chars().take(MAX_IGNORED_KEY_CHARS).collect::<String>()))
        .collect()
}

/// The JSON keys `T`'s derived `Deserialize` reads (field names after renames, without skipped fields), asked of
/// serde itself so the list can't drift from the struct.
pub fn keys_of<T: serde::de::DeserializeOwned>() -> &'static [&'static str] {
    use serde::de::{value::Error, Error as _, Visitor};
    struct Fields<'a>(&'a mut &'static [&'static str]);
    impl<'de> serde::Deserializer<'de> for Fields<'_> {
        type Error = Error;
        fn deserialize_any<V: Visitor<'de>>(self, _: V) -> Result<V::Value, Error> {
            Err(Error::custom("not a struct"))
        }
        fn deserialize_struct<V: Visitor<'de>>(
            self,
            _: &'static str,
            fields: &'static [&'static str],
            _: V,
        ) -> Result<V::Value, Error> {
            *self.0 = fields;
            Err(Error::custom("fields only"))
        }
        serde::forward_to_deserialize_any! {
            bool i8 i16 i32 i64 i128 u8 u16 u32 u64 u128 f32 f64 char str string bytes byte_buf option unit
            unit_struct newtype_struct seq tuple tuple_struct map enum identifier ignored_any
        }
    }
    let mut fields: &'static [&'static str] = &[];
    let _ = T::deserialize(Fields(&mut fields));
    fields
}

/// A SNOTEL triplet as the engine accepts it: `<digits>:<two capital letters>:SNTL`, e.g. "490:ID:SNTL". It names
/// the station's detail file, so nothing else may reach a file name.
pub fn valid_triplet(t: &str) -> bool {
    let mut parts = t.split(':');
    let (Some(id), Some(st), Some(net), None) = (parts.next(), parts.next(), parts.next(), parts.next()) else {
        return false;
    };
    (1..=10).contains(&id.len())
        && id.bytes().all(|b| b.is_ascii_digit())
        && st.len() == 2
        && st.bytes().all(|b| b.is_ascii_uppercase())
        && net == "SNTL"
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
    /// Effective blend weight for tomorrow and for day 3; `None` when the model isn't used that day (it doesn't
    /// cover the day, e.g. GFS while it copies HRRR, or HRRR past ~2 days).
    pub w1: Option<f64>,
    pub w3: Option<f64>,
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
    /// Stations built with a caveat, with the reason. Unusable history: "history unusable, using ...: why", naming
    /// the weights the station got instead (the pooled record of every station, or the hand-set prior weights).
    /// History without observations says so the same way, and input keys the engine doesn't read are named, all
    /// joined with "; ".
    pub warnings: BTreeMap<String, String>,
}

fn r3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

/// A station after parsing and grading, before weighting (which needs every station's record).
struct Prepared<'a> {
    input: &'a StationInput,
    off: i64,
    today: i64,
    hourly: Hourly,
    obs: BTreeMap<i64, ObsDay>,
    hist: History,
    skill: Skill,
    /// Why the station's verification history was unusable, if it was (non-fatal: it is weighted without it).
    history_error: Option<String>,
}

fn prepare(s: &StationInput, now: i64, window_days: i64) -> Result<Prepared<'_>, String> {
    if !valid_triplet(&s.t) {
        return Err("invalid station triplet (expected e.g. 490:ID:SNTL)".into());
    }
    if s.offset_h.abs() > MAX_OFFSET_H {
        return Err(format!("bad offset_h {}", s.offset_h));
    }
    let off = s.offset_h * HOUR;
    let fc = s.forecast.as_ref().ok_or("no forecast")?;
    let hourly = forecast_from_open_meteo(fc, off)?;
    let today = local_day(now, off);
    let obs = s.obs.as_ref().map(observed).unwrap_or_default();
    let (hist, history_error) = match s
        .history
        .as_ref()
        .map(|h| history_from_open_meteo(h, off, MAX_GRADED_LEAD, history_hours(window_days)))
    {
        Some(Ok(h)) => (history_days(&h, off), None),
        Some(Err(e)) => (Default::default(), Some(e)),
        None => (Default::default(), None),
    };
    let skill = score(&obs, &hist, |d| d >= today - window_days && d < today);
    Ok(Prepared { input: s, off, today, hourly, obs, hist, skill, history_error })
}

/// Longest history time axis accepted: the pipeline asks for the window plus a day each side (UTC dates);
/// allow a week of slack.
fn history_hours(window_days: i64) -> usize {
    (window_days as usize + 7) * 24
}

/// Run `f` for one station, turning a panic into that station's error so it can never abort the whole build.
fn isolated<T>(f: impl FnOnce() -> Result<T, String>) -> Result<T, String> {
    catch_unwind(AssertUnwindSafe(f)).unwrap_or_else(|e| {
        let msg = e
            .downcast_ref::<String>()
            .cloned()
            .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
            .unwrap_or_default();
        Err(format!("engine error: {msg}"))
    })
}

fn finish(p: Prepared, now: i64, window_days: i64, cfg: Config, regional: Option<&Skill>) -> Detail {
    let params = Params::from_skill_with(&p.skill, cfg, regional);
    let ctx = Context { offset: p.off, prev: p.obs.get(&(p.today - 1)).copied(), recent: p.input.recent };
    let b = blend(&p.hourly, &params, &ctx, now, &[]);
    let stat = |id: &str, lead: u8| p.skill.get(id).and_then(|m| m.get(&lead)).copied().unwrap_or_default();
    let mut board: Vec<BoardRow> = MODELS
        .iter()
        .filter(|m| p.hourly.m.contains_key(m.id) || stat(m.id, 1).n > 0)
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
                w1: b.days.get(1).and_then(|d| d.w.get(m.id).copied()),
                w3: b.days.get(3).and_then(|d| d.w.get(m.id).copied()),
            }
        })
        .collect();
    board.sort_by(|a, b| b.w1.unwrap_or(-1.0).total_cmp(&a.w1.unwrap_or(-1.0)));
    let (start, end) = (p.today - window_days, p.today - 1);
    let graded_days = (start..=end).filter(|d| p.obs.get(d).and_then(|o| o.precip).is_some()).count() as u32;
    let graded =
        (graded_days > 0).then(|| Graded { from: date_string(start), to: date_string(end), days: graded_days });
    Detail {
        t: p.input.t.clone(),
        name: p.input.name.clone(),
        built: now,
        ctx,
        params,
        hourly: p.hourly,
        blend: b,
        board,
        graded,
    }
}

/// Build the index and every station's detail. Stations that fail are listed in `failed`, never fatal; a build
/// where no station succeeds is an error, so it is never published as `ok`.
///
/// Two passes: grade every station, pool the records into a regional one, then weight each station (shrunk
/// toward the regional record when the config pools) and blend.
pub fn build(input: &BuildInput) -> Result<(Index, Vec<Detail>), String> {
    let now = parse_utc(&input.built).ok_or("bad built time")?;
    if !(1..=MAX_WINDOW_DAYS).contains(&input.window_days) {
        return Err(format!("window_days must be 1 to {MAX_WINDOW_DAYS}"));
    }
    let cfg = Config { bias_correct: input.bias_correct, ..Default::default() };
    let mut failed = input.rejected.clone();
    let mut warnings = BTreeMap::new();
    let mut prepared = Vec::new();
    for s in &input.stations {
        match isolated(|| prepare(s, now, input.window_days)) {
            Ok(p) => prepared.push(p),
            Err(e) => {
                failed.insert(s.t.clone(), e);
            }
        }
    }
    let mut region = Skill::new();
    for p in &prepared {
        for (id, leads) in &p.skill {
            for (lead, st) in leads {
                region.entry(id.clone()).or_default().entry(*lead).or_default().merge(st);
            }
        }
    }

    // Walk-forward scoring of the published config and each tuning variant, all on the same station-days.
    let records: Vec<StationRecord> = prepared
        .iter()
        .map(|p| StationRecord { obs: &p.obs, hist: &p.hist, start: p.today - input.window_days, end: p.today - 1 })
        .collect();
    let flat = |v: Vec<Vec<Point>>| v.into_iter().flatten().collect::<Vec<Point>>();
    let points = flat(walk_forward_all(&records, cfg));
    let variant_points: Vec<Vec<Point>> =
        variants().into_iter().map(|(_, v)| flat(walk_forward_all(&records, v))).collect();
    drop(records);

    let regional = cfg.regional.then_some(&region);
    // A station without a usable record of its own leans on the pooled record when there is one (C11), so say which.
    let pooled = regional.is_some_and(|r| r.values().flat_map(|m| m.values()).any(|s| s.n > 0));
    let fallback = if pooled { "the pooled record of every station" } else { "prior weights" };
    for p in &prepared {
        let mut why = Vec::new();
        if let Some(e) = &p.history_error {
            why.push(format!("history unusable, using {fallback}: {e}"));
        } else if p.input.history.is_some() && p.input.obs.is_none() {
            // Nothing to grade the history against: as good as no record (M-1).
            why.push(format!("no observations to grade its history against, using {fallback}"));
        }
        if let Some(keys) = input.ignored_station_keys.get(&p.input.t) {
            why.push(format!("ignored input keys the engine doesn't read: {}", keys.join(", ")));
        }
        if !why.is_empty() {
            warnings.insert(p.input.t.clone(), why.join("; "));
        }
    }
    let mut details = Vec::new();
    for p in prepared {
        let t = p.input.t.clone();
        match isolated(|| Ok(finish(p, now, input.window_days, cfg, regional))) {
            Ok(d) => details.push(d),
            Err(e) => {
                failed.insert(t, e);
            }
        }
    }
    if details.is_empty() {
        let first = failed.iter().next().map(|(t, e)| format!("; first: {t}: {e}")).unwrap_or_default();
        return Err(format!("no station could be built ({} failed{first})", failed.len()));
    }
    let window = details.iter().find_map(|d| d.graded.clone());
    let mut top_at: BTreeMap<String, u32> = BTreeMap::new();
    for d in &details {
        if let Some(top) = d.board.first().filter(|row| row.n > 0) {
            *top_at.entry(top.id.clone()).or_default() += 1;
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
    let lead_stat = |id: &str, lead: u8| region.get(id).and_then(|m| m.get(&lead)).copied().unwrap_or_default();
    let mut models: Vec<PooledRow> = MODELS
        .iter()
        .map(|m| (m.id, lead_stat(m.id, 1), lead_stat(m.id, graded_lead(3))))
        .filter(|(_, s1, s3)| s1.n > 0 || s3.n > 0)
        .map(|(id, s1, s3)| PooledRow {
            id: id.to_string(),
            n: s1.n,
            mae: s1.mae().map(r3),
            bias: s1.bias().map(r3),
            n3: s3.n,
            mae3: s3.mae().map(r3),
            top_at: top_at.get(id).copied().unwrap_or(0),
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

/// File name for a station's detail: "490_ID.json", like the season series files. [`build`] only publishes
/// stations with a [valid triplet](valid_triplet); as a second guard, only ASCII letters and digits of the
/// triplet reach the name, so it is always a bare file name inside the output directory.
pub fn detail_file(triplet: &str) -> String {
    let clean = |s: Option<&str>| s.unwrap_or("").chars().filter(char::is_ascii_alphanumeric).collect::<String>();
    let mut parts = triplet.split(':');
    format!("{}_{}.json", clean(parts.next()), clean(parts.next()))
}
