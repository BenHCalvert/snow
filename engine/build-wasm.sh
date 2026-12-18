#!/bin/sh
# Build the engine for the browser into web/public/engine/.
# Needs: rustup target add wasm32-unknown-unknown, and wasm-bindgen-cli at the version in Cargo.lock
# (cargo install wasm-bindgen-cli --version <x.y.z>).
set -eu
cd "$(dirname "$0")"
cargo build --release --locked --lib --target wasm32-unknown-unknown --features wasm
wasm-bindgen --target web --no-typescript --out-dir ../web/public/engine \
  target/wasm32-unknown-unknown/release/snow_engine.wasm
ls -l ../web/public/engine
