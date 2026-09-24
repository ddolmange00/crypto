//! Bar contract (ARCHITECTURE.md §2 `Bar`; STRATEGY §3 OBS-02 봉 SSOT). No IO.
//!
//! A bar is `[open_time, open_time + interval)` labelled by `open_time` (time.rs). Native 1m
//! source bars and derived series never share a `SeriesId`; late corrections are new
//! `bar_source_revision`s, never in-place edits.
use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::num::{Px, Ts, Vol};
use crate::symbol::{Symbol, Venue};
use crate::time::Tf;

/// Source series (native venue bars) or a series derived by re-aggregation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum SeriesOrigin {
    Native,
    Derived,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SeriesId {
    pub venue: Venue,
    pub symbol: Symbol,
    pub origin: SeriesOrigin,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarFields {
    pub series_id: SeriesId,
    pub tf: Tf,
    pub open_time: Ts,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
    pub volume: Vol,
    /// Final (closed) bar; decisions use finalized bars only.
    pub finalized: bool,
    pub bar_source_revision: u32,
    /// Applied at a later barrier than its own (§5-5 "늦게 온 봉").
    pub late: bool,
}

fn check_bar(fields: &BarFields) -> Result<(), ContractError> {
    const OBJECT: &str = "Bar";
    ensure(
        fields.tf.is_bar_open(fields.open_time)?,
        OBJECT,
        "open_time is a bar boundary of tf",
    )?;
    ensure(fields.low.0 > 0, OBJECT, "prices are positive")?;
    ensure(fields.low <= fields.high, OBJECT, "low <= high")?;
    ensure(
        fields.low <= fields.open && fields.open <= fields.high,
        OBJECT,
        "low <= open <= high",
    )?;
    ensure(
        fields.low <= fields.close && fields.close <= fields.high,
        OBJECT,
        "low <= close <= high",
    )?;
    ensure(fields.volume.0 >= 0, OBJECT, "volume >= 0")
}

validated_contract!(
    /// OHLCV bar on the e8 grid.
    #[derive(Debug, Clone, PartialEq, Eq)]
    Bar,
    BarFields,
    check_bar
);

impl Bar {
    /// Exclusive end `open_time + interval`.
    pub fn close_time(&self) -> Result<Ts, ContractError> {
        Ok(self.tf.bar_close(self.open_time)?)
    }

    pub fn bar_ref(&self) -> Result<BarRef, ContractError> {
        BarRef::try_from(BarRefFields {
            symbol: self.series_id.symbol,
            tf: self.tf,
            open_time: self.open_time,
            close_time: self.close_time()?,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarRefFields {
    pub symbol: Symbol,
    pub tf: Tf,
    pub open_time: Ts,
    pub close_time: Ts,
}

fn check_bar_ref(fields: &BarRefFields) -> Result<(), ContractError> {
    ensure(
        fields.tf.bar_close(fields.open_time)? == fields.close_time,
        "BarRef",
        "close_time = open_time + interval",
    )
}

validated_contract!(
    /// Reference to the bar an event was decided on (LevelEvent, TriggerEvent).
    #[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
    BarRef,
    BarRefFields,
    check_bar_ref
);
