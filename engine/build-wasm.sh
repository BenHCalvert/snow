#!/bin/sh
# Build the engine for the browser into web/public/engine/.
# Needs: rustup target add wasm32-unknown-unknown, and wasm-bindgen-cli at the version in Cargo.lock
# (cargo install wasm-bindgen-cli --version <x.y.z>).
set -eu
cd "$(dirname "$0")"
cargo build --release --locked --lib --target wasm32-unknown-unknown --features wasm
# Drop the debug name and producers sections: about 44% of the raw file (perf budget P8, <= 400 KB raw).
# A WASM panic then shows no Rust function names in the console trace.
wasm-bindgen --target web --no-typescript --remove-name-section --remove-producers-section \
  --out-dir ../web/public/engine target/wasm32-unknown-unknown/release/snow_engine.wasm
ls -l ../web/public/engine
