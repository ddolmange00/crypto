//! Decision recording of one ablation-check run (`super` module docs): the scenario replay's
//! card revisions, funnel records, error lines and card outcomes, the no-fill campaign path of
//! every open card (`perf::campaign::CampaignProbe`) and the pinned-thesis emissions of every
//! TRIGGERED card ([`ThesisProbe`]), each folded into its own decision chain and one combined
//! chain in arrival order.
//!
//! Thesis pin (decision, canon silent before the 80 % shadow): no fill exists in the replay, so a
//! card's pinned thesis is created at its TRIGGERED close — the live LSM track of the card's view
//! then and the card's own `pinned_geometry` (`create_pinned_thesis` takes no other geometry; a
//! card without one is counted `NO_PINNED_GEOMETRY`) — the same proxy as the C50-14 outcomes
//! (fills are the shadow's). It then reads every later 1m bar and
//! sTF close of the card's sTF until the pair fires or the card's TTL horizon ends.
use std::collections::BTreeMap;

use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::fingerprint::{DecisionChain, RunKey, transition_digest};
use crypto_domain::ids::{CampaignId, CardId, Digest32};
use crypto_domain::num::Ts;
use crypto_domain::scenario::ScenarioLifecycle;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LsmContext, PinnedBar, RangeSource, StfClose};
use crypto_scenario::thesis::{
    PinnedThesis, ThesisPolicy, ThesisStep, apply_thesis_bar_with, create_pinned_thesis,
};
use serde::Serialize;

use crate::dump::DumpError;
use crate::dump::map_close::find_stf_bar;
use crate::perf::campaign::CampaignProbe;
use crate::replay::ReplaySinkWithOutcomes;
use crate::replay::driver::{ReplaySink, StepView};
use crate::replay::lines::{ErrorLine, FunnelLine, RevisionLine};
use crate::replay::outcome::OutcomeLine;

/// Run key of every check chain: the chains differ only by their decisions.
const CHAIN_KEY: RunKey = RunKey(Digest32([0x70; 32]));

/// One ordered decision stream.
#[derive(Debug, Clone)]
pub struct Chain {
    chain: DecisionChain,
    pub items: u64,
}

impl Chain {
    fn new() -> Chain {
        Chain {
            chain: DecisionChain::genesis(&CHAIN_KEY),
            items: 0,
        }
    }

    fn push(&mut self, text: &str) -> Result<(), String> {
        self.items += 1;
        let digest = transition_digest(&text).map_err(|error| error.to_string())?;
        self.chain
            .push(self.items, digest)
            .map_err(|error| error.to_string())?;
        Ok(())
    }

    pub fn head(&self) -> Digest32 {
        self.chain.head
    }
}

/// Counts of one run (the report's card / campaign / thesis columns).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct CheckCounts {
    pub cards: u64,
    pub triggered: u64,
    pub revisions: u64,
    pub funnel: u64,
    pub errors: u64,
    pub campaign_sized: u64,
    pub campaign_approved: u64,
    pub thesis_pins: u64,
    pub thesis_emissions: u64,
    pub thesis_deaths: u64,
    /// TRIGGERED cards whose thesis could not be pinned, by reason.
    pub thesis_unpinned: BTreeMap<String, u64>,
}

/// One pinned thesis in flight.
struct ThesisRun {
    thesis: PinnedThesis,
    stf: Tf,
    horizon_end: Ts,
}

/// Pinned-thesis emissions of the TRIGGERED cards (module docs).
pub struct ThesisProbe {
    policy: ThesisPolicy,
    runs: BTreeMap<CardId, ThesisRun>,
    /// Cards TRIGGERED in the current step (pinned at its `inspect_step`).
    triggered: Vec<CardId>,
    pub tape: Vec<String>,
}

impl ThesisProbe {
    pub fn new(policy: ThesisPolicy) -> ThesisProbe {
        ThesisProbe {
            policy,
            runs: BTreeMap::new(),
            triggered: Vec::new(),
            tape: Vec::new(),
        }
    }

    fn record(&mut self, card_id: CardId, step: &ThesisStep, counts: &mut CheckCounts) {
        for emission in &step.signals {
            counts.thesis_emissions += 1;
            if emission.death.is_some() {
                counts.thesis_deaths += 1;
            }
            self.tape.push(format!(
                "{:016x} {:?} {:?} {:?}",
                card_id.0, emission.signal.kind, emission.signal.level_event, emission.death
            ));
        }
    }

    /// Feeds the running theses, then pins the cards TRIGGERED in this step.
    fn apply_step(&mut self, step: &StepView<'_>, counts: &mut CheckCounts) -> Result<(), String> {
        let ids: Vec<CardId> = self.runs.keys().copied().collect();
        for card_id in ids {
            self.feed(card_id, step, counts)?;
        }
        for card_id in std::mem::take(&mut self.triggered) {
            self.pin(card_id, step, counts)?;
        }
        Ok(())
    }

    fn feed(
        &mut self,
        card_id: CardId,
        step: &StepView<'_>,
        counts: &mut CheckCounts,
    ) -> Result<(), String> {
        let Some(run) = self.runs.get(&card_id) else {
            return Ok(());
        };
        let (mut thesis, stf, horizon_end) = (run.thesis.clone(), run.stf, run.horizon_end);
        let mut steps = Vec::new();
        for bar in step.minutes {
            let ctx = LsmContext {
                tick: step.tick,
                available_at: bar.close_time().map_err(|e| e.to_string())?,
            };
            let (next, out) = apply_thesis_bar_with(
                &thesis,
                PinnedBar::Intrabar(bar),
                &ctx,
                step.lsm,
                &self.policy,
            )
            .map_err(|e| e.to_string())?;
            thesis = next;
            steps.push(out);
        }
        let at = step.decision_at;
        if let Some(close) = build_stf_close(step, stf)? {
            let ctx = LsmContext {
                tick: step.tick,
                available_at: at,
            };
            let (next, out) = apply_thesis_bar_with(
                &thesis,
                PinnedBar::Close(close),
                &ctx,
                step.lsm,
                &self.policy,
            )
            .map_err(|e| e.to_string())?;
            thesis = next;
            steps.push(out);
        }
        for out in &steps {
            self.record(card_id, out, counts);
        }
        if thesis.dead || at >= horizon_end {
            self.runs.remove(&card_id);
        } else if let Some(run) = self.runs.get_mut(&card_id) {
            run.thesis = thesis;
        }
        Ok(())
    }

    fn pin(
        &mut self,
        card_id: CardId,
        step: &StepView<'_>,
        counts: &mut CheckCounts,
    ) -> Result<(), String> {
        let mut unpinned = |reason: &str| {
            *counts
                .thesis_unpinned
                .entry(reason.to_string())
                .or_insert(0) += 1;
        };
        let Some(ctx) = step.book.read_card(card_id).map_err(|e| e.to_string())? else {
            unpinned("CARD_CLOSED");
            return Ok(());
        };
        let card = ctx.card;
        let lane = step.lanes.iter().find(|(stf, _)| *stf == card.scenario_tf);
        let Some(track) = lane.and_then(|(_, lsm)| lsm.read_track(card.view_id)) else {
            unpinned("NO_TRACK");
            return Ok(());
        };
        if card.pinned_geometry.is_none() {
            unpinned("NO_PINNED_GEOMETRY");
            return Ok(());
        }
        let thesis = match create_pinned_thesis(CampaignId(card_id.0), card, track) {
            Ok(thesis) => thesis,
            Err(_) => {
                unpinned("THESIS_INPUT");
                return Ok(());
            }
        };
        let interval = card
            .scenario_tf
            .fixed_interval()
            .ok_or("sTF interval")?
            .checked_mul(i64::from(card.ttl_bars))
            .map_err(|e| e.to_string())?;
        let horizon_end = step
            .decision_at
            .checked_add(interval)
            .map_err(|e| e.to_string())?;
        counts.thesis_pins += 1;
        self.tape
            .push(format!("{:016x} PIN {}", card_id.0, step.decision_at.0));
        self.runs.insert(
            card_id,
            ThesisRun {
                thesis,
                stf: card.scenario_tf,
                horizon_end,
            },
        );
        Ok(())
    }
}

/// The sTF close of `stf` at the step's decision instant (`None` = not a close of `stf`): the
/// confirmed bar, or GAPPED when the bar book has none (as `dump::lsm` lanes).
fn build_stf_close<'s>(step: &StepView<'s>, stf: Tf) -> Result<Option<StfClose<'s>>, String> {
    let at = step.decision_at;
    if !stf.is_bar_open(at).map_err(|e| e.to_string())? {
        return Ok(None);
    }
    let close = match find_stf_bar(step.bars, stf, at).map_err(|e| e.to_string())? {
        Some(bar) => StfClose::Closed {
            bar,
            range_source: RangeSource::Intrabar,
        },
        None => StfClose::Gapped {
            bar_ref: BarRef::try_from(BarRefFields {
                symbol: step.symbol,
                tf: stf,
                open_time: stf.bar_open(Ts(at.0 - 1)).map_err(|e| e.to_string())?,
                close_time: at,
            })
            .map_err(|e| e.to_string())?,
        },
    };
    Ok(Some(close))
}

/// The check sink of one arm run (module docs).
pub struct DecisionSink {
    pub campaign: CampaignProbe,
    pub thesis: ThesisProbe,
    pub counts: CheckCounts,
    /// scenario (revisions · funnel · errors · outcomes), campaign, thesis, combined.
    pub scenario_chain: Chain,
    pub campaign_chain: Chain,
    pub thesis_chain: Chain,
    pub combined: Chain,
    campaign_seen: usize,
    thesis_seen: usize,
    triggered_seen: Vec<CardId>,
    pub failure: Option<String>,
}

impl DecisionSink {
    pub fn new(campaign: CampaignProbe, thesis: ThesisProbe) -> DecisionSink {
        DecisionSink {
            campaign,
            thesis,
            counts: CheckCounts::default(),
            scenario_chain: Chain::new(),
            campaign_chain: Chain::new(),
            thesis_chain: Chain::new(),
            combined: Chain::new(),
            campaign_seen: 0,
            thesis_seen: 0,
            triggered_seen: Vec::new(),
            failure: None,
        }
    }

    fn push_scenario(&mut self, text: &str) -> Result<(), DumpError> {
        self.scenario_chain.push(text).map_err(failure)?;
        self.combined.push(text).map_err(failure)
    }

    fn drain_probes(&mut self) -> Result<(), String> {
        for line in &self.campaign.tape[self.campaign_seen..] {
            self.campaign_chain.push(line)?;
            self.combined.push(line)?;
        }
        self.campaign_seen = self.campaign.tape.len();
        for line in &self.thesis.tape[self.thesis_seen..] {
            self.thesis_chain.push(line)?;
            self.combined.push(line)?;
        }
        self.thesis_seen = self.thesis.tape.len();
        self.counts.campaign_sized = self.campaign.counts.sized;
        self.counts.campaign_approved = self.campaign.counts.approved;
        Ok(())
    }
}

fn failure(error: String) -> DumpError {
    DumpError::Argument {
        name: "ablation check",
        value: error,
        rule: "decision chain",
    }
}

fn to_json<T: Serialize>(line: &T) -> Result<String, DumpError> {
    Ok(serde_json::to_string(line)?)
}

impl ReplaySink for DecisionSink {
    fn write_package_decision(
        &mut self,
        line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        self.push_scenario(&to_json(line)?)
    }
    fn write_package_review(
        &mut self,
        line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        self.push_scenario(&to_json(line)?)
    }
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError> {
        self.counts.revisions += 1;
        if line.from == 0 {
            self.counts.cards += 1;
        }
        if line.lifecycle == ScenarioLifecycle::Triggered
            && let Ok(id) = u64::from_str_radix(&line.card_id, 16)
            && !self.triggered_seen.contains(&CardId(id))
        {
            self.counts.triggered += 1;
            self.triggered_seen.push(CardId(id));
            self.thesis.triggered.push(CardId(id));
        }
        let text = to_json(line)?;
        self.push_scenario(&text)
    }

    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError> {
        self.counts.funnel += 1;
        let text = to_json(line)?;
        self.push_scenario(&text)
    }

    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError> {
        self.counts.errors += 1;
        let text = to_json(line)?;
        self.push_scenario(&text)
    }

    fn record_step(&mut self, _step_us: u64, _load_us: Option<u64>) {}

    fn inspect_step(&mut self, step: &StepView<'_>) -> Result<(), DumpError> {
        if self.failure.is_some() {
            return Ok(());
        }
        let result = self
            .campaign
            .apply_step(step)
            .map_err(|error| error.to_string())
            .and_then(|()| self.thesis.apply_step(step, &mut self.counts))
            .and_then(|()| self.drain_probes());
        if let Err(error) = result {
            self.failure = Some(error);
        }
        Ok(())
    }
}

impl ReplaySinkWithOutcomes for DecisionSink {
    fn as_replay_sink(&mut self) -> &mut dyn ReplaySink {
        self
    }

    fn write_outcome(&mut self, line: &OutcomeLine) -> Result<(), DumpError> {
        let text = to_json(line)?;
        self.push_scenario(&text)
    }
}
