//! Offline performance bench (perf review, not part of CI; loop 2 adds the `parse_input` timing). Ignored by default; run with:
//!
//! ```text
//! SNOW_BENCH_STATIONS=87 SNOW_BENCH_OUT=/tmp/bench cargo test --release --test perf_bench -- --ignored --nocapture
//! ```
//!
//! Builds a realistic CLI input (every station gets the Galena Summit forecast and 60-day history shapes, with
//! per-station noise so the work isn't identical), then times each stage of `build` and the browser re-blend
//! path. With SNOW_BENCH_OUT set it also writes the engine input and the published output there, so the CLI can
//! be timed and measured for peak memory (`/usr/bin/time -v snow-engine build ...`) and the files gzipped.

mod common;

use std::time::Instant;

use serde_json::{json, Value};
use snow_engine::blend::blend;
use snow_engine::hourly::forecast_from_open_meteo;
use snow_engine::publish::{build, detail_file, BuildInput};

fn jitter(v: &mut Value, rng: &mut common::Rng, key_prefix: &str) {
    for (k, arr) in v["hourly"].as_object_mut().unwrap().iter_mut() {
        if !k.starts_with(key_prefix) {
            continue;
        }
        for x in arr.as_array_mut().unwrap() {
            if let Some(f) = x.as_f64() {
                *x = json!(((f * (0.7 + 0.6 * rng.next())) * 10000.0).round() / 10000.0);
            }
        }
    }
}

fn input(n: usize) -> Value {
    let (hist, obs) = common::galena_history();
    let fc = common::galena_forecast();
    let mut rng = common::Rng::new(99);
    let stations: Vec<Value> = (0..n)
        .map(|i| {
            let mut f = fc.clone();
            let mut h = hist.clone();
            jitter(&mut f, &mut rng, "precipitation");
            jitter(&mut h, &mut rng, "precipitation");
            json!({"t": format!("{}:ID:SNTL", 1000 + i), "name": format!("Station {i}"), "offset_h": common::MST,
                   "forecast": f, "history": h, "obs": obs, "recent": 2.0})
        })
        .collect();
    json!({"built": common::BUILT, "window_days": 60, "stations": stations})
}

fn ms(t: Instant) -> f64 {
    t.elapsed().as_secs_f64() * 1000.0
}

#[test]
#[ignore]
fn bench_build() {
    let n: usize = std::env::var("SNOW_BENCH_STATIONS").ok().and_then(|s| s.parse().ok()).unwrap_or(87);
    let out = std::env::var("SNOW_BENCH_OUT").ok().map(std::path::PathBuf::from);

    let t = Instant::now();
    let raw = input(n).to_string();
    println!("generate input: {n} stations, {} bytes, {:.0} ms", raw.len(), ms(t));
    if let Some(dir) = &out {
        std::fs::create_dir_all(dir).unwrap();
        std::fs::write(dir.join("engine-input.json"), &raw).unwrap();
    }

    let t = Instant::now();
    let parsed: BuildInput = serde_json::from_str(&raw).unwrap();
    println!("parse BuildInput: {:.0} ms", ms(t));

    // Loop 2: the CLI now reads its input through `parse_input` (sanitize pass + Value tree + per-station
    // from_value), so time that path too, and the sanitize pass on its own.
    let t = Instant::now();
    let clean = snow_engine::input::sanitize_json(&raw);
    println!(
        "sanitize_json: {:.0} ms (unchanged input borrowed: {})",
        ms(t),
        matches!(clean, std::borrow::Cow::Borrowed(_))
    );
    let t = Instant::now();
    let via = snow_engine::publish::parse_input(&raw).unwrap();
    println!("parse_input: {:.0} ms ({} stations, {} rejected)", ms(t), via.stations.len(), via.rejected.len());
    drop(via);

    let t = Instant::now();
    let (index, details) = build(&parsed).unwrap();
    println!("build(): {:.0} ms ({} built, {} failed)", ms(t), details.len(), index.failed.len());

    let t = Instant::now();
    let idx = serde_json::to_string(&index).unwrap();
    let mut det_bytes = 0usize;
    let mut det_max = 0usize;
    for d in &details {
        let s = serde_json::to_string(d).unwrap();
        det_bytes += s.len();
        det_max = det_max.max(s.len());
        if let Some(dir) = &out {
            std::fs::create_dir_all(dir.join("out/forecast")).unwrap();
            std::fs::write(dir.join("out/forecast").join(detail_file(&d.t)), &s).unwrap();
        }
    }
    if let Some(dir) = &out {
        std::fs::write(dir.join("out/forecast.json"), &idx).unwrap();
    }
    println!(
        "serialize: {:.0} ms; forecast.json {} bytes; details total {} bytes, max {} bytes",
        ms(t),
        idx.len(),
        det_bytes,
        det_max
    );
}

#[test]
#[ignore]
fn bench_browser_paths() {
    // What the browser runs per Refresh (fromOpenMeteo + blend) and per model toggle (blend), timed natively.
    let raw = common::galena_forecast().to_string();
    let parsed: BuildInput = serde_json::from_str(&input(1).to_string()).unwrap();
    let (_, details) = build(&parsed).unwrap();
    let d = &details[0];
    let iters = 500;

    let t = Instant::now();
    for _ in 0..iters {
        let v: Value = serde_json::from_str(&raw).unwrap();
        std::hint::black_box(forecast_from_open_meteo(&v, d.ctx.offset).unwrap());
    }
    println!("fromOpenMeteo (parse {} bytes + convert): {:.3} ms/iter", raw.len(), ms(t) / iters as f64);

    let off = vec!["gfs_seamless".to_string(), "icon_seamless".to_string()];
    let t = Instant::now();
    for _ in 0..iters {
        std::hint::black_box(blend(&d.hourly, &d.params, &d.ctx, d.built, &off));
    }
    println!("blend (2 models off): {:.3} ms/iter", ms(t) / iters as f64);

    // The WASM API round-trips JSON strings: include that cost too.
    let (hs, ps, cs) = (
        serde_json::to_string(&d.hourly).unwrap(),
        serde_json::to_string(&d.params).unwrap(),
        serde_json::to_string(&d.ctx).unwrap(),
    );
    let t = Instant::now();
    for _ in 0..iters {
        let h = serde_json::from_str(&hs).unwrap();
        let p = serde_json::from_str(&ps).unwrap();
        let c = serde_json::from_str(&cs).unwrap();
        std::hint::black_box(serde_json::to_string(&blend(&h, &p, &c, d.built, &off)).unwrap());
    }
    println!(
        "blend incl. JSON in/out ({} + {} + {} bytes): {:.3} ms/iter",
        hs.len(),
        ps.len(),
        cs.len(),
        ms(t) / iters as f64
    );
}
