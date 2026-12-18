//! The CLI the GitHub Action runs.

mod common;

use std::process::Command;

fn bin() -> Command {
    Command::new(env!("CARGO_BIN_EXE_snow-engine"))
}

#[test]
fn models_prints_the_table() {
    let out = bin().arg("models").output().unwrap();
    assert!(out.status.success());
    let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    let ids: Vec<&str> = v.as_array().unwrap().iter().map(|m| m["id"].as_str().unwrap()).collect();
    assert_eq!(ids.len(), 8);
    assert!(ids.contains(&"ecmwf_aifs025_single") && ids.contains(&"ncep_rrfs_conus"));
}

#[test]
fn build_writes_index_and_details() {
    let dir = std::env::temp_dir().join(format!("snow-engine-cli-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let input = dir.join("in.json");
    std::fs::write(&input, common::build_input().to_string()).unwrap();
    let out =
        bin().args(["build", "--input", input.to_str().unwrap(), "--out", dir.to_str().unwrap()]).output().unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    let index: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join("forecast.json")).unwrap()).unwrap();
    assert_eq!(index["status"], "ok");
    assert!(index["attribution"].as_str().unwrap().contains("CC BY 4.0"));
    assert!(dir.join("forecast/490_ID.json").exists());
    assert!(dir.join("forecast/978_ID.json").exists());
    assert!(!dir.join("forecast/999_ID.json").exists());
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn bad_usage_fails_cleanly() {
    let out = bin().arg("nope").output().unwrap();
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("usage"));
    let out = bin().args(["build", "--input", "/nonexistent.json", "--out", "/tmp"]).output().unwrap();
    assert!(!out.status.success());
}
