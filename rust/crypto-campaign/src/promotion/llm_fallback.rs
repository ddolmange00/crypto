//! LLM fallback alert (STRATEGY D-41 "LLM 폴백 = 알림만"; §3 OBS-07 TEXT/LLM FALLBACK; §6 MGMT-01
//! 관리 중 특수 사건 "LLM 폴백"; T106). No IO.
//!
//! A FALLBACK classification envelope (the news classifier failed: timeout, invalid schema, …)
//! raises exactly one alert and nothing else: no SCOUT or new-card hold, no MGMT-01 R10 increase
//! block, no `EVENT_IMPACT` card evidence for that envelope, no protection or reduction effect.
//! D-41 retired the old SAF-15 hold (`llm.fallback_block_s` 1800 s) because news is late and
//! record-only context, so a classifier outage must not stop entries. The alert names the core
//! symbols among the classifier's input `instrument_ids` so the operator sees which feeds went
//! blind. Historical replay has TEXT = MISSING, which is not a FALLBACK envelope, so it raises no
//! alert.
//!
//! Decisions (canon silent): an instrument id names a core symbol by its canonical code (`BTC`) or
//! its Binance USDⓈ-M code (`BTCUSDT`); anything else is outside CORE. Every FALLBACK envelope
//! raises its alert, also when no core symbol is among the inputs (`symbols` empty).
use std::collections::BTreeSet;

use crypto_domain::num::Ts;
use crypto_domain::semantic::{ClassificationEnvelopeV1, FallbackReason, ValidationStatus};
use crypto_domain::symbol::Symbol;

/// The alert one FALLBACK envelope raises (module doc): a record only, it holds nothing.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FallbackAlert {
    /// Core symbols among the classifier's input `instrument_ids` (empty = the inputs name none).
    pub symbols: BTreeSet<Symbol>,
    /// The envelope's `available_at`: the instant the failed classification completed.
    pub available_at: Ts,
    /// Why the classifier fell back (`Some` for every validated FALLBACK envelope: the envelope
    /// contract sets `fallback_reason` iff FALLBACK).
    pub reason: Option<FallbackReason>,
}

/// A core symbol named by its canonical code (`BTC`) or Binance USDⓈ-M code (`BTCUSDT`); anything
/// else is outside CORE (module doc "Decisions"). Shared with `crypto-runtime`'s TEXT context
/// loader (`replay::context::text_ctx`, PLAN I38-d), which reads the same input `instrument_ids`.
pub fn read_core_symbol(id: &str) -> Option<Symbol> {
    Symbol::parse(id)
        .or_else(|_| Symbol::from_binance_um_code(id))
        .ok()
}

/// `None` for a VALID envelope; the one [`FallbackAlert`] of a FALLBACK envelope (module doc).
pub fn evaluate_llm_fallback(
    envelope: &ClassificationEnvelopeV1,
    instrument_ids: &[String],
) -> Option<FallbackAlert> {
    if envelope.validation_status == ValidationStatus::Valid {
        return None;
    }
    Some(FallbackAlert {
        symbols: instrument_ids
            .iter()
            .filter_map(|id| read_core_symbol(id))
            .collect(),
        available_at: envelope.available_at,
        reason: envelope.fallback_reason,
    })
}
