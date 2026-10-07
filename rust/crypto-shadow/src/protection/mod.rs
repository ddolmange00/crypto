//! Protection evaluator: the resident `E_rt` stop model over mark 1m with the mark source chain
//! (PLAN I31 C80-03; STRATEGY §6 MGMT-05 · §9 EXEC-00 4 · 5 · 6 · EXEC-04; §3 OBS-07 MARK row;
//! ARCHITECTURE §1-3 row `protection_eval` (runtime step ③) · §1-4 purity · §5-5 step order; T47
//! T82 T129 T130). Pure, integer only. No IO.
//!
//! Purity: this module reads domain contract objects only — no campaign, scenario or map crate
//! (ARCHITECTURE §1-4, enforced by `crypto-runtime/tests/arch_kernel_purity.rs`), so the
//! supervisor can run it alone from a checkpoint.
//!
//! - [`mark`]: sources S1~S4, the judging basis of a minute (`PROT_UNION`, `MARK_UNAVAILABLE`),
//!   breach price, `ProtectionSourceChanged` hysteresis.
//! - [`lines`]: the `E_rt` line history with effective times (each minute judged with its own
//!   line).
//! - [`eval`]: [`protection_eval`] with its per-campaign [`ProtectionBook`] (in-order backlog,
//!   S3 `_LATE` retro fill, `(campaign, stop_version)` idempotency).
//!
//! `S_close` (sTF close rule R6) is not evaluated here: it is a close-based decision of the
//! decision list, filled by the next decision's reduce-only exit (`crate::fills`). The ratchet
//! of both lines lives in `crypto_campaign::ratchet`.
pub mod eval;
pub mod lines;
pub mod mark;
pub mod snapshot;

pub use eval::{
    BacklogEviction, PROTECTION_FILL_TAG, ProtectionBook, ProtectionError, ProtectionEval,
    ProtectionFill, ProtectionInput, compute_protection_fill_key, protection_eval,
};
pub use lines::{LineHistoryError, StopLineAt, StopLineHistory};
pub use mark::{
    Breach, JudgeBasis, MarkBar, MarkMinute, MarkSourceTracker, MinuteReadiness, OfficialMark,
    ProtectionPolicy, ProtectionSourceChanged, assess_minute, evaluate_basis_breach,
    evaluate_breach, observed_source,
};
pub use snapshot::{
    MarkSourceCandidateSnapshot, MarkSourceTrackerSnapshot, PendingMinuteSnapshot,
    ProtectionBookSnapshot, ProtectionSnapshotError, ProtectionSnapshotLimits, StopLineAtSnapshot,
    StopLineHistorySnapshot,
};
