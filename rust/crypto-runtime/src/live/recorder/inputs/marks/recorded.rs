//! Merge exact recorded closed slots; raw sample times/prices are never reconstructed from OHLC.
use super::*;

#[cfg(test)]
mod tests;

pub(in crate::live::recorder::inputs) struct PreparedRecordedMarks {
    minutes: BTreeMap<(Symbol, Ts), (MarkFact, Ts)>,
    floors: BTreeMap<(Symbol, MarkSource), Ts>,
    samples: BTreeMap<(Symbol, MarkSource), SampleState>,
    keep: Ts,
    backfill: BTreeMap<Symbol, crate::live::ingest::MinuteBackfillProof>,
}

impl LiveMarks {
    pub(in crate::live::recorder::inputs) fn prepare_recorded(
        &self,
        facts: &[(Symbol, MarkFact, Ts)],
        keep: Ts,
        at: Ts,
    ) -> Result<PreparedRecordedMarks, LiveError> {
        self.prepare_recorded_with_backfill(facts, keep, at, self.backfill.clone())
    }

    pub(in crate::live::recorder::inputs) fn prepare_recorded_with_backfill(
        &self,
        facts: &[(Symbol, MarkFact, Ts)],
        keep: Ts,
        at: Ts,
        mut backfill: BTreeMap<Symbol, crate::live::ingest::MinuteBackfillProof>,
    ) -> Result<PreparedRecordedMarks, LiveError> {
        let mut minutes = BTreeMap::new();
        let mut floors = BTreeMap::new();
        for &(symbol, fact, receipt) in facts {
            if let Some((_, observed)) = fact.official
                && let Some(proof) = backfill.get_mut(&symbol)
                && !proof.contains_recorded(fact.open_time, observed)
                && proof.can_admit(fact.open_time, observed)
            {
                proof.record(fact.open_time, observed)?;
            }
            validate_recorded_fact(
                symbol,
                fact,
                receipt,
                self.official_window,
                backfill.get(&symbol),
            )?;
            for (source, slot) in [
                (MarkSource::MarkWs, fact.ws),
                (MarkSource::MarkSampled, fact.sampled),
            ] {
                if slot.is_some() {
                    let key = (symbol, source);
                    let old = floors
                        .get(&key)
                        .copied()
                        .or_else(|| self.reconciled_closed.get(&key).copied());
                    floors.insert(
                        key,
                        old.map_or(fact.open_time, |open| open.max(fact.open_time)),
                    );
                }
            }
            let key = (symbol, fact.open_time);
            let known = minutes
                .get(&key)
                .or_else(|| self.minutes.get(&key))
                .copied();
            let combined = merge_recorded(known, fact, receipt)?;
            if fact.open_time >= keep {
                minutes.insert(key, combined);
            }
        }
        for symbol in CORE_SYMBOLS {
            let retained = self
                .minutes
                .keys()
                .filter(|(s, open)| *s == symbol && *open >= keep)
                .count();
            let added = minutes
                .keys()
                .filter(|key| key.0 == symbol && !self.minutes.contains_key(key))
                .count();
            if retained
                .checked_add(added)
                .is_none_or(|n| n > self.max_minutes)
            {
                return Err(LiveError::frame("recorded mark identity capacity exceeded"));
            }
        }
        let mut samples = BTreeMap::new();
        for (&key, &closed) in &floors {
            let Some(original) = self.samples.get(&key) else {
                continue;
            };
            let mut sample = original.clone();
            if sample
                .builder
                .capture_snapshot()
                .open
                .as_ref()
                .is_some_and(|open| open.open_time <= closed)
            {
                // This restored accumulator is only an incomplete prefix of the sealed fact.
                // Discard it using the existing interruption contract, preserving the raw last
                // observation and counters instead of inventing the missing samples.
                let fence = at
                    .max(sample.latest_receipt.unwrap_or(at))
                    .max(sample.last.map_or(at, |(seen, _)| seen))
                    .max(sample.builder.read_interrupted_through().unwrap_or(at));
                sample.builder.interrupt_open(fence)?;
                sample.latest_receipt = None;
                sample.finalized_through = sample.builder.read_finalized_through();
                samples.insert(key, sample);
            }
        }
        Ok(PreparedRecordedMarks {
            minutes,
            floors,
            samples,
            keep,
            backfill,
        })
    }

    pub(in crate::live::recorder::inputs) fn apply_recorded(
        &mut self,
        prepared: PreparedRecordedMarks,
    ) {
        self.trim_before(prepared.keep);
        self.minutes.extend(prepared.minutes);
        self.reconciled_closed.extend(prepared.floors);
        self.samples.extend(prepared.samples);
        self.backfill = prepared.backfill;
    }
}

fn validate_recorded_fact(
    symbol: Symbol,
    fact: MarkFact,
    receipt: Ts,
    window: Dur,
    backfill: Option<&crate::live::ingest::MinuteBackfillProof>,
) -> Result<(), LiveError> {
    let close = Tf::M1.bar_close(fact.open_time)?;
    if fact.last.is_some()
        || fact.ws.is_none() && fact.sampled.is_none() && fact.official.is_none()
        || receipt < close
    {
        return Err(LiveError::frame("recorded recorder mark source differs"));
    }
    for ohlc in [fact.ws, fact.sampled, fact.official.map(|(bar, _)| bar)]
        .into_iter()
        .flatten()
    {
        validate_ohlc(symbol, fact.open_time, ohlc)?;
    }
    if fact
        .official
        .is_some_and(|(_, observed)| observed < close || observed > receipt)
        || fact
            .official
            .map(|(_, observed)| {
                close.checked_add(window).map(|end| {
                    observed > end
                        && !backfill
                            .is_some_and(|proof| proof.contains_recorded(fact.open_time, observed))
                })
            })
            .transpose()?
            .unwrap_or(false)
    {
        return Err(LiveError::frame("recorded official mark receipt differs"));
    }
    Ok(())
}

fn merge_recorded(
    known: Option<(MarkFact, Ts)>,
    incoming: MarkFact,
    receipt: Ts,
) -> Result<(MarkFact, Ts), LiveError> {
    let Some((old, available)) = known else {
        return Ok((incoming, receipt));
    };
    fn slot<T: Copy + PartialEq>(old: Option<T>, new: Option<T>) -> Result<Option<T>, LiveError> {
        if matches!((old, new), (Some(a), Some(b)) if a != b) {
            return Err(LiveError::frame(
                "recorded mark closed slot identity changed",
            ));
        }
        Ok(old.or(new))
    }
    let merged = MarkFact {
        open_time: old.open_time,
        ws: slot(old.ws, incoming.ws)?,
        sampled: slot(old.sampled, incoming.sampled)?,
        official: slot(old.official, incoming.official)?,
        last: None,
    };
    // An already-known subset cannot refresh the original dependency receipt.
    let available = if merged == old {
        available
    } else {
        available.max(receipt)
    };
    Ok((merged, available))
}
