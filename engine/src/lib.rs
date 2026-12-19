//! # snow-engine
//!
//! A multi-model snow forecast that grades itself. For each SNOTEL station it:
//!
//! 1. reads hourly precipitation and temperature from eight weather models ([`hourly`]),
//! 2. turns precipitation into snow with a temperature-based snow ratio ([`slr`]) and sums local days ([`daily`]),
//! 3. grades each model's past forecasts against what the station's gauge measured ([`obs`], [`verify`]),
//! 4. weights models by recent error, shrunk toward lead-time priors when the record is short ([`weights`]),
//! 5. blends them into a daily forecast with a range and a ski-quality call ([`blend`], [`calls`]),
//! 6. checks, out of sample, whether the blend beats the best single model ([`eval`]).
//!
//! The same code runs natively in the scheduled GitHub Action (the `snow-engine` CLI, [`publish`]) and in the
//! browser as WebAssembly (`wasm` feature), where it re-blends the latest model run with the published weights.

pub mod blend;
pub mod calls;
pub mod daily;
pub mod eval;
pub mod hourly;
pub mod input;
pub mod model;
pub mod obs;
pub mod publish;
pub mod slr;
pub mod time;
pub mod verify;
pub mod weights;

#[cfg(feature = "wasm")]
pub mod wasm;
