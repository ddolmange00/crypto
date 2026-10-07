//! Exact bounded sample builders and retained merged mark identities.
use super::*;
use crate::live::rollup::MarkMinuteBuilderSnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SampleSnapshot {
    pub symbol: Symbol,
    pub source: MarkSource,
    pub builder: MarkMinuteBuilderSnapshot,
    pub last: Option<(Ts, Px)>,
    pub latest_receipt: Option<Ts>,
    pub finalized_through: Option<Ts>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MinuteSnapshot {
    pub symbol: Symbol,
    pub fact: MarkFact,
    pub receipt: Ts,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiveMarksSnapshot {
    pub schema: String,
    pub max_minutes: usize,
    pub official_window: Dur,
    pub samples: Vec<SampleSnapshot>,
    pub minutes: Vec<MinuteSnapshot>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub reconciled_closed: Vec<(Symbol, MarkSource, Ts)>,
    pub trimmed_before: Option<Ts>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub backfill: Vec<(Symbol, crate::live::ingest::MinuteBackfillProof)>,
}

impl LiveMarks {
    pub(in crate::live::recorder::inputs) fn capture_snapshot(&self) -> LiveMarksSnapshot {
        LiveMarksSnapshot {
            schema: if self.backfill.is_empty() {
                "crypto.v3.LiveMarks.v3"
            } else {
                "crypto.v3.LiveMarks.v4"
            }
            .into(),
            max_minutes: self.max_minutes,
            official_window: self.official_window,
            trimmed_before: self.trimmed_before,
            backfill: self
                .backfill
                .iter()
                .map(|(symbol, proof)| (*symbol, proof.clone()))
                .collect(),
            reconciled_closed: self
                .reconciled_closed
                .iter()
                .map(|(&(symbol, source), &open)| (symbol, source, open))
                .collect(),
            samples: self
                .samples
                .iter()
                .map(|(&(symbol, source), x)| SampleSnapshot {
                    symbol,
                    source,
                    builder: x.builder.capture_snapshot(),
                    last: x.last,
                    latest_receipt: x.latest_receipt,
                    finalized_through: x.finalized_through,
                })
                .collect(),
            minutes: self
                .minutes
                .iter()
                .map(|(&(symbol, _), &(fact, receipt))| MinuteSnapshot {
                    symbol,
                    fact,
                    receipt,
                })
                .collect(),
        }
    }

    pub(in crate::live::recorder::inputs) fn restore_snapshot_checked(
        dto: LiveMarksSnapshot,
        at: Ts,
        max_minutes: usize,
        official_window: Dur,
        budget: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let refuse = || LiveError::frame("invalid live marks snapshot");
        let entries = dto
            .samples
            .iter()
            .try_fold(
                dto.minutes
                    .len()
                    .checked_add(dto.reconciled_closed.len())
                    .and_then(|n| n.checked_add(dto.backfill.len()))
                    .ok_or_else(refuse)?,
                |n, x| {
                    n.checked_add(
                        1 + usize::from(x.builder.open.is_some())
                            + usize::from(x.builder.last_emitted.is_some())
                            + usize::from(x.builder.interrupted_through.is_some()),
                    )
                },
            )
            .ok_or_else(refuse)?;
        let strings = dto
            .samples
            .iter()
            .try_fold(dto.schema.len(), |n, x| {
                n.checked_add(x.builder.schema.len())
            })
            .ok_or_else(refuse)?;
        if !(dto.schema == "crypto.v3.LiveMarks.v3" && dto.backfill.is_empty()
            || dto.schema == "crypto.v3.LiveMarks.v4" && dto.backfill.len() == CORE_SYMBOLS.len()
            || dto.schema == "crypto.v3.LiveMarks.v2"
                && dto.reconciled_closed.is_empty()
                && dto.backfill.is_empty())
            || dto.max_minutes != max_minutes
            || max_minutes == 0
            || official_window.0 < 0
            || dto.official_window != official_window
            || dto.samples.len() > 10
            || dto.reconciled_closed.len() > 10
            || entries > budget.max_entries
            || strings > budget.max_string_bytes
            || dto
                .trimmed_before
                .is_some_and(|x| x > at || !Tf::M1.is_bar_open(x).unwrap_or(false))
        {
            return Err(refuse());
        }
        let mut backfill = BTreeMap::new();
        for ((symbol, proof), expected) in dto.backfill.into_iter().zip(CORE_SYMBOLS) {
            proof.validate_sealed(at)?;
            if symbol != expected {
                return Err(refuse());
            }
            backfill.insert(symbol, proof);
        }
        let mut reconciled_closed = BTreeMap::new();
        let mut previous = None;
        for (symbol, source, open) in dto.reconciled_closed {
            let key = (symbol, source);
            if previous.is_some_and(|old| old >= key)
                || !CORE_SYMBOLS.contains(&symbol)
                || !matches!(source, MarkSource::MarkWs | MarkSource::MarkSampled)
                || !Tf::M1.is_bar_open(open)?
                || Tf::M1.bar_close(open)? > at
            {
                return Err(refuse());
            }
            previous = Some(key);
            reconciled_closed.insert(key, open);
        }
        let mut samples = BTreeMap::new();
        let mut previous = None;
        for x in dto.samples {
            let key = (x.symbol, x.source);
            if previous.is_some_and(|p| p >= key)
                || !matches!(x.source, MarkSource::MarkWs | MarkSource::MarkSampled)
            {
                return Err(refuse());
            }
            previous = Some(key);
            let Some((last, price)) = x.last else {
                if x.builder.interrupted_through.is_none()
                    || x.builder.open.is_some()
                    || x.builder.last_emitted.is_some()
                    || x.builder.dropped_late != 0
                    || x.builder.dropped_partial != 0
                    || x.latest_receipt.is_some()
                    || x.finalized_through.is_some()
                {
                    return Err(refuse());
                }
                let builder = MarkMinuteBuilder::restore_snapshot_checked(x.builder, at, x.source)?;
                samples.insert(
                    key,
                    SampleState {
                        builder,
                        last: None,
                        latest_receipt: None,
                        finalized_through: None,
                    },
                );
                continue;
            };
            let last_open = Tf::M1.bar_open(last)?;
            if last > at
                || price.0 <= 0
                || x.builder.dropped_late != 0
                || x.finalized_through != x.builder.last_emitted
                || x.latest_receipt
                    .is_some_and(|receipt| receipt < last || receipt > at)
                || x.builder.open.is_some() != x.latest_receipt.is_some()
                || x.builder.open.as_ref().is_some_and(|open| {
                    reconciled_closed
                        .get(&key)
                        .is_some_and(|closed| open.open_time <= *closed)
                })
                || (x.builder.open.is_some()
                    && x.builder
                        .interrupted_through
                        .is_some_and(|fence| last <= fence))
            {
                return Err(refuse());
            }
            match &x.builder.open {
                Some(open) if open.open_time == last_open && open.close == price => {}
                None if x.finalized_through == Some(last_open) => {}
                None if x
                    .builder
                    .interrupted_through
                    .is_some_and(|fence| last <= fence) => {}
                _ => return Err(refuse()),
            }
            let builder = MarkMinuteBuilder::restore_snapshot_checked(x.builder, at, x.source)?;
            samples.insert(
                key,
                SampleState {
                    builder,
                    last: x.last,
                    latest_receipt: x.latest_receipt,
                    finalized_through: x.finalized_through,
                },
            );
        }
        let mut minutes = BTreeMap::new();
        let mut previous = None;
        let mut per_symbol = BTreeMap::<Symbol, usize>::new();
        for x in dto.minutes {
            let fact = x.fact;
            let key = (x.symbol, fact.open_time);
            if previous.is_some_and(|p| p >= key)
                || fact.last.is_some()
                || fact.ws.is_none() && fact.sampled.is_none() && fact.official.is_none()
                || dto
                    .trimmed_before
                    .is_some_and(|floor| fact.open_time < floor)
                || x.receipt > at
                || Tf::M1.bar_close(fact.open_time)? > x.receipt
            {
                return Err(refuse());
            }
            previous = Some(key);
            for ohlc in [fact.ws, fact.sampled, fact.official.map(|(bar, _)| bar)]
                .into_iter()
                .flatten()
            {
                validate_ohlc(x.symbol, fact.open_time, ohlc)?;
            }
            if let Some((_, receipt)) = fact.official {
                let close = Tf::M1.bar_close(fact.open_time)?;
                if receipt < close
                    || receipt > close.checked_add(official_window)?
                        && !backfill
                            .get(&x.symbol)
                            .is_some_and(|proof| proof.contains_recorded(fact.open_time, receipt))
                    || receipt > x.receipt
                {
                    return Err(refuse());
                }
            }
            for source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
                let present = if source == MarkSource::MarkWs {
                    fact.ws.is_some()
                } else {
                    fact.sampled.is_some()
                };
                if present
                    && !samples.get(&(x.symbol, source)).is_some_and(|sample| {
                        sample
                            .finalized_through
                            .is_some_and(|done| done >= fact.open_time)
                    })
                    && !reconciled_closed
                        .get(&(x.symbol, source))
                        .is_some_and(|done| *done >= fact.open_time)
                {
                    return Err(refuse());
                }
            }
            let count = per_symbol.entry(x.symbol).or_default();
            *count = count.checked_add(1).ok_or_else(refuse)?;
            if *count > max_minutes {
                return Err(refuse());
            }
            minutes.insert(key, (fact, x.receipt));
        }
        Ok(Self {
            max_minutes,
            official_window,
            samples,
            minutes,
            reconciled_closed,
            trimmed_before: dto.trimmed_before,
            backfill,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    type Fallible = Result<(), Box<dyn std::error::Error>>;
    const START: i64 = 1_704_067_200_000_000;
    fn budget() -> SnapshotLimits {
        SnapshotLimits {
            max_entries: 100,
            max_string_bytes: 1000,
        }
    }
    fn bytes(x: &LiveMarks) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec(&x.capture_snapshot())
    }

    #[test]
    fn merged_marks_json_preserves_receipt_and_sample_timer_continuation() -> Fallible {
        let mut native = LiveMarks::new(8, Dur::MINUTE);
        for source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
            for (second, price) in [(10, 100), (70, 105), (80, 110), (90, 101)] {
                let at = Ts(START + second * Dur::SECOND.0);
                native.observe_sample(
                    Symbol::BTC,
                    source,
                    at,
                    Px(price * 100_000_000),
                    Ts(at.0 + 1000),
                )?;
            }
        }
        let cutoff = Ts(START + 91 * Dur::SECOND.0);
        let dto = serde_json::from_slice(&bytes(&native)?)?;
        let mut restored =
            LiveMarks::restore_snapshot_checked(dto, cutoff, 8, Dur::MINUTE, budget())?;
        let due = Ts(START + 2 * Dur::MINUTE.0 + 3 * Dur::SECOND.0);
        assert_eq!(
            serde_json::to_vec(&native.close_due(due, Dur::SECOND)?)?,
            serde_json::to_vec(&restored.close_due(due, Dur::SECOND)?)?
        );
        // Official S3 was received earlier but dequeued later; merge cannot backdate the body.
        let official = MarkOhlc {
            open: Px(106 * 100_000_000),
            high: Px(111 * 100_000_000),
            low: Px(100 * 100_000_000),
            close: Px(102 * 100_000_000),
        };
        let open = Ts(START + Dur::MINUTE.0);
        let receipt = Ts(START + 2 * Dur::MINUTE.0 + Dur::SECOND.0);
        assert_eq!(
            native.merge(
                Symbol::BTC,
                open,
                MarkSource::MarkOfficial,
                official,
                receipt
            )?,
            restored.merge(
                Symbol::BTC,
                open,
                MarkSource::MarkOfficial,
                official,
                receipt
            )?
        );
        assert_eq!(native.minutes[&(Symbol::BTC, open)].1, due);
        assert_eq!(bytes(&native)?, bytes(&restored)?);
        let dto = serde_json::from_slice(&bytes(&native)?)?;
        restored = LiveMarks::restore_snapshot_checked(dto, due, 8, Dur::MINUTE, budget())?;
        let next = Ts(START + 2 * Dur::MINUTE.0 + 10 * Dur::SECOND.0);
        assert_eq!(
            native.observe_sample(
                Symbol::BTC,
                MarkSource::MarkWs,
                next,
                Px(108 * 100_000_000),
                next
            )?,
            restored.observe_sample(
                Symbol::BTC,
                MarkSource::MarkWs,
                next,
                Px(108 * 100_000_000),
                next
            )?
        );
        native.trim_before(open);
        restored.trim_before(open);
        assert_eq!(bytes(&native)?, bytes(&restored)?);
        Ok(())
    }

    #[test]
    fn merged_marks_refuses_duplicates_future_relations_and_budgets() -> Fallible {
        let mut native = LiveMarks::new(8, Dur::MINUTE);
        for second in [10, 70, 130] {
            let at = Ts(START + second * Dur::SECOND.0);
            native.observe_sample(
                Symbol::BTC,
                MarkSource::MarkWs,
                at,
                Px(100 * 100_000_000),
                at,
            )?;
        }
        let at = Ts(START + 131 * Dur::SECOND.0);
        let dto = native.capture_snapshot();
        assert!(
            LiveMarks::restore_snapshot_checked(dto.clone(), at, 7, Dur::MINUTE, budget()).is_err()
        );
        assert!(
            LiveMarks::restore_snapshot_checked(
                dto.clone(),
                at,
                8,
                Dur::MINUTE,
                SnapshotLimits {
                    max_entries: 1,
                    max_string_bytes: 1000
                }
            )
            .is_err()
        );
        assert!(
            LiveMarks::restore_snapshot_checked(
                dto.clone(),
                at,
                8,
                Dur::MINUTE,
                SnapshotLimits {
                    max_entries: 100,
                    max_string_bytes: 1
                }
            )
            .is_err()
        );
        for case in 0..8 {
            let mut bad = dto.clone();
            match case {
                0 => bad.samples.push(bad.samples[0].clone()),
                1 => bad.minutes.push(bad.minutes[0].clone()),
                2 => bad.samples[0].latest_receipt = Some(Ts(at.0 + 1)),
                3 => bad.samples[0].finalized_through = None,
                4 => bad.minutes[0].receipt = Ts(START),
                5 => bad.trimmed_before = Some(Ts(at.0 + Dur::MINUTE.0)),
                6 => bad.samples[0].builder.dropped_late = 1,
                _ => {
                    bad.reconciled_closed.push((
                        Symbol::BTC,
                        MarkSource::MarkWs,
                        Ts(START + Dur::MINUTE.0),
                    ));
                    bad.samples[0].finalized_through = None;
                }
            }
            assert!(
                LiveMarks::restore_snapshot_checked(bad, at, 8, Dur::MINUTE, budget()).is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn authenticated_closed_floor_restores_without_fabricating_raw_samples_and_survives_trim()
    -> Fallible {
        let mut native = LiveMarks::new(8, Dur::MINUTE);
        for second in [10, 70, 130] {
            let at = Ts(START + second * Dur::SECOND.0);
            native.observe_sample(Symbol::BTC, MarkSource::MarkWs, at, Px(100), at)?;
        }
        let at = Ts(START + 131 * Dur::SECOND.0);
        let mut dto = native.capture_snapshot();
        dto.samples.clear();
        assert!(
            LiveMarks::restore_snapshot_checked(dto.clone(), at, 8, Dur::MINUTE, budget()).is_err()
        );
        let proof = (Symbol::BTC, MarkSource::MarkWs, Ts(START + Dur::MINUTE.0));
        dto.reconciled_closed.push(proof);
        let wire = serde_json::to_vec(&dto)?;
        let mut restored = LiveMarks::restore_snapshot_checked(
            serde_json::from_slice(&wire)?,
            at,
            8,
            Dur::MINUTE,
            budget(),
        )?;
        assert!(restored.samples.is_empty());
        assert_eq!(serde_json::to_vec(&restored.capture_snapshot())?, wire);
        restored.trim_before(Ts(START + 2 * Dur::MINUTE.0));
        assert!(restored.minutes.is_empty());
        assert_eq!(restored.capture_snapshot().reconciled_closed, vec![proof]);
        let snapshot = restored.capture_snapshot();
        LiveMarks::restore_snapshot_checked(snapshot, at, 8, Dur::MINUTE, budget())?;
        Ok(())
    }

    #[test]
    fn closed_floor_refuses_invalid_order_grid_source_cutoff_and_budget_but_reads_empty_v2()
    -> Fallible {
        let native = LiveMarks::new(8, Dur::MINUTE);
        let at = Ts(START + Dur::MINUTE.0);
        let mut dto = native.capture_snapshot();
        assert_eq!(dto.schema, "crypto.v3.LiveMarks.v3");
        dto.schema = "crypto.v3.LiveMarks.v2".into();
        let json = serde_json::to_value(&dto)?;
        assert!(json.get("reconciled_closed").is_none());
        LiveMarks::restore_snapshot_checked(
            serde_json::from_value(json)?,
            at,
            8,
            Dur::MINUTE,
            budget(),
        )?;
        dto.schema = "crypto.v3.LiveMarks.v3".into();
        dto.reconciled_closed
            .push((Symbol::BTC, MarkSource::MarkWs, Ts(START)));
        for case in 0..7 {
            let mut bad = dto.clone();
            match case {
                0 => bad.reconciled_closed.push(bad.reconciled_closed[0]),
                1 => bad
                    .reconciled_closed
                    .insert(0, (Symbol::BTC, MarkSource::MarkSampled, Ts(START))),
                2 => bad.reconciled_closed[0].1 = MarkSource::MarkOfficial,
                3 => bad.reconciled_closed[0].2 = Ts(START + Dur::MINUTE.0),
                4 => bad.reconciled_closed[0].2 = Ts(START + 1),
                5 => bad.schema = "crypto.v3.LiveMarks.v2".into(),
                _ => bad.reconciled_closed = vec![bad.reconciled_closed[0]; 11],
            }
            assert!(
                LiveMarks::restore_snapshot_checked(bad, at, 8, Dur::MINUTE, budget()).is_err(),
                "closed proof damage {case}"
            );
        }
        let small = SnapshotLimits {
            max_entries: 0,
            ..budget()
        };
        assert!(LiveMarks::restore_snapshot_checked(dto, at, 8, Dur::MINUTE, small).is_err());
        // A genuine partial accumulator is valid until a recorded closed proof covers it.
        let mut native = LiveMarks::new(8, Dur::MINUTE);
        for second in [10, 70] {
            let at = Ts(START + second * Dur::SECOND.0);
            native.observe_sample(Symbol::BTC, MarkSource::MarkWs, at, Px(100), at)?;
        }
        let at = Ts(START + 131 * Dur::SECOND.0);
        let mut overlapping = native.capture_snapshot();
        LiveMarks::restore_snapshot_checked(overlapping.clone(), at, 8, Dur::MINUTE, budget())?;
        let open = overlapping.samples[0]
            .builder
            .open
            .as_ref()
            .ok_or("native open sample")?
            .open_time;
        assert_eq!(open, Ts(START + Dur::MINUTE.0));
        overlapping
            .reconciled_closed
            .push((Symbol::BTC, MarkSource::MarkWs, open));
        assert!(
            LiveMarks::restore_snapshot_checked(overlapping, at, 8, Dur::MINUTE, budget()).is_err()
        );
        Ok(())
    }
}
