use super::{Rows, refuse};
use crate::replay::{ReplayError, context::*};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Ts, Vol};
use crypto_domain::symbol::Symbol;
use crypto_scenario::{
    cot_ctx::CotWeek, data_axes::AxisRow, liquidity_ctx::SupplyRow,
    oi_aggregate_ctx::OiAggregateRow, sentiment_ctx::SentimentRow,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

type SupplyEntry = (i64, i64, i128);
type CotEntry = (i64, i64, i64, Option<i64>);
type CotCaptureOwner<'a> = (Symbol, Digest32, Rows<'a, CotWeek, CotEntry>);
type OiEntry = (
    i64,
    i64,
    bool,
    Option<i128>,
    Option<i64>,
    Vec<String>,
    Vec<String>,
    Vec<String>,
);
type BorrowedOiEntry<'a> = (
    i64,
    i64,
    bool,
    Option<i128>,
    Option<i64>,
    &'a [String],
    &'a [String],
    &'a [String],
);
#[derive(Serialize)]
pub(super) struct CaptureSlow<'a> {
    sentiment: Option<(Digest32, &'a [SentimentRow])>,
    liquidity: Option<(Digest32, Rows<'a, SupplyRow, SupplyEntry>)>,
    cot: Option<Vec<CotCaptureOwner<'a>>>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct SnapshotSlow {
    sentiment: Option<(Digest32, Vec<SentimentRow>)>,
    liquidity: Option<(Digest32, Vec<SupplyEntry>)>,
    cot: Option<Vec<(Symbol, Digest32, Vec<CotEntry>)>>,
}
pub(super) type CaptureOi<'a> = Vec<(
    Symbol,
    Digest32,
    Rows<'a, OiAggregateRow, BorrowedOiEntry<'a>>,
)>;
pub(super) type SnapshotOi = Vec<(Symbol, Digest32, Vec<OiEntry>)>;

impl<'a> CaptureSlow<'a> {
    pub(super) fn capture(c: &'a data_axes::SlowDataContext) -> Self {
        Self {
            sentiment: c.sentiment.as_ref().map(|s| (s.digest, s.rows.as_slice())),
            liquidity: c.liquidity.as_ref().map(|s| {
                (
                    s.digest,
                    Rows {
                        rows: &s.rows,
                        project: |r| (r.at_us, r.available_at_us, r.total_circulating_usd_e8.0),
                    },
                )
            }),
            cot: c.cot.as_ref().map(|c| {
                c.series
                    .iter()
                    .map(|(symbol, s)| {
                        (
                            *symbol,
                            s.digest,
                            Rows {
                                rows: &s.rows,
                                project: |r| {
                                    (r.as_of_us, r.release_at_us, r.available_at_us, r.net_oi_e8)
                                },
                            },
                        )
                    })
                    .collect()
            }),
        }
    }
}
pub(super) fn capture_oi(c: &oi_aggregate_ctx::OiAggregateContext) -> CaptureOi<'_> {
    c.series
        .iter()
        .map(|(symbol, s)| {
            (
                *symbol,
                s.digest,
                Rows {
                    rows: &s.rows,
                    project: |r| {
                        (
                            r.at_us,
                            r.available_at_us,
                            r.complete,
                            r.aggregate_single_base_e8,
                            r.weighted_funding_per_hour_e8,
                            r.venues_expected.as_slice(),
                            r.venues_present.as_slice(),
                            r.weighted_funding_venues.as_slice(),
                        )
                    },
                },
            )
        })
        .collect()
}
fn validate_rows<R: AxisRow>(
    rows: &[R],
    end: Ts,
    validate: impl Fn(&R) -> bool,
) -> Result<(), ReplayError> {
    if rows
        .iter()
        .any(|r| r.available_at() < r.at() || r.available_at() > end || !validate(r))
        || rows.windows(2).any(|p| p[1].at() <= p[0].at())
    {
        return Err(refuse("original slow axis row/order/cut"));
    }
    Ok(())
}
fn axis_digest<R: Serialize>(
    schema: &str,
    symbol: Option<&str>,
    rows: &[R],
    digest: Digest32,
) -> Result<(), ReplayError> {
    if canonical_digest("crypto.v3.I47AxisArtifact.v1", &(schema, symbol, rows))? != digest {
        return Err(refuse("original slow axis digest"));
    }
    Ok(())
}
impl SnapshotSlow {
    pub(super) fn restore(
        self,
        switches: ContextSwitches,
        end: Ts,
        symbols: &[Symbol],
    ) -> Result<data_axes::SlowDataContext, ReplayError> {
        if self.sentiment.is_some() != switches.sentiment
            || self.liquidity.is_some() != switches.liquidity
            || self.cot.is_some() != switches.cot
        {
            return Err(refuse("original slow axis switches"));
        }
        let sentiment = self
            .sentiment
            .map(|(digest, rows)| -> Result<_, ReplayError> {
                validate_rows(&rows, end, |r| r.value <= 100)?;
                axis_digest(sentiment_ctx::SCHEMA, None, &rows, digest)?;
                Ok(axis_artifact::LoadedAxis { rows, digest })
            })
            .transpose()?;
        let liquidity = self
            .liquidity
            .map(|(digest, rows)| -> Result<_, ReplayError> {
                let rows: Vec<_> = rows
                    .into_iter()
                    .map(|(at_us, available_at_us, total)| SupplyRow {
                        at_us,
                        available_at_us,
                        total_circulating_usd_e8: Vol(total),
                    })
                    .collect();
                validate_rows(&rows, end, |r| r.total_circulating_usd_e8.0 > 0)?;
                axis_digest(liquidity_ctx::SCHEMA, None, &rows, digest)?;
                Ok(axis_artifact::LoadedAxis { rows, digest })
            })
            .transpose()?;
        let cot = self
            .cot
            .map(|saved| -> Result<_, ReplayError> {
                let mut series = BTreeMap::new();
                for (symbol, digest, rows) in saved {
                    let rows: Vec<_> = rows
                        .into_iter()
                        .map(
                            |(as_of_us, release_at_us, available_at_us, net_oi_e8)| CotWeek {
                                as_of_us,
                                release_at_us,
                                available_at_us,
                                net_oi_e8,
                            },
                        )
                        .collect();
                    validate_rows(&rows, end, |r| {
                        r.as_of_us <= r.release_at_us
                            && r.net_oi_e8.is_none_or(|n| {
                                (-crypto_domain::num::E8..=crypto_domain::num::E8).contains(&n)
                            })
                    })?;
                    if !matches!(symbol, Symbol::BTC | Symbol::ETH)
                        || !symbols.contains(&symbol)
                        || series
                            .insert(symbol, axis_artifact::LoadedAxis { rows, digest })
                            .is_some()
                    {
                        return Err(refuse("original COT symbol membership"));
                    }
                }
                if series.keys().copied().collect::<Vec<_>>()
                    != [Symbol::BTC, Symbol::ETH]
                        .into_iter()
                        .filter(|s| symbols.contains(s))
                        .collect::<Vec<_>>()
                {
                    return Err(refuse("original COT member missing"));
                }
                // COT's loader discarded raw market contributions; its original source digest is
                // authenticated together with actual derived week semantics by the outer genesis.
                Ok(cot_ctx::CotContext { series })
            })
            .transpose()?;
        Ok(data_axes::SlowDataContext {
            sentiment,
            liquidity,
            cot,
        })
    }
}
pub(super) fn restore_oi(
    saved: SnapshotOi,
    end: Ts,
    symbols: &[Symbol],
) -> Result<oi_aggregate_ctx::OiAggregateContext, ReplayError> {
    let mut series = BTreeMap::new();
    for (symbol, digest, saved_rows) in saved {
        let rows: Vec<_> = saved_rows
            .into_iter()
            .map(
                |(
                    at_us,
                    available_at_us,
                    complete,
                    aggregate_single_base_e8,
                    weighted_funding_per_hour_e8,
                    venues_expected,
                    venues_present,
                    weighted_funding_venues,
                )| OiAggregateRow {
                    at_us,
                    available_at_us,
                    complete,
                    aggregate_single_base_e8,
                    weighted_funding_per_hour_e8,
                    venues_expected,
                    venues_present,
                    weighted_funding_venues,
                },
            )
            .collect();
        validate_rows(&rows, end, |r| {
            r.aggregate_single_base_e8.is_none_or(|n| n >= 0)
        })?;
        let code = format!("{symbol:?}");
        axis_digest(oi_aggregate_ctx::SCHEMA, Some(&code), &rows, digest)?;
        if !symbols.contains(&symbol)
            || series
                .insert(symbol, axis_artifact::LoadedAxis { rows, digest })
                .is_some()
        {
            return Err(refuse("original OI symbol membership"));
        }
    }
    if series.keys().copied().collect::<Vec<_>>()
        != crypto_domain::symbol::CORE_SYMBOLS
            .into_iter()
            .filter(|s| symbols.contains(s))
            .collect::<Vec<_>>()
    {
        return Err(refuse("original OI member missing"));
    }
    Ok(oi_aggregate_ctx::OiAggregateContext { series })
}
