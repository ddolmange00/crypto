//! TOML subset of the ablation arm files (ARCHITECTURE §5-6 "TOML float 금지 — 정수 + 단위 접미 또는
//! 10진 문자열"). Pure: takes text, no IO. Written when the registry lived in the kernel (no `toml`
//! dependency there); kept after the move so the float and escape refusals stay exactly the arm
//! file contract:
//!
//! - blank lines and `#` comments (outside strings);
//! - `[a]` / `[a.b]` table headers (bare keys `A-Za-z0-9_-`, dotted);
//! - `key = value` with a bare key; value = integer (`-?digits`, `_` between digits), basic string
//!   `"…"` without escapes, `true` / `false`.
//!
//! Anything else is refused with its line: floats (`0.35`, `1e3`, `inf`, `nan` unquoted),
//! arrays, inline tables, escapes, duplicate tables or keys, keys before the first table.
use std::collections::BTreeMap;

/// A parsed scalar.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub enum RawValue {
    Int(i64),
    Str(String),
    Bool(bool),
}

/// Why the text was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum TomlSubsetError {
    #[error("line {line}: float value `{text}` (TOML float is forbidden, ARCHITECTURE §5-6)")]
    Float { line: usize, text: String },
    #[error("line {line}: `{text}` is outside the ablation TOML subset")]
    Syntax { line: usize, text: String },
    #[error("line {line}: duplicate `{key}`")]
    Duplicate { line: usize, key: String },
    #[error("line {line}: key outside a table")]
    KeyOutsideTable { line: usize },
}

/// `table path → key → value`, both in byte order.
pub type Tables = BTreeMap<String, BTreeMap<String, RawValue>>;

fn is_bare_key(text: &str) -> bool {
    !text.is_empty()
        && text
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
}

/// Drops a `#` comment that is not inside a string.
fn strip_comment(line: &str) -> &str {
    let mut in_string = false;
    for (index, byte) in line.bytes().enumerate() {
        match byte {
            b'"' => in_string = !in_string,
            b'#' if !in_string => return &line[..index],
            _ => {}
        }
    }
    line
}

fn read_int(text: &str) -> Option<i64> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let clean = !digits.is_empty()
        && digits
            .bytes()
            .all(|byte| byte.is_ascii_digit() || byte == b'_')
        && !digits.starts_with('_')
        && !digits.ends_with('_')
        && !digits.contains("__");
    if !clean {
        return None;
    }
    text.replace('_', "").parse().ok()
}

fn looks_like_float(text: &str) -> bool {
    let body = text.trim_start_matches(['+', '-']);
    matches!(body, "inf" | "nan")
        || (body.bytes().any(|byte| byte.is_ascii_digit())
            && body.bytes().all(|byte| {
                byte.is_ascii_digit() || matches!(byte, b'.' | b'e' | b'E' | b'_' | b'+' | b'-')
            })
            && body.bytes().any(|byte| matches!(byte, b'.' | b'e' | b'E')))
}

fn read_value(line: usize, text: &str) -> Result<RawValue, TomlSubsetError> {
    let syntax = || TomlSubsetError::Syntax {
        line,
        text: text.to_string(),
    };
    if let Some(inner) = text.strip_prefix('"') {
        let body = inner.strip_suffix('"').ok_or_else(syntax)?;
        if body.contains(['"', '\\']) {
            return Err(syntax());
        }
        return Ok(RawValue::Str(body.to_string()));
    }
    match text {
        "true" => return Ok(RawValue::Bool(true)),
        "false" => return Ok(RawValue::Bool(false)),
        _ => {}
    }
    if let Some(value) = read_int(text) {
        return Ok(RawValue::Int(value));
    }
    if looks_like_float(text) {
        return Err(TomlSubsetError::Float {
            line,
            text: text.to_string(),
        });
    }
    Err(syntax())
}

fn read_header(line: usize, content: &str) -> Result<String, TomlSubsetError> {
    let syntax = || TomlSubsetError::Syntax {
        line,
        text: content.to_string(),
    };
    let name = content
        .strip_prefix('[')
        .and_then(|rest| rest.strip_suffix(']'))
        .ok_or_else(syntax)?
        .trim();
    if name.starts_with('[') || !name.split('.').all(is_bare_key) {
        return Err(syntax());
    }
    Ok(name.to_string())
}

/// Parses `text` (module grammar).
pub fn parse_tables(text: &str) -> Result<Tables, TomlSubsetError> {
    let mut tables = Tables::new();
    let mut current: Option<String> = None;
    for (index, raw) in text.lines().enumerate() {
        let line = index + 1;
        let content = strip_comment(raw).trim();
        if content.is_empty() {
            continue;
        }
        if content.starts_with('[') {
            let name = read_header(line, content)?;
            if tables.insert(name.clone(), BTreeMap::new()).is_some() {
                return Err(TomlSubsetError::Duplicate { line, key: name });
            }
            current = Some(name);
            continue;
        }
        let (key, value) = content
            .split_once('=')
            .map(|(key, value)| (key.trim(), value.trim()))
            .filter(|(key, _)| is_bare_key(key))
            .ok_or_else(|| TomlSubsetError::Syntax {
                line,
                text: content.to_string(),
            })?;
        let value = read_value(line, value)?;
        let table = current
            .as_ref()
            .and_then(|name| tables.get_mut(name))
            .ok_or(TomlSubsetError::KeyOutsideTable { line })?;
        if table.insert(key.to_string(), value).is_some() {
            return Err(TomlSubsetError::Duplicate {
                line,
                key: key.to_string(),
            });
        }
    }
    Ok(tables)
}
