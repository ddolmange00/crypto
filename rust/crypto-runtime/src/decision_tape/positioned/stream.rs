//! Incremental physical range validation with at most one bounded cut retained.
use crypto_store::tape::TapeError;

use super::*;

/// Drain to EOF to verify the expected final physical row. Every failure is terminal.
pub struct PositionedTapeReader<I> {
    records: I,
    expected: Option<(u64, u64)>,
    consumed: u64,
    allow_capture: bool,
    previous: Option<Ts>,
    finished: bool,
    verified_eof: bool,
    prefix: TapePrefix,
    recorder: recorder::RecorderTapeState,
    checkpoint_anchor: Option<u64>,
}

#[cfg(all(test, feature = "live"))]
mod checkpoint_capture_tests {
    use super::*;

    #[test]
    fn checkpoint_suffix_keeps_clock_skew_capture_without_admitting_it_as_input()
    -> Result<(), Box<dyn std::error::Error>> {
        use crate::live::normalize::{IngestSequencer, ws::decode_ws_text};
        let frame = decode_ws_text(
            r#"{"stream":"btcusdt@markPrice@1s","data":{"e":"markPriceUpdate","E":1791486857000,"s":"BTCUSDT","p":"81460","i":"81502","r":"0.00002344","T":1791504000000}}"#,
            Ts(1791486856901099),
        )?;
        let frame = IngestSequencer::new().assign(frame, CapabilityState::Ready);
        let record =
            crate::live::recorder::tape::build_tape_record(&frame).ok_or("mark capture")?;
        let row = StoredTapeRecord {
            tape_seq: 1,
            record,
        };
        let mut replay =
            PositionedTapeReader::new(std::iter::once(Ok(row.clone())), Some((1, 1)), true)?;
        assert!(replay.next_item().ok_or("strict replay error")?.is_err());
        let mut sealed = PositionedTapeReader::for_checkpoint_anchor(
            std::iter::once(Ok(row.clone())),
            Some((1, 1)),
            1,
        )?;
        assert!(sealed.next_item().ok_or("sealed prefix error")?.is_err());
        let mut lineage = PositionedTapeReader::for_checkpoint_anchor(
            std::iter::once(Ok(row.clone())),
            Some((1, 1)),
            0,
        )?;
        assert!(
            matches!(
                lineage.next_item().ok_or("suffix capture")??,
                PositionedTapeItem::Capture(_)
            ),
            "the observation is never a kernel step"
        );
        assert!(lineage.next_item().is_none());
        assert!(lineage.verified_prefix().is_some());
        let mut corrupt = row;
        corrupt.record.key.ingest_seq = Some(999);
        let mut lineage = PositionedTapeReader::for_checkpoint_anchor(
            std::iter::once(Ok(corrupt)),
            Some((1, 1)),
            0,
        )?;
        assert!(lineage.next_item().ok_or("key identity error")?.is_err());
        assert!(lineage.verified_prefix().is_none());
        Ok(())
    }
}

impl<I: Iterator<Item = Result<StoredTapeRecord, TapeError>>> PositionedTapeReader<I> {
    pub fn new(
        records: I,
        expected: Option<(u64, u64)>,
        allow_capture: bool,
    ) -> Result<Self, DecisionTapeError> {
        if expected.is_some_and(|(first, last)| first == 0 || last < first) {
            return Err(invalid("invalid expected decision cut sequence range"));
        }
        bounds::validate_policy(DecisionTapePolicy::default())?;
        Ok(Self {
            records,
            expected,
            consumed: 0,
            allow_capture,
            previous: None,
            finished: false,
            verified_eof: false,
            prefix: TapePrefix::new(expected.map_or(1, |(first, _)| first)).map_err(invalid)?,
            recorder: recorder::RecorderTapeState::default(),
            checkpoint_anchor: None,
        })
    }

    /// The sealed prefix and every native cut retain ordinary PIT validation. Later raw
    /// captures are retained hash evidence and are never supplied as kernel inputs.
    pub(crate) fn for_checkpoint_anchor(
        records: I,
        expected: Option<(u64, u64)>,
        anchor_last_seq: u64,
    ) -> Result<Self, DecisionTapeError> {
        let mut reader = Self::new(records, expected, true)?;
        reader.checkpoint_anchor = Some(anchor_last_seq);
        Ok(reader)
    }

    /// Available only after a successful drain of the entire expected physical range.
    /// A terminal error is finished but never authenticates a prefix.
    pub fn verified_prefix(&self) -> Option<TapePrefix> {
        self.verified_eof.then_some(self.prefix)
    }

    fn read_row(&mut self) -> Result<Option<StoredTapeRecord>, DecisionTapeError> {
        let Some(row) = self.records.next() else {
            let expected_count = self.expected.map_or(0, |(first, last)| last - first + 1);
            if self.consumed != expected_count {
                return Err(invalid("decision cut sequence range is incomplete"));
            }
            return Ok(None);
        };
        let row = row.map_err(invalid)?;
        let Some((first, last)) = self.expected else {
            return Err(invalid("invalid expected decision cut sequence range"));
        };
        let next = first.checked_add(self.consumed).filter(|seq| *seq <= last);
        if next != Some(row.tape_seq) {
            return Err(invalid("decision cut sequence is missing or out of order"));
        }
        bounds::record_bytes(&row.record, DecisionTapePolicy::default().max_record_bytes)?;
        let bytes = physical_row_bytes(&row, DecisionTapePolicy::default())?;
        self.prefix.append_canonical(&bytes);
        self.consumed += 1;
        Ok(Some(row))
    }

    fn read_item(&mut self) -> Result<Option<PositionedTapeItem>, DecisionTapeError> {
        let before = self.prefix;
        let before_seq = self
            .expected
            .map_or(0, |(first, _)| first - 1 + self.consumed);
        let Some(first) = self.read_row()? else {
            return Ok(None);
        };
        if let Some(admission) = decode_stored_minute_admission(&first, before_seq, before)? {
            if !self.allow_capture {
                return Err(invalid(
                    "minute admission is outside the decision-only Tape contract",
                ));
            }
            self.recorder.validate_admission(&admission.admission)?;
            return Ok(Some(PositionedTapeItem::Admission(admission)));
        }
        if let Some(fault) = decode_worker_fault(&first.record)? {
            if !self.allow_capture {
                return Err(invalid(
                    "worker fault is outside the decision-only Tape contract",
                ));
            }
            self.recorder.validate_worker_fault(&fault)?;
            return Ok(Some(PositionedTapeItem::Capture(first)));
        }
        let capture = if self.allow_capture {
            if self
                .checkpoint_anchor
                .is_some_and(|anchor| first.tape_seq > anchor)
            {
                self.recorder.is_checkpoint_suffix_capture(&first.record)?
            } else {
                self.recorder.is_capture_record(&first.record)?
            }
        } else {
            false
        };
        if capture {
            return Ok(Some(PositionedTapeItem::Capture(first)));
        }
        let policy = DecisionTapePolicy::default();
        let chunked = version(&first) == Some(DECISION_CHUNK_VERSION);
        let mut total = bounds::record_bytes(&first.record, policy.max_record_bytes)?;
        let mut cut = vec![first];
        if chunked {
            loop {
                // Refuse before pulling another row into this cut's retained collection.
                if cut.len() >= policy.max_records_per_cut {
                    return Err(invalid("complete cut exceeds max_records_per_cut"));
                }
                let row = self
                    .read_row()?
                    .ok_or_else(|| invalid("decision chunk has no seal"))?;
                let sealed = matches!(
                    version(&row),
                    Some(DECISION_SEAL_VERSION | chunks::QUOTE_SEAL_VERSION)
                );
                if !sealed && version(&row) != Some(DECISION_CHUNK_VERSION) {
                    return Err(invalid("decision chunk is interrupted by another record"));
                }
                bounds::add_bytes(
                    &mut total,
                    bounds::record_bytes(&row.record, policy.max_record_bytes)?,
                    policy.max_cut_bytes,
                )?;
                cut.push(row);
                if sealed {
                    break;
                }
            }
        }
        let first = cut[0].tape_seq;
        let last = cut[cut.len() - 1].tape_seq;
        let mut step = decode_positioned_steps(&cut, Some((first, last)), false)?
            .into_iter()
            .next()
            .ok_or_else(|| invalid("missing decoded decision cut"))?;
        step.position.prefix_first_seq = self.expected.map_or(1, |(first, _)| first);
        step.position.prefix_digest = self.prefix.digest;
        self.recorder.validate_step(&step.step)?;
        if self
            .previous
            .is_some_and(|at| step.position.decision_at <= at)
        {
            return Err(invalid("decision cuts are duplicated or out of order"));
        }
        self.previous = Some(step.position.decision_at);
        Ok(Some(PositionedTapeItem::Step(step)))
    }

    /// Use for recovery whenever nondecision authorization can occur in this physical Tape.
    /// Drain through EOF: a yielded admission or cut alone does not authenticate the full tail.
    pub fn next_item(&mut self) -> Option<Result<PositionedTapeItem, DecisionTapeError>> {
        if self.finished {
            return None;
        }
        match self.read_item() {
            Ok(Some(item)) => Some(Ok(item)),
            Ok(None) => {
                self.finished = true;
                self.verified_eof = true;
                None
            }
            Err(error) => {
                self.finished = true;
                Some(Err(error))
            }
        }
    }
}

fn version(row: &StoredTapeRecord) -> Option<&str> {
    row.record
        .payload
        .get("version")
        .and_then(serde_json::Value::as_str)
}

impl<I: Iterator<Item = Result<StoredTapeRecord, TapeError>>> Iterator for PositionedTapeReader<I> {
    type Item = Result<PositionedTapeStep, DecisionTapeError>;
    fn next(&mut self) -> Option<Self::Item> {
        loop {
            match self.next_item()? {
                Ok(PositionedTapeItem::Capture(row)) => match decode_worker_fault(&row.record) {
                    Ok(Some(_)) => {
                        self.finished = true;
                        return Some(Err(invalid(
                            "worker fault requires the positioned item API",
                        )));
                    }
                    Err(error) => {
                        self.finished = true;
                        return Some(Err(error));
                    }
                    Ok(None) => continue,
                },
                Ok(PositionedTapeItem::Step(step)) => return Some(Ok(step)),
                Ok(PositionedTapeItem::Admission(_)) => {
                    self.finished = true;
                    return Some(Err(invalid(
                        "minute admission requires the positioned item API",
                    )));
                }
                Err(error) => return Some(Err(error)),
            }
        }
    }
}
