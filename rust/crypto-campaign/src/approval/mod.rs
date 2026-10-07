//! Campaign approval (PLAN I29 C60-06 · C60-07; STRATEGY §8 RISK-00 2 · 5 · RISK-03 · RISK-06;
//! ARCHITECTURE §1-3 rows `admission_key` · `allocate` · §2 `RiskApproval` · §5-5 step ⑨). No IO.
//!
//! Step ⑨ order after management (exits before new risk): `sizing`/`feasibility` size each request
//! → [`allocate`] admits greedily under joint margin and liquidation feasibility → the admitted
//! request's stage or layer is reserved (`reservation::CampaignBudget`) → the runtime builds the
//! domain `CapitalGrant` with the current `kill_epoch` → [`approve_risk_increase`] mints the
//! one-shot [`RiskApproval`] → [`RiskApproval::into_order_intent`] hands shadow the
//! [`ApprovedOrderIntent`], whose [`ApprovedOrderIntent::admit`] shadow's effect gate calls at
//! step ⑩ with the current authority, the campaign's `CampaignBudget` (reservation still open)
//! and the spent-intent set.
//!
//! The certificate cannot be deserialized, cloned or built outside this crate:
//!
//! ```compile_fail
//! fn deserializable<T: serde::de::DeserializeOwned>() {}
//! deserializable::<crypto_campaign::approval::RiskApproval>();
//! ```
//! ```compile_fail
//! fn deserializable<T: serde::de::DeserializeOwned>() {}
//! deserializable::<crypto_campaign::approval::ApprovedOrderIntent>();
//! ```
//! ```compile_fail
//! fn clonable<T: Clone>() {}
//! clonable::<crypto_campaign::approval::ApprovedOrderIntent>();
//! ```
//! ```compile_fail
//! let _ = crypto_campaign::approval::ApprovedOrderIntent { binding: todo!() };
//! ```
pub mod allocate;
pub mod certificate;
pub mod gate;

pub use allocate::{
    Allocation, AllocationCandidate, AllocationError, AllocationRow, AllocationVerdict,
    JointLiquidation, MarginBook, allocate,
};
pub use certificate::{
    AdmittedIncrease, ApprovedOrderIntent, EffectRefusal, RiskApproval, SpentIntents,
    SpentIntentsSnapshot,
};
pub use gate::{ApprovalError, ApprovalRefusal, IncreaseContext, approve_risk_increase};
