//! `mmr_table.v1` — versioned static MMR config (STRATEGY §5 SC-CORE 「청산 실행 가능성」 표 MMR 행 ·
//! §8 RISK-00 3 · §12 PARAM-00 `mmr_table.v1` · §21-3 "v3 MMR 모형"; PLAN I29 C60-05). The runtime
//! reads `config/v3/mmr_table.v1.toml` and passes the text to [`parse_mmr_table`]; this module does no
//! IO. The table is a model (provenance C_MODELLED, leverageBracket is a SIGNED endpoint and is never
//! queried), single tier, `cum` per symbol, plus `venue.max_notional_usdt`: a combined symbol notional
//! above it has an unknown tier and is denied (`crate::feasibility`).
//!
//! Accepted text (a strict TOML subset, anything else is an error):
//! ```text
//! # comment
//! version = "mmr_table.v1"
//! provenance = "C_MODELLED"          # A_DIRECT | B_RECONSTRUCTED | C_MODELLED | D_ESTIMATED
//! max_notional_usdt = 1000000        # decimal, USDT
//! [symbols.BTC]                      # exactly the five core symbols, once each
//! mmr = 0.004                        # decimal rate, 0 <= mmr < 1
//! cum_usdt = 0                       # decimal USDT, >= 0
//! ```
//! Decimals are parsed from the text exactly (never through a float, ARCHITECTURE §5-2 "원천 문자열").
//! Unknown, duplicate or missing keys and sections are errors (a typo must not fall back to a default).
use std::collections::BTreeMap;

use crypto_domain::envelope::Provenance;
use crypto_domain::instrument::InstrumentSpec;
use crypto_domain::num::convert::parse_decimal_e8;
use crypto_domain::num::{E8, Money, NumError, Rate};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};

/// One symbol's single-tier maintenance terms: `MM = Notional × mmr − cum`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MmrRow {
    pub mmr: Rate,
    pub cum: Money,
}

/// Parsed `mmr_table.v1`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MmrTable {
    pub version: String,
    pub provenance: Provenance,
    /// `venue.max_notional_usdt` (Money e16).
    pub max_notional: Money,
    pub rows: BTreeMap<Symbol, MmrRow>,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum MmrTableError {
    #[error("line {line}: {reason}")]
    Syntax { line: usize, reason: &'static str },
    #[error("line {line}: unknown key `{key}`")]
    UnknownKey { line: usize, key: String },
    #[error("line {line}: duplicate `{key}`")]
    Duplicate { line: usize, key: String },
    #[error("line {line}: `{key}`: {source}")]
    Value {
        line: usize,
        key: String,
        source: NumError,
    },
    #[error("line {line}: `{key}` out of range ({rule})")]
    OutOfRange {
        line: usize,
        key: String,
        rule: &'static str,
    },
    #[error("line {line}: section `{name}` is not `symbols.<core symbol>`")]
    Section { line: usize, name: String },
    #[error("missing `{0}`")]
    Missing(String),
    #[error("InstrumentSpec for {symbol:?} does not match {version}: {field}")]
    SpecMismatch {
        symbol: Symbol,
        version: String,
        field: &'static str,
    },
}

#[derive(Default)]
struct TopKeys {
    version: Option<String>,
    provenance: Option<Provenance>,
    max_notional: Option<Money>,
}

#[derive(Default)]
struct SymbolKeys {
    mmr: Option<Rate>,
    cum: Option<Money>,
}

/// Drops a `#` comment outside a quoted string.
fn strip_comment(line: &str) -> &str {
    let mut in_quote = false;
    for (index, ch) in line.char_indices() {
        match ch {
            '"' => in_quote = !in_quote,
            '#' if !in_quote => return &line[..index],
            _ => {}
        }
    }
    line
}

enum Value<'a> {
    Text(&'a str),
    Bare(&'a str),
}

fn split_pair(line: usize, text: &str) -> Result<(&str, Value<'_>), MmrTableError> {
    let (key, value) = text.split_once('=').ok_or(MmrTableError::Syntax {
        line,
        reason: "expected `key = value`",
    })?;
    let (key, value) = (key.trim(), value.trim());
    let bare_key = !key.is_empty()
        && key
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || ch == '_');
    if !bare_key {
        return Err(MmrTableError::Syntax {
            line,
            reason: "key must be a bare key",
        });
    }
    if let Some(rest) = value.strip_prefix('"') {
        let inner = rest.strip_suffix('"').ok_or(MmrTableError::Syntax {
            line,
            reason: "unterminated string",
        })?;
        if inner.contains(['"', '\\']) {
            return Err(MmrTableError::Syntax {
                line,
                reason: "escapes are not accepted",
            });
        }
        return Ok((key, Value::Text(inner)));
    }
    if value.is_empty() {
        return Err(MmrTableError::Syntax {
            line,
            reason: "empty value",
        });
    }
    Ok((key, Value::Bare(value)))
}

fn read_text<'a>(line: usize, key: &str, value: Value<'a>) -> Result<&'a str, MmrTableError> {
    let Value::Text(text) = value else {
        return Err(MmrTableError::Syntax {
            line,
            reason: "expected a quoted string",
        });
    };
    if text.is_empty() {
        return Err(MmrTableError::OutOfRange {
            line,
            key: key.to_string(),
            rule: "non-empty",
        });
    }
    Ok(text)
}

fn read_decimal_e8(line: usize, key: &str, value: Value<'_>) -> Result<i128, MmrTableError> {
    let Value::Bare(text) = value else {
        return Err(MmrTableError::Syntax {
            line,
            reason: "expected a bare decimal",
        });
    };
    parse_decimal_e8(text).map_err(|source| MmrTableError::Value {
        line,
        key: key.to_string(),
        source,
    })
}

fn read_usdt(line: usize, key: &str, value: Value<'_>) -> Result<Money, MmrTableError> {
    let e8 = read_decimal_e8(line, key, value)?;
    e8.checked_mul(i128::from(E8))
        .map(Money)
        .ok_or_else(|| MmrTableError::Value {
            line,
            key: key.to_string(),
            source: NumError::Overflow {
                op: "USDT → Money"
            },
        })
}

fn read_provenance(line: usize, text: &str) -> Result<Provenance, MmrTableError> {
    match text {
        "A_DIRECT" => Ok(Provenance::ADirect),
        "B_RECONSTRUCTED" => Ok(Provenance::BReconstructed),
        "C_MODELLED" => Ok(Provenance::CModelled),
        "D_ESTIMATED" => Ok(Provenance::DEstimated),
        _ => Err(MmrTableError::OutOfRange {
            line,
            key: "provenance".to_string(),
            rule: "one of A_DIRECT, B_RECONSTRUCTED, C_MODELLED, D_ESTIMATED",
        }),
    }
}

fn set_once<T>(
    slot: &mut Option<T>,
    value: T,
    line: usize,
    key: &str,
) -> Result<(), MmrTableError> {
    if slot.is_some() {
        return Err(MmrTableError::Duplicate {
            line,
            key: key.to_string(),
        });
    }
    *slot = Some(value);
    Ok(())
}

fn apply_top_key(
    top: &mut TopKeys,
    line: usize,
    key: &str,
    value: Value<'_>,
) -> Result<(), MmrTableError> {
    match key {
        "version" => {
            let text = read_text(line, key, value)?.to_string();
            set_once(&mut top.version, text, line, key)
        }
        "provenance" => {
            let provenance = read_provenance(line, read_text(line, key, value)?)?;
            set_once(&mut top.provenance, provenance, line, key)
        }
        "max_notional_usdt" => {
            let money = read_usdt(line, key, value)?;
            if money.0 <= 0 {
                return Err(MmrTableError::OutOfRange {
                    line,
                    key: key.to_string(),
                    rule: "> 0",
                });
            }
            set_once(&mut top.max_notional, money, line, key)
        }
        _ => Err(MmrTableError::UnknownKey {
            line,
            key: key.to_string(),
        }),
    }
}

fn apply_symbol_key(
    keys: &mut SymbolKeys,
    line: usize,
    key: &str,
    value: Value<'_>,
) -> Result<(), MmrTableError> {
    match key {
        "mmr" => {
            let e8 = read_decimal_e8(line, key, value)?;
            if !(0..i128::from(E8)).contains(&e8) {
                return Err(MmrTableError::OutOfRange {
                    line,
                    key: key.to_string(),
                    rule: "0 <= mmr < 1",
                });
            }
            let rate = Rate(i64::try_from(e8).map_err(|_| MmrTableError::Value {
                line,
                key: key.to_string(),
                source: NumError::OutOfRange { target: "Rate" },
            })?);
            set_once(&mut keys.mmr, rate, line, key)
        }
        "cum_usdt" => {
            let money = read_usdt(line, key, value)?;
            if money.0 < 0 {
                return Err(MmrTableError::OutOfRange {
                    line,
                    key: key.to_string(),
                    rule: ">= 0",
                });
            }
            set_once(&mut keys.cum, money, line, key)
        }
        _ => Err(MmrTableError::UnknownKey {
            line,
            key: key.to_string(),
        }),
    }
}

fn read_section(line: usize, text: &str) -> Result<Symbol, MmrTableError> {
    let section_error = || MmrTableError::Section {
        line,
        name: text.to_string(),
    };
    let name = text
        .strip_prefix('[')
        .and_then(|rest| rest.strip_suffix(']'))
        .ok_or_else(section_error)?
        .trim();
    let code = name.strip_prefix("symbols.").ok_or_else(section_error)?;
    Symbol::parse(code).map_err(|_| section_error())
}

fn build_table(
    top: TopKeys,
    sections: BTreeMap<Symbol, SymbolKeys>,
) -> Result<MmrTable, MmrTableError> {
    let missing = |name: &str| MmrTableError::Missing(name.to_string());
    let mut rows = BTreeMap::new();
    for symbol in CORE_SYMBOLS {
        let keys = sections
            .get(&symbol)
            .ok_or_else(|| missing(&format!("[symbols.{}]", symbol.code())))?;
        let row = MmrRow {
            mmr: keys
                .mmr
                .ok_or_else(|| missing(&format!("symbols.{}.mmr", symbol.code())))?,
            cum: keys
                .cum
                .ok_or_else(|| missing(&format!("symbols.{}.cum_usdt", symbol.code())))?,
        };
        rows.insert(symbol, row);
    }
    Ok(MmrTable {
        version: top.version.ok_or_else(|| missing("version"))?,
        provenance: top.provenance.ok_or_else(|| missing("provenance"))?,
        max_notional: top
            .max_notional
            .ok_or_else(|| missing("max_notional_usdt"))?,
        rows,
    })
}

/// Parses the `mmr_table.v1` text (module doc grammar).
pub fn parse_mmr_table(text: &str) -> Result<MmrTable, MmrTableError> {
    let mut top = TopKeys::default();
    let mut sections: BTreeMap<Symbol, SymbolKeys> = BTreeMap::new();
    let mut current: Option<Symbol> = None;
    for (index, raw) in text.lines().enumerate() {
        let line = index + 1;
        let content = strip_comment(raw).trim();
        if content.is_empty() {
            continue;
        }
        if content.starts_with('[') {
            let symbol = read_section(line, content)?;
            if sections.insert(symbol, SymbolKeys::default()).is_some() {
                return Err(MmrTableError::Duplicate {
                    line,
                    key: format!("[symbols.{}]", symbol.code()),
                });
            }
            current = Some(symbol);
            continue;
        }
        let (key, value) = split_pair(line, content)?;
        match current.and_then(|symbol| sections.get_mut(&symbol)) {
            Some(keys) => apply_symbol_key(keys, line, key, value)?,
            None => apply_top_key(&mut top, line, key, value)?,
        }
    }
    build_table(top, sections)
}

impl MmrTable {
    pub fn row(&self, symbol: Symbol) -> Result<MmrRow, MmrTableError> {
        self.rows
            .get(&symbol)
            .copied()
            .ok_or_else(|| MmrTableError::Missing(format!("symbols.{}", symbol.code())))
    }

    /// The spec carries this table's version and the same mmr / cum (one MMR source).
    pub fn validate_spec(&self, spec: &InstrumentSpec) -> Result<(), MmrTableError> {
        let mismatch = |field| MmrTableError::SpecMismatch {
            symbol: spec.symbol,
            version: self.version.clone(),
            field,
        };
        if spec.mmr_table_version != self.version {
            return Err(mismatch("mmr_table_version"));
        }
        let row = self.row(spec.symbol)?;
        if spec.mmr != row.mmr {
            return Err(mismatch("mmr"));
        }
        if spec.mmr_cum != row.cum {
            return Err(mismatch("mmr_cum"));
        }
        Ok(())
    }
}
