//! Context layer ④ (PLAN I38-d C90-20): the durable §19 classification outbox, loaded once per run and read PIT at
//! every step through `crypto_scenario::text_ctx` and `crypto_campaign::promotion::llm_fallback`.
//!
//! **Outbox** (`<data root>/exchange_v3/semantic/outbox/<YYYY-MM>.jsonl`, [`outbox_dir`]; ARCHITECTURE §3 row n,
//! §4-1 "LLM 분류": `python -m crypto_semantic classify` appends one line per classified text event, never
//! rewritten). Each line is `{ schema, instrument_ids: [String], envelope: ClassificationEnvelopeV1 }` —
//! `instrument_ids` is the classifier's input
//! manifest (§19 입력), carried beside the envelope because a `FALLBACK` envelope's `classification` is `null` (no
//! `affected` list to fall back on, `ClassificationEnvelopeV1` contract). Deserializing each envelope into the
//! domain's validated contract re-checks the schema and closed enums (`deny_unknown_fields`, `EventClassificationV1`'s
//! own validating `Deserialize`) and the loader itself re-checks `classification.affected ⊆ instrument_ids`
//! (`EventClassificationV1Fields.affected` module doc "checked by the runtime against the input manifest") — a
//! classification naming a symbol outside its own input manifest refuses the row (never a hallucinated `affected`).
//! Re-checking `evidence_quotes` against the original article text is the classifier's job at write time (§19
//! 검증), the runtime never re-reads the source article.
//!
//! **PIT.** A row is read once its envelope's `available_at` (§19: the classification's completion instant) is
//! `≤` the run window's end (never a future row, I1); rows are sorted by `available_at`. A `VALID` envelope is the
//! active classification of its `affected` symbols over `[available_at, expires_at)` ([`TextContext::read_active`],
//! card evidence `EVENT_IMPACT`, `crypto_scenario::text_ctx`). A `FALLBACK` envelope holds SCOUT and new cards of its
//! input `instrument_ids` ∩ CORE for `llm.fallback_block_s` from `available_at`
//! ([`TextContext::is_fallback_held`], `crypto_campaign::promotion::llm_fallback`,
//! `crypto_scenario::tags::SymbolCapabilities.text_fallback`), independent of its own `expires_at`.
//!
//! **Historical coverage.** Text collection is forward-only (PLAN I38-d): a run whose window predates collection, or
//! any run before the outbox directory exists, reads no rows — TEXT capability MISSING, never a laundered NEUTRAL (I13).
//! Unlike the macro calendar ([`super::macro_ctx`]) a missing outbox is not a boot failure: STATE-05 requires the
//! D-30 calendar before any run because event windows are canon core, but TEXT classification is an optional
//! context layer with no history before this PLAN slice.
use std::path::{Path, PathBuf};

use crypto_campaign::promotion::{
    FallbackHold, FallbackOutcome, LlmFallbackPolicy, evaluate_llm_fallback, is_new_risk_held,
    read_core_symbol,
};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::semantic::{
    ClassificationEnvelopeV1, ClassificationEnvelopeV1Fields, ValidationStatus,
};
use crypto_domain::symbol::Symbol;
use crypto_scenario::book::TextFeed;
use serde::Deserialize;

use super::ContextSwitches;
use crate::replay::ReplayError;

/// Outbox directory relative to the data root (ARCHITECTURE §3 row n, `config/v3/storage_policy.toml` store `n`).
pub const OUTBOX_RELATIVE: &str = "exchange_v3/semantic/outbox";
/// Suffix of a month file (`<YYYY-MM>.jsonl`).
pub const MONTH_SUFFIX: &str = ".jsonl";
pub const OUTBOX_SCHEMA: &str = "crypto.v3.classification_outbox.v1";
/// Tag of the digest of the outbox rows a run reads (fingerprint).
pub const ARTIFACT_TAG: &str = "crypto.v3.TextArtifact.v1";

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct OutboxRowDoc {
    schema: String,
    instrument_ids: Vec<String>,
    envelope: ClassificationEnvelopeV1Fields,
}

/// The outbox directory of a lake rooted at `lake_root` (`<data root>/lake` -> `<data root>/exchange_v3/semantic/
/// outbox`, module doc).
pub fn outbox_dir(lake_root: &Path) -> PathBuf {
    lake_root
        .parent()
        .unwrap_or(lake_root)
        .join(OUTBOX_RELATIVE)
}

/// One outbox row as the loader keeps it.
#[derive(Debug, Clone, PartialEq, Eq)]
struct TextRow {
    instrument_ids: Vec<String>,
    envelope: ClassificationEnvelopeV1,
}

/// The loaded outbox (module doc).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadedText {
    rows: Vec<TextRow>,
    holds: Vec<FallbackHold>,
    digest: Digest32,
}

/// TEXT inputs of one run (module doc); `None` = switched off.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct TextContext {
    loaded: Option<LoadedText>,
}

/// No TEXT inputs (synthetic kernels, runs with the switch off).
pub static EMPTY_TEXT: TextContext = TextContext { loaded: None };

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Manifest {
        rule: "text context",
        detail: detail.to_string(),
    }
}

fn read_artifact(path: &Path) -> Result<String, ReplayError> {
    std::fs::read_to_string(path).map_err(|source| ReplayError::Io {
        path: path.to_path_buf(),
        source,
    })
}

/// The month files of `dir`, sorted by name (`None` = no outbox yet).
fn list_month_files(dir: &Path) -> Result<Option<Vec<PathBuf>>, ReplayError> {
    if !dir.is_dir() {
        return Ok(None);
    }
    let io = |source| ReplayError::Io {
        path: dir.to_path_buf(),
        source,
    };
    let mut files = Vec::new();
    for entry in std::fs::read_dir(dir).map_err(io)? {
        let path = entry.map_err(io)?.path();
        if path.is_file()
            && path
                .file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.ends_with(MONTH_SUFFIX))
        {
            files.push(path);
        }
    }
    files.sort();
    Ok(Some(files))
}

/// Whole rows (input manifest + the full envelope, classification body included): two outboxes that differ in any
/// value a run can read never share a fingerprint.
fn compute_digest(rows: &[TextRow]) -> Result<Digest32, ReplayError> {
    let entries: Vec<(&[String], &ClassificationEnvelopeV1)> = rows
        .iter()
        .map(|row| (row.instrument_ids.as_slice(), &row.envelope))
        .collect();
    Ok(canonical_digest(ARTIFACT_TAG, &("text", entries))?)
}

fn read_row(line: &str, at: &str) -> Result<TextRow, ReplayError> {
    let row: OutboxRowDoc =
        serde_json::from_str(line).map_err(|error| refuse(format!("{at}: {error}")))?;
    if row.schema != OUTBOX_SCHEMA {
        return Err(refuse(format!("{at}: outbox schema {:?}", row.schema)));
    }
    let envelope: ClassificationEnvelopeV1 = row
        .envelope
        .try_into()
        .map_err(|error| refuse(format!("{at}: {error}")))?;
    if let Some(classification) = envelope.classification.as_ref()
        && !classification
            .affected
            .iter()
            .all(|id| row.instrument_ids.iter().any(|input_id| input_id == id))
    {
        return Err(refuse(format!(
            "{at}: affected {:?} is not a subset of the input instrument_ids {:?}",
            classification.affected, row.instrument_ids
        )));
    }
    Ok(TextRow {
        instrument_ids: row.instrument_ids,
        envelope,
    })
}

fn load_outbox(dir: &Path, window_end: i64) -> Result<LoadedText, ReplayError> {
    let mut rows = Vec::new();
    for path in list_month_files(dir)?.unwrap_or_default() {
        let text = read_artifact(&path)?;
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .unwrap_or("?");
        for (index, line) in text.lines().enumerate() {
            if line.trim().is_empty() {
                continue;
            }
            let row = read_row(line, &format!("{name}:{}", index + 1))?;
            if row.envelope.available_at.0 <= window_end {
                rows.push(row);
            }
        }
    }
    rows.sort_by_key(|row| row.envelope.available_at);
    let policy = LlmFallbackPolicy::v3_initial();
    let mut holds = Vec::new();
    for row in &rows {
        let outcome = evaluate_llm_fallback(&row.envelope, &row.instrument_ids, &policy)
            .map_err(|error| refuse(format!("fallback hold: {error}")))?;
        if let Some(FallbackOutcome::Hold(hold)) = outcome {
            holds.push(hold);
        }
    }
    let digest = compute_digest(&rows)?;
    Ok(LoadedText {
        rows,
        holds,
        digest,
    })
}

impl TextContext {
    /// The TEXT inputs `switches` read for the run window ending at `window_end` from `outbox_dir`
    /// ([`outbox_dir`] of the run's lake root; module doc).
    pub fn load(
        outbox_dir: &Path,
        switches: ContextSwitches,
        window_end: i64,
    ) -> Result<TextContext, ReplayError> {
        Ok(TextContext {
            loaded: switches
                .text_layer
                .then(|| load_outbox(outbox_dir, window_end))
                .transpose()?,
        })
    }

    /// The active `VALID` classification of `symbol` at `at` (module doc): the symbol must be in the
    /// classification's own `affected` list (the classifier may narrow its input manifest; a FALLBACK row's hold
    /// uses the manifest instead). `None` = off, no row affects this
    /// symbol, or the newest applicable envelope is FALLBACK (a FALLBACK envelope never yields an evidence item —
    /// `is_fallback_held` covers it instead).
    pub fn read_active(&self, symbol: Symbol, at: Ts) -> Option<TextFeed<'_>> {
        let loaded = self.loaded.as_ref()?;
        loaded
            .rows
            .iter()
            .rev()
            .find(|row| {
                row.envelope.validation_status == ValidationStatus::Valid
                    && row.envelope.available_at <= at
                    && at < row.envelope.expires_at
                    && row
                        .envelope
                        .classification
                        .as_ref()
                        .is_some_and(|classification| {
                            classification
                                .affected
                                .iter()
                                .filter_map(|id| read_core_symbol(id))
                                .any(|core| core == symbol)
                        })
            })
            .and_then(|row| {
                row.envelope
                    .classification
                    .as_ref()
                    .map(|classification| TextFeed {
                        classification,
                        available_at: row.envelope.available_at,
                    })
            })
    }

    /// `symbol` is held by a FALLBACK envelope at `at` (module doc; `SymbolCapabilities.text_fallback`, T106).
    pub fn is_fallback_held(&self, symbol: Symbol, at: Ts) -> bool {
        self.loaded
            .as_ref()
            .is_some_and(|loaded| is_new_risk_held(&loaded.holds, symbol, at))
    }

    /// Fingerprint section: a digest of the rows a run reads and the fallback-block policy (`# unverified
    /// initial`, SAF-15) — `None` with the switch off.
    pub fn identity(&self) -> Option<String> {
        self.loaded.as_ref().map(|loaded| loaded.digest.to_hex())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    type TestResult = Result<(), Box<dyn std::error::Error>>;

    /// Writes `rows` (one JSON object each, any layout) as the month file `2026-09.jsonl` of `dir`.
    fn write_outbox(dir: &Path, rows: &[String]) -> Result<(), Box<dyn std::error::Error>> {
        std::fs::create_dir_all(dir)?;
        let mut body = String::new();
        for row in rows {
            let value: serde_json::Value = serde_json::from_str(row)?;
            body.push_str(&serde_json::to_string(&value)?);
            body.push('\n');
        }
        std::fs::write(dir.join(format!("2026-09{MONTH_SUFFIX}")), body)?;
        Ok(())
    }

    fn valid_row(available_at: i64, expires_at: i64) -> String {
        format!(
            r#"{{
                "schema": "{OUTBOX_SCHEMA}",
                "instrument_ids": ["BTC"],
                "envelope": {{
                    "classification": {{
                        "evidence_quotes": [],
                        "reasoning": "",
                        "event_kind": "REGULATORY",
                        "direction": "POSITIVE",
                        "magnitude": 2,
                        "risk": "MEDIUM",
                        "horizon": "DAYS",
                        "affected": ["BTC"],
                        "confidence": 90000000,
                        "policy_tone": "NOT_STATED"
                    }},
                    "validation_status": "VALID",
                    "fallback_reason": null,
                    "model": "laya:multilingual",
                    "prompt_version": "v1",
                    "input_hash": "{}",
                    "generated_at": {available_at},
                    "available_at": {available_at},
                    "expires_at": {expires_at}
                }}
            }}"#,
            "0".repeat(64)
        )
    }

    fn fallback_row(available_at: i64) -> String {
        format!(
            r#"{{
                "schema": "{OUTBOX_SCHEMA}",
                "instrument_ids": ["BTC"],
                "envelope": {{
                    "classification": null,
                    "validation_status": "FALLBACK",
                    "fallback_reason": "TIMEOUT",
                    "model": "laya:multilingual",
                    "prompt_version": "v1",
                    "input_hash": "{}",
                    "generated_at": {available_at},
                    "available_at": {available_at},
                    "expires_at": {available_at}
                }}
            }}"#,
            "1".repeat(64)
        )
    }

    #[test]
    fn missing_outbox_is_empty_not_a_boot_failure() -> TestResult {
        let dir = TempDir::new()?;
        let ctx = TextContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000_000_000)?;
        assert_eq!(ctx.read_active(Symbol::BTC, Ts(0)), None);
        assert!(!ctx.is_fallback_held(Symbol::BTC, Ts(0)));
        assert_eq!(ctx.identity(), Some(compute_digest(&[])?.to_hex()));
        Ok(())
    }

    #[test]
    fn switch_off_reads_nothing() -> TestResult {
        let dir = TempDir::new()?;
        write_outbox(dir.path(), &[valid_row(0, 100)])?;
        let mut switches = ContextSwitches::V3_INITIAL;
        switches.text_layer = false;
        let ctx = TextContext::load(dir.path(), switches, 1_000)?;
        assert_eq!(ctx.identity(), None);
        assert_eq!(ctx.read_active(Symbol::BTC, Ts(50)), None);
        Ok(())
    }

    #[test]
    fn a_valid_row_is_active_over_available_at_expires_at_and_only_for_its_symbol() -> TestResult {
        let dir = TempDir::new()?;
        write_outbox(dir.path(), &[valid_row(100, 200)])?;
        let ctx = TextContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert_eq!(ctx.read_active(Symbol::BTC, Ts(99)), None);
        assert!(ctx.read_active(Symbol::BTC, Ts(100)).is_some());
        assert!(ctx.read_active(Symbol::BTC, Ts(199)).is_some());
        assert_eq!(ctx.read_active(Symbol::BTC, Ts(200)), None);
        assert_eq!(ctx.read_active(Symbol::ETH, Ts(150)), None);
        Ok(())
    }

    #[test]
    fn a_fallback_row_holds_new_risk_and_gives_no_evidence_item() -> TestResult {
        let dir = TempDir::new()?;
        write_outbox(dir.path(), &[fallback_row(100)])?;
        let ctx = TextContext::load(dir.path(), ContextSwitches::V3_INITIAL, 10_000)?;
        assert_eq!(ctx.read_active(Symbol::BTC, Ts(150)), None);
        assert!(!ctx.is_fallback_held(Symbol::BTC, Ts(99)));
        assert!(ctx.is_fallback_held(Symbol::BTC, Ts(100)));
        assert!(ctx.is_fallback_held(
            Symbol::BTC,
            Ts(100 + LlmFallbackPolicy::v3_initial().block.0 - 1)
        ));
        assert!(!ctx.is_fallback_held(
            Symbol::BTC,
            Ts(100 + LlmFallbackPolicy::v3_initial().block.0)
        ));
        Ok(())
    }

    #[test]
    fn affected_outside_the_input_instrument_ids_is_refused() -> TestResult {
        let dir = TempDir::new()?;
        let row = valid_row(100, 200).replace(r#""affected": ["BTC"]"#, r#""affected": ["ETH"]"#);
        write_outbox(dir.path(), &[row])?;
        let result = TextContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000);
        assert!(result.is_err(), "ETH is not in instrument_ids [\"BTC\"]");
        Ok(())
    }

    #[test]
    fn a_valid_row_is_active_only_for_its_affected_symbols_not_the_whole_manifest() -> TestResult {
        let dir = TempDir::new()?;
        let row = valid_row(100, 200).replace(
            r#""instrument_ids": ["BTC"]"#,
            r#""instrument_ids": ["BTC", "ETH"]"#,
        );
        write_outbox(dir.path(), &[row])?;
        let ctx = TextContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert!(ctx.read_active(Symbol::BTC, Ts(150)).is_some());
        assert_eq!(
            ctx.read_active(Symbol::ETH, Ts(150)),
            None,
            "ETH is in the manifest but not affected"
        );
        Ok(())
    }

    /// A real `python -m crypto_semantic classify` output (PLAN I38-d, 2026-09-28 live evaluation run against
    /// Ollaya `laya:multilingual` and Ollama `gemma4:12b`, headlines only, no summary): six rows, two escalated
    /// to Ollama with real `evidence_quotes` copied verbatim from the headline. Frozen verbatim (not regenerated)
    /// so this test never calls a live model; it only proves the Rust loader accepts the real Python writer's
    /// byte-for-byte output.
    /// 2026-09-29: the six rows were moved verbatim (envelopes and manifests unchanged) from the old single-JSON
    /// outbox into this month-file layout (ARCHITECTURE §3 row n), one line each with the row `schema`.
    const REAL_CRYPTO_SEMANTIC_OUTPUT: &str = include_str!("text_ctx_fixture_real_output.jsonl");

    #[test]
    fn a_real_crypto_semantic_output_file_loads_and_reads_correctly() -> TestResult {
        let dir = TempDir::new()?;
        std::fs::write(
            dir.path().join(format!("2026-09{MONTH_SUFFIX}")),
            REAL_CRYPTO_SEMANTIC_OUTPUT,
        )?;
        let ctx = TextContext::load(
            dir.path(),
            ContextSwitches::V3_INITIAL,
            1_790_700_000_000_000,
        )?;
        // Every row is VALID, so no fallback hold and every row is readable as an EVENT_IMPACT feed.
        assert!(!ctx.is_fallback_held(Symbol::BTC, Ts(1_790_566_690_587_721)));
        let feed = ctx
            .read_active(Symbol::BTC, Ts(1_790_566_695_149_120))
            .ok_or("the sanctions row is active")?;
        assert_eq!(
            feed.classification.event_kind,
            crypto_domain::semantic::TextEventKind::Regulatory
        );
        assert_eq!(feed.classification.evidence_quotes.len(), 1);
        Ok(())
    }

    #[test]
    fn a_row_available_after_the_window_end_is_never_loaded() -> TestResult {
        let dir = TempDir::new()?;
        write_outbox(dir.path(), &[valid_row(500, 600)])?;
        let ctx = TextContext::load(dir.path(), ContextSwitches::V3_INITIAL, 400)?;
        assert_eq!(ctx.read_active(Symbol::BTC, Ts(550)), None);
        Ok(())
    }
}
