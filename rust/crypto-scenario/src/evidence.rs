//! Evidence providers RF3 · RF4 · RF6 (STRATEGY §15 D-19 "증거 제공자 3"; §5 SC-SB/SC-RF 보조
//! 증거 "펀딩 음수 극단·군중 숏 쏠림(RF3·RF4·RF6 = 증거 제공자)"; PLAN I27 C50-09). No IO.
//!
//! What each Arm A weapon measured (D-22 DEMOTE-TO-EVIDENCE: the question is kept, the trading
//! authority is removed):
//! - **RF3 `crowd_fade`** (`strategies/crowding/RF3_crowd_fade_scalp/detectors.py:199-414`): crowd
//!   (global account long/short ratio) against smart money (top-trader position ratio); the log
//!   divergence `ln(crowd/top)` scored by a robust z; `|z| ≥ 2.0` with div and z of the same sign
//!   names the crowded side, and a bar-aligned taker flow flip to the fade side confirms it.
//! - **RF4 `funding_fade`** (`RF4_funding_fade_scalp/detectors.py:193-251`): `|funding| ≥ 0.0005`
//!   per interval; positive funding = longs pay = crowded long → fade short, negative → fade long.
//! - **RF6 `lsr_flat_funding`** (`RF6_lsr_flat_funding_scalp/detectors.py:170-238`): long/short
//!   account ratio `≥ 2.5` (crowded long → fade short) or `≤ 0.4` (crowded short → fade long), only
//!   while funding is flat (`|funding| ≤ 0.00005`, the weapon identity).
//!
//! A provider answers for one card side: SUPPORTING (the fade side is the card side), CONFLICTING
//! (the fade side is the other side), SILENT (inputs present, predicate not met) or UNKNOWN (an
//! input missing, not yet available at `decision_at`, not finite, or its capability not READY).
//! Never a size, score or probability (I14); a missing input is UNKNOWN, never a neutral 0 (I13).
//!
//! Decisions (canon silent):
//! - **Trigger-shaped gates are dropped**: RF3's reversal candle, RF4's 1h ADX/EMA/15m RSI guards,
//!   RF6's ADX/RSI guards, the regime and overlay vetoes and the ATR stops. Trend state is the map's
//!   (STATE-01/03 rank and alignment), triggers and stops are the card's; §15 keeps only
//!   "군중 쏠림 z · 펀딩 극단 · LSR 극단 = 증거".
//! - **RF3 divergence sign = sign(crowd − top)**, identical to the sign of `ln(crowd/top)` for
//!   positive ratios, so the kernel needs no transcendental (§5-4). The robust z itself comes from
//!   its producer as a statistic (`crypto-runtime` `replay::context::stats`, PLAN I38-a).
//! - **Capabilities**: funding = `FUNDING`, taker flow = `TRADE` (the aggTrades 1m rollup R9;
//!   Arm A's kline taker aggregates are not read). The long/short ratios have no capability in the
//!   OBS-01 registry (their stream is R12, PLAN I38-a); their reading is the only gate.
//! - **Freshness**: a reading counts once `available_at ≤ decision_at`; a staleness ceiling is
//!   미확인 (Arm A's gate lived in `strategies/requirements.py`), so the caller passes only readings
//!   the data layer admitted.
use serde::{Deserialize, Serialize};

use crypto_domain::capability::{Capability, CapabilityMask, MaskState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Rate, Ts};
use crypto_domain::symbol::Side;

pub mod context;
pub mod snapshot;
pub use snapshot::EvidenceRecordSnapshot;

/// The three demoted weapons.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum EvidenceProvider {
    #[serde(rename = "RF3")]
    Rf3,
    #[serde(rename = "RF4")]
    Rf4,
    #[serde(rename = "RF6")]
    Rf6,
    #[serde(rename = "FEAR_GREED")]
    FearGreed,
    #[serde(rename = "STABLECOIN_LIQUIDITY")]
    StablecoinLiquidity,
    #[serde(rename = "COT_POSITIONING")]
    CotPositioning,
    #[serde(rename = "OI_AGGREGATE_FUNDING")]
    OiAggregateFunding,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EvidenceFamily {
    Crowd,
    Funding,
    LongShort,
    Sentiment,
    Liquidity,
    Cot,
}
impl EvidenceProvider {
    pub const fn is_context(self) -> bool {
        matches!(
            self,
            Self::FearGreed
                | Self::StablecoinLiquidity
                | Self::CotPositioning
                | Self::OiAggregateFunding
        )
    }
    pub const fn family(self) -> EvidenceFamily {
        match self {
            Self::Rf3 => EvidenceFamily::Crowd,
            Self::Rf4 | Self::OiAggregateFunding => EvidenceFamily::Funding,
            Self::Rf6 => EvidenceFamily::LongShort,
            Self::FearGreed => EvidenceFamily::Sentiment,
            Self::StablecoinLiquidity => EvidenceFamily::Liquidity,
            Self::CotPositioning => EvidenceFamily::Cot,
        }
    }
    pub const fn source(self) -> crypto_domain::scenario::EvidenceSource {
        use crypto_domain::scenario::EvidenceSource as S;
        match self {
            Self::Rf3 => S::Rf3,
            Self::Rf4 => S::Rf4,
            Self::Rf6 => S::Rf6,
            Self::FearGreed => S::FearGreed,
            Self::StablecoinLiquidity => S::StablecoinLiquidity,
            Self::CotPositioning => S::CotPositioning,
            Self::OiAggregateFunding => S::OiAggregateFunding,
        }
    }
    pub const fn from_source(source: crypto_domain::scenario::EvidenceSource) -> Option<Self> {
        use crypto_domain::scenario::EvidenceSource as S;
        match source {
            S::Rf3 => Some(Self::Rf3),
            S::Rf4 => Some(Self::Rf4),
            S::Rf6 => Some(Self::Rf6),
            S::FearGreed => Some(Self::FearGreed),
            S::StablecoinLiquidity => Some(Self::StablecoinLiquidity),
            S::CotPositioning => Some(Self::CotPositioning),
            S::OiAggregateFunding => Some(Self::OiAggregateFunding),
            _ => None,
        }
    }
}

/// Provider thresholds; every value `# unverified initial`, source on the field.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct EvidencePolicy {
    /// RF3 `rf3_z_threshold` 2.0, inclusive (`RF3_crowd_fade_scalp/detectors.py:237-238`).
    pub rf3_z_threshold_f64: f64,
    /// RF3 `rf3_flow_flip_z` 0.0, strict on both sides (`detectors.py:266-283`).
    pub rf3_flow_flip_z_f64: f64,
    /// RF4 `rf4_funding_overheated` 0.0005, inclusive (`RF4_funding_fade_scalp/detectors.py:193-194`).
    pub rf4_funding_extreme: Rate,
    /// RF6 `rf6_funding_flat_bound` 0.00005, inclusive (`RF6_lsr_flat_funding_scalp/detectors.py:172-175`).
    pub rf6_funding_flat: Rate,
    /// RF6 `rf6_lsr_long_extreme` 2.5, inclusive (`detectors.py:151,182`).
    pub rf6_lsr_long_extreme: Rate,
    /// RF6 `rf6_lsr_short_extreme` 0.4, inclusive (`detectors.py:152,182`).
    pub rf6_lsr_short_extreme: Rate,
}

impl EvidencePolicy {
    /// Arm A initial values (see field docs).
    pub const INITIAL: EvidencePolicy = EvidencePolicy {
        rf3_z_threshold_f64: 2.0,
        rf3_flow_flip_z_f64: 0.0,
        rf4_funding_extreme: Rate(50_000),
        rf6_funding_flat: Rate(5_000),
        rf6_lsr_long_extreme: Rate(250_000_000),
        rf6_lsr_short_extreme: Rate(40_000_000),
    };
}

/// An observed input with its availability and grade (OBS-01 provenance).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Reading<T> {
    pub value: T,
    pub available_at: Ts,
    pub provenance: Provenance,
}

/// RF3 positioning input: both ratios (Rate e8) and the producer's robust z of `ln(crowd/top)`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CrowdPositioning {
    /// Global account long/short ratio.
    pub crowd_lsr: Rate,
    /// Top-trader position long/short ratio.
    pub top_lsr: Rate,
    pub divergence_z_f64: f64,
}

/// RF3 flow input: taker imbalance z of the evaluation bar against strictly earlier bars.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TakerFlow {
    pub delta_z_f64: f64,
}

/// Inputs for one symbol at one decision; `None` = not carried.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct EvidenceInputs {
    pub crowd: Option<Reading<CrowdPositioning>>,
    pub taker_flow: Option<Reading<TakerFlow>>,
    /// Funding rate per interval (Rate e8).
    pub funding_rate: Option<Reading<Rate>>,
    /// Global account long/short ratio (Rate e8).
    pub long_short_ratio: Option<Reading<Rate>>,
}

/// Which input a record refers to.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EvidenceInput {
    CrowdPositioning,
    TakerFlow,
    FundingRate,
    LongShortRatio,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EvidenceVerdict {
    Supporting,
    Conflicting,
    Silent,
    Unknown,
}

/// Why a verdict is UNKNOWN.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum UnknownCause {
    CapabilityNotReady(Capability),
    InputMissing(EvidenceInput),
    NotYetAvailable(EvidenceInput),
    InvalidInput(EvidenceInput),
    ContextNotSupplied,
}

/// Why a verdict is SILENT (why-not record).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum SilentReason {
    NotExtreme,
    SignMismatch,
    FlowNotFlipped,
    FundingNotFlat,
}

/// Provenance of one input the verdict used.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InputProvenance {
    pub input: EvidenceInput,
    pub available_at: Ts,
    pub provenance: Provenance,
}

/// One provider's answer for one card side.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct EvidenceRecord {
    pub provider: EvidenceProvider,
    pub card_side: Side,
    pub verdict: EvidenceVerdict,
    pub unknown_cause: Option<UnknownCause>,
    pub silent_reason: Option<SilentReason>,
    pub inputs: Vec<InputProvenance>,
    /// Arm A file the question comes from.
    pub legacy_source: &'static str,
}

/// Evaluation context of one card.
#[derive(Debug, Clone, Copy)]
pub struct EvidenceContext<'a> {
    pub card_side: Side,
    pub decision_at: Ts,
    pub mask: &'a CapabilityMask,
    pub inputs: &'a EvidenceInputs,
    pub policy: &'a EvidencePolicy,
}

const RF3_SOURCE: &str = "strategies/crowding/RF3_crowd_fade_scalp/detectors.py:199-414";
const RF4_SOURCE: &str = "strategies/crowding/RF4_funding_fade_scalp/detectors.py:193-251";
const RF6_SOURCE: &str = "strategies/crowding/RF6_lsr_flat_funding_scalp/detectors.py:170-238";

/// Outcome before the record is assembled: fade side or silence.
enum Finding {
    Fade(Side),
    Silent(SilentReason),
}

/// Records inputs as they are admitted; the first refusal is the UNKNOWN cause.
struct Admission<'a> {
    context: &'a EvidenceContext<'a>,
    inputs: Vec<InputProvenance>,
}

impl<'a> Admission<'a> {
    fn new(context: &'a EvidenceContext<'a>) -> Admission<'a> {
        Admission {
            context,
            inputs: Vec::new(),
        }
    }

    fn require_capability(&self, capability: Capability) -> Result<(), UnknownCause> {
        match self.context.mask.state(capability) {
            MaskState::Ready => Ok(()),
            MaskState::Degraded | MaskState::Missing => {
                Err(UnknownCause::CapabilityNotReady(capability))
            }
        }
    }

    fn admit<T: Copy>(
        &mut self,
        input: EvidenceInput,
        reading: Option<Reading<T>>,
    ) -> Result<T, UnknownCause> {
        let reading = reading.ok_or(UnknownCause::InputMissing(input))?;
        if reading.available_at > self.context.decision_at {
            return Err(UnknownCause::NotYetAvailable(input));
        }
        self.inputs.push(InputProvenance {
            input,
            available_at: reading.available_at,
            provenance: reading.provenance,
        });
        Ok(reading.value)
    }
}

fn is_below(value: f64, bound: f64) -> bool {
    value.total_cmp(&bound).is_lt()
}

fn find_rf3(admission: &mut Admission<'_>) -> Result<Finding, UnknownCause> {
    let inputs = admission.context.inputs;
    let policy = admission.context.policy;
    let crowd = admission.admit(EvidenceInput::CrowdPositioning, inputs.crowd)?;
    admission.require_capability(Capability::Trade)?;
    let flow = admission.admit(EvidenceInput::TakerFlow, inputs.taker_flow)?;
    let z = crowd.divergence_z_f64;
    if crowd.crowd_lsr.0 <= 0 || crowd.top_lsr.0 <= 0 || !z.is_finite() {
        return Err(UnknownCause::InvalidInput(EvidenceInput::CrowdPositioning));
    }
    if !flow.delta_z_f64.is_finite() {
        return Err(UnknownCause::InvalidInput(EvidenceInput::TakerFlow));
    }
    if is_below(z.abs(), policy.rf3_z_threshold_f64) {
        return Ok(Finding::Silent(SilentReason::NotExtreme));
    }
    let crowd_over_long = crowd.crowd_lsr > crowd.top_lsr && z.total_cmp(&0.0).is_gt();
    let crowd_over_short = crowd.crowd_lsr < crowd.top_lsr && z.total_cmp(&0.0).is_lt();
    let fade = match (crowd_over_long, crowd_over_short) {
        (true, _) => Side::Short,
        (_, true) => Side::Long,
        _ => return Ok(Finding::Silent(SilentReason::SignMismatch)),
    };
    let flip = policy.rf3_flow_flip_z_f64;
    let flipped = match fade {
        Side::Short => is_below(flow.delta_z_f64, -flip),
        Side::Long => is_below(flip, flow.delta_z_f64),
    };
    Ok(if flipped {
        Finding::Fade(fade)
    } else {
        Finding::Silent(SilentReason::FlowNotFlipped)
    })
}

fn find_rf4(admission: &mut Admission<'_>) -> Result<Finding, UnknownCause> {
    admission.require_capability(Capability::Funding)?;
    let inputs = admission.context.inputs;
    let extreme = admission.context.policy.rf4_funding_extreme;
    let funding = admission.admit(EvidenceInput::FundingRate, inputs.funding_rate)?;
    Ok(if funding >= extreme {
        Finding::Fade(Side::Short)
    } else if funding.0 <= -extreme.0 {
        Finding::Fade(Side::Long)
    } else {
        Finding::Silent(SilentReason::NotExtreme)
    })
}

fn find_rf6(admission: &mut Admission<'_>) -> Result<Finding, UnknownCause> {
    admission.require_capability(Capability::Funding)?;
    let inputs = admission.context.inputs;
    let policy = admission.context.policy;
    let funding = admission.admit(EvidenceInput::FundingRate, inputs.funding_rate)?;
    let lsr = admission.admit(EvidenceInput::LongShortRatio, inputs.long_short_ratio)?;
    if lsr.0 <= 0 {
        return Err(UnknownCause::InvalidInput(EvidenceInput::LongShortRatio));
    }
    if funding.0.abs() > policy.rf6_funding_flat.0 {
        return Ok(Finding::Silent(SilentReason::FundingNotFlat));
    }
    Ok(if lsr >= policy.rf6_lsr_long_extreme {
        Finding::Fade(Side::Short)
    } else if lsr <= policy.rf6_lsr_short_extreme {
        Finding::Fade(Side::Long)
    } else {
        Finding::Silent(SilentReason::NotExtreme)
    })
}

/// `provider`'s verdict for the card side in `context`.
pub fn evaluate_evidence(
    provider: EvidenceProvider,
    context: &EvidenceContext<'_>,
) -> EvidenceRecord {
    let mut admission = Admission::new(context);
    let (finding, legacy_source) = match provider {
        EvidenceProvider::Rf3 => (find_rf3(&mut admission), RF3_SOURCE),
        EvidenceProvider::Rf4 => (find_rf4(&mut admission), RF4_SOURCE),
        EvidenceProvider::Rf6 => (find_rf6(&mut admission), RF6_SOURCE),
        EvidenceProvider::FearGreed
        | EvidenceProvider::StablecoinLiquidity
        | EvidenceProvider::CotPositioning
        | EvidenceProvider::OiAggregateFunding => (
            Err(UnknownCause::ContextNotSupplied),
            "I48:typed_context_frame",
        ),
    };
    let (verdict, unknown_cause, silent_reason) = match finding {
        Err(cause) => (EvidenceVerdict::Unknown, Some(cause), None),
        Ok(Finding::Silent(reason)) => (EvidenceVerdict::Silent, None, Some(reason)),
        Ok(Finding::Fade(side)) if side == context.card_side => {
            (EvidenceVerdict::Supporting, None, None)
        }
        Ok(Finding::Fade(_)) => (EvidenceVerdict::Conflicting, None, None),
    };
    EvidenceRecord {
        provider,
        card_side: context.card_side,
        verdict,
        unknown_cause,
        silent_reason,
        inputs: admission.inputs,
        legacy_source,
    }
}
