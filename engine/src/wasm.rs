//! Browser bindings. JSON in, JSON out, so the JavaScript side stays a thin wrapper.

use serde_json::Value;
use wasm_bindgen::prelude::*;

use crate::blend::{blend as blend_impl, Context};
use crate::hourly::{check_same_place, forecast_from_open_meteo, Hourly};
use crate::weights::Params;

fn err(e: impl std::fmt::Display) -> JsValue {
    JsValue::from_str(&e.to_string())
}

/// Engine version, to show which build is running.
#[wasm_bindgen]
pub fn version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
}

/// Convert a raw Open-Meteo forecast response (one location, GMT) into the engine's hourly JSON.
///
/// A malformed response (time axis out of order or decades long, bad offset) is an error string, never a trap:
/// traps leak the module's stack, and the page keeps one instance for the whole session.
///
/// `lat` and `lon` (optional, the station's degrees) turn on ruling L5: an answer for a place more than 0.5° away
/// is the error "Open-Meteo answered for another location". Callers that pass only `raw` and `offset_s` get no
/// check, as before.
#[wasm_bindgen(js_name = fromOpenMeteo)]
pub fn from_open_meteo(raw: &str, offset_s: f64, lat: Option<f64>, lon: Option<f64>) -> Result<String, JsValue> {
    if !offset_s.is_finite() || offset_s.abs() > 18.0 * 3600.0 {
        return Err(err("bad UTC offset"));
    }
    let v: Value = serde_json::from_str(raw).map_err(err)?;
    check_same_place(&v, lat, lon).map_err(err)?;
    let h = forecast_from_open_meteo(&v, offset_s as i64).map_err(err)?;
    serde_json::to_string(&h).map_err(err)
}

/// Blend hourly model output with published params. `disabled` is a comma-separated list of model ids.
#[wasm_bindgen]
pub fn blend(hourly: &str, params: &str, ctx: &str, now_ms: f64, disabled: &str) -> Result<String, JsValue> {
    let h: Hourly = serde_json::from_str(hourly).map_err(err)?;
    let p: Params = serde_json::from_str(params).map_err(err)?;
    let c: Context = serde_json::from_str(ctx).map_err(err)?;
    let off: Vec<String> = disabled.split(',').map(str::trim).filter(|s| !s.is_empty()).map(String::from).collect();
    let b = blend_impl(&h, &p, &c, (now_ms / 1000.0).floor() as i64, &off);
    serde_json::to_string(&b).map_err(err)
}
