//! Restore original unpublished rows only after authenticating their Tape and current publications.
use super::snapshot::{
    PreparedStoreBuffers, StoreSinkSnapshot, StoreWindowSnapshot, canonical_store_root,
};
use super::*;
use crate::decision_tape::{DecisionTapePosition, PositionedTapeItem, PositionedTapeReader};
use crypto_store::lake::{PublicationDisposition, PublicationHistory};
use crypto_store::tape::{TapePrefix, physical_row_bytes};

pub(super) struct ValidatedCheckpointCut {
    cut: DecisionTapePosition,
    prefix: TapePrefix,
    next_seq: u64,
    observed_at: Ts,
}

/// All fallible checks precede this handle; it contains no writer or execution authority.
pub(in crate::live::recorder) struct PreparedBufferAdoption {
    bars: Windows<BarRow>,
    marks: Windows<MarkRow>,
    trades: Windows<TradeRow>,
    open_interest: Windows<OpenInterestRow>,
    premium: Windows<PremiumRow>,
    oi_hist: Windows<OpenInterestHistRow>,
    positioning: Windows<PositioningRow>,
    funding: Windows<FundingRow>,
    hl_asset_ctx: Windows<HlAssetCtxRow>,
    counters: SinkCounters,
}

impl StoreRollupSink {
    /// An absent native cut permits original captures and authenticated zero-cut metadata.
    /// No decision receipt, enriched WAL cut or reset writer can stand in for zero decisions.
    pub(in crate::live::recorder) fn validate_checkpoint_position(
        &self,
        position: Option<&DecisionTapePosition>,
        at: Ts,
    ) -> Result<(), LiveError> {
        if let Some(cut) = position {
            return self.validate_checkpoint_cut(cut, at);
        }
        self.tape.validate_ingest_origin().map_err(sink_error)?;
        let prefix = self.tape.prefix().map_err(sink_error)?;
        let next = self.tape.next_seq();
        if self.last_decision_receipt.is_some() || prefix.first_seq != 1 || next == 0 {
            return Err(sink_error(
                "zero-cut checkpoint Tape origin or decision receipt differs",
            ));
        }
        let range = (next > 1).then(|| (1, next - 1));
        self.tape
            .with_locked_reader(|reader| {
                let mut steps =
                    PositionedTapeReader::new(reader.records(), range, true).map_err(sink_error)?;
                while let Some(item) = steps.next_item() {
                    match item.map_err(sink_error)? {
                        PositionedTapeItem::Capture(_) => {}
                        PositionedTapeItem::Admission(marker) => {
                            if marker.admission.last_cut.is_some()
                                || marker.admission.observed_at > at
                            {
                                return Err(sink_error(
                                    "zero-cut metadata has another cut or future receipt",
                                ));
                            }
                        }
                        PositionedTapeItem::Step(_) => {
                            return Err(sink_error(
                                "zero-cut checkpoint contains an enriched decision",
                            ));
                        }
                    }
                }
                if steps.verified_prefix() != Some(prefix) {
                    return Err(sink_error(
                        "zero-cut checkpoint complete Tape prefix differs",
                    ));
                }
                Ok(())
            })
            .map_err(sink_error)?
    }

    /// Matches the complete physical EOF authenticated by cold recovery/WAL reconciliation.
    pub(in crate::live::recorder) fn validate_recovery_tape(
        &self,
        expected: TapePrefix,
        range: Option<(u64, u64)>,
    ) -> Result<(), LiveError> {
        let next = match range {
            Some((first, last)) if first == expected.first_seq && first <= last => {
                last.checked_add(1)
            }
            None if expected.first_seq == 1 => Some(1),
            _ => None,
        };
        if self.tape.prefix().map_err(sink_error)? != expected || next != Some(self.tape.next_seq())
        {
            return Err(sink_error("recovery complete Tape prefix/range changed"));
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn validate_checkpoint_cut(
        &self,
        cut: &DecisionTapePosition,
        at: Ts,
    ) -> Result<(), LiveError> {
        let prefix = self.tape.prefix().map_err(sink_error)?;
        if at < cut.decision_at
            || cut.last_seq >= self.tape.next_seq()
            || cut.prefix_first_seq != prefix.first_seq
        {
            return Err(sink_error("checkpoint sink observation/Tape cut differs"));
        }
        // The native append receipt binds normal captures without re-reading historical Tape.
        if let Some(receipt) = self.last_decision_receipt {
            if receipt.seqs != Some((cut.first_seq, cut.last_seq))
                || receipt.prefix.first_seq != cut.prefix_first_seq
                || receipt.prefix.digest != cut.prefix_digest
            {
                return Err(sink_error(
                    "checkpoint sink is not the session's latest cut",
                ));
            }
            return Ok(());
        }
        // Nothing can append through this exclusive owner without changing the prefix/sequence.
        // A changed cut, earlier observation or even one new metadata row requires a new scan.
        if self.checkpoint_cut.borrow().as_ref().is_some_and(|saved| {
            saved.cut == *cut
                && saved.prefix == prefix
                && saved.next_seq == self.tape.next_seq()
                && saved.observed_at <= at
        }) {
            return Ok(());
        }
        // Reopened writers have no in-memory cut receipt. Authenticate the actual complete EOF.
        let began = std::time::Instant::now();
        self.tape
            .with_locked_reader(|reader| {
                let mut steps = PositionedTapeReader::new(
                    reader.records(),
                    Some((prefix.first_seq, self.tape.next_seq() - 1)),
                    true,
                )
                .map_err(sink_error)?;
                let mut last = None;
                while let Some(item) = steps.next_item() {
                    match item.map_err(sink_error)? {
                        PositionedTapeItem::Capture(_) => {}
                        PositionedTapeItem::Step(step) => last = Some(step.position),
                        PositionedTapeItem::Admission(marker) => {
                            // Physical binding only: session/cold owners authorize permissions.
                            if marker.admission.last_cut.as_ref() != last.as_ref()
                                || marker.admission.observed_at > at
                            {
                                return Err(sink_error(
                                    "reopened metadata preceding cut or receipt differs",
                                ));
                            }
                        }
                    }
                }
                if last.as_ref() != Some(cut) || steps.verified_prefix() != Some(prefix) {
                    return Err(sink_error("reopened sink cut/complete Tape prefix differs"));
                }
                Ok(())
            })
            .map_err(sink_error)??;
        *self.checkpoint_cut.borrow_mut() = Some(ValidatedCheckpointCut {
            cut: cut.clone(),
            prefix,
            next_seq: self.tape.next_seq(),
            observed_at: at,
        });
        eprintln!(
            "recorder checkpoint Tape authentication next_seq={} elapsed_ms={}",
            self.tape.next_seq(),
            began.elapsed().as_millis()
        );
        Ok(())
    }

    /// The handle originates in an authenticated joint checkpoint. Reconcile each original
    /// row, including its receipt, against current files before attaching any buffer.
    /// This restores storage continuity only; it grants no market/session execution authority.
    pub fn restore_checkpoint_buffers(
        &mut self,
        prepared: PreparedStoreBuffers,
        history: &PublicationHistory,
        at: Ts,
    ) -> Result<(), LiveError> {
        if prepared.has_reconciliation() {
            return Err(sink_error(
                "recheckpoint reconciliation requires joint cold owner adoption",
            ));
        }
        let adoption = self.prepare_checkpoint_buffers(prepared, history, at)?;
        self.apply_checkpoint_buffers(adoption);
        Ok(())
    }

    pub(in crate::live::recorder) fn prepare_checkpoint_buffers(
        &self,
        prepared: PreparedStoreBuffers,
        history: &PublicationHistory,
        at: Ts,
    ) -> Result<PreparedBufferAdoption, LiveError> {
        self.prepare_checkpoint_buffers_controlled(prepared, history, at, &Default::default())
    }

    pub(in crate::live::recorder) fn prepare_checkpoint_buffers_controlled(
        &self,
        prepared: PreparedStoreBuffers,
        history: &PublicationHistory,
        at: Ts,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<PreparedBufferAdoption, LiveError> {
        control.check().map_err(sink_error)?;
        let mut saved = prepared.into_snapshot();
        self.validate_buffer_destination(&saved, history, at)?;
        self.validate_buffer_tape(&saved, control)?;
        let mut reconciled = 0u64;
        macro_rules! prepare {
            ($field:ident, $assess:ident) => {
                let $field = reconcile_windows(
                    saved.$field,
                    |symbol, row| history.$assess(symbol, row).map_err(sink_error),
                    &mut reconciled,
                    control,
                )?;
            };
        }
        prepare!(bars, assess_buffered_bar);
        prepare!(marks, assess_buffered_mark);
        prepare!(trades, assess_buffered_trade);
        prepare!(open_interest, assess_buffered_open_interest);
        prepare!(premium, assess_buffered_premium);
        prepare!(oi_hist, assess_buffered_oi_hist);
        prepare!(positioning, assess_buffered_positioning);
        prepare!(funding, assess_buffered_funding);
        prepare!(hl_asset_ctx, assess_buffered_hl_asset_ctx);
        saved.counters.rows_reconciled = saved
            .counters
            .rows_reconciled
            .checked_add(reconciled)
            .ok_or_else(|| sink_error("restored publication counter exhausted"))?;
        control.check().map_err(sink_error)?;
        Ok(PreparedBufferAdoption {
            bars,
            marks,
            trades,
            open_interest,
            premium,
            oi_hist,
            positioning,
            funding,
            hl_asset_ctx,
            counters: saved.counters,
        })
    }

    pub(in crate::live::recorder) fn apply_checkpoint_buffers(
        &mut self,
        prepared: PreparedBufferAdoption,
    ) {
        self.bars = prepared.bars;
        self.marks = prepared.marks;
        self.trades = prepared.trades;
        self.open_interest = prepared.open_interest;
        self.premium = prepared.premium;
        self.oi_hist = prepared.oi_hist;
        self.positioning = prepared.positioning;
        self.funding = prepared.funding;
        self.hl_asset_ctx = prepared.hl_asset_ctx;
        self.counters = prepared.counters;
        // Current watermark/preflight/caps remain current; restoring an old W0 is unsafe.
    }

    fn validate_buffer_destination(
        &self,
        saved: &StoreSinkSnapshot,
        history: &PublicationHistory,
        at: Ts,
    ) -> Result<(), LiveError> {
        if self.counters != SinkCounters::default()
            || self.publication.is_some()
            || self.trade_publications.is_some()
            || self.recovery.is_some()
            || !self.bars.is_empty()
            || !self.marks.is_empty()
            || !self.trades.is_empty()
            || !self.open_interest.is_empty()
            || !self.premium.is_empty()
            || !self.oi_hist.is_empty()
            || !self.positioning.is_empty()
            || !self.funding.is_empty()
            || !self.hl_asset_ctx.is_empty()
        {
            return Err(sink_error("buffer restore requires an untouched sink"));
        }
        if at < saved.captured_at
            || history.availability_cutoff_us() != at.0
            || history.lake_root() != saved.lake_root
            || canonical_store_root(&self.config.lake_root)? != saved.lake_root
            || canonical_store_root(&self.config.tape_root)? != saved.tape_root
            || self.config.window != saved.window
            || self.settle != saved.settle
            || self.config.producer != saved.producer
            || self.config.capture_id != saved.capture_id
        {
            return Err(sink_error("buffer root/policy/source/cutoff differs"));
        }
        Ok(())
    }

    fn validate_buffer_tape(
        &self,
        saved: &StoreSinkSnapshot,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<(), LiveError> {
        let current = self.tape.prefix().map_err(sink_error)?;
        if current.first_seq != saved.tape_prefix.first_seq
            || self.tape.next_seq() < saved.next_tape_seq
        {
            return Err(sink_error("buffer checkpoint Tape origin/range differs"));
        }
        if self.tape.next_seq() == saved.next_tape_seq {
            return if current == saved.tape_prefix {
                Ok(())
            } else {
                Err(sink_error("buffer checkpoint Tape prefix differs"))
            };
        }
        self.tape
            .with_locked_reader_controlled(control, |reader| {
                let mut prefix = TapePrefix::new(current.first_seq).map_err(sink_error)?;
                let mut next = current.first_seq;
                let mut records = reader.records();
                while next < saved.next_tape_seq {
                    // Do not fetch and then discard an error just beyond the saved prefix.
                    let row = records
                        .next()
                        .ok_or_else(|| sink_error("buffer Tape prefix ended early"))?
                        .map_err(sink_error)?;
                    if row.tape_seq != next {
                        return Err(sink_error("buffer Tape prefix gap"));
                    }
                    prefix.append_canonical(
                        &physical_row_bytes(row.tape_seq, &row.record).map_err(sink_error)?,
                    );
                    next = next
                        .checked_add(1)
                        .ok_or_else(|| sink_error("Tape sequence overflow"))?;
                }
                if next != saved.next_tape_seq || prefix != saved.tape_prefix {
                    return Err(sink_error(
                        "buffer checkpoint is not an original Tape prefix",
                    ));
                }
                Ok(())
            })
            .map_err(sink_error)?
    }
}

fn reconcile_windows<R: LakeRow>(
    windows: Vec<StoreWindowSnapshot<R>>,
    assess: impl Fn(Symbol, &R) -> Result<PublicationDisposition, LiveError>,
    reconciled: &mut u64,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<Windows<R>, LiveError> {
    let mut result = BTreeMap::new();
    for window in windows {
        control.check().map_err(sink_error)?;
        let mut retained = Vec::new();
        for row in window.rows {
            control.check().map_err(sink_error)?;
            if assess(window.symbol, &row)? == PublicationDisposition::AlreadyPublished {
                *reconciled = reconciled
                    .checked_add(1)
                    .ok_or_else(|| sink_error("restored publication count overflow"))?;
            } else {
                retained.push(row);
            }
        }
        if !retained.is_empty() {
            result.insert((window.symbol, window.window.t0_us), retained);
        }
    }
    Ok(result)
}
