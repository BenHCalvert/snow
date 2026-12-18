//! `snow-engine` command line, run by the scheduled GitHub Action.
//!
//! ```text
//! snow-engine models                          print the model table as JSON (the pipeline requests these)
//! snow-engine build --input IN.json --out DIR  write DIR/forecast.json and DIR/forecast/<id>_<state>.json
//! ```

use std::fs;
use std::path::PathBuf;
use std::process::ExitCode;

use snow_engine::model::MODELS;
use snow_engine::publish::{build, detail_file, BuildInput};

const USAGE: &str = "usage: snow-engine models | snow-engine build --input IN.json --out DIR";

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn run(args: &[String]) -> Result<(), String> {
    match args.first().map(String::as_str) {
        Some("models") => {
            println!("{}", serde_json::to_string_pretty(MODELS).map_err(|e| e.to_string())?);
            Ok(())
        }
        Some("build") => {
            let input = arg(args, "--input").ok_or(USAGE)?;
            let out = PathBuf::from(arg(args, "--out").ok_or(USAGE)?);
            let raw = fs::read_to_string(&input).map_err(|e| format!("{input}: {e}"))?;
            let parsed: BuildInput = serde_json::from_str(&raw).map_err(|e| format!("{input}: {e}"))?;
            let (index, details) = build(&parsed)?;
            let dir = out.join("forecast");
            fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
            for d in &details {
                let json = serde_json::to_string(d).map_err(|e| e.to_string())?;
                fs::write(dir.join(detail_file(&d.t)), json).map_err(|e| e.to_string())?;
            }
            fs::write(out.join("forecast.json"), serde_json::to_string(&index).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
            eprintln!(
                "forecast: {} stations, {} failed; blend vs best model: {}",
                details.len(),
                index.failed.len(),
                index
                    .skill
                    .blend
                    .as_ref()
                    .map(|b| format!("MAE {:.3}\" vs {:?} {:?} over {} station-days", b.mae, b.best, b.best_mae, b.n))
                    .unwrap_or_else(|| "not enough history".into())
            );
            for v in &index.skill.tuning {
                eprintln!("  tuning {:<28} next-day MAE {:.3}\" over {} station-days", v.name, v.mae, v.n);
            }
            for (t, e) in &index.failed {
                eprintln!("  failed {t}: {e}");
            }
            for (t, e) in &index.warnings {
                eprintln!("  warning {t}: {e}");
            }
            Ok(())
        }
        _ => Err(USAGE.into()),
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{e}");
            ExitCode::FAILURE
        }
    }
}
