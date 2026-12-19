//! Make the pipeline's JSON safe to parse strictly, without letting one station's data fail the whole file.
//!
//! The pipeline writes the engine input with Python's `json` module, which reads an upstream `1e999` as infinity
//! and writes it back as the bare token `Infinity` (or `NaN`), and which reads arrays nested far deeper than
//! `serde_json`'s recursion limit. Either would fail the parse of the whole input, so every station would lose
//! its forecast because of one response.

use std::borrow::Cow;

/// Containers nested deeper than this are replaced by `null`. The engine reads nothing deeper than about 6
/// levels (input > stations > station > forecast > hourly > time), and `serde_json` refuses more than 128.
pub const MAX_DEPTH: usize = 32;

/// Index just past the string that starts at `i` (a `"`), or the end of the input if it never closes.
fn skip_string(b: &[u8], i: usize) -> usize {
    let mut j = i + 1;
    while j < b.len() {
        match b[j] {
            b'\\' => j += 2,
            b'"' => return j + 1,
            _ => j += 1,
        }
    }
    b.len()
}

/// Index just past the array or object that starts at `i`, or the end of the input if it never closes.
fn skip_container(b: &[u8], i: usize) -> usize {
    let mut depth = 0usize;
    let mut j = i;
    while j < b.len() {
        match b[j] {
            b'"' => {
                j = skip_string(b, j);
                continue;
            }
            b'[' | b'{' => depth += 1,
            b']' | b'}' => {
                depth -= 1;
                if depth == 0 {
                    return j + 1;
                }
            }
            _ => {}
        }
        j += 1;
    }
    b.len()
}

/// Replace, outside strings, the non-finite tokens `NaN`, `Infinity` and `-Infinity` and numbers too large for
/// an `f64` with `null`, and any array or object nested deeper than [`MAX_DEPTH`] with `null`. Everything else
/// is left byte for byte, so valid JSON within those limits comes back unchanged (and isn't copied).
pub fn sanitize_json(raw: &str) -> Cow<'_, str> {
    let b = raw.as_bytes();
    let mut out = String::new();
    let mut copied = 0; // bytes of `raw` already in `out`
    let replace = |out: &mut String, from: usize, to: usize, copied: &mut usize| {
        out.push_str(&raw[*copied..from]);
        out.push_str("null");
        *copied = to;
    };
    let mut depth = 0usize;
    let mut i = 0;
    while i < b.len() {
        match b[i] {
            b'"' => i = skip_string(b, i),
            b'[' | b'{' if depth >= MAX_DEPTH => {
                let end = skip_container(b, i);
                replace(&mut out, i, end, &mut copied);
                i = end;
            }
            b'[' | b'{' => {
                depth += 1;
                i += 1;
            }
            b']' | b'}' => {
                depth = depth.saturating_sub(1);
                i += 1;
            }
            _ => {
                let rest = &raw[i..];
                let token = ["NaN", "Infinity", "-Infinity"].into_iter().find(|t| rest.starts_with(t));
                if let Some(t) = token {
                    replace(&mut out, i, i + t.len(), &mut copied);
                    i += t.len();
                } else if b[i] == b'-' || b[i].is_ascii_digit() {
                    let len = rest
                        .bytes()
                        .take_while(|c| matches!(c, b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E'))
                        .count();
                    let num = &rest[..len];
                    let big = num.contains(['e', 'E']) || len > 300;
                    if big && num.parse::<f64>().is_ok_and(|x| !x.is_finite()) {
                        replace(&mut out, i, i + len, &mut copied);
                    }
                    i += len.max(1);
                } else {
                    i += 1;
                }
            }
        }
    }
    if copied == 0 {
        return Cow::Borrowed(raw);
    }
    out.push_str(&raw[copied..]);
    Cow::Owned(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn valid_json_is_unchanged() {
        let s = r#"{"a":[1,-2.5e3,null,"NaN Infinity [[["],"b":{"c":true}}"#;
        assert!(matches!(sanitize_json(s), Cow::Borrowed(_)));
    }

    #[test]
    fn non_finite_tokens_become_null() {
        let s = r#"{"p":[NaN,Infinity,-Infinity,1e999,-1e999,0.5],"s":"Infinity"}"#;
        assert_eq!(sanitize_json(s), r#"{"p":[null,null,null,null,null,0.5],"s":"Infinity"}"#);
        let v: serde_json::Value = serde_json::from_str(&sanitize_json(s)).unwrap();
        assert_eq!(v["p"][5], 0.5);
    }

    #[test]
    fn deep_nesting_is_cut_off() {
        let deep = format!(r#"{{"x":{}{}, "y":1}}"#, "[".repeat(500), "]".repeat(500));
        let v: serde_json::Value = serde_json::from_str(&sanitize_json(&deep)).unwrap();
        assert_eq!(v["y"], 1);
        // Strings with brackets and escaped quotes inside a cut-off subtree don't confuse the scan.
        let tricky = format!(r#"{{"x":{}"]\"[" {}, "y":2}}"#, "[".repeat(40), "]".repeat(40));
        let v: serde_json::Value = serde_json::from_str(&sanitize_json(&tricky)).unwrap();
        assert_eq!(v["y"], 2);
    }

    #[test]
    fn unterminated_input_does_not_panic() {
        for s in ["", "\"", "\"\\", "[[[", "-", "N", "{\"a\":Inf", &"[".repeat(100)] {
            let _ = sanitize_json(s);
        }
    }
}
