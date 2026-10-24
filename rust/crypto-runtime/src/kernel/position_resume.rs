//! Current economic owners, separate from analysis and market-history checkpoints.
use super::boundary::ConfirmedAccountingBoundary;
use super::state::decision_snapshot::DecisionStateSnapshot;
use super::state::snapshot::CampaignSnapshotLimits;
use super::*;
use crypto_store::ledger::{LedgerPolicy, LedgerReader};
mod legacy;
mod tape;
pub use legacy::read_legacy_positions;
pub use tape::{QuoteExecution, QuoteExecutionKind};

/// Existing commit/queue bounds apply to the single SQLite materialized owner.
pub(crate) fn limits() -> CampaignSnapshotLimits {
    let entries = LedgerQueuePolicy::INITIAL.max_queued_rows;
    CampaignSnapshotLimits {
        max_entries: entries,
        max_string_bytes: LedgerPolicy::default().max_bytes_per_commit as usize,
        protection: crypto_shadow::protection::ProtectionSnapshotLimits {
            max_pending_minutes: entries,
            max_line_history: entries,
            max_filled_versions: entries,
        },
    }
}

/// Read current positions directly. A later partial economic group is an explicit
/// refusal: it must be reconciled, never silently replaced by an older inventory.
pub fn read_current_positions(
    reader: &LedgerReader,
    config: &KernelConfig,
    root: &std::path::Path,
    artifact_limits: crypto_store::checkpoint::CheckpointLimits,
) -> Result<
    Option<(
        DecisionState,
        HashChain,
        Option<ConfirmedAccountingBoundary>,
    )>,
    KernelError,
> {
    let Some((seq, bytes)) = reader
        .read_position_resume(LedgerPolicy::default().max_bytes_per_commit)
        .map_err(|error| KernelError::Ledger(error.to_string()))?
    else {
        return Ok(None);
    };
    let row = reader
        .read_row(seq)
        .map_err(|error| KernelError::Ledger(error.to_string()))?
        .ok_or_else(|| KernelError::Ledger("position anchor missing".into()))?;
    let (snapshot, confirmed) = if row.kind
        == crypto_domain::transition::DurableTransitionKind::Checkpoint
    {
        let anchor =
            super::ledger::snapshot::VerifiedLedgerCheckpoint::read(reader, seq, config.run_key)?;
        if !anchor.file().path.contains("/positions/") {
            return Err(KernelError::Ledger(
                "position file namespace differs".into(),
            ));
        }
        let snapshot: DecisionStateSnapshot =
            crypto_store::checkpoint::read_checkpoint(root, anchor.file(), artifact_limits)
                .map_err(|error| KernelError::Ledger(error.to_string()))?;
        if serde_json::to_vec(&snapshot).map_err(|error| KernelError::Ledger(error.to_string()))?
            != bytes
        {
            return Err(KernelError::Ledger(
                "position row differs from sealed source".into(),
            ));
        }
        (snapshot, anchor.accounting())
    } else {
        let (boundary, confirmed) =
            boundary::AccountingBoundary::read_at(reader, seq, config.run_key)?;
        let snapshot: DecisionStateSnapshot = serde_json::from_slice(&bytes)
            .map_err(|error| KernelError::Ledger(format!("position resume: {error}")))?;
        let state = DecisionState::restore_snapshot_checked(
            snapshot.clone(),
            config,
            boundary.decision_at,
            limits(),
            Some(reader),
        )?;
        if crypto_domain::ids::canonical_digest(
            crate::recovery::DECISION_SUMMARY_TAG,
            &state.build_summary(),
        )? != boundary.decision_digest
        {
            return Err(KernelError::Ledger(
                "position resume differs from its accounting fence".into(),
            ));
        }
        (snapshot, Some(confirmed))
    };
    let at = snapshot.captured_at;
    let state =
        DecisionState::restore_snapshot_checked(snapshot, config, at, limits(), Some(reader))?;
    for row in reader.rows_after(seq) {
        let row = row.map_err(|error| KernelError::Ledger(error.to_string()))?;
        if boundary::is_effect(row.kind)
            || row.kind == crypto_domain::transition::DurableTransitionKind::AccountingBoundary
        {
            return Err(KernelError::PositionResumeSuffix);
        }
    }
    let tail = reader
        .verify()
        .map_err(|error| KernelError::Ledger(error.to_string()))?;
    Ok(Some((
        state,
        HashChain::resume(tail.chain.last_seq, tail.chain.head),
        confirmed,
    )))
}

#[derive(Debug, Clone, Copy, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CurrentMark {
    pub symbol: Symbol,
    pub price: Px,
    pub source_at: Ts,
    pub basis: crypto_shadow::protection::JudgeBasis,
}
#[derive(Debug, Clone, Copy, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CurrentTrade {
    pub symbol: Symbol,
    pub price: Px,
    pub source_at: Ts,
}
impl<'a> Kernel<'a> {
    /// Cold recovery has already reproduced and matched the durable cut prefix. At the
    /// authenticated Tape EOF, publish only its original queued rows in existing lane order.
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by live WAL adoption (live/recorder/checkpoint/recovery/wal.rs).
    pub(crate) fn flush_recovered_ledger(&mut self) -> Result<(), KernelError> {
        self.ledger.submit(Vec::new())?;
        Ok(())
    }

    /// One actual dequeue cut has one accounting fence, across control and CORE5 quotes.
    pub fn apply_position_step(
        &mut self,
        at: Ts,
        controls: Option<(&StepBatch, &StepPayloads)>,
        marks: &[CurrentMark],
        trades: &[CurrentTrade],
    ) -> Result<Vec<DurableTransition>, KernelError> {
        self.ledger.validate_capacity()?;
        if at < self.config.genesis_at || self.last_decision_at.is_some_and(|last| at <= last) {
            return Err(KernelError::Protection(
                "position cut does not advance time".into(),
            ));
        }
        let mut state = self.state.clone();
        let mut work = StepWork {
            run_key: Some(self.config.run_key),
            ..StepWork::default()
        };
        if let Some((batch, payloads)) = controls {
            if batch.decision_at != at {
                return Err(KernelError::Protection(
                    "position control cut differs".into(),
                ));
            }
            self.apply_control_inputs(&mut state, &mut work, batch, payloads)?;
        }
        protection::apply_pending_stops(&mut state, at, &mut work)?;
        for mark in marks {
            if mark.price.0 <= 0
                || mark.source_at > at
                || !matches!(
                    mark.basis,
                    crypto_shadow::protection::JudgeBasis::MarkWs
                        | crypto_shadow::protection::JudgeBasis::MarkSampled
                )
            {
                return Err(KernelError::Protection(
                    "current mark price/time/basis differs".into(),
                ));
            }
            self.apply_mark_protection(&mut state, &mut work, *mark, at)?;
        }
        for trade in trades {
            if trade.price.0 <= 0 || trade.source_at > at {
                return Err(KernelError::Protection(
                    "current trade price/time differs".into(),
                ));
            }
            self.apply_trade_reduce(&mut state, &mut work, *trade, at)?;
        }
        self.ledger
            .bind_accounting(&state, self.config, at, &mut work)?;
        let changed = !work.transitions.is_empty();
        let rows = self.ledger.submit(work.transitions)?;
        if changed {
            state.last_decision_at = Some(at);
            self.last_decision_at = Some(at);
            self.state = state;
        }
        for mark in marks {
            self.current_marks.insert(mark.symbol, (mark.price, at));
        }
        Ok(rows)
    }
    pub fn protect_current_mark(
        &mut self,
        symbol: Symbol,
        mark: Px,
        source_at: Ts,
        at: Ts,
        basis: crypto_shadow::protection::JudgeBasis,
    ) -> Result<Vec<DurableTransition>, KernelError> {
        self.apply_position_step(
            at,
            None,
            &[CurrentMark {
                symbol,
                price: mark,
                source_at,
                basis,
            }],
            &[],
        )
    }
    fn apply_control_inputs(
        &self,
        state: &mut DecisionState,
        work: &mut StepWork,
        batch: &StepBatch,
        payloads: &StepPayloads,
    ) -> Result<(), KernelError> {
        let at = batch.decision_at;
        let inputs = event::sort_step_events(batch, payloads)?;
        retention::apply_retention_audits(state, &inputs.retention_audits, at, work)?;
        authority::apply_authority(state, &inputs, self.config, at, work)?;
        authority::apply_capabilities(state, &inputs.capabilities, at, work)?;
        authority::apply_package_activations(
            state,
            &inputs.package_activations,
            self.config.genesis_at,
            at,
            work,
        )?;
        let mut effects = Vec::new();
        if !state.authority.mode.allows_new_risk() {
            for c in state.campaigns.values() {
                effects.push(campaign::manage::ManageEffect::CancelIncreases {
                    campaign_id: c.campaign_id,
                    source: format!("AUTHORITY:{:?}", state.authority.mode),
                });
                if state.authority.mode == crypto_domain::authority::KillMode::Flatten
                    && c.inventory().0 > 0
                {
                    effects.push(campaign::manage::ManageEffect::Exit {
                        campaign_id: c.campaign_id,
                        qty: c.inventory(),
                        reason: Some(crypto_domain::campaign::ExitReason::KillFlatten),
                    });
                }
            }
        }
        takeover::record_opposite_holds(state, at, work)?;
        let mut campaign_step = StepCampaign::new(self.config, at, &[]);
        campaign_step.apply_effects(state, &[], effects, Vec::new(), work)?;
        campaign_step.apply_order_ticks(state, &[], work)?;
        work.force_accounting = state.last_inbox_seq != self.state.last_inbox_seq
            || state.retention_audit != self.state.retention_audit;
        Ok(())
    }
    pub(super) fn apply_trade_reduce(
        &self,
        state: &mut DecisionState,
        work: &mut StepWork,
        trade: CurrentTrade,
        at: Ts,
    ) -> Result<(), KernelError> {
        let CurrentTrade {
            symbol,
            price,
            source_at,
        } = trade;
        let spec = self
            .config
            .specs
            .get(&symbol)
            .ok_or_else(|| KernelError::Protection("trade instrument unavailable".into()))?;
        // M-5: the replay exit slip, as the current-mark path.
        let slip = match self.lanes.iter().find(|lane| lane.symbol() == symbol) {
            Some(lane) => protection::compute_exit_slip(lane, self.config, at)?,
            None => spec.tick,
        };
        let (due, rest): (Vec<_>, Vec<_>) = std::mem::take(&mut state.exits)
            .into_iter()
            .partition(|exit| exit.symbol == symbol && exit.intent.body.created_at <= source_at);
        state.exits = rest;
        for exit in due {
            let Some(c) = state.campaigns.get(&exit.campaign_id) else {
                continue;
            };
            let qty = crypto_domain::num::floor_to_step(
                exit.qty.min(takeover::reduce_limit_at(
                    state,
                    exit.campaign_id,
                    source_at,
                )),
                spec.step,
            )
            .map_err(|error| KernelError::Protection(error.to_string()))?;
            if qty.0 == 0 {
                state.exits.push(exit);
                continue;
            }
            let fill = crypto_shadow::fills::evaluate_exit_quote(
                &exit.intent,
                c.side,
                qty,
                price,
                source_at,
                slip,
                spec.tick,
                &self.config.policies.fees,
            )
            .map_err(|error| KernelError::Protection(error.to_string()))?;
            if !campaign::booking::book_reduce_fill(
                state,
                exit.campaign_id,
                &fill,
                crypto_campaign::accounting::ReduceCause::Voluntary,
                crypto_campaign::accounting::Liquidity::Taker,
                exit.reason,
                at,
                work,
            )? {
                state.exits.push(exit);
            }
        }
        Ok(())
    }
    pub(super) fn apply_mark_protection(
        &self,
        state: &mut DecisionState,
        work: &mut StepWork,
        mark: CurrentMark,
        received_at: Ts,
    ) -> Result<(), KernelError> {
        let CurrentMark {
            symbol,
            price: mark,
            source_at: _,
            basis,
        } = mark;
        let spec =
            self.config.specs.get(&symbol).ok_or_else(|| {
                KernelError::Protection("current mark instrument unavailable".into())
            })?;
        // M-5 (2026-10-14 pre-shadow review): live mark and trade fills take the replay exit slip
        // (`exec.slip`, `protection::compute_exit_slip`) instead of one tick, so the shadow judges
        // live and replayed exits with one cost model.
        let slip = match self.lanes.iter().find(|lane| lane.symbol() == symbol) {
            Some(lane) => protection::compute_exit_slip(lane, self.config, received_at)?,
            None => spec.tick,
        };
        protection::apply_pending_stops(state, received_at, work)?;
        let ids: Vec<_> = state
            .campaigns
            .values()
            .filter(|c| c.symbol == symbol && c.inventory().0 > 0)
            .map(|c| c.campaign_id)
            .collect();
        for id in ids {
            if takeover::has_opposite(state, id)
                && (takeover::net_owner(state, symbol) != Some(id)
                    || state.exits.iter().any(|exit| exit.symbol == symbol))
            {
                continue;
            }
            let limit = takeover::reduce_limit(state, id);
            let c = state
                .campaigns
                .get(&id)
                .ok_or_else(|| KernelError::Protection("position disappeared".into()))?;
            let (Some(protection), Some(mut book)) = (c.protection, c.protection_book.clone())
            else {
                return Err(KernelError::Protection(
                    "held inventory has no original protection owner".into(),
                ));
            };
            let protection = crypto_domain::shadow::ProtectionState::try_from(
                crypto_domain::shadow::ProtectionStateFields {
                    mark_source: basis.mark_source(),
                    ..*protection
                },
            )?;
            let fill = book
                .evaluate_current_mark(
                    &protection,
                    &c.stop_lines,
                    mark,
                    limit,
                    received_at,
                    spec.step,
                    spec.tick,
                    slip,
                    &self.config.policies.fees,
                    basis,
                )
                .map_err(|error| KernelError::Protection(error.to_string()))?;
            if let Some(fill) = fill {
                let Some(sources) = super::funding::correction::assess_inventory_change(
                    state,
                    id,
                    &fill.fill,
                    received_at,
                    work,
                )?
                else {
                    continue;
                };
                let c = state
                    .campaigns
                    .get_mut(&id)
                    .ok_or_else(|| KernelError::Protection("position disappeared".into()))?;
                c.protection_book = Some(book);
                c.protection = Some(protection);
                let trail = self.config.policies.scenario.trail_stop_reason;
                protection::book_stop_fill(
                    state,
                    id,
                    &fill,
                    (&sources, trail),
                    received_at,
                    work,
                )?;
            }
        }
        Ok(())
    }
    /// Resume economic ownership without requiring chart/scenario history. New entries
    /// still require the ordinary analysis/risk pipeline; this method grants none.
    pub fn restore_current_positions(
        &mut self,
        reader: &LedgerReader,
        root: &std::path::Path,
        artifact_limits: crypto_store::checkpoint::CheckpointLimits,
    ) -> Result<bool, KernelError> {
        let Some((mut state, chain, confirmed)) =
            read_current_positions(reader, self.config, root, artifact_limits)?
        else {
            return Ok(false);
        };
        self.ledger.validate_writer_health()?;
        // Market capabilities belong to the attached analysis owner: each step pairs them with
        // the lane cursors (`market::record_states`) and every capture re-validates that pair
        // (`input_snapshot`). The position row is only refreshed at accounting boundaries, so it
        // can be older than the analysis checkpoint (2026-10-10: boundary 507 at 17:55 with all
        // RECOVERING vs analysis 2308 at 18:48 READY) and its capabilities would make the
        // handoff checkpoint unrestorable. Economic and P0 rows after that boundary are refused
        // by `read_current_positions`, so no position, order or authority fact is replaced here.
        state.capabilities = std::mem::take(&mut self.state.capabilities);
        self.last_decision_at = state.last_decision_at;
        self.state = state;
        self.ledger.restore_position_chain(
            chain,
            confirmed,
            boundary::pending_digest(&self.state)?,
        );
        Ok(true)
    }
}
