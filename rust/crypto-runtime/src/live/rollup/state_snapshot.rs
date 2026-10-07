//! Exact mutable capture rollups. No transport, replay authority or threshold changes.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};
fn check(
    schema: &str,
    expected: &str,
    entries: usize,
    limits: SnapshotLimits,
) -> Result<(), LiveError> {
    if schema != expected || schema.len() > limits.max_string_bytes || entries > limits.max_entries
    {
        return Err(refuse());
    }
    Ok(())
}
/// The failing check is named by its source line (many checks share this refusal).
#[track_caller]
fn refuse() -> LiveError {
    let at = std::panic::Location::caller();
    LiveError::frame(format!(
        "invalid live rollup snapshot ({}:{})",
        at.file(),
        at.line()
    ))
}
fn closed(open: Ts, at: Ts) -> Result<(), LiveError> {
    if !Tf::M1.is_bar_open(open)? || minute_close(open)? > at {
        return Err(refuse());
    }
    Ok(())
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarDeduperSnapshot {
    pub schema: String,
    pub last_open: Vec<(Symbol, Ts)>,
}
impl BarDeduper {
    pub fn capture_snapshot(&self) -> BarDeduperSnapshot {
        BarDeduperSnapshot {
            schema: "crypto.v3.BarDeduper.v1".into(),
            last_open: self.last_open.iter().map(|(s, t)| (*s, *t)).collect(),
        }
    }
    pub fn restore_snapshot_checked(
        dto: BarDeduperSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        check(
            &dto.schema,
            "crypto.v3.BarDeduper.v1",
            dto.last_open.len(),
            limits,
        )?;
        let mut last_open = BTreeMap::new();
        let mut previous = None;
        for (symbol, time) in dto.last_open {
            closed(time, at)?;
            if previous.is_some_and(|p| p >= symbol) {
                return Err(refuse());
            }
            previous = Some(symbol);
            last_open.insert(symbol, time);
        }
        Ok(Self { last_open })
    }
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkRowSnapshot {
    pub open_time: Ts,
    pub revision: i32,
    pub available_at: Ts,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
    pub source: MarkSource,
}
impl MarkRowSnapshot {
    fn capture(r: &MarkRow) -> Self {
        Self {
            open_time: Ts(r.open_time_us),
            revision: r.revision,
            available_at: Ts(r.available_at_us),
            open: Px(r.open_e8),
            high: Px(r.high_e8),
            low: Px(r.low_e8),
            close: Px(r.close_e8),
            source: r.mark_source,
        }
    }
    fn restore(self, at: Ts) -> Result<MarkRow, LiveError> {
        closed(self.open_time, at)?;
        if self.available_at > at
            || !matches!(self.source, MarkSource::MarkWs | MarkSource::MarkSampled)
        {
            return Err(refuse());
        }
        check_row(MarkRow {
            open_time_us: self.open_time.0,
            revision: self.revision,
            available_at_us: self.available_at.0,
            open_e8: self.open.0,
            high_e8: self.high.0,
            low_e8: self.low.0,
            close_e8: self.close.0,
            mark_source: self.source,
        })
    }
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkRowSelectorSnapshot {
    pub schema: String,
    pub official_window: Dur,
    pub pending: Vec<MarkRowSnapshot>,
    pub last_emitted: Option<Ts>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub reconciled_published: Vec<Ts>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub backfill: Option<crate::live::ingest::MinuteBackfillProof>,
}
impl MarkRowSelector {
    pub fn capture_snapshot(&self) -> MarkRowSelectorSnapshot {
        MarkRowSelectorSnapshot {
            schema: if self.backfill.is_some() {
                "crypto.v3.MarkRowSelector.v3"
            } else {
                "crypto.v3.MarkRowSelector.v2"
            }
            .into(),
            official_window: self.official_window,
            pending: self
                .pending
                .values()
                .map(MarkRowSnapshot::capture)
                .collect(),
            last_emitted: self.last_emitted,
            reconciled_published: self.reconciled_published.iter().copied().collect(),
            backfill: self.backfill.clone(),
        }
    }
    pub fn restore_snapshot_checked(
        dto: MarkRowSelectorSnapshot,
        at: Ts,
        expected_official_window: Dur,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let expected_schema = match dto.schema.as_str() {
            "crypto.v3.MarkRowSelector.v1"
                if dto.reconciled_published.is_empty() && dto.backfill.is_none() =>
            {
                "crypto.v3.MarkRowSelector.v1"
            }
            "crypto.v3.MarkRowSelector.v2" if dto.backfill.is_none() => {
                "crypto.v3.MarkRowSelector.v2"
            }
            "crypto.v3.MarkRowSelector.v3" if dto.backfill.is_some() => {
                "crypto.v3.MarkRowSelector.v3"
            }
            _ => return Err(refuse()),
        };
        check(
            &dto.schema,
            expected_schema,
            dto.pending
                .len()
                .checked_add(dto.reconciled_published.len())
                .and_then(|n| n.checked_add(usize::from(dto.backfill.is_some())))
                .ok_or_else(refuse)?,
            limits,
        )?;
        if dto.official_window != expected_official_window || expected_official_window.0 < 0 {
            return Err(refuse());
        }
        if let Some(proof) = &dto.backfill {
            proof.validate_sealed(at)?;
            let tail = dto.last_emitted.map(minute_close).transpose()?;
            let consumed_window = proof.window.is_some_and(|plan| proof.through > plan.start);
            if if proof.finished && proof.through > proof.start {
                tail.is_none_or(|tail| tail < proof.through)
            } else if consumed_window {
                tail != Some(proof.through)
            } else {
                tail.is_some_and(|tail| tail > proof.through)
            } {
                return Err(LiveError::frame(format!(
                    "invalid live rollup snapshot: mark backfill/emission tail differ: tail={:?}                      start={} through={} finished={} window={:?} pending={}",
                    tail.map(|t| t.0),
                    proof.start.0,
                    proof.through.0,
                    proof.finished,
                    proof.window.map(|w| (w.start.0, w.end.0)),
                    dto.pending.len(),
                )));
            }
        }
        if let Some(last) = dto.last_emitted {
            closed(last, at)?;
        }
        let mut pending = BTreeMap::new();
        let mut previous = dto.last_emitted;
        for row in dto.pending {
            let open = row.open_time;
            if previous.is_some_and(|p| p >= open) {
                return Err(refuse());
            }
            previous = Some(open);
            pending.insert(open, row.restore(at)?);
        }
        let mut reconciled_published = BTreeSet::new();
        let mut previous = dto.last_emitted;
        for open in dto.reconciled_published {
            closed(open, at)?;
            if previous.is_some_and(|p| p >= open) || pending.contains_key(&open) {
                return Err(refuse());
            }
            previous = Some(open);
            reconciled_published.insert(open);
        }
        Ok(Self {
            official_window: expected_official_window,
            pending,
            last_emitted: dto.last_emitted,
            reconciled_published,
            backfill: dto.backfill,
        })
    }
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeMinuteSnapshot {
    pub open_time: Ts,
    pub available_at: Ts,
    pub taker_buy_volume: Vol,
    pub taker_sell_volume: Vol,
    pub agg_trade_count: u64,
    pub cvd: Vol,
    pub first_id: u64,
    pub last_id: u64,
}
impl TradeMinuteSnapshot {
    fn capture(x: &TradeMinute) -> Self {
        Self {
            open_time: x.open_time,
            available_at: x.available_at,
            taker_buy_volume: x.taker_buy_volume,
            taker_sell_volume: x.taker_sell_volume,
            agg_trade_count: x.agg_trade_count,
            cvd: x.cvd,
            first_id: x.first_id,
            last_id: x.last_id,
        }
    }
    fn restore(self, at: Ts) -> Result<TradeMinute, LiveError> {
        let span = self
            .last_id
            .checked_sub(self.first_id)
            .map(|n| u128::from(n) + 1);
        if !Tf::M1.is_bar_open(self.open_time)?
            || self.open_time > at
            || self.available_at < self.open_time
            || self.available_at > at
            || self.taker_buy_volume.0 < 0
            || self.taker_sell_volume.0 < 0
            || self.agg_trade_count == 0
            || span.is_none_or(|n| u128::from(self.agg_trade_count) > n)
            || self
                .taker_buy_volume
                .0
                .checked_sub(self.taker_sell_volume.0)
                != Some(self.cvd.0)
        {
            return Err(refuse());
        }
        Ok(TradeMinute {
            open_time: self.open_time,
            available_at: self.available_at,
            taker_buy_volume: self.taker_buy_volume,
            taker_sell_volume: self.taker_sell_volume,
            agg_trade_count: self.agg_trade_count,
            cvd: self.cvd,
            first_id: self.first_id,
            last_id: self.last_id,
        })
    }
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeMinuteBuilderSnapshot {
    pub catchup_until: Option<Ts>,
    pub poll_covered_through: Option<Ts>,
    pub poll_coverage_required: bool,
    pub schema: String,
    pub symbol: Symbol,
    pub last_id: Option<u64>,
    pub last_trade_time: Option<Ts>,
    pub open: Option<TradeMinuteSnapshot>,
    pub last_emitted: Option<Ts>,
    pub first_is_partial: bool,
    pub dropped_late: u64,
    pub dropped_partial: u64,
}
impl TradeMinuteBuilder {
    pub fn capture_snapshot(&self) -> TradeMinuteBuilderSnapshot {
        TradeMinuteBuilderSnapshot {
            schema: "crypto.v3.TradeMinuteBuilder.v3".into(),
            catchup_until: self.catchup_until,
            poll_covered_through: self.poll_covered_through,
            poll_coverage_required: self.poll_coverage_required,
            symbol: self.symbol,
            last_id: self.last_id,
            last_trade_time: self.last_trade_time,
            open: self.open.as_ref().map(TradeMinuteSnapshot::capture),
            last_emitted: self.last_emitted,
            first_is_partial: self.first_is_partial,
            dropped_late: self.dropped_late,
            dropped_partial: self.dropped_partial,
        }
    }
    pub fn restore_snapshot_checked(
        dto: TradeMinuteBuilderSnapshot,
        at: Ts,
        expected_symbol: Symbol,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        check(
            &dto.schema,
            "crypto.v3.TradeMinuteBuilder.v3",
            usize::from(dto.open.is_some())
                + usize::from(dto.catchup_until.is_some())
                + usize::from(dto.poll_covered_through.is_some())
                + usize::from(dto.last_trade_time.is_some()),
            limits,
        )?;
        if dto.symbol != expected_symbol
            || dto.last_id.is_some() != dto.last_trade_time.is_some()
            || dto.last_trade_time.is_some_and(|time| time > at)
            || dto.catchup_until.is_some_and(|until| until > at)
            || dto.poll_covered_through.is_some_and(|covered| covered > at)
            || !dto.poll_coverage_required
                && (dto.poll_covered_through.is_some() || dto.catchup_until.is_some())
            || dto.catchup_until.is_some_and(|until| {
                dto.poll_covered_through
                    .is_some_and(|covered| covered >= until)
            })
            || dto.last_emitted.is_some() && dto.dropped_partial == 0
            || !dto.first_is_partial && (dto.last_emitted.is_none() || dto.dropped_partial == 0)
            || dto.last_id.is_none() && (dto.open.is_some() || !dto.first_is_partial)
        {
            return Err(refuse());
        }
        for time in [
            dto.catchup_until,
            dto.poll_covered_through,
            dto.last_trade_time,
        ]
        .into_iter()
        .flatten()
        {
            Tf::M1.bar_open(time)?;
        }
        if let Some(last) = dto.last_emitted {
            closed(last, at)?;
        }
        let open = dto.open.map(|x| x.restore(at)).transpose()?;
        if let Some(x) = &open
            && (dto.last_emitted.is_some_and(|last| x.open_time <= last)
                || dto.last_id.is_none_or(|last| last < x.last_id))
        {
            return Err(refuse());
        }
        Ok(Self {
            catchup_until: dto.catchup_until,
            poll_covered_through: dto.poll_covered_through,
            poll_coverage_required: dto.poll_coverage_required,
            symbol: expected_symbol,
            last_id: dto.last_id,
            last_trade_time: dto.last_trade_time,
            open,
            last_emitted: dto.last_emitted,
            first_is_partial: dto.first_is_partial,
            dropped_late: dto.dropped_late,
            dropped_partial: dto.dropped_partial,
        })
    }
}

impl BarDeduperSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: self.last_open.len(),
            max_string_bytes: self.schema.len(),
        })
    }
}

impl MarkRowSelectorSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: self
                .pending
                .len()
                .checked_add(self.reconciled_published.len())
                .and_then(|n| n.checked_add(usize::from(self.backfill.is_some())))
                .ok_or_else(refuse)?,
            max_string_bytes: self.schema.len(),
        })
    }
}

impl TradeMinuteBuilderSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: usize::from(self.open.is_some())
                + usize::from(self.catchup_until.is_some())
                + usize::from(self.poll_covered_through.is_some())
                + usize::from(self.last_trade_time.is_some()),
            max_string_bytes: self.schema.len(),
        })
    }
}
