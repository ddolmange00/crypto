//! Explicit native result DTOs; enums are closed and liquidation mass remains exact i128 Money.
use super::*;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Money, Px};
use crypto_domain::symbol::Symbol;
use crypto_map::liquidation::LiqBucket;
use crypto_scenario::cross_venue_ctx::CrossVenueDirection;
use crypto_scenario::data_axes::{AxisDirection, AxisReading};
use crypto_scenario::macro_ctx::{MacroEventKind, RiskRegime, SurpriseDirection};
use crypto_scenario::options_ctx::VolRegime;
use serde::{Deserialize, Serialize};

macro_rules! enum_codec {
    ($module:ident, $native:ident, {$($variant:ident => $name:literal),+ $(,)?}) => {
        mod $module {
            use super::*;
            pub fn serialize<S: serde::Serializer>(value: &$native, serializer: S) -> Result<S::Ok, S::Error> {
                serializer.serialize_str(match value {$($native::$variant => $name),+})
            }
            pub fn deserialize<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<$native, D::Error> {
                match String::deserialize(deserializer)?.as_str() {
                    $($name => Ok($native::$variant),)+
                    _ => Err(serde::de::Error::custom("unknown evaluated native enum")),
                }
            }
        }
    };
}
enum_codec!(risk, RiskRegime, {RiskOn => "RISK_ON", Neutral => "NEUTRAL", RiskOff => "RISK_OFF"});
enum_codec!(event, MacroEventKind, {Cpi => "CPI", Nfp => "NFP", Pce => "PCE", Fomc => "FOMC"});
enum_codec!(surprise, SurpriseDirection, {SupportsLong => "SUPPORTS_LONG", SupportsShort => "SUPPORTS_SHORT", Neutral => "NEUTRAL", Mixed => "MIXED"});
enum_codec!(vol, VolRegime, {RiskOn => "RISK_ON", Neutral => "NEUTRAL", RiskOff => "RISK_OFF"});
enum_codec!(cross, CrossVenueDirection, {SupportsLong => "SUPPORTS_LONG", SupportsShort => "SUPPORTS_SHORT", Neutral => "NEUTRAL"});
enum_codec!(axis, AxisDirection, {SupportsLong => "SUPPORTS_LONG", SupportsShort => "SUPPORTS_SHORT", Silent => "SILENT"});

macro_rules! native_snapshot {
    ($dto:ident, $native:ty, {$($(#[$meta:meta])* $field:ident: $ty:ty),+ $(,)?}) => {
        #[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
        #[serde(deny_unknown_fields)]
        pub struct $dto { $($(#[$meta])* pub $field: $ty),+ }
        impl From<$native> for $dto {
            fn from(value: $native) -> Self { Self { $($field: value.$field),+ } }
        }
        impl From<$dto> for $native {
            fn from(value: $dto) -> Self { Self { $($field: value.$field),+ } }
        }
    };
}
native_snapshot!(MacroRegimeSnapshot, MacroRegime, {
    #[serde(with = "risk")] risk: RiskRegime,
    above_trend: bool, vix: i64, dollar_change_bp: i64, rates_change_bp: i64,
    dollar_stress: bool, rates_stress: bool, available_at: Ts,
});
native_snapshot!(MacroSurpriseSnapshot, MacroSurprise, {
    #[serde(with = "event")] kind: MacroEventKind,
    #[serde(with = "surprise")] direction: SurpriseDirection,
    z_e8: i64, available_at: Ts,
});
native_snapshot!(DvolRegimeSnapshot, DvolRegime, {
    #[serde(with = "vol")] risk: VolRegime,
    percentile_e8: i64, value_e8: i64, available_at: Ts,
});
native_snapshot!(GammaSnapshotDto, GammaSnapshot, {
    snapshot_at: Ts, available_at: Ts, gex_total_e8: i64,
    call_wall: Option<Px>, put_wall: Option<Px>,
});
native_snapshot!(CrossVenueSnapshot, CrossVenueReading, {
    #[serde(with = "cross")] direction: CrossVenueDirection,
    premium_vs_perp_pct_e8: i64, available_at: Ts,
});
native_snapshot!(AxisSnapshot, AxisReading, {
    #[serde(with = "axis")] direction: AxisDirection,
    value_e8: i64, available_at: Ts, provenance: Provenance,
});
native_snapshot!(LiquidationBucketSnapshot, LiqBucket, {
    lo: Px, hi: Px, long_liq: Money, short_liq: Money,
});

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DataAxesSnapshot {
    pub sentiment: Option<AxisSnapshot>,
    pub liquidity: Option<AxisSnapshot>,
    pub cot: Option<AxisSnapshot>,
    pub oi_aggregate: Option<AxisSnapshot>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package_evidence: Option<crypto_scenario::evidence::context::PackageEvidenceFrame>,
}
impl From<DataAxisReadings> for DataAxesSnapshot {
    fn from(value: DataAxisReadings) -> Self {
        Self {
            sentiment: value.sentiment.map(Into::into),
            liquidity: value.liquidity.map(Into::into),
            cot: value.cot.map(Into::into),
            oi_aggregate: value.oi_aggregate.map(Into::into),
            package_evidence: value.package_evidence,
        }
    }
}
impl From<DataAxesSnapshot> for DataAxisReadings {
    fn from(value: DataAxesSnapshot) -> Self {
        Self {
            sentiment: value.sentiment.map(Into::into),
            liquidity: value.liquidity.map(Into::into),
            cot: value.cot.map(Into::into),
            oi_aggregate: value.oi_aggregate.map(Into::into),
            package_evidence: value.package_evidence,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiquidationSnapshot {
    pub symbol: Symbol,
    pub at: Ts,
    pub available_at: Ts,
    pub epoch: Ts,
    pub bucket_width: Px,
    pub buckets: Vec<LiquidationBucketSnapshot>,
    pub intervals: u32,
    pub intervals_with_oi: u32,
    pub intervals_with_venue: u32,
}
impl From<&LiqMapSnapshot> for LiquidationSnapshot {
    fn from(value: &LiqMapSnapshot) -> Self {
        Self {
            symbol: value.symbol,
            at: value.at,
            available_at: value.available_at,
            epoch: value.epoch,
            bucket_width: value.bucket_width,
            buckets: value.buckets.iter().copied().map(Into::into).collect(),
            intervals: value.intervals,
            intervals_with_oi: value.intervals_with_oi,
            intervals_with_venue: value.intervals_with_venue,
        }
    }
}
impl From<LiquidationSnapshot> for LiqMapSnapshot {
    fn from(value: LiquidationSnapshot) -> Self {
        Self {
            symbol: value.symbol,
            at: value.at,
            available_at: value.available_at,
            epoch: value.epoch,
            bucket_width: value.bucket_width,
            buckets: value.buckets.into_iter().map(Into::into).collect(),
            intervals: value.intervals,
            intervals_with_oi: value.intervals_with_oi,
            intervals_with_venue: value.intervals_with_venue,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvaluatedContextSnapshot {
    pub assessed_at: Ts,
    pub evidence_fed: bool,
    pub liquidation: Option<LiquidationSnapshot>,
    pub macro_regime: Option<MacroRegimeSnapshot>,
    pub macro_surprise: Option<MacroSurpriseSnapshot>,
    pub vol_regime: Option<DvolRegimeSnapshot>,
    pub gamma: Option<GammaSnapshotDto>,
    pub cross_venue: Option<CrossVenueSnapshot>,
    pub data_axes: DataAxesSnapshot,
    pub text: Option<EvaluatedText>,
}
impl From<&EvaluatedContext> for EvaluatedContextSnapshot {
    fn from(value: &EvaluatedContext) -> Self {
        Self {
            assessed_at: value.assessed_at,
            evidence_fed: value.evidence_fed,
            liquidation: value.liquidation.as_ref().map(Into::into),
            macro_regime: value.macro_regime.map(Into::into),
            macro_surprise: value.macro_surprise.map(Into::into),
            vol_regime: value.vol_regime.map(Into::into),
            gamma: value.gamma.map(Into::into),
            cross_venue: value.cross_venue.map(Into::into),
            data_axes: value.data_axes.into(),
            text: value.text.clone(),
        }
    }
}
impl From<EvaluatedContextSnapshot> for EvaluatedContext {
    fn from(value: EvaluatedContextSnapshot) -> Self {
        Self {
            assessed_at: value.assessed_at,
            evidence_fed: value.evidence_fed,
            liquidation: value.liquidation.map(Into::into),
            macro_regime: value.macro_regime.map(Into::into),
            macro_surprise: value.macro_surprise.map(Into::into),
            vol_regime: value.vol_regime.map(Into::into),
            gamma: value.gamma.map(Into::into),
            cross_venue: value.cross_venue.map(Into::into),
            data_axes: value.data_axes.into(),
            text: value.text,
        }
    }
}
