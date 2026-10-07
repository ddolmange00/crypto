//! Attach authenticated publication history before the resumed recorder accepts any output.
use super::super::core::publication::TradeRecoveryReadiness;
use super::*;
use crypto_store::lake::{PublicationDisposition, PublicationHistory};

impl StoreRollupSink {
    pub(in crate::live::recorder) fn prepare_recovery_publications(
        held: BTreeMap<(Symbol, Ts), MarkRow>,
        max_entries: usize,
    ) -> Result<super::recovery_guard::RecoveryPublications, LiveError> {
        super::recovery_guard::RecoveryPublications::new(held, max_entries)
    }

    /// The cold coordinator has already prepared the same-root buffers and original core.
    pub(in crate::live::recorder) fn apply_recovery_publications(
        &mut self,
        history: PublicationHistory,
        replay: super::super::core::publication::TradePublicationReplay,
        guard: super::recovery_guard::RecoveryPublications,
    ) {
        self.publication = Some(history);
        self.trade_publications = Some(replay);
        self.recovery = Some(guard);
    }

    /// Joint preparation: only proved pending mark slots are resolved. Original trade output
    /// obligations remain until exact native catchup output has passed this sink's guard.
    pub fn reconcile_checkpoint_publications(
        &mut self,
        core: &mut super::super::core::RecorderCore,
        history: PublicationHistory,
        at: Ts,
        limits: crypto_domain::snapshot::SnapshotLimits,
    ) -> Result<(), LiveError> {
        let prepared = core.prepare_publication_reconciliation(&history, at, limits)?;
        self.reconcile_publications(history)?;
        self.trade_publications = Some(core.apply_publication_reconciliation(prepared));
        Ok(())
    }

    pub fn read_pending_trade_publications(&self) -> Option<usize> {
        self.trade_publications
            .as_ref()
            .map(|replay| replay.pending_count())
    }

    /// Only incomplete native catchup is retryable; invalid owners and lineage are errors.
    pub(in crate::live::recorder) fn read_trade_recovery_readiness(
        &self,
        core: &super::super::core::RecorderCore,
    ) -> Result<TradeRecoveryReadiness, LiveError> {
        self.trade_publications
            .as_ref()
            .ok_or_else(|| sink_error("checkpoint publication reconciliation not prepared"))?
            .read_readiness(core)
    }

    pub(in crate::live::recorder) fn describe_trade_recovery_wait(
        &self,
        core: &super::super::core::RecorderCore,
    ) -> String {
        self.trade_publications.as_ref().map_or_else(
            || "trade reconciliation not prepared".into(),
            |t| t.describe_waiting(core),
        )
    }

    /// Trade proof only; this grants no kernel/session/transport execution authority.
    pub fn confirm_trade_publications(
        &self,
        core: &super::super::core::RecorderCore,
    ) -> Result<(), LiveError> {
        self.trade_publications
            .as_ref()
            .ok_or_else(|| sink_error("checkpoint publication reconciliation not prepared"))?
            .confirm(core)
    }

    /// Positive history for this exact lake. This does not authorize a runnable recovered core.
    /// Unknown or conflicting historical output returns an error before buffering; the native
    /// recorder latches that error, so partially advanced builders require fresh recovery.
    pub fn reconcile_publications(&mut self, history: PublicationHistory) -> Result<(), LiveError> {
        if self.publication.is_some()
            || self.recovery.is_some()
            || self.counters != SinkCounters::default()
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
            return Err(sink_error("publication history requires a fresh sink"));
        }
        let root = std::fs::canonicalize(&self.config.lake_root).map_err(sink_error)?;
        if root != history.lake_root() {
            return Err(sink_error("publication history belongs to another lake"));
        }
        self.publication = Some(history);
        Ok(())
    }

    pub(super) fn record_reconciled(
        &mut self,
        previous: Option<PublicationDisposition>,
    ) -> Result<bool, LiveError> {
        if previous != Some(PublicationDisposition::AlreadyPublished) {
            return Ok(false);
        }
        self.counters.rows_reconciled = self
            .counters
            .rows_reconciled
            .checked_add(1)
            .ok_or_else(|| sink_error("reconciled publication counter exhausted"))?;
        Ok(true)
    }
}
