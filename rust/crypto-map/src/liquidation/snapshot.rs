//! Mutable epoch checkpoint bound to trusted immutable inputs, never a read-view clone.
use super::*;
use crypto_domain::ids::Digest32;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiqAccumulatorSnapshot {
    pub epoch: Ts,
    pub width: Option<i64>,
    pub long: Vec<(i64, Money)>,
    pub short: Vec<(i64, Money)>,
    pub processed_end: Ts,
    pub processed_admitted: Ts,
    pub intervals: u32,
    pub intervals_with_oi: u32,
    pub intervals_with_venue: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiqRunnerSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub input_binding: Digest32,
    pub next_start: Ts,
    pub last_read: Option<Ts>,
    pub accumulators: Vec<LiqAccumulatorSnapshot>,
}

pub struct PreparedLiqMapSnapshot {
    next_start: Ts,
    last_read: Option<Ts>,
    accumulators: Vec<LiqAccumulator>,
}

fn require(ok: bool, detail: &'static str) -> Result<(), LiqMapError> {
    if ok {
        Ok(())
    } else {
        Err(LiqMapError::Order { detail })
    }
}

impl LiqMapRunner {
    pub fn capture_snapshot_checked(&self, at: Ts) -> Result<LiqRunnerSnapshot, LiqMapError> {
        require(
            self.last_read.is_none_or(|last| last <= at),
            "future liquidation read cursor",
        )?;
        require(
            self.accs.iter().all(|a| a.processed_admitted <= at),
            "future liquidation admission",
        )?;
        Ok(LiqRunnerSnapshot {
            schema: "crypto.v3.LiqRunnerSnapshot.v1".into(),
            captured_at: at,
            input_binding: self.input_binding,
            next_start: self.next_start,
            last_read: self.last_read,
            accumulators: self
                .accs
                .iter()
                .map(|a| LiqAccumulatorSnapshot {
                    epoch: a.epoch,
                    width: a.width,
                    long: a.long.iter().map(|(k, m)| (*k, Money(*m))).collect(),
                    short: a.short.iter().map(|(k, m)| (*k, Money(*m))).collect(),
                    processed_end: a.processed_end,
                    processed_admitted: a.processed_admitted,
                    intervals: a.intervals,
                    intervals_with_oi: a.intervals_with_oi,
                    intervals_with_venue: a.intervals_with_venue,
                })
                .collect(),
        })
    }

    pub fn prepare_snapshot_checked(
        &self,
        s: LiqRunnerSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedLiqMapSnapshot, LiqMapError> {
        self.prepare_snapshot_view(s, at, limits, None)
    }

    pub fn prepare_snapshot_with_inputs(
        &self,
        s: LiqRunnerSnapshot,
        at: Ts,
        limits: SnapshotLimits,
        native: &LiqInputs,
    ) -> Result<PreparedLiqMapSnapshot, LiqMapError> {
        self.validate_native_inputs(native)?;
        self.prepare_snapshot_view(s, at, limits, Some(native))
    }

    fn prepare_snapshot_view(
        &self,
        s: LiqRunnerSnapshot,
        at: Ts,
        limits: SnapshotLimits,
        native: Option<&LiqInputs>,
    ) -> Result<PreparedLiqMapSnapshot, LiqMapError> {
        let count = s
            .accumulators
            .iter()
            .try_fold(s.accumulators.len(), |n, a| {
                n.checked_add(a.long.len())?.checked_add(a.short.len())
            });
        require(
            count.is_some_and(|n| n <= limits.max_entries)
                && s.schema.len() <= limits.max_string_bytes,
            "liquidation snapshot allocation bound",
        )?;
        require(
            s.schema == "crypto.v3.LiqRunnerSnapshot.v1"
                && s.captured_at == at
                && s.input_binding == self.input_binding,
            "liquidation snapshot schema/cut/input binding differs",
        )?;
        require(
            s.next_start >= self.data_start
                && s.next_start.0.rem_euclid(STEP_US) == 0
                && s.next_start <= at.max(self.data_start),
            "liquidation interval cursor differs",
        )?;
        require(
            s.last_read.is_none_or(|last| last <= at)
                && (s.last_read.is_some()
                    || (s.next_start == self.data_start && s.accumulators.is_empty())),
            "liquidation read cursor differs",
        )?;
        if let Some(last) = s.last_read {
            let inputs = native.map_or_else(
                || LiqInputView::seed(&self.inputs),
                |tail| LiqInputView::with_native(&self.inputs, tail, last),
            );
            require(
                build_interval_plan_view(inputs, self.symbol, s.next_start, &self.policy)
                    .is_none_or(|plan| plan.admitted_at > last),
                "liquidation cursor skipped admitted interval",
            )?;
        }
        let mut expected_epochs = Vec::new();
        let mut last_plan = None;
        if s.next_start > self.data_start {
            let last_start = Ts(s
                .next_start
                .0
                .checked_sub(STEP_US)
                .ok_or(LiqMapError::Order {
                    detail: "liquidation cursor underflow",
                })?);
            let selected_at = s
                .accumulators
                .first()
                .map_or(s.last_read.unwrap_or(at), |acc| acc.processed_admitted);
            let inputs = native.map_or_else(
                || LiqInputView::seed(&self.inputs),
                |tail| LiqInputView::with_native(&self.inputs, tail, selected_at),
            );
            let plan = build_interval_plan_view(inputs, self.symbol, last_start, &self.policy)
                .ok_or(LiqMapError::Order {
                    detail: "liquidation last interval lacks source",
                })?;
            require(
                plan.admitted_at <= s.last_read.unwrap_or(at),
                "liquidation interval admitted after read",
            )?;
            let epoch = self.policy.epoch.0;
            let current =
                last_start
                    .0
                    .div_euclid(epoch)
                    .checked_mul(epoch)
                    .ok_or(LiqMapError::Order {
                        detail: "liquidation epoch overflow",
                    })?;
            let previous = current.checked_sub(epoch).ok_or(LiqMapError::Order {
                detail: "liquidation epoch underflow",
            })?;
            for value in [previous, current] {
                if value >= self.data_start.0 {
                    expected_epochs.push(Ts(value));
                }
            }
            last_plan = Some(plan);
        }
        require(
            s.accumulators.iter().map(|a| a.epoch).eq(expected_epochs),
            "liquidation accumulator epoch ownership differs",
        )?;
        let mut accumulators = Vec::with_capacity(s.accumulators.len());
        for a in s.accumulators {
            let expected =
                (i128::from(s.next_start.0) - i128::from(a.epoch.0)) / i128::from(STEP_US);
            require(
                a.processed_end == s.next_start
                    && i128::from(a.intervals) == expected
                    && a.intervals_with_oi <= a.intervals
                    && a.intervals_with_venue <= a.intervals,
                "liquidation counters/end differ",
            )?;
            require(
                last_plan
                    .as_ref()
                    .is_some_and(|p| a.processed_admitted == p.admitted_at)
                    && a.processed_admitted <= at
                    && a.width.is_none_or(|w| w > 0),
                "liquidation admission/width differs",
            )?;
            require(
                a.width.is_some() || (a.long.is_empty() && a.short.is_empty()),
                "liquidation mass without width",
            )?;
            let long = restore_side(a.long, a.width)?;
            let short = restore_side(a.short, a.width)?;
            let sum = long
                .values()
                .chain(short.values())
                .try_fold(0i128, |n, m| n.checked_add(*m));
            require(
                sum.is_some_and(|n| n.checked_mul(1_000_000_000).is_some()),
                "liquidation mass arithmetic overflow",
            )?;
            accumulators.push(LiqAccumulator {
                epoch: a.epoch,
                width: a.width,
                long,
                short,
                processed_end: a.processed_end,
                processed_admitted: a.processed_admitted,
                intervals: a.intervals,
                intervals_with_oi: a.intervals_with_oi,
                intervals_with_venue: a.intervals_with_venue,
            });
        }
        Ok(PreparedLiqMapSnapshot {
            next_start: s.next_start,
            last_read: s.last_read,
            accumulators,
        })
    }

    /// Apply only to the same trusted owner used to prepare; enclosing callers prepare all first.
    pub fn apply_snapshot(&mut self, s: PreparedLiqMapSnapshot) {
        self.next_start = s.next_start;
        self.last_read = s.last_read;
        self.accs = s.accumulators;
    }
}

fn restore_side(
    entries: Vec<(i64, Money)>,
    width: Option<i64>,
) -> Result<BTreeMap<i64, i128>, LiqMapError> {
    require(
        entries.windows(2).all(|w| w[0].0 < w[1].0),
        "liquidation bins duplicate/unordered",
    )?;
    let mut side = BTreeMap::new();
    for (key, mass) in entries {
        require(
            key >= 0
                && mass.0 > 0
                && width.is_some_and(|width| {
                    key.checked_add(1)
                        .and_then(|k| k.checked_mul(width))
                        .is_some()
                }),
            "liquidation bin mass/geometry differs",
        )?;
        side.insert(key, mass.0);
    }
    Ok(side)
}
