//! Exact observed context cursors and partial joins; restoring never runs pair expiration.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

use super::super::samples::LastSampleBuilderSnapshot;

const SCHEMA: &str = "crypto.v3.ContextRollups.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingPairSnapshot {
    pub symbol: Symbol,
    pub at: Ts,
    pub global: Option<(Rate, Ts)>,
    pub top: Option<(Rate, Ts)>,
    pub first_seen: Option<Ts>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContextRollupsSnapshot {
    pub schema: String,
    pub last_oi: Vec<(Symbol, Ts)>,
    pub last_positioning: Vec<(Symbol, Ts)>,
    pub last_funding: Vec<(Symbol, Ts)>,
    pub pending: Vec<PendingPairSnapshot>,
    pub hl: Vec<(Symbol, LastSampleBuilderSnapshot<HlAssetCtx>)>,
    pub positioning_unpaired: u64,
}

fn refuse(detail: &str) -> LiveError {
    LiveError::frame(format!("context rollup snapshot: {detail}"))
}

impl ContextRollupsSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        let (max_entries, max_string_bytes) = self.snapshot_usage()?;
        Ok(SnapshotLimits {
            max_entries,
            max_string_bytes,
        })
    }

    /// Includes every map entry and nested half/sample/cursor, without saturating sums.
    pub fn snapshot_usage(&self) -> Result<(usize, usize), LiveError> {
        let mut entries = self.last_oi.len();
        for count in [
            self.last_positioning.len(),
            self.last_funding.len(),
            self.pending.len(),
            self.hl.len(),
        ] {
            entries = entries
                .checked_add(count)
                .ok_or_else(|| refuse("entry count overflow"))?;
        }
        for pair in &self.pending {
            let count = usize::from(pair.global.is_some()) + usize::from(pair.top.is_some());
            entries = entries
                .checked_add(count)
                .ok_or_else(|| refuse("half count overflow"))?;
        }
        let mut strings = self.schema.len();
        for (_, builder) in &self.hl {
            entries = entries
                .checked_add(builder.entry_count())
                .ok_or_else(|| refuse("nested count overflow"))?;
            strings = strings
                .checked_add(builder.schema.len())
                .ok_or_else(|| refuse("string count overflow"))?;
        }
        Ok((entries, strings))
    }
}

impl ContextRollups {
    pub fn capture_snapshot(&self) -> ContextRollupsSnapshot {
        ContextRollupsSnapshot {
            schema: SCHEMA.into(),
            last_oi: self.last_oi.iter().map(|(&s, &at)| (s, at)).collect(),
            last_positioning: self
                .last_positioning
                .iter()
                .map(|(&s, &at)| (s, at))
                .collect(),
            last_funding: self.last_funding.iter().map(|(&s, &at)| (s, at)).collect(),
            pending: self
                .pending
                .iter()
                .map(|(&(symbol, at), pair)| PendingPairSnapshot {
                    symbol,
                    at,
                    global: pair.global,
                    top: pair.top,
                    first_seen: pair.first_seen,
                })
                .collect(),
            hl: self
                .hl
                .iter()
                .map(|(&s, b)| (s, b.capture_snapshot()))
                .collect(),
            positioning_unpaired: self.positioning_unpaired,
        }
    }

    /// Receipts establish observation, not minute closure or dequeue consumption. An overdue
    /// half and a half older than the last joined snapshot are native reachable states.
    pub fn restore_snapshot_checked(
        dto: ContextRollupsSnapshot,
        cutoff: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let (entries, strings) = dto.snapshot_usage()?;
        if dto.schema != SCHEMA || entries > limits.max_entries || strings > limits.max_string_bytes
        {
            return Err(refuse("schema or nested budget differs"));
        }
        let last_oi = restore_cursors(dto.last_oi, cutoff, true)?;
        let last_positioning = restore_cursors(dto.last_positioning, cutoff, true)?;
        let last_funding = restore_cursors(dto.last_funding, cutoff, false)?;
        let mut pending = BTreeMap::new();
        let mut previous = None;
        for pair in dto.pending {
            let key = (pair.symbol, pair.at);
            let half = match (pair.global, pair.top) {
                (Some(half), None) | (None, Some(half)) => half,
                _ => return Err(refuse("pending pair must retain exactly one half")),
            };
            if previous.is_some_and(|old| key <= old)
                || pair.at.0.rem_euclid(5 * Dur::MINUTE.0) != 0
                || pair.at > half.1
                || half.1 > cutoff
                || pair.first_seen != Some(half.1)
            {
                return Err(refuse("pending pair order, grid or receipt differs"));
            }
            checked(PositioningRow {
                open_time_us: pair.at.0,
                revision: 0,
                available_at_us: available(pair.at, half.1)?.0,
                global_long_short_ratio_e8: half.0.0,
                top_position_long_short_ratio_e8: half.0.0,
            })?;
            previous = Some(key);
            pending.insert(
                key,
                PendingPair {
                    global: pair.global,
                    top: pair.top,
                    first_seen: pair.first_seen,
                },
            );
        }
        let mut hl = BTreeMap::new();
        let mut previous = None;
        for (symbol, builder) in dto.hl {
            if previous.is_some_and(|old| symbol <= old) {
                return Err(refuse("duplicate or unordered Hyperliquid builder"));
            }
            previous = Some(symbol);
            let restored =
                LastSampleBuilder::restore_snapshot_checked(builder, cutoff, limits, |closed| {
                    build_hl_row(symbol, closed).map(|_| ())
                })?;
            hl.insert(symbol, restored);
        }
        Ok(Self {
            last_oi,
            last_positioning,
            last_funding,
            pending,
            hl,
            positioning_unpaired: dto.positioning_unpaired,
        })
    }
}

fn restore_cursors(
    cursors: Vec<(Symbol, Ts)>,
    cutoff: Ts,
    five_minute: bool,
) -> Result<BTreeMap<Symbol, Ts>, LiveError> {
    let mut out = BTreeMap::new();
    let mut previous = None;
    for (symbol, at) in cursors {
        if previous.is_some_and(|old| symbol <= old)
            || at > cutoff
            || (five_minute && at.0.rem_euclid(5 * Dur::MINUTE.0) != 0)
            || (!five_minute && at.0.checked_sub(1).is_none())
        {
            return Err(refuse("duplicate, unordered, future or off-grid cursor"));
        }
        // Funding labels may straddle receipt-time minute close, as the native owner permits.
        if !five_minute {
            Tf::M1.bar_open(Ts(at.0 - 1))?.checked_add(Dur::MINUTE)?;
        }
        previous = Some(symbol);
        out.insert(symbol, at);
    }
    Ok(out)
}
