//! End-to-end: realistic Galena Summit inputs through the whole engine.

mod common;

use snow_engine::blend::blend;
use snow_engine::calls::Call;
use snow_engine::publish::{build, BuildInput, Detail};
use snow_engine::time::parse_utc;

fn run() -> (snow_engine::publish::Index, Vec<Detail>) {
    let input: BuildInput = serde_json::from_value(common::build_input()).unwrap();
    build(&input).unwrap()
}

fn galena(details: &[Detail]) -> &Detail {
    details.iter().find(|d| d.t == "490:ID:SNTL").unwrap()
}

#[test]
fn gfs_storm_total_is_not_inflated() {
    let (_, details) = run();
    let d = galena(details.as_slice());
    let fri = &d.blend.days[1];
    let sat = &d.blend.days[2];
    assert_eq!((fri.date.as_str(), sat.date.as_str()), ("2026-12-18", "2026-12-19"));
    // GFS alone: 1.81" of water. Open-Meteo's 7:1 says 12.4", the prototype said ~20".
    let gfs = sat.m["gfs_seamless"].snow + fri.m.get("gfs_seamless").map_or(0.0, |m| m.snow);
    let hrrr_fri = fri.m["ncep_hrrr_conus"].snow;
    assert!(!fri.m.contains_key("gfs_seamless"), "GFS copies HRRR on Friday and is dropped");
    let gfs_like = gfs + hrrr_fri;
    assert!((12.0..18.0).contains(&gfs_like), "GFS-like 2-day snow {gfs_like}");
    // The blend leans hard on the model with the best record here (ICON in this synthetic history), so it lands
    // near ICON's total, inside the models' spread and under GFS.
    let two_day = fri.snow.unwrap() + sat.snow.unwrap();
    let icon = fri.m["icon_seamless"].snow + sat.m["icon_seamless"].snow;
    let ec = fri.m["ecmwf_ifs025"].snow + sat.m["ecmwf_ifs025"].snow;
    assert!(two_day > ec && two_day < gfs_like, "blended 2-day {two_day}");
    assert!(
        (two_day - icon).abs() < (two_day - ec).abs(),
        "blend {two_day} should sit nearer ICON {icon} than ECMWF {ec}"
    );
    assert!(sat.lo.unwrap() < sat.snow.unwrap() && sat.snow.unwrap() < sat.hi.unwrap());
    // Saturday's storm comes with a southwest wind strong enough to flag drifting (context, not a rating).
    let wind = sat.wind.unwrap();
    assert!((200.0..=250.0).contains(&wind.dir.unwrap()), "{wind:?}");
    assert!(wind.gust.unwrap() >= 30.0);
    assert!(sat.tags.contains(&"Wind loading".to_string()));
    assert!(!d.blend.days[6].tags.contains(&"Wind loading".to_string()));
    // Highs in the upper 20s with 4"+ of snow: powder, not dense.
    assert_eq!(sat.call, Some(Call::Powder));
    assert!(sat.tmax.unwrap() <= 31.0);
}

#[test]
fn leaderboard_finds_the_wet_and_dry_models() {
    let (_, details) = run();
    let d = galena(details.as_slice());
    let row = |id: &str| d.board.iter().find(|r| r.id == id).unwrap();
    assert!(row("gem_seamless").bias.unwrap() < 0.75, "GEM runs ~40% dry");
    assert!(row("ncep_hrrr_conus").bias.unwrap() > 1.1, "HRRR runs wet");
    assert_eq!(row("gfs_seamless").n, 0, "GFS's lead-1 record is HRRR's, so it isn't double counted");
    assert!(row("gfs_seamless").n3 > 10);
    assert!(row("icon_seamless").mae.unwrap() < row("ncep_hrrr_conus").mae.unwrap());
    // ICON's accuracy earns it more than its prior; the board is sorted by tomorrow's weight.
    let prior = snow_engine::weights::Params::priors();
    assert!(row("icon_seamless").w1.unwrap() > prior.weight("icon_seamless", 1));
    // GFS copies HRRR on Friday, so it isn't used that day: no weight, rather than a misleading share.
    assert_eq!(row("gfs_seamless").w1, None);
    assert!(row("gfs_seamless").w3.is_some());
    let fri = &d.blend.days[1];
    assert!(!fri.w.contains_key("gfs_seamless"));
    assert!((fri.w.values().sum::<f64>() - 1.0).abs() < 0.003);
    assert!(d.board.windows(2).all(|w| w[0].w1 >= w[1].w1));
    // Bias correction is off by default (it raised the walk-forward error on real data).
    assert!(d.params.k.iter().all(|k| k.is_empty()));
    assert_eq!(d.board[0].id, "icon_seamless");
    assert_eq!(d.graded.as_ref().unwrap().days, 60);
}

#[test]
fn index_summarizes_skill_and_reports_failures() {
    let (index, details) = run();
    assert_eq!(details.len(), 2);
    assert!(index.failed["999:ID:SNTL"].contains("limit exceeded"));
    let b = index.skill.blend.as_ref().unwrap();
    assert!(b.n > 15);
    // Out of sample, the blend should at least beat the typical model.
    let mut maes: Vec<f64> = b.models.iter().filter(|m| m.coverage >= 0.8).map(|m| m.mae).collect();
    maes.sort_by(f64::total_cmp);
    assert!(b.mae <= maes[maes.len() / 2], "blend {} vs median model {}", b.mae, maes[maes.len() / 2]);
    let g = &index.sites["490:ID:SNTL"];
    assert!(g.f3.unwrap() > 5.0);
    assert_eq!(g.h0, parse_utc("2026-12-18T07:00").unwrap());
    // Bogus has no history: priors only, still a forecast.
    assert!(index.warnings.is_empty());
    // Every tuning variant is scored on the same station-days as the default.
    assert_eq!(index.skill.tuning.len(), snow_engine::eval::variants().len());
    assert!(index.skill.tuning.iter().all(|v| v.n == index.skill.tuning[0].n));
    assert_eq!(index.skill.tuning[0].mae, b.mae);
    // Bogus has no history of its own: it borrows the regional record (partial pooling), not the hand priors.
    let bogus = details.iter().find(|d| d.t == "978:ID:SNTL").unwrap();
    assert!(bogus.graded.is_none());
    assert_ne!(bogus.params, snow_engine::weights::Params::priors());
    assert!(bogus.params.weight("icon_seamless", 1) > 0.4);
    // 8°F warmer: some of Saturday's precipitation falls as rain or heavy snow.
    let sat = &bogus.blend.days[2];
    assert!(sat.ratio.unwrap() < 9.5);
    assert!(matches!(sat.call, Some(Call::Dense) | Some(Call::RainRisk)));
}

#[test]
fn published_detail_reblends_to_the_same_answer() {
    // This is what the browser does with WASM: read the detail file, blend again. Same inputs, same output.
    let (_, details) = run();
    let d = galena(details.as_slice());
    let json = serde_json::to_string(d).unwrap();
    let back: Detail = serde_json::from_str(&json).unwrap();
    let again = blend(&back.hourly, &back.params, &back.ctx, back.built, &[]);
    assert_eq!(again, d.blend);
}

#[test]
fn unusable_history_falls_back_to_priors() {
    let mut input = common::build_input();
    input["stations"][0]["history"] = serde_json::json!({"hourly": {"time": ["2026-12-01T00:00"]}});
    let input: BuildInput = serde_json::from_value(input).unwrap();
    let (index, details) = build(&input).unwrap();
    assert!(index.warnings["490:ID:SNTL"].contains("prior weights"));
    assert_eq!(galena(&details).params, snow_engine::weights::Params::priors());
    // no station has history now
}

#[test]
fn turning_off_the_wet_models_lowers_the_storm() {
    let (_, details) = run();
    let d = galena(details.as_slice());
    let off = ["gfs_seamless".to_string(), "icon_seamless".to_string(), "ncep_hrrr_conus".to_string()];
    let dry = blend(&d.hourly, &d.params, &d.ctx, d.built, &off);
    assert!(dry.days[2].snow.unwrap() < d.blend.days[2].snow.unwrap());
    assert!(!dry.used.contains(&"gfs_seamless".to_string()));
}

/// `SNOW_WRITE_FIXTURES=1 cargo test` refreshes the front end's fixtures from this engine output, so the
/// TypeScript tests exercise the real JSON shape.
#[test]
fn write_web_fixtures() {
    if std::env::var("SNOW_WRITE_FIXTURES").is_err() {
        return;
    }
    let (index, details) = run();
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../web/src/test/fixtures");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("forecast.json"), serde_json::to_string_pretty(&index).unwrap()).unwrap();
    std::fs::write(dir.join("490_ID.json"), serde_json::to_string(galena(&details)).unwrap()).unwrap();
}

/// The committed fixtures are what this engine publishes, so a change to the JSON shape or to grading and weighting
/// can't pass the engine tests while the front end's tests and parity checks still read the old output (M-2).
/// After an intended change, refresh them with `SNOW_WRITE_FIXTURES=1 cargo test`.
#[test]
fn web_fixtures_match_engine_output() {
    let (index, details) = run();
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../web/src/test/fixtures");
    let expect = [
        ("forecast.json", serde_json::to_string_pretty(&index).unwrap()),
        ("490_ID.json", serde_json::to_string(galena(&details)).unwrap()),
    ];
    for (name, now) in expect {
        let Ok(committed) = std::fs::read_to_string(dir.join(name)) else {
            continue; // the crate on its own, without the web app (e.g. packaged): nothing to compare
        };
        assert!(committed == now, "web/src/test/fixtures/{name} is stale: run `SNOW_WRITE_FIXTURES=1 cargo test`");
    }
}
