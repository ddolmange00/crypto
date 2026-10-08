//! Original normalized seed owners, using the existing bounded typed Arrow/ZSTD codec.
use super::{ResidentSeed, validate_spec};
use crate::dump::book::{BarBook, BarBookSnapshot};
use crate::live::recorder::resident::{ResidentGenesis, ResidentSourceIdentity, refuse};
use crate::replay::ReplayError;
use crate::replay::context::{ContextSeries, FundingPoint, LiqSeries, PositioningPoint};
use crate::replay::kernel_run::KernelRunSpec;
use crypto_domain::num::{Dur, Px, Rate, Ts, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_map::liquidation::{LiqInputs, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint};
use crypto_scenario::micro::{AggIdRange, TapeMinute, TradeMinuteStats, TradeRollup1m};
use crypto_store::checkpoint::{
    CheckpointEncodingObservation, CheckpointLimits, CheckpointReadControl,
    read_checkpoint_with_seed_controlled, write_checkpoint, write_checkpoint_observed,
};
use crypto_store::ledger::CheckpointFile;
use serde::ser::SerializeSeq;
use serde::{Deserialize, Serialize, Serializer};
use std::collections::BTreeMap;
use std::path::Path;

const SCHEMA: &str = "crypto.v3.ResidentOriginalSeed.v1";
mod book;
mod decode;
type TradeTuple = (Ts, Ts, Option<(i128, i128, Option<(u64, u64)>)>);
type FundingTuple = (Ts, Ts, Dur, Rate);
type PositioningTuple = (Ts, Ts, Rate, Rate);
type MinuteTuple = (Ts, Ts, Px, Px, i128, i128, i128);
type OiTuple = (Ts, Ts, i128);
type TopTuple = (Ts, Ts, Rate);
type VenueTuple = (Ts, Ts, i128, u32);

/// Project a borrowed slice directly into typed scalar columns, without another whole row copy.
struct Rows<'a, T, U> {
    rows: &'a [T],
    project: fn(&T) -> U,
}
impl<T, U: Serialize> Serialize for Rows<'_, T, U> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut seq = serializer.serialize_seq(Some(self.rows.len()))?;
        for row in self.rows {
            seq.serialize_element(&(self.project)(row))?;
        }
        seq.end()
    }
}

#[derive(Serialize)]
struct Capture<'a> {
    schema: &'static str,
    seed_at: Ts,
    venue: Venue,
    bindings: Vec<ResidentSourceIdentity>,
    sources: Vec<CaptureSource<'a>>,
}
#[derive(Serialize)]
struct CaptureSource<'a> {
    symbol: Symbol,
    history_start: Ts,
    #[serde(serialize_with = "book::serialize")]
    book: BarBookSnapshot,
    context: CaptureContext<'a>,
}
#[derive(Serialize)]
struct CaptureContext<'a> {
    trades: Rows<'a, TradeRollup1m, TradeTuple>,
    trade_coverage: &'a [(Ts, Ts)],
    funding: Rows<'a, FundingPoint, FundingTuple>,
    funding_coverage: &'a [(Ts, Ts)],
    positioning: Rows<'a, PositioningPoint, PositioningTuple>,
    positioning_coverage: &'a [(Ts, Ts)],
    liquidation: Option<CaptureLiquidation<'a>>,
}
#[derive(Serialize)]
struct CaptureLiquidation<'a> {
    data_start: Ts,
    minutes: Rows<'a, LiqMinute, MinuteTuple>,
    oi: Rows<'a, LiqOiPoint, OiTuple>,
    top: Rows<'a, LiqTopPoint, TopTuple>,
    hyperliquid: Rows<'a, LiqVenuePoint, VenueTuple>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OriginalSeed {
    schema: String,
    seed_at: Ts,
    venue: Venue,
    bindings: Vec<ResidentSourceIdentity>,
    sources: Vec<OriginalSource>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OriginalSource {
    symbol: Symbol,
    history_start: Ts,
    book: BarBookSnapshot,
    context: OriginalContext,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OriginalContext {
    trades: Vec<TradeTuple>,
    trade_coverage: Vec<(Ts, Ts)>,
    funding: Vec<FundingTuple>,
    funding_coverage: Vec<(Ts, Ts)>,
    positioning: Vec<PositioningTuple>,
    positioning_coverage: Vec<(Ts, Ts)>,
    liquidation: Option<OriginalLiquidation>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OriginalLiquidation {
    data_start: Ts,
    minutes: Vec<MinuteTuple>,
    oi: Vec<OiTuple>,
    top: Vec<TopTuple>,
    hyperliquid: Vec<VenueTuple>,
}

impl ResidentSeed {
    /// Normalize and publish the exact original owners before `PreparedResident` consumes them.
    /// The caller owns storage preflight, retention and the durable pointer publication.
    pub fn publish_artifact(
        &mut self,
        spec: &KernelRunSpec,
        root: &Path,
        relative_dir: &str,
        limits: CheckpointLimits,
    ) -> Result<CheckpointFile, ReplayError> {
        self.publish_artifact_impl(spec, root, relative_dir, limits, None)
    }

    /// Metadata from the same original encoder pass; values and resource fences are unchanged.
    pub fn publish_artifact_observed(
        &mut self,
        spec: &KernelRunSpec,
        root: &Path,
        relative_dir: &str,
        limits: CheckpointLimits,
        observation: &mut CheckpointEncodingObservation,
    ) -> Result<CheckpointFile, ReplayError> {
        self.publish_artifact_impl(spec, root, relative_dir, limits, Some(observation))
    }

    fn publish_artifact_impl(
        &mut self,
        spec: &KernelRunSpec,
        root: &Path,
        relative_dir: &str,
        limits: CheckpointLimits,
        observation: Option<&mut CheckpointEncodingObservation>,
    ) -> Result<CheckpointFile, ReplayError> {
        validate_spec(spec)?;
        limits.validate().map_err(refuse)?;
        let bindings = self.identify(spec)?;
        let mut sources = Vec::with_capacity(CORE_SYMBOLS.len());
        for symbol in CORE_SYMBOLS {
            sources.push(CaptureSource {
                symbol,
                history_start: self.history_starts[&symbol],
                book: self.books[&symbol].capture_snapshot_checked(Ts(spec.from_us))?,
                context: CaptureContext::capture(&self.contexts[&symbol]),
            });
        }
        let state = Capture {
            schema: SCHEMA,
            seed_at: Ts(spec.from_us),
            venue: spec.venue,
            bindings,
            sources,
        };
        match observation {
            Some(observation) => {
                write_checkpoint_observed(root, relative_dir, &state, limits, observation)
            }
            None => write_checkpoint(root, relative_dir, &state, limits),
        }
        .map_err(refuse)
    }

    /// Authenticate and restore the pinned original seed, without reopening the mutable lake.
    pub fn read_artifact(
        spec: &KernelRunSpec,
        root: &Path,
        pointer: &CheckpointFile,
        genesis: &ResidentGenesis,
        codec_limits: CheckpointLimits,
        owner_limits: SnapshotLimits,
    ) -> Result<Self, ReplayError> {
        Self::read_artifact_controlled(
            spec,
            root,
            pointer,
            genesis,
            codec_limits,
            owner_limits,
            &CheckpointReadControl::default(),
        )
    }

    pub(crate) fn read_artifact_controlled(
        spec: &KernelRunSpec,
        root: &Path,
        pointer: &CheckpointFile,
        genesis: &ResidentGenesis,
        codec_limits: CheckpointLimits,
        owner_limits: SnapshotLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self, ReplayError> {
        control.check().map_err(refuse)?;
        validate_spec(spec)?;
        if owner_limits.max_entries == 0 || owner_limits.max_string_bytes == 0 {
            return Err(refuse("zero original seed owner budget"));
        }
        let checked_genesis = ResidentGenesis::capture(
            genesis.seed_at(),
            spec.venue,
            genesis.sources().to_vec(),
            genesis.fingerprint().clone(),
        )?;
        if checked_genesis != *genesis {
            return Err(refuse("invalid original seed pinned genesis"));
        }
        // The codec bounds compressed/decompressed bytes, tokens, strings, depth and allocation
        // hints before decoding. Aggregate native-owner limits are checked before domain restore.
        let state = read_checkpoint_with_seed_controlled(
            root,
            pointer,
            codec_limits,
            decode::Seed(owner_limits),
            control,
        )
        .map_err(refuse)?;
        state.validate(spec, genesis, owner_limits)?;
        control.check().map_err(refuse)?;
        let mut seed = Self {
            books: BTreeMap::new(),
            contexts: BTreeMap::new(),
            history_starts: BTreeMap::new(),
        };
        for source in state.sources {
            control.check().map_err(refuse)?;
            seed.history_starts
                .insert(source.symbol, source.history_start);
            seed.books.insert(
                source.symbol,
                BarBook::restore_snapshot_checked(
                    source.book,
                    spec.venue,
                    source.symbol,
                    state.seed_at,
                    owner_limits,
                )?,
            );
            seed.contexts
                .insert(source.symbol, source.context.restore());
        }
        if seed.identify(spec)? != genesis.sources() {
            return Err(refuse(
                "restored original seed differs from pinned genesis sources",
            ));
        }
        control.check().map_err(refuse)?;
        Ok(seed)
    }
}

impl<'a> CaptureContext<'a> {
    fn capture(context: &'a ContextSeries) -> Self {
        Self {
            trades: Rows {
                rows: &context.trades,
                project: trade_tuple,
            },
            trade_coverage: &context.trade_coverage,
            funding: Rows {
                rows: &context.funding,
                project: |p| (p.funding_time, p.admitted_at, p.interval, p.rate),
            },
            funding_coverage: &context.funding_coverage,
            positioning: Rows {
                rows: &context.positioning,
                project: |p| (p.snapshot_at, p.admitted_at, p.crowd, p.top),
            },
            positioning_coverage: &context.positioning_coverage,
            liquidation: context.liquidation.as_ref().map(|liq| CaptureLiquidation {
                data_start: liq.data_start,
                minutes: Rows {
                    rows: &liq.inputs.minutes,
                    project: |p| {
                        (
                            p.open_time,
                            p.admitted_at,
                            p.high,
                            p.low,
                            p.volume.0,
                            p.quote_volume.0,
                            p.taker_buy_quote.0,
                        )
                    },
                },
                oi: Rows {
                    rows: &liq.inputs.oi,
                    project: |p| (p.at, p.admitted_at, p.open_interest.0),
                },
                top: Rows {
                    rows: &liq.inputs.top,
                    project: |p| (p.at, p.admitted_at, p.ratio),
                },
                hyperliquid: Rows {
                    rows: &liq.inputs.hyperliquid,
                    project: |p| {
                        (
                            p.sample_time,
                            p.admitted_at,
                            p.open_interest.0,
                            p.max_leverage,
                        )
                    },
                },
            }),
        }
    }
}
fn trade_tuple(p: &TradeRollup1m) -> TradeTuple {
    (
        p.open_time,
        p.available_at,
        match p.tape {
            TapeMinute::Gapped => None,
            TapeMinute::Complete(s) => Some((
                s.taker_buy.0,
                s.taker_sell.0,
                s.agg_ids.map(|i| (i.first, i.last)),
            )),
        },
    )
}

impl OriginalSeed {
    fn validate(
        &self,
        spec: &KernelRunSpec,
        genesis: &ResidentGenesis,
        limits: SnapshotLimits,
    ) -> Result<(), ReplayError> {
        if self.schema != SCHEMA
            || self.seed_at != Ts(spec.from_us)
            || self.seed_at != genesis.seed_at()
            || self.venue != spec.venue
            || self.bindings != genesis.sources()
            || self.sources.iter().map(|s| s.symbol).collect::<Vec<_>>() != CORE_SYMBOLS
            || self
                .sources
                .iter()
                .zip(&self.bindings)
                .any(|(s, b)| s.history_start != b.history_start)
        {
            return Err(refuse(
                "original seed schema, sources or pinned cut differs",
            ));
        }
        let mut count = self.sources.len().checked_add(self.bindings.len());
        let mut text = Some(self.schema.len());
        for source in &self.sources {
            let book = &source.book;
            let context = &source.context;
            let lengths = [
                book.series.len(),
                book.unread.len(),
                book.aggregator.derived_tfs.len(),
                book.aggregator.minutes.len(),
                book.aggregator.pending.len(),
                book.aggregator.materialized.len(),
                book.aggregator.sealed.len(),
                context.trades.len(),
                context.trade_coverage.len(),
                context.funding.len(),
                context.funding_coverage.len(),
                context.positioning.len(),
                context.positioning_coverage.len(),
            ];
            for n in lengths
                .into_iter()
                .chain(book.series.iter().map(|s| s.bars.len()))
            {
                count = count.and_then(|c| c.checked_add(n));
            }
            if let Some(liq) = &context.liquidation {
                for n in [
                    liq.minutes.len(),
                    liq.oi.len(),
                    liq.top.len(),
                    liq.hyperliquid.len(),
                ] {
                    count = count.and_then(|c| c.checked_add(n));
                }
            }
            text = text.and_then(|n| n.checked_add(book.schema.len()));
            for span in &book.unread {
                text = text.and_then(|n| n.checked_add(span.reason.len()));
            }
        }
        if count.is_none_or(|n| n > limits.max_entries)
            || text.is_none_or(|n| n > limits.max_string_bytes)
        {
            return Err(refuse("original seed aggregate owner bounds exceeded"));
        }
        Ok(())
    }
}

impl OriginalContext {
    fn restore(self) -> ContextSeries {
        ContextSeries {
            trades: self
                .trades
                .into_iter()
                .map(|(open_time, available_at, stats)| TradeRollup1m {
                    open_time,
                    available_at,
                    tape: stats.map_or(TapeMinute::Gapped, |(buy, sell, ids)| {
                        TapeMinute::Complete(TradeMinuteStats {
                            taker_buy: Vol(buy),
                            taker_sell: Vol(sell),
                            agg_ids: ids.map(|(first, last)| AggIdRange { first, last }),
                        })
                    }),
                })
                .collect(),
            trade_coverage: self.trade_coverage,
            funding: self
                .funding
                .into_iter()
                .map(|(funding_time, admitted_at, interval, rate)| FundingPoint {
                    funding_time,
                    admitted_at,
                    interval,
                    rate,
                })
                .collect(),
            funding_coverage: self.funding_coverage,
            positioning: self
                .positioning
                .into_iter()
                .map(|(snapshot_at, admitted_at, crowd, top)| PositioningPoint {
                    snapshot_at,
                    admitted_at,
                    crowd,
                    top,
                })
                .collect(),
            positioning_coverage: self.positioning_coverage,
            liquidation: self.liquidation.map(|liq| LiqSeries {
                data_start: liq.data_start,
                inputs: LiqInputs {
                    minutes: liq
                        .minutes
                        .into_iter()
                        .map(
                            |(open_time, admitted_at, high, low, volume, quote, taker)| LiqMinute {
                                open_time,
                                admitted_at,
                                high,
                                low,
                                volume: Vol(volume),
                                quote_volume: Vol(quote),
                                taker_buy_quote: Vol(taker),
                            },
                        )
                        .collect(),
                    oi: liq
                        .oi
                        .into_iter()
                        .map(|(at, admitted_at, oi)| LiqOiPoint {
                            at,
                            admitted_at,
                            open_interest: Vol(oi),
                        })
                        .collect(),
                    top: liq
                        .top
                        .into_iter()
                        .map(|(at, admitted_at, ratio)| LiqTopPoint {
                            at,
                            admitted_at,
                            ratio,
                        })
                        .collect(),
                    hyperliquid: liq
                        .hyperliquid
                        .into_iter()
                        .map(
                            |(sample_time, admitted_at, oi, max_leverage)| LiqVenuePoint {
                                sample_time,
                                admitted_at,
                                open_interest: Vol(oi),
                                max_leverage,
                            },
                        )
                        .collect(),
                },
            }),
        }
    }
}
