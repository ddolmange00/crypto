//! LLM fallback hold (STRATEGY §6 MGMT-01 관리 중 특수 사건 "LLM 폴백" · R10; §3 OBS-07 TEXT/LLM
//! FALLBACK; §8 RISK-06; §12 PARAM-00 `llm.fallback_block_s` 1800 (SAF-15); T106). No IO.
//!
//! A FALLBACK classification envelope holds SCOUT and new cards for the core symbols among its
//! input `instrument_ids`, for `llm.fallback_block_s` from the envelope's `available_at`. An empty
//! intersection is an alert only. The hold feeds the book's `SymbolCapabilities.text_fallback`
//! (`crypto_scenario::tags`, card readiness) and MGMT-01 R10 (increase rows only); it carries no
//! protection or reduction effect (보호·축소 무영향). Historical replay has TEXT = MISSING, which is
//! not a FALLBACK envelope, so it produces no hold.
//!
//! Decisions (canon silent): an instrument id names a core symbol by its canonical code (`BTC`) or
//! its Binance USDⓈ-M code (`BTCUSDT`); anything else is outside CORE. The hold covers
//! `[available_at, available_at + block)`.
use std::collections::BTreeSet;

use crypto_domain::num::{Dur, NumError, Ts};
use crypto_domain::semantic::{ClassificationEnvelopeV1, ValidationStatus};
use crypto_domain::symbol::Symbol;

/// `llm.fallback_block_s` (PARAM-00).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LlmFallbackPolicy {
    /// 1800 s `# unverified initial` (PARAM-00 `llm.fallback_block_s`, SAF-15).
    pub block: Dur,
}

impl LlmFallbackPolicy {
    pub const fn v3_initial() -> Self {
        Self {
            block: Dur(1_800 * Dur::SECOND.0),
        }
    }
}

/// New-risk hold for `symbols` over `[from, until)`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FallbackHold {
    pub symbols: BTreeSet<Symbol>,
    pub from: Ts,
    pub until: Ts,
}

/// What a FALLBACK envelope does.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FallbackOutcome {
    Hold(FallbackHold),
    /// `instrument_ids ∩ CORE` is empty.
    AlertOnly,
}

/// A core symbol named by its canonical code (`BTC`) or Binance USDⓈ-M code (`BTCUSDT`); anything
/// else is outside CORE (module doc "Decisions"). Shared with `crypto-runtime`'s TEXT context
/// loader (`replay::context::text_ctx`, PLAN I38-d), which reads the same input `instrument_ids`.
pub fn read_core_symbol(id: &str) -> Option<Symbol> {
    Symbol::parse(id)
        .or_else(|_| Symbol::from_binance_um_code(id))
        .ok()
}

/// `None` for a VALID envelope.
pub fn evaluate_llm_fallback(
    envelope: &ClassificationEnvelopeV1,
    instrument_ids: &[String],
    policy: &LlmFallbackPolicy,
) -> Result<Option<FallbackOutcome>, NumError> {
    if envelope.validation_status == ValidationStatus::Valid {
        return Ok(None);
    }
    let symbols: BTreeSet<Symbol> = instrument_ids
        .iter()
        .filter_map(|id| read_core_symbol(id))
        .collect();
    if symbols.is_empty() {
        return Ok(Some(FallbackOutcome::AlertOnly));
    }
    let from = envelope.available_at;
    Ok(Some(FallbackOutcome::Hold(FallbackHold {
        symbols,
        from,
        until: from.checked_add(policy.block)?,
    })))
}

/// SCOUT and new cards of `symbol` are held at `at` (the book's `text_fallback`, R10).
pub fn is_new_risk_held(holds: &[FallbackHold], symbol: Symbol, at: Ts) -> bool {
    holds
        .iter()
        .any(|hold| hold.symbols.contains(&symbol) && hold.from <= at && at < hold.until)
}
