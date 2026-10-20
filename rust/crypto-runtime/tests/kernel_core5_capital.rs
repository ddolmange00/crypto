//! I46 regression: an actually filled A reservation may release only its unused remainder.
//! BTC/ETH reuse F1's two rich seeds. SOL/XRP/BNB share the same Kernel/account with small
//! unready seeds and real bar inputs in the original regression below; that evidence does not
//! establish five rich, eligible markets. The separate whole_history child tests that boundary.
#[allow(dead_code)]
mod book_partial_fixture;
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
#[path = "kernel_core5_capital/whole_history.rs"]
mod whole_history;

use book_partial_fixture as market;
use crypto_campaign::feasibility::{
    IsolatedPosition, MarginClaim, assess_margin_capacity, compute_margin_claim,
};
use crypto_domain::bar::Bar;
use crypto_domain::campaign::{ExitReason, LayerKind};
use crypto_domain::ids::{CampaignId, CardId};
use crypto_domain::num::{Money, Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, OrderState};
use crypto_domain::symbol::{CORE_SYMBOLS, Side, Symbol, Venue};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::DurableTransition;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::state::{CampaignState, DecisionState, StageOrder};
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource, ledger::WriterSink};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_scenario::bundle::entry::PackageEntryRecord;
use crypto_scenario::bundle::readiness::PackageReadiness;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use first_trade_fixture as first;
use kernel_fixture::*;
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

// Keep F2's complete existing normal-history input window; no shortened eligibility window.
const DECISION_MINUTES: i64 = 6200;
const SMALL_SEED_SYMBOLS: [Symbol; 3] = [Symbol::SOL, Symbol::XRP, Symbol::BNB];
// A small native first fill makes the released margin distinguishable from the full grant.
// This is a source fixture quantity, not a production sizing or approval override.
const PARTIAL_DIVISOR: i64 = 100;
// Same explicit diagnostic bound as the retained eligible B gate records; never an account limit.
const MAX_OWNER_EVIDENCE: usize = 64;

#[derive(Debug)]
struct NativeCommittedOwner {
    campaign_id: CampaignId,
    symbol: Symbol,
    package: Option<crypto_domain::strategy_activation::PackagePin>,
    opened_at: Option<Ts>,
    closed: Option<ExitReason>,
    inventory: Qty,
    r0_plan: Money,
    leverage: u32,
    claims: Vec<MarginClaim>,
    outstanding_risk: Money,
}

impl NativeCommittedOwner {
    fn describe(&self) -> Value {
        let claims: Vec<_> = self
            .claims
            .iter()
            .map(|claim| {
                serde_json::json!({
                    "margin_e16": claim.margin.0.to_string(),
                    "expected_fees_e16": claim.expected_fees.0.to_string(),
                })
            })
            .collect();
        serde_json::json!({
            "campaign_id": self.campaign_id, "symbol": self.symbol,
            "package": self.package, "opened_at": self.opened_at, "closed": self.closed,
            "inventory_e8": self.inventory.0.to_string(), "r0_plan_e16": self.r0_plan.0.to_string(),
            "leverage": self.leverage, "claims": claims,
            "outstanding_risk_e16": self.outstanding_risk.0.to_string(),
        })
    }
}

struct NativeApprovalCapacity {
    // Original owners immediately before this actual kernel step, not injected claims.
    before: Vec<NativeCommittedOwner>,
    candidate: MarginClaim,
    receipt: Value,
    reservation_count: usize,
    economic_effects: BTreeSet<K>,
}

#[derive(Default)]
struct GateEvidence {
    entries: BTreeMap<CardId, PackageEntryRecord>,
    readiness: BTreeMap<CardId, PackageReadiness>,
    approved_card: Option<CardId>,
    approved_at: Option<Ts>,
    first_b_owner: Option<NativeCommittedOwner>,
    first_b_at: Option<Ts>,
    b_reservations: usize,
    approved_capacity: Option<NativeApprovalCapacity>,
}

struct PartialOwner {
    order: StageOrder,
    campaign: CampaignState,
    original_claim: MarginClaim,
    index: usize,
    cancel_pending: bool,
    canceled_at: Option<Ts>,
    after_cancel: Option<NativeCommittedOwner>,
}

#[derive(Default, serde::Serialize)]
struct FixtureEvidence {
    rows: BTreeMap<K, usize>,
    last_completed_index: Option<usize>,
    book_inputs: usize,
    trade_inputs: usize,
    consuming_prints: usize,
    first_receipts: Vec<Value>,
    last_receipts: VecDeque<Value>,
    last_market: Option<Value>,
    first_consuming_input: Option<Value>,
    first_reservation: Option<Value>,
    first_fill: Option<Value>,
}

impl FixtureEvidence {
    fn record(&mut self, receipt: Value) {
        // Original facts only, with an explicit fixed diagnostic bound; no tick archive.
        if self.first_receipts.len() < 16 {
            self.first_receipts.push(receipt);
        } else {
            if self.last_receipts.len() == 16 {
                self.last_receipts.pop_front();
            }
            self.last_receipts.push_back(receipt);
        }
    }

    fn observe_inputs(
        &mut self,
        step: &TapeStep,
        state: &DecisionState,
        index: usize,
    ) -> Fallible<()> {
        use crypto_runtime::kernel::event::EventPayload;
        let mut source = Vec::new();
        for envelope in &step.batch.events {
            match step.payloads.get(&envelope.event_id) {
                Some(EventPayload::Book(book)) => {
                    self.book_inputs += 1;
                    source.push(serde_json::json!({"envelope": envelope, "book": book}));
                }
                Some(EventPayload::Trade(trade)) => {
                    self.trade_inputs += 1;
                    self.consuming_prints += usize::from(trade.buyer_is_maker);
                    source.push(serde_json::json!({"envelope": envelope, "trade": trade}));
                }
                _ => {}
            }
        }
        if source.is_empty() {
            return Ok(());
        }
        let order = state
            .orders
            .values()
            .find(|order| order.symbol == Symbol::BTC);
        let working = order
            .map(|order| {
                let source = order.order.capture_source(step.batch.decision_at)?;
                Ok::<_, Box<dyn std::error::Error>>(serde_json::json!({
                    "intent_hash": order.order.intent_hash(), "kind": order.kind,
                    "target": order.order.target(), "booked": order.order.booked(),
                    "state": order.order.state(), "resting_px": order.order.resting_px(),
                    "arms": source.fields().arms,
                }))
            })
            .transpose()?;
        let input = serde_json::json!({
            "index": index, "decision_at": step.batch.decision_at,
            "present_mask": step.batch.barrier.present_mask,
            "working_before": working, "market": source,
        });
        if index == 4561 || order.is_some() {
            self.record(input.clone());
        }
        if self.first_consuming_input.is_none()
            && step.payloads.values().any(
                |payload| matches!(payload, EventPayload::Trade(trade) if trade.buyer_is_maker),
            )
        {
            self.first_consuming_input = Some(input.clone());
        }
        self.last_market = Some(input);
        Ok(())
    }

    fn observe_rows(&mut self, rows: &[DurableTransition], index: usize) {
        self.last_completed_index = Some(index);
        for row in rows {
            *self.rows.entry(row.kind).or_default() += 1;
            let p = &row.payload;
            let receipt = if p["schema"] == "crypto.v3.package_entry.v1" {
                let readiness = rows
                    .iter()
                    .find(|r| {
                        r.payload["schema"] == "crypto.v3.package_readiness.v1"
                            && r.payload["card_id"] == p["card_id"]
                    })
                    .map(|r| &r.payload["readiness"]);
                Some(serde_json::json!({
                    "index": index, "kind": row.kind, "at": row.available_at,
                    "card_id": p["card_id"], "package": p["package"]["key"],
                    "stage": p["stage"], "trigger": p["trigger"],
                    "execution_ready": p["execution_ready"],
                    "evaluation": p["evaluation"], "readiness": readiness,
                }))
            } else if p["schema"] == "crypto.v3.package_readiness.v1" {
                Some(serde_json::json!({
                    "index": index, "kind": row.kind, "at": row.available_at,
                    "card_id": p["card_id"], "readiness": p["readiness"],
                }))
            } else if p["schema"] == "crypto.v3.package_candidate_rejection.v1" {
                Some(serde_json::json!({
                    "index": index, "kind": row.kind, "at": row.available_at,
                    "card_id": p["card_id"], "package": p["package"]["key"],
                    "stage": p["stage"], "reason": p["reason"],
                }))
            } else if matches!(
                row.kind,
                K::CapitalReserved
                    | K::OrderIntent
                    | K::ShadowOrderCreated
                    | K::FillObserved
                    | K::ShadowOrderCanceled
                    | K::CapabilityDegraded
                    | K::CapabilityRecovered
                    | K::CampaignClosed
            ) {
                Some(serde_json::json!({
                    "index": index, "kind": row.kind, "at": row.available_at,
                    "symbol": p["symbol"], "campaign_id": p["campaign_id"],
                    "intent_hash": p["intent_hash"], "package": p["package"],
                    "qty_e8": p["qty_e8"], "booked_e8": p["booked_e8"],
                    "arm": p["arm"], "state": p["state"], "reason": p["reason"],
                    "capability": p["capability"],
                }))
            } else {
                None
            };
            if let Some(receipt) = receipt {
                if row.kind == K::CapitalReserved && self.first_reservation.is_none() {
                    self.first_reservation = Some(receipt.clone());
                }
                if row.kind == K::FillObserved && self.first_fill.is_none() {
                    self.first_fill = Some(receipt.clone());
                }
                self.record(receipt);
            }
        }
    }
}

#[test]
fn actual_queue_partial_cancellation_releases_shared_capital_for_another_symbol() -> Fallible<()> {
    let config = core5_config()?;
    let (btc, eth, bars) = first::history(DECISION_MINUTES)?;
    let last = bars.last().ok_or("normal bars")?[0].close_time()?;
    let small = SMALL_SEED_SYMBOLS
        .into_iter()
        .map(|symbol| Ok((symbol, BarBook::new(Venue::BinanceUm, symbol)?)))
        .collect::<Fallible<Vec<_>>>()?;
    let dir = tempfile::Builder::new().prefix("i46_capital_").tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        sources(&btc, &eth, &small, last),
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    assert!(kernel.state().campaigns.is_empty() && kernel.state().orders.is_empty());
    let (owner, gates) = execute_prefix(&mut kernel, &config, &bars)?;
    validate_other_symbol_approval(&kernel, &owner, &gates)?;
    validate_released_capacity_needed(&kernel, &config, &owner, &gates)?;
    validate_account_and_protection(&kernel, &config, &owner)?;
    validate_durable_receipts(&kernel, &path, &owner, &gates)?;
    Ok(())
}

fn core5_config() -> Fallible<KernelConfig> {
    let mut config = first::config()?;
    // Original v53 native evidence at r=.15: full A+B=7363.560510017064933,
    // A alone=5824.271669517651875, shared equity=9999.8859334. The same native
    // sizing equation gives .20371<r<.2575 before discrete lot/leverage gates.
    // r=.22 is inside that derived interval; the actual strict capacity assertions below
    // still have to prove the original normal-history grants and needed canceled remainder.
    config.policies.risk.r_fraction = crypto_domain::num::Rate(22_000_000);
    for symbol in CORE_SYMBOLS {
        config.specs.insert(
            symbol,
            crypto_runtime::perf::campaign::build_spec(Venue::BinanceUm, symbol, &config.mmr)?,
        );
    }
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    Ok(config)
}

fn sources<'a>(
    btc: &'a BarBook,
    eth: &'a BarBook,
    small: &'a [(Symbol, BarBook)],
    last: Ts,
) -> Vec<SymbolSource<'a>> {
    let mut result = vec![
        first::source(btc, last, Symbol::BTC),
        first::source(eth, last, Symbol::ETH),
    ];
    result.extend(small.iter().map(|(symbol, book)| SymbolSource {
        symbol: *symbol,
        book,
        history_start: Ts(SYNTH_START),
        last_close: last,
        context: &EMPTY_CONTEXT,
    }));
    result
}

fn core5_step(bars: &[Bar]) -> Fallible<TapeStep> {
    let mut result = bars.to_vec();
    for symbol in SMALL_SEED_SYMBOLS {
        let mut fields = bars.first().ok_or("BTC normal bar")?.clone().into_fields();
        fields.series_id.symbol = symbol;
        result.push(Bar::try_from(fields)?);
    }
    let step = first::step(&result)?;
    assert_eq!(
        step.batch.barrier.present_mask,
        BTreeSet::from(CORE_SYMBOLS)
    );
    Ok(step)
}

fn execute_prefix(
    kernel: &mut Kernel<'_>,
    config: &KernelConfig,
    bars: &[Vec<Bar>],
) -> Fallible<(PartialOwner, GateEvidence)> {
    execute_prefix_with(kernel, config, bars, core5_step)
}

fn execute_prefix_with(
    kernel: &mut Kernel<'_>,
    config: &KernelConfig,
    bars: &[Vec<Bar>],
    build_step: fn(&[Bar]) -> Fallible<TapeStep>,
) -> Fallible<(PartialOwner, GateEvidence)> {
    let mut partial = None;
    let mut gates = GateEvidence::default();
    let mut stop = None;
    let mut evidence = FixtureEvidence::default();
    for (index, bars) in bars.iter().enumerate() {
        let mut step = build_step(bars)?;
        if index == 0 {
            first::clear(&mut step)?;
        }
        append_market(
            &mut step,
            kernel.state(),
            config,
            bars,
            index,
            partial.is_none(),
        )?;
        evidence.observe_inputs(&step, kernel.state(), index)?;
        if partial
            .as_ref()
            .is_some_and(|owner: &PartialOwner| index == owner.index + 1)
        {
            first::swap(
                &mut step,
                &kernel.state().package_registry,
                kernel.state().authority.kill_epoch,
            )?;
        }
        // Retain one bounded pre-cut view only after A's actual cancellation. It is replaced,
        // not archived, until the real B producer emits its next reservation.
        let before = if partial
            .as_ref()
            .is_some_and(|owner| owner.canceled_at.is_some())
        {
            read_committed_owners(kernel.state())?
        } else {
            Vec::new()
        };
        let rows = kernel.step(&step.batch, &step.payloads)?;
        evidence.observe_rows(&rows, index);
        if partial.is_none() {
            partial = read_partial(kernel.state(), index)?;
        }
        if let Some(owner) = partial.as_mut() {
            observe_cancellation(kernel.state(), owner, &rows)?;
            market::validate_protected(kernel.state(), &owner.campaign, &mut stop)?;
        }
        observe_b_gates(&mut gates, &rows, kernel.state())?;
        // Both original A/B packages are active at startup. An earlier native ETH B
        // reservation is not the post-cancel capital reuse this fixture must prove.
        if partial
            .as_ref()
            .and_then(|owner| owner.canceled_at)
            .is_some_and(|canceled| {
                gates
                    .approved_at
                    .is_some_and(|approved| approved > canceled)
            })
        {
            gates.approved_capacity = Some(read_approval_capacity(
                before,
                &rows,
                kernel.state(),
                gates.approved_card.ok_or("actual B card")?,
            )?);
            break;
        }
    }
    let Some(partial) = partial else {
        let evidence = serde_json::to_string(&evidence)?;
        return Err(format!(
            "no original normal-history QUEUE partial; bounded native fixture evidence={evidence}; final authority={:?}; final capabilities={:?}; final summary={:?}",
            kernel.state().authority, kernel.state().capabilities, kernel.state().build_summary()
        ).into());
    };
    Ok((partial, gates))
}

fn append_market(
    step: &mut TapeStep,
    state: &DecisionState,
    config: &KernelConfig,
    bars: &[Bar],
    index: usize,
    before_partial: bool,
) -> Fallible<()> {
    if index < 4561 {
        return Ok(());
    }
    let order = state
        .orders
        .values()
        .find(|order| order.symbol == Symbol::BTC);
    let consume = match (before_partial, order) {
        (true, Some(order))
            if bars[0].low
                < order
                    .order
                    .resting_px()
                    .ok_or("native queue resting price")? =>
        {
            let source = order.order.capture_source(step.batch.decision_at)?;
            let ahead = source.fields().arms.queue.ok_or("native queue arm")?.ahead;
            let step = config.specs[&Symbol::BTC].step.0;
            let units = (order.order.target().0 / step / PARTIAL_DIVISOR).max(1);
            Some(Qty(ahead
                .0
                .checked_add(units * step)
                .ok_or("source print quantity")?))
        }
        _ => None,
    };
    // Preserve the original F2 queue/book identity; bar envelopes occupy sequences 0..4.
    let sequence = (index as u64)
        .checked_mul(8)
        .and_then(|value| value.checked_add(5))
        .ok_or("source sequence")?;
    market::market_with_sequence(step, index, consume, sequence)
}

fn read_partial(state: &DecisionState, index: usize) -> Fallible<Option<PartialOwner>> {
    let Some(order) = state.orders.values().find(|order| {
        order.symbol == Symbol::BTC
            && order.order.booked().0 > 0
            && order.order.booked() < order.order.target()
    }) else {
        return Ok(None);
    };
    let campaign = state
        .campaigns
        .get(&order.campaign_id)
        .ok_or("native partial campaign")?;
    assert_eq!(
        campaign
            .pin
            .package
            .as_ref()
            .ok_or("original full pin")?
            .key
            .id,
        "REFERENCE_A"
    );
    assert_eq!(order.kind, LayerKind::Build(EntryStage::Scout));
    assert_eq!(order.order.fills().len(), 1);
    assert_eq!(order.order.fills()[0].arm, FillArm::Queue);
    assert_eq!(order.consumed_fills, 1);
    assert_eq!(campaign.inventory(), order.order.booked());
    assert!(campaign.thesis.is_some());
    let source = order
        .margin_source
        .ok_or("original native A grant margin source")?;
    let sources = campaign
        .margin_sources
        .as_ref()
        .ok_or("original native A grant owner")?;
    assert_eq!(
        sources.sources.len(),
        1,
        "counterfactual replaces the single original A grant"
    );
    assert_eq!(sources.sources.get(&order.reservation_id), Some(&source));
    Ok(Some(PartialOwner {
        order: order.clone(),
        campaign: campaign.clone(),
        original_claim: source.claim(),
        index,
        cancel_pending: false,
        canceled_at: None,
        after_cancel: None,
    }))
}

fn observe_cancellation(
    state: &DecisionState,
    owner: &mut PartialOwner,
    rows: &[DurableTransition],
) -> Fallible<()> {
    let hash = owner.order.order.intent_hash();
    if let Some(order) = state.orders.get(&hash) {
        owner.cancel_pending |= order.order.state() == OrderState::CancelPending;
        if order.order.state() == OrderState::CancelPending {
            let campaign = &state.campaigns[&order.campaign_id];
            assert!(
                campaign
                    .budget
                    .released_reservation(order.reservation_id)
                    .is_none(),
                "cancel-pending must retain the original open reservation"
            );
            let original = order.margin_source.ok_or("native pending original grant")?;
            let qty = original.target_qty.checked_sub(order.order.booked())?;
            let unfilled = compute_margin_claim(
                &IsolatedPosition {
                    side: campaign.side,
                    qty,
                    cost: Money::notional(original.limit_px, qty),
                },
                original.leverage,
                original.emergency_px,
                campaign.ledger.fee_schedule(),
            )?;
            assert!(
                campaign.claims.contains(&unfilled),
                "cancel-pending released unused margin early"
            );
        }
    }
    for row in rows.iter().filter(|row| {
        row.kind == K::ShadowOrderCanceled && row.payload["intent_hash"] == hash.to_hex()
    }) {
        assert!(
            owner.cancel_pending,
            "native cancellation must follow CancelPending"
        );
        assert!(
            owner.canceled_at.replace(row.available_at).is_none(),
            "cancel confirms once"
        );
        assert_eq!(row.payload["booked_e8"], owner.order.order.booked().0);
        assert!(!state.orders.contains_key(&hash));
        let campaign = &state.campaigns[&owner.order.campaign_id];
        let release = campaign
            .budget
            .released_reservation(owner.order.reservation_id)
            .ok_or("original reservation release")?;
        assert_eq!(release.reservation.filled_qty, owner.order.order.booked());
        assert!(release.unfilled_risk.0 > 0);
        assert_eq!(campaign.budget.outstanding_risk()?, Money(0));
        let original = owner
            .order
            .margin_source
            .ok_or("native original canceled grant")?;
        let held = campaign.ledger.calculate_margin_claim(
            original.leverage,
            campaign
                .protection
                .ok_or("actual held protection")?
                .realtime_stop
                .px,
        )?;
        assert_eq!(
            campaign.claims,
            held.into_iter().collect::<Vec<_>>(),
            "terminal cancellation must retain actual held inventory and free only unused margin"
        );
        owner.after_cancel = Some(read_committed_owner(campaign)?);
    }
    Ok(())
}

fn observe_b_gates(
    gates: &mut GateEvidence,
    rows: &[DurableTransition],
    state: &DecisionState,
) -> Fallible<()> {
    for row in rows {
        if row.payload["schema"] == "crypto.v3.package_entry.v1"
            && row.payload["package"]["key"]["id"] == "REFERENCE_B"
        {
            let entry: PackageEntryRecord = serde_json::from_value(row.payload.clone())?;
            if entry.trigger.bar_ref.symbol == Symbol::ETH
                && entry.stage == EntryStage::Confirmation
                && entry.evaluation.eligible
            {
                gates.readiness.remove(&entry.card_id);
                gates.entries.insert(entry.card_id, entry);
                assert!(gates.entries.len() <= 64, "bounded native B gate evidence");
            }
        }
        if row.payload["schema"] == "crypto.v3.package_readiness.v1" {
            let card: CardId = serde_json::from_value(row.payload["card_id"].clone())?;
            // Keep the judgment of this actual eligible attempt, not a later quiet poll.
            if gates
                .entries
                .get(&card)
                .is_some_and(|entry| entry.at == row.available_at)
            {
                gates.readiness.insert(
                    card,
                    serde_json::from_value(row.payload["readiness"].clone())?,
                );
            }
        }
        if row.kind == K::CapitalReserved && row.payload["symbol"] == "ETH" {
            let id = serde_json::from_value(row.payload["campaign_id"].clone())?;
            let campaign = state.campaigns.get(&id).ok_or("reserved B campaign")?;
            if campaign
                .pin
                .package
                .as_ref()
                .is_some_and(|pin| pin.key.id == "REFERENCE_B")
            {
                gates.b_reservations += 1;
                if gates.first_b_owner.is_none() {
                    gates.first_b_owner = Some(read_committed_owner(campaign)?);
                    gates.first_b_at = Some(row.available_at);
                }
                gates.approved_card = Some(campaign.card_id);
                gates.approved_at = Some(row.available_at);
            }
        }
    }
    Ok(())
}

fn read_committed_owner(campaign: &CampaignState) -> Fallible<NativeCommittedOwner> {
    assert!(
        campaign.claims.len() <= MAX_OWNER_EVIDENCE,
        "native claim diagnostic bound"
    );
    Ok(NativeCommittedOwner {
        campaign_id: campaign.campaign_id,
        symbol: campaign.symbol,
        package: campaign.pin.package.as_deref().cloned(),
        opened_at: campaign.opened_at,
        closed: campaign.closed,
        inventory: campaign.inventory(),
        r0_plan: campaign.r0_plan,
        leverage: campaign.mgmt.leverage,
        claims: campaign.claims.clone(),
        outstanding_risk: campaign.budget.outstanding_risk()?,
    })
}

fn read_committed_owners(state: &DecisionState) -> Fallible<Vec<NativeCommittedOwner>> {
    let mut owners = Vec::new();
    let mut claims = 0;
    for campaign in state
        .campaigns
        .values()
        .filter(|campaign| campaign.is_open() || campaign.inventory().0 > 0)
    {
        assert!(
            owners.len() < MAX_OWNER_EVIDENCE
                && campaign.claims.len() <= MAX_OWNER_EVIDENCE - claims,
            "native owner/claim diagnostic bound; no truncation of committed capital"
        );
        claims += campaign.claims.len();
        owners.push(read_committed_owner(campaign)?);
    }
    Ok(owners)
}

fn read_approval_capacity(
    before: Vec<NativeCommittedOwner>,
    rows: &[DurableTransition],
    state: &DecisionState,
    card: CardId,
) -> Fallible<NativeApprovalCapacity> {
    let campaign = state
        .campaigns
        .values()
        .find(|campaign| campaign.card_id == card)
        .ok_or("actual B grant owner")?;
    let old_count = before
        .iter()
        .find(|owner| owner.campaign_id == campaign.campaign_id)
        .map_or(0, |owner| owner.claims.len());
    let id = serde_json::to_value(campaign.campaign_id)?;
    let reservations = || rows.iter().filter(|row| row.kind == K::CapitalReserved);
    let selected = || reservations().filter(|row| row.payload["campaign_id"] == id);
    assert_eq!(
        campaign.claims.len(),
        old_count + selected().count(),
        "original B grants appended"
    );
    let economic_effects = rows
        .iter()
        .map(|row| row.kind)
        .filter(|kind| {
            matches!(
                kind,
                K::FillObserved
                    | K::FundingSettled
                    | K::FundingCorrected
                    | K::CampaignClosed
                    | K::ProtectionTakenOver
            )
        })
        .collect();
    Ok(NativeApprovalCapacity {
        before,
        candidate: *campaign.claims.last().ok_or("native B margin claim")?,
        receipt: selected()
            .next_back()
            .ok_or("original B reservation receipt")?
            .payload
            .clone(),
        reservation_count: reservations().count(),
        economic_effects,
    })
}

fn validate_other_symbol_approval(
    kernel: &Kernel<'_>,
    owner: &PartialOwner,
    gates: &GateEvidence,
) -> Fallible<()> {
    let canceled = owner.canceled_at.ok_or("native remainder never canceled")?;
    let entry = gates
        .approved_card
        .and_then(|card| gates.entries.get(&card))
        .or_else(|| gates.entries.values().max_by_key(|entry| entry.at))
        .ok_or("ETH B did not reach its original eligible H4 program")?;
    assert!(entry.execution_ready && entry.evaluation.eligible);
    assert_eq!(entry.trigger.trigger_tf, crypto_domain::time::Tf::H4);
    let readiness = gates
        .readiness
        .get(&entry.card_id)
        .ok_or("B original common gate receipt")?;
    assert!(
        readiness.compatibility.passed()
            && readiness.programs.passed()
            && readiness.inputs.passed()
            && readiness.research.judgment.passed(),
        "B blocked by a non-capital gate: {readiness:?}"
    );
    assert_eq!(
        gates.approved_card,
        Some(entry.card_id),
        "Released native A remainder must fund the original ETH B candidate. A target/booked={:?}/{:?}, retained claims={:?}, B gates={readiness:?}",
        owner.order.order.target(),
        owner.order.order.booked(),
        kernel.state().campaigns[&owner.order.campaign_id].claims
    );
    assert!(readiness.approval.passed());
    assert!(gates.approved_at.ok_or("B approval time")? > canceled);
    assert_eq!(kernel.state().package_registry.snapshot().generation, 1);
    let held = &kernel.state().campaigns[&owner.order.campaign_id];
    assert!(
        held.closed.is_none() && held.inventory().0 > 0,
        "B must be admitted while A still holds actual inventory, before any full exit frees its claim"
    );
    assert_eq!(held.inventory(), owner.order.order.booked());
    Ok(())
}

fn validate_account_and_protection(
    kernel: &Kernel<'_>,
    config: &KernelConfig,
    owner: &PartialOwner,
) -> Fallible<()> {
    let state = kernel.state();
    let held = &state.campaigns[&owner.order.campaign_id];
    validate_approved_order_grid(state, config, &owner.order)?;
    assert_eq!(owner.order.order.side(), Side::Long);
    let canceled = owner.canceled_at.ok_or("actual A terminal cancellation")?;
    let approved = state
        .last_decision_at
        .ok_or("actual B completed approval cut")?;
    let other = state
        .orders
        .values()
        .find(|order| {
            order.symbol == Symbol::ETH
                && order.posted_at > canceled
                && order.posted_at == approved
                && order
                    .order
                    .intent()
                    .body
                    .package
                    .as_ref()
                    .is_some_and(|pin| pin.key.id == "REFERENCE_B")
        })
        .ok_or("actual approved ETH B order")?;
    validate_approved_order_grid(state, config, other)?;
    assert_eq!(other.order.side(), Side::Short);
    assert_eq!(held.pin, owner.campaign.pin);
    assert_eq!(held.r0_plan, owner.campaign.r0_plan);
    assert_eq!(held.budget.r_filled(), owner.campaign.budget.r_filled());
    assert_eq!(held.ledger.fees_paid(), owner.order.order.fills()[0].fee);
    held.ledger.validate_against_budget(&held.budget)?;
    assert!(
        held.protection
            .ok_or("actual partial protection")?
            .reduce_only
    );
    assert!(state.debt.debt(held.campaign_id)?.is_none());
    assert!(
        state
            .campaigns
            .values()
            .all(|campaign| !SMALL_SEED_SYMBOLS.contains(&campaign.symbol))
    );
    let report = kernel.read_economic_report()?;
    assert_eq!(
        report
            .marks
            .iter()
            .map(|mark| mark.symbol)
            .collect::<BTreeSet<_>>(),
        BTreeSet::from(CORE_SYMBOLS)
    );
    let wallet = config
        .policies
        .risk
        .shadow_equity_init
        .checked_sub(held.ledger.fees_paid())?
        .checked_sub(held.ledger.funding_paid()?)?;
    assert_eq!(report.wallet_e16, wallet.0.to_string());
    assert_eq!(report.fees_e16, held.ledger.fees_paid().0.to_string());
    assert_eq!(
        report.funding_e16,
        held.ledger.funding_paid()?.0.to_string()
    );
    assert!(report.prefix_confirmed && report.writer_failure.is_none());
    Ok(())
}

fn validate_approved_order_grid(
    state: &DecisionState,
    config: &KernelConfig,
    order: &StageOrder,
) -> Fallible<()> {
    let spec = &config.specs[&order.symbol];
    assert!(
        spec.tick.0 > 1,
        "fixture must distinguish venue and global geometry ticks"
    );
    let campaign = state
        .campaigns
        .get(&order.campaign_id)
        .ok_or("original campaign")?;
    let source = order
        .margin_source
        .ok_or("original approved margin source")?;
    assert_eq!(
        campaign
            .margin_sources
            .as_ref()
            .ok_or("original grant book")?
            .sources
            .get(&order.reservation_id),
        Some(&source)
    );
    assert_eq!(source.approval_intent_hash, order.approval_intent_hash);
    assert_eq!(source.reservation_id, order.reservation_id);
    assert_eq!(source.layer_id, order.layer_id);
    assert_eq!(source.kind, order.kind);
    assert_eq!(source.target_qty, order.order.intent().body.qty);
    assert_eq!(
        source.limit_px.0 % spec.tick.0,
        0,
        "{:?} original approved price",
        order.symbol
    );
    assert_eq!(
        spec.floor_qty(source.target_qty, source.limit_px)?,
        source.target_qty
    );
    assert_eq!(campaign.pin.package, order.order.intent().body.package);
    let policy = order
        .order
        .intent()
        .body
        .limit_policy
        .ok_or("original native limit policy")?;
    assert_eq!(policy.cap_px.0 % spec.tick.0, 0);
    assert_eq!(policy.room_limit_px.0 % spec.tick.0, 0);
    if let Some(resting) = order.order.resting_px() {
        assert_eq!(
            resting.0 % spec.tick.0,
            0,
            "{:?} actual native resting price",
            order.symbol
        );
    }
    Ok(())
}

fn validate_released_capacity_needed(
    kernel: &Kernel<'_>,
    config: &KernelConfig,
    owner: &PartialOwner,
    gates: &GateEvidence,
) -> Fallible<()> {
    let other = kernel
        .state()
        .campaigns
        .values()
        .find(|campaign| Some(campaign.card_id) == gates.approved_card)
        .ok_or("new native B reservation")?;
    let full_claims = std::iter::once(&owner.original_claim)
        .chain(&other.claims)
        .try_fold(Money(0), |total, claim| total.checked_add(claim.total()?))?;
    let axes = kernel.build_readmodel_axes(config.config_hash, Default::default())?;
    let equity = axes
        .into_iter()
        .find(|axis| axis.axis == "capital")
        .and_then(|axis| {
            axis.rows
                .into_iter()
                .find(|row| row.get("key").is_some_and(|key| key == "common-equity"))
        })
        .ok_or("native common sizing equity")?;
    let equity = Money(
        equity
            .get("equity_e16")
            .and_then(Value::as_str)
            .ok_or("native common equity decimal")?
            .parse()?,
    );
    let capacity_evidence = build_capacity_evidence(kernel, config, owner, gates, equity)?;
    assert_eq!(
        capacity_evidence["capacity_matches_approval_cut"], true,
        "comparison must use the actual B allocation cut: {capacity_evidence}"
    );
    assert_eq!(
        capacity_evidence["native_before_b_fits"], true,
        "native released book must fit actual B: {capacity_evidence}"
    );
    assert_eq!(
        capacity_evidence["native_if_full_a_kept_fits"], false,
        "same native B grant must need actual terminal release: {capacity_evidence}"
    );
    assert!(
        full_claims > equity,
        "fixture must require the canceled remainder: original full A plus actual B claims={full_claims:?}, native equity={equity:?}; admission that already fits the old claim is not this regression; bounded original native capacity evidence={capacity_evidence}"
    );
    Ok(())
}

fn build_capacity_evidence(
    kernel: &Kernel<'_>,
    config: &KernelConfig,
    owner: &PartialOwner,
    gates: &GateEvidence,
    equity: Money,
) -> Fallible<Value> {
    let capacity = gates
        .approved_capacity
        .as_ref()
        .ok_or("original B capacity cut")?;
    let actual: Vec<_> = capacity
        .before
        .iter()
        .flat_map(|owner| owner.claims.iter().copied())
        .collect();
    let kept_full_a: Vec<_> = capacity
        .before
        .iter()
        .filter(|held| held.campaign_id != owner.campaign.campaign_id)
        .flat_map(|held| held.claims.iter().copied())
        .chain(std::iter::once(owner.original_claim))
        .collect();
    // Use the real consumer equation over retained native facts. The counterfactual never
    // enters Kernel/state/ledger; keeping the old A grant must deny the same real B grant.
    let actual_capacity = assess_margin_capacity(equity, &actual, &capacity.candidate)?;
    let full_capacity = assess_margin_capacity(equity, &kept_full_a, &capacity.candidate)?;
    let after = read_committed_owners(kernel.state())?;
    let first_b_now = gates
        .first_b_owner
        .as_ref()
        .and_then(|original| kernel.state().campaigns.get(&original.campaign_id))
        .map(read_committed_owner)
        .transpose()?;
    let original_a = read_committed_owner(&owner.campaign)?;
    let a_mult = crypto_campaign::sizing::build_multipliers(
        &config.policies.scenario,
        owner.campaign.alignment,
        owner.campaign.rank,
    );
    Ok(serde_json::json!({
        "risk_fraction_e8": config.policies.risk.r_fraction.0.to_string(),
        "initial_equity_e16": config.policies.risk.shadow_equity_init.0.to_string(),
        "scout_share_e8": config.policies.reservation.stage_share(EntryStage::Scout).0.to_string(),
        "confirmation_share_e8": config.policies.reservation.stage_share(EntryStage::Confirmation).0.to_string(),
        "a_alignment_mult_e8": a_mult.alignment.0.to_string(), "a_rank_mult_e8": a_mult.rank.0.to_string(),
        "a_target_e8": owner.order.order.target().0.to_string(),
        "a_booked_e8": owner.order.order.booked().0.to_string(), "a_u_e8": owner.order.u_px.0.to_string(),
        "a_original_grant_owner": original_a.describe(),
        "a_after_cancel": owner.after_cancel.as_ref().map(NativeCommittedOwner::describe),
        "first_b_reserved_at": gates.first_b_at, "b_reservation_count": gates.b_reservations,
        "first_b_original": gates.first_b_owner.as_ref().map(NativeCommittedOwner::describe),
        "first_b_current": first_b_now.as_ref().map(NativeCommittedOwner::describe),
        "actual_b_grant_receipt": capacity.receipt,
        "b_margin_e16": capacity.candidate.margin.0.to_string(),
        "b_expected_fees_e16": capacity.candidate.expected_fees.0.to_string(),
        "b_claim_total_e16": capacity.candidate.total()?.0.to_string(),
        "committed_before_actual_b_cut": capacity.before.iter().map(NativeCommittedOwner::describe).collect::<Vec<_>>(),
        "committed_after_actual_b_cut": after.iter().map(NativeCommittedOwner::describe).collect::<Vec<_>>(),
        "native_completed_cut_equity_e16": equity.0.to_string(),
        "approval_cut_reservations": capacity.reservation_count, "approval_cut_economic_effects": capacity.economic_effects,
        // Same current 1m mark at native allocation and completed-cut projection. Additional
        // fills/settlements/closures or another grant make this comparison diagnostic only.
        "capacity_matches_approval_cut": capacity.reservation_count == 1 && capacity.economic_effects.is_empty(),
        "native_before_b_remaining_e16": actual_capacity.remaining_margin.0.to_string(),
        "native_before_b_fits": actual_capacity.fits,
        "native_if_full_a_kept_remaining_e16": full_capacity.remaining_margin.0.to_string(),
        "native_if_full_a_kept_fits": full_capacity.fits,
    }))
}

fn validate_durable_receipts(
    kernel: &Kernel<'_>,
    path: &std::path::Path,
    owner: &PartialOwner,
    gates: &GateEvidence,
) -> Fallible<()> {
    let reader = LedgerReader::open(path, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_eq!(tail.chain.last_seq, kernel.confirmation().chain_seq);
    assert_eq!(kernel.confirmation().queued_rows, 0);
    assert_eq!(kernel.confirmation().pending_boundaries, 0);
    let mut counts = BTreeMap::new();
    let mut a_reserved = None;
    let mut a_posted = None;
    let mut a_filled = None;
    let mut b_reserved = false;
    let mut b_intent = false;
    for row in reader.rows_after(0) {
        let row = row?;
        let payload: Value = if let Some(reference) = row.external_payload() {
            serde_json::from_slice(&reader.read_external_payload(&reference)?)?
        } else {
            row.payload_value()?
        };
        if payload["campaign_id"] == serde_json::to_value(owner.order.campaign_id)? {
            match row.kind {
                K::CapitalReserved => a_reserved = Some(row.available_at),
                K::ShadowOrderCreated => a_posted = Some(row.available_at),
                K::FillObserved
                    if payload["intent_hash"] == owner.order.order.intent_hash().to_hex() =>
                {
                    assert_eq!(payload["qty_e8"], owner.order.order.booked().0);
                    assert_eq!(payload["arm"], "QUEUE");
                    assert_eq!(
                        payload["accounting"]["pin"],
                        serde_json::to_value(&owner.campaign.pin)?
                    );
                    a_filled = Some(row.available_at);
                    *counts.entry("a_fill").or_insert(0) += 1;
                }
                K::ShadowOrderCanceled
                    if payload["intent_hash"] == owner.order.order.intent_hash().to_hex() =>
                {
                    *counts.entry("a_cancel").or_insert(0) += 1
                }
                _ => {}
            }
        }
        if payload["symbol"] == "ETH" && Some(row.available_at) == gates.approved_at {
            b_reserved |= row.kind == K::CapitalReserved;
            b_intent |= row.kind == K::OrderIntent
                && payload["package"]["key"]["id"] == "REFERENCE_B"
                && payload["reduce_only"] == false;
        }
    }
    assert_eq!(counts.get("a_fill"), Some(&1));
    assert_eq!(counts.get("a_cancel"), Some(&1));
    assert!(
        a_reserved.ok_or("native A certificate/reservation")? <= a_posted.ok_or("native A post")?
    );
    assert!(a_posted.ok_or("native A post")? < a_filled.ok_or("native A fill")?);
    assert!(a_filled.ok_or("native A fill")? < owner.canceled_at.ok_or("native A cancel")?);
    assert!(
        b_reserved && b_intent,
        "physical B reservation and common approved intent"
    );
    verify_accounting_boundary(kernel, path)?;
    Ok(())
}
