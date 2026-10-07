//! The liquidation map over time: canonical-epoch accumulators advanced interval by interval as
//! their inputs are admitted, and the snapshot a decision at `T` reads.
//!
//! - **Epochs.** An accumulator starts at every epoch boundary `k · epoch` (Unix epoch µs) the
//!   inputs cover from their first interval. The map at `T` is the accumulator started at
//!   `floor(T / epoch) · epoch − epoch`, so it is a function of the rows in `[that epoch, T]` only —
//!   the same whether a run started two weeks or two months earlier (live and replay agree once
//!   both hold the rows). Before such an accumulator exists (not enough history) the map is `None`.
//! - **PIT.** Interval `k` is applied once `T ≥ admitted_at(k)` (`super::interval`) and every
//!   earlier interval was applied (time order). The snapshot then removes the buckets reached by the
//!   1m bars admitted by `T` after the accumulator's last applied interval (the consumption rule is
//!   idempotent, so applying those bars again later changes nothing). Nothing admitted after `T` is
//!   read.
use crypto_domain::num::{Money, Px, Ts};
use crypto_domain::symbol::Symbol;

use super::LiqMapError;
use super::input_view::LiqInputView;
use super::interval::build_interval_plan_view;
use super::interval::{LiqInputs, STEP_US};
use super::policy::LiqMapPolicy;
use super::state::LiqAccumulator;

#[path = "binding.rs"]
mod binding;
#[path = "snapshot.rs"]
mod snapshot;
pub use snapshot::{LiqAccumulatorSnapshot, LiqRunnerSnapshot, PreparedLiqMapSnapshot};

/// One price bucket of a snapshot.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LiqBucket {
    pub lo: Px,
    pub hi: Px,
    /// Estimated notional of long positions liquidated in the bucket (below their entries).
    pub long_liq: Money,
    /// Estimated notional of short positions liquidated in the bucket (above their entries).
    pub short_liq: Money,
}

impl LiqBucket {
    pub fn mid(&self) -> i64 {
        self.lo.0 + (self.hi.0 - self.lo.0) / 2
    }

    pub fn total(&self) -> i128 {
        self.long_liq.0 + self.short_liq.0
    }
}

/// The map a decision at `at` reads (`D_ESTIMATED`, STRATEGY OBS-01).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiqMapSnapshot {
    pub symbol: Symbol,
    pub at: Ts,
    /// Latest admission among the inputs the snapshot read (≤ `at`).
    pub available_at: Ts,
    pub epoch: Ts,
    pub bucket_width: Px,
    /// Ascending by price.
    pub buckets: Vec<LiqBucket>,
    pub intervals: u32,
    pub intervals_with_oi: u32,
    pub intervals_with_venue: u32,
}

impl LiqMapSnapshot {
    /// Share (ppm) of the accumulator's intervals that had a Binance OI step.
    pub fn oi_coverage_ppm(&self) -> i64 {
        if self.intervals == 0 {
            return 0;
        }
        i64::from(self.intervals_with_oi) * 1_000_000 / i64::from(self.intervals)
    }
}

/// The map runner of one symbol (module docs).
#[derive(Debug, Clone)]
pub struct LiqMapRunner {
    input_binding: crypto_domain::ids::Digest32,
    symbol: Symbol,
    policy: LiqMapPolicy,
    inputs: LiqInputs,
    data_start: Ts,
    next_start: Ts,
    accs: Vec<LiqAccumulator>,
    last_read: Option<Ts>,
}

impl LiqMapRunner {
    /// A runner over `inputs` whose first interval starts at `data_start` (5m aligned; an
    /// accumulator starts only at an epoch boundary at or after it).
    pub fn new(
        symbol: Symbol,
        policy: LiqMapPolicy,
        inputs: LiqInputs,
        data_start: Ts,
    ) -> Result<LiqMapRunner, LiqMapError> {
        policy.validate()?;
        if data_start.0.rem_euclid(STEP_US) != 0 {
            return Err(LiqMapError::Order {
                detail: "data start on the 5m grid",
            });
        }
        Ok(LiqMapRunner {
            input_binding: binding::calculate_input_binding(symbol, &policy, &inputs, data_start)?,
            symbol,
            policy,
            inputs,
            data_start,
            next_start: data_start,
            accs: Vec::new(),
            last_read: None,
        })
    }

    /// The first epoch boundary at or after `at`.
    pub fn epoch_at_or_after(policy: &LiqMapPolicy, at: Ts) -> Ts {
        let epoch = policy.epoch.0;
        Ts(at.0.div_euclid(epoch) * epoch
            + if at.0.rem_euclid(epoch) == 0 {
                0
            } else {
                epoch
            })
    }

    /// The data start a run needs so that the map exists from `first_decision` on.
    pub fn required_data_start(policy: &LiqMapPolicy, first_decision: Ts) -> Ts {
        let epoch = policy.epoch.0;
        Ts(first_decision.0.div_euclid(epoch) * epoch - epoch)
    }

    fn reading_epoch(&self, at: Ts) -> Ts {
        let epoch = self.policy.epoch.0;
        Ts(at.0.div_euclid(epoch) * epoch - epoch)
    }

    /// Applies every interval admitted by `at` (module docs).
    pub fn advance(&mut self, at: Ts) -> Result<(), LiqMapError> {
        self.advance_view(at, None)
    }

    pub fn next_interval_start(&self) -> Ts {
        self.next_start
    }

    /// Immutable seed observations cannot be corrected through the native tail.
    pub fn validate_native_inputs(&self, native: &LiqInputs) -> Result<(), LiqMapError> {
        let differs = native.minutes.iter().any(|row| {
            self.inputs
                .minutes
                .binary_search_by_key(&row.open_time, |r| r.open_time)
                .ok()
                .is_some_and(|i| {
                    let old = self.inputs.minutes[i];
                    (
                        old.high,
                        old.low,
                        old.volume,
                        old.quote_volume,
                        old.taker_buy_quote,
                    ) != (
                        row.high,
                        row.low,
                        row.volume,
                        row.quote_volume,
                        row.taker_buy_quote,
                    )
                })
        }) || native.oi.iter().any(|row| {
            self.inputs
                .oi
                .binary_search_by_key(&row.at, |r| r.at)
                .ok()
                .is_some_and(|i| self.inputs.oi[i].open_interest != row.open_interest)
        }) || native.top.iter().any(|row| {
            self.inputs
                .top
                .binary_search_by_key(&row.at, |r| r.at)
                .ok()
                .is_some_and(|i| self.inputs.top[i].ratio != row.ratio)
        }) || native.hyperliquid.iter().any(|row| {
            self.inputs
                .hyperliquid
                .binary_search_by_key(&row.sample_time, |r| r.sample_time)
                .ok()
                .is_some_and(|i| {
                    (
                        self.inputs.hyperliquid[i].open_interest,
                        self.inputs.hyperliquid[i].max_leverage,
                    ) != (row.open_interest, row.max_leverage)
                })
        });
        if differs {
            return Err(LiqMapError::Order {
                detail: "native source differs from immutable seed",
            });
        }
        Ok(())
    }

    fn advance_view(&mut self, at: Ts, native: Option<&LiqInputs>) -> Result<(), LiqMapError> {
        if self.last_read.is_some_and(|last| at < last) {
            return Err(LiqMapError::Order {
                detail: "reads advance in decision time",
            });
        }
        self.last_read = Some(at);
        let epoch = self.policy.epoch.0;
        let inputs = native.map_or_else(
            || LiqInputView::seed(&self.inputs),
            |tail| LiqInputView::with_native(&self.inputs, tail, at),
        );
        while let Some(plan) =
            build_interval_plan_view(inputs, self.symbol, self.next_start, &self.policy)
        {
            if plan.admitted_at > at {
                break;
            }
            let start = plan.start;
            if start.0.rem_euclid(epoch) == 0 && start >= self.data_start {
                self.accs.push(LiqAccumulator::new(start));
            }
            let keep_from = start.0.div_euclid(epoch) * epoch - epoch;
            self.accs.retain(|acc| acc.epoch.0 >= keep_from);
            for acc in &mut self.accs {
                acc.apply_interval(&plan, &self.policy)?;
            }
            self.next_start = plan.end;
        }
        Ok(())
    }

    /// The snapshot a decision at `at` reads; `None` without an accumulator of the reading epoch.
    pub fn read_snapshot(&mut self, at: Ts) -> Result<Option<LiqMapSnapshot>, LiqMapError> {
        self.read_snapshot_view(at, None)
    }

    pub fn read_snapshot_with_inputs(
        &mut self,
        at: Ts,
        native: &LiqInputs,
    ) -> Result<Option<LiqMapSnapshot>, LiqMapError> {
        self.validate_native_inputs(native)?;
        self.read_snapshot_view(at, Some(native))
    }

    fn read_snapshot_view(
        &mut self,
        at: Ts,
        native: Option<&LiqInputs>,
    ) -> Result<Option<LiqMapSnapshot>, LiqMapError> {
        self.advance_view(at, native)?;
        let epoch = self.reading_epoch(at);
        let Some(acc) = self.accs.iter().find(|acc| acc.epoch == epoch) else {
            return Ok(None);
        };
        let mut view = acc.clone();
        let mut available_at = acc.processed_admitted;
        let inputs = native.map_or_else(
            || LiqInputView::seed(&self.inputs),
            |tail| LiqInputView::with_native(&self.inputs, tail, at),
        );
        for minute in inputs.minutes(acc.processed_end, Ts(i64::MAX)) {
            if minute.admitted_at > at {
                break;
            }
            view.consume_range(minute.low, minute.high);
            available_at = available_at.max(minute.admitted_at);
        }
        Ok(Some(build_snapshot(self.symbol, at, available_at, &view)))
    }
}

fn build_snapshot(
    symbol: Symbol,
    at: Ts,
    available_at: Ts,
    acc: &LiqAccumulator,
) -> LiqMapSnapshot {
    let width = acc.width.unwrap_or(1);
    let mut keys: Vec<i64> = acc.long.keys().chain(acc.short.keys()).copied().collect();
    keys.sort();
    keys.dedup();
    let buckets = keys
        .into_iter()
        .map(|key| LiqBucket {
            lo: Px(key * width),
            hi: Px((key + 1) * width),
            long_liq: Money(acc.long.get(&key).copied().unwrap_or(0)),
            short_liq: Money(acc.short.get(&key).copied().unwrap_or(0)),
        })
        .collect();
    LiqMapSnapshot {
        symbol,
        at,
        available_at,
        epoch: acc.epoch,
        bucket_width: Px(width),
        buckets,
        intervals: acc.intervals,
        intervals_with_oi: acc.intervals_with_oi,
        intervals_with_venue: acc.intervals_with_venue,
    }
}
