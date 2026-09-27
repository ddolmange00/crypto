//! `perf step --stage campaign` (PLAN I29 C60-10): the scenario stage (map + LSM + book, as
//! `--stage scenario`) plus, at every grid close, the campaign path a live step ⑨ would run for
//! every open (ARMED / TRIGGERED) card with no fills, timed apart:
//! equity snapshot (init = `account.shadow_equity_init`, empty ledger) → `R0_plan` → `size_stage`
//! of the card's next planned stage at the gate's `order_limit` (`ScenarioBook::read_card`) →
//! `evaluate_feasibility` of the single-leg position → one `allocate` over the close's candidates
//! → for every admitted candidate `CampaignBudget::open` + `reserve_stage` → `approve_risk_increase`.
//!
//! Measurement-only inputs (never a real run):
//! - **Authority = CLEAR** (kill epoch 1): the genesis authority is KILL_ENTRIES and would refuse
//!   every increase (T127); the measurement switches it so the full approval path runs. No real
//!   run, replay or shadow step may do this — KILL_CLEAR is an operator command (AGENTS §1).
//! - No v3 instrument history exists: the spec of the measured symbol is [`build_spec`] — tick and
//!   `LOT_SIZE` step from the Arm A `config/universe.py:72-76` table (Binance USDⓈ-M exchangeInfo,
//!   2026-05), `min_qty` = step, `min_notional` 5 USDT (same table), MMR from
//!   `config/v3/mmr_table.v1.toml` (read from the file, `parse_mmr_table`). The scenario stage keeps
//!   its e8 tick (as C50-12), so card prices are not re-aligned to the venue tick.
//! - Cost terms of a card: the book's pricing rule re-applied (`estimate_slip` on the step's
//!   `ATR_1m` / `ATR_5m`, the context's settled funding while FUNDING is READY — else the fallback —
//!   over `cost.expected_hold_bars`, PLAN I38-a); the book does not expose the terms
//!   it priced a card with (API gap, reported). `stress_slip` = that slip; `A_s` = the card
//!   anchor's `A`.
//! - Joint liquidation for `allocate`: the admitted same-symbol same-side candidates plus the
//!   candidate as one isolated position against their outermost E (`resolve_outermost_emergency`);
//!   an opposite-side candidate is not combined.
//! - D-30 macro window at the close (`StepView::event_window`, PLAN I38-c): no request is built, as
//!   step ⑨ posts no stage inside a window.
//! - Ids: campaign = the card id, layer = the stage's position in the plan (1-based), reservation
//!   1, intent hash = domain digest of `(card id, stage, close)` (ids are 16-hex strings on the
//!   wire); grant expiry = one sTF bar.
use std::collections::BTreeMap;
use std::path::Path;
use std::time::Instant;

use crypto_campaign::approval::{AllocationCandidate, SpentIntents};
use crypto_campaign::feasibility::{
    FeasibilityInput, FeasibilityVerdict, IsolatedPosition, MmrTable, PositionLeg,
    evaluate_feasibility, parse_mmr_table,
};
use crypto_campaign::policy::CampaignRiskPolicy;
use crypto_campaign::protection_debt::ProtectionDebtBook;
use crypto_campaign::reservation::ReservationPolicy;
use crypto_campaign::sizing::{
    EquityInputs, SizedStage, SizingPolicy, StageSizing, StageSizingInput, build_multipliers,
    compute_equity_snapshot, compute_r0_plan, size_stage_with,
};
use crypto_domain::authority::{AuthorityState, AuthorityStateFields, KillMode};
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{CampaignId, Digest32, LayerId, canonical_digest};
use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::{E8, Money, Px, Qty, Ts};
use crypto_domain::scenario::{EntryStage, ScenarioLifecycle};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_scenario::book::CardContext;
use crypto_scenario::risk_geometry::{CostTerms, SlipInputs, estimate_fund_rate, estimate_slip};
use serde::Serialize;

use crate::replay::ReplayError;
use crate::replay::driver::StepView;

mod approve;

/// Why the probe could not be set up or a close's campaign path failed (exit 2).
pub(super) fn refuse(detail: String) -> ReplayError {
    ReplayError::Campaign(detail)
}

/// Counts of the campaign path over one run (identical in every run: deterministic).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct CampaignCounts {
    /// Open cards seen at the closes (a card open for k closes counts k times).
    pub candidates: u64,
    pub sized: u64,
    /// Not sized, by reason (`StageSkip` or the probe's own: NO_SLIP, NO_STAGE, REQUEST_INVALID).
    pub skipped: BTreeMap<String, u64>,
    pub feasibility_denied: BTreeMap<String, u64>,
    pub allocated: u64,
    pub allocation_denied: BTreeMap<String, u64>,
    pub reserve_refused: BTreeMap<String, u64>,
    pub approved: u64,
    pub approval_refused: BTreeMap<String, u64>,
}

fn bump(map: &mut BTreeMap<String, u64>, key: &str) {
    *map.entry(key.to_string()).or_insert(0) += 1;
}

/// Tick, step (= min_qty) and min_notional in e8 of `config/universe.py:72-76` (module docs).
const SPEC_TABLE: [(Symbol, i64, i64); 5] = [
    (Symbol::BTC, 10_000_000, 100_000),
    (Symbol::ETH, 1_000_000, 100_000),
    (Symbol::SOL, 100_000, 1_000_000),
    (Symbol::XRP, 10_000, 10_000_000),
    (Symbol::BNB, 1_000_000, 100_000),
];
/// `min_notional` 5.0 USDT of every row of `config/universe.py:72-76`.
const MIN_NOTIONAL_USDT: i128 = 5;

/// The measured symbol's spec (module docs).
pub fn build_spec(
    venue: Venue,
    symbol: Symbol,
    table: &MmrTable,
) -> Result<InstrumentSpec, ReplayError> {
    let (_, tick, step) = SPEC_TABLE
        .iter()
        .find(|(code, _, _)| *code == symbol)
        .copied()
        .ok_or_else(|| refuse(format!("no spec row for {symbol}")))?;
    let row = table
        .row(symbol)
        .map_err(|error| refuse(error.to_string()))?;
    Ok(InstrumentSpec::try_from(InstrumentSpecFields {
        venue,
        symbol,
        effective_from: Ts(0),
        tick: Px(tick),
        step: Qty(step),
        min_qty: Qty(step),
        min_notional: Money(MIN_NOTIONAL_USDT * i128::from(E8) * i128::from(E8)),
        mmr: row.mmr,
        mmr_cum: row.cum,
        mmr_table_version: table.version.clone(),
        provenance: Provenance::CModelled,
    })?)
}

/// The variant name of a skip, denial or refusal (the count key).
fn name_variant(value: &impl std::fmt::Debug) -> String {
    let text = format!("{value:?}");
    text.split(['(', ' ', '{'])
        .next()
        .unwrap_or("OTHER")
        .to_string()
}

/// A card's stage request with the terms it was priced with.
struct CardRequest {
    request: CapitalRequest,
    stage: EntryStage,
    terms: CostTerms,
    r0_plan: Money,
}

/// One admitted-candidate's facts kept beside the allocation.
struct Pending {
    stage: EntryStage,
    planned: Vec<EntryStage>,
    r0_plan: Money,
    sized: SizedStage,
    expected_fees: Money,
    grant_expiry: Ts,
    /// Buffer inputs of the joint liquidation check.
    stress_slip: Px,
    a_s: f64,
}

/// The campaign policies the probe reads (the §12 initial values, or an ablation arm's).
#[derive(Debug, Clone, Copy)]
pub struct CampaignPolicies {
    pub risk: CampaignRiskPolicy,
    pub reservation: ReservationPolicy,
    pub sizing: SizingPolicy,
}

impl CampaignPolicies {
    pub const fn v3_initial() -> Self {
        Self {
            risk: CampaignRiskPolicy::v3_initial(),
            reservation: ReservationPolicy::INITIAL,
            sizing: SizingPolicy::v3_initial(),
        }
    }
}

/// The campaign path of one run (module docs).
pub struct CampaignProbe {
    policy: CampaignRiskPolicy,
    reservation: ReservationPolicy,
    sizing: SizingPolicy,
    table: MmrTable,
    spec: InstrumentSpec,
    authority: AuthorityState,
    protection: ProtectionDebtBook,
    spent: SpentIntents,
    pub counts: CampaignCounts,
    pub campaign_us: Vec<u64>,
    /// One line per close: the open cards' target plans, the sized candidates (qty, u, leverage,
    /// liquidation price) and the counts after the close (the C70-10 decision tape).
    pub tape: Vec<String>,
}

impl CampaignProbe {
    pub fn load(
        mmr_path: &Path,
        venue: Venue,
        symbol: Symbol,
    ) -> Result<CampaignProbe, ReplayError> {
        CampaignProbe::load_with(mmr_path, venue, symbol, CampaignPolicies::v3_initial())
    }

    /// The probe with `policies` (the C70-10 ablation harness).
    pub fn load_with(
        mmr_path: &Path,
        venue: Venue,
        symbol: Symbol,
        policies: CampaignPolicies,
    ) -> Result<CampaignProbe, ReplayError> {
        let text = std::fs::read_to_string(mmr_path).map_err(|source| ReplayError::Io {
            path: mmr_path.to_path_buf(),
            source,
        })?;
        let table = parse_mmr_table(&text).map_err(|error| refuse(error.to_string()))?;
        let spec = build_spec(venue, symbol, &table)?;
        let authority = AuthorityState::try_from(AuthorityStateFields {
            kill_epoch: 1,
            mode: KillMode::Clear,
            reason: "perf step --stage campaign: measurement only, never a real run".to_string(),
            tripped_at: Ts(0),
            available_at: Ts(0),
        })?;
        Ok(CampaignProbe {
            policy: policies.risk,
            reservation: policies.reservation,
            sizing: policies.sizing,
            table,
            spec,
            authority,
            protection: ProtectionDebtBook::new(),
            spent: SpentIntents::new(),
            counts: CampaignCounts::default(),
            campaign_us: Vec::new(),
            tape: Vec::new(),
        })
    }

    /// The campaign path of one grid close, timed (module docs).
    pub fn apply_step(&mut self, step: &StepView<'_>) -> Result<(), ReplayError> {
        let clock = Instant::now();
        let equity = compute_equity_snapshot(&EquityInputs {
            init: self.policy.shadow_equity_init,
            realized_pnl: Money(0),
            fees_paid: Money(0),
            funding_paid: Money(0),
            unrealized_at_mark: Money(0),
        })
        .map_err(|error| refuse(error.to_string()))?;
        let mut candidates = Vec::new();
        let mut notes: Vec<String> = Vec::new();
        let mut pending: BTreeMap<Digest32, Pending> = BTreeMap::new();
        let open_cards = if step.event_window {
            // D-30: risk increase 0 inside a macro window — step ⑨ posts no stage (PLAN I38-c).
            notes.push("EVENT_WINDOW".to_string());
            Vec::new()
        } else {
            step.book.read_open_card_ids()
        };
        for card_id in open_cards {
            let Some(ctx) = step
                .book
                .read_card(card_id)
                .map_err(|error| refuse(error.to_string()))?
            else {
                continue;
            };
            self.counts.candidates += 1;
            notes.push(format!("{card_id} plan {:?}", ctx.target_plan));
            let Some(request) = self.build_request(step, &ctx, equity)? else {
                continue;
            };
            if let Some((candidate, facts)) = self.size_candidate(step, &ctx, request)? {
                notes.push(format!(
                    "{card_id} {:?} qty {} u {} limit {}",
                    facts.stage,
                    facts.sized.qty.0,
                    facts.sized.u_px.0,
                    candidate.request.limit_px.0
                ));
                pending.insert(candidate.request.intent_hash, facts);
                candidates.push(candidate);
            }
        }
        self.allocate_and_approve(step, equity, candidates, &pending)?;
        if !notes.is_empty() {
            let at = step.decision_at.0;
            self.tape.push(format!("{at} {notes:?} {:?}", self.counts));
        }
        let micros = u64::try_from(clock.elapsed().as_micros()).unwrap_or(u64::MAX);
        self.campaign_us.push(micros);
        Ok(())
    }

    /// The next planned stage's `CapitalRequest` at the gate's `order_limit`, or a skip count.
    fn build_request(
        &mut self,
        step: &StepView<'_>,
        ctx: &CardContext<'_>,
        equity: Money,
    ) -> Result<Option<CardRequest>, ReplayError> {
        let card = ctx.card;
        if !matches!(
            card.lifecycle,
            ScenarioLifecycle::Armed | ScenarioLifecycle::Triggered
        ) {
            bump(&mut self.counts.skipped, "NOT_OPEN");
            return Ok(None);
        }
        let reservation = self.reservation;
        let next = card.stages.iter().enumerate().find(|(_, stage)| {
            !ctx.filled.contains(stage) && reservation.stage_share(**stage).0 > 0
        });
        let Some((index, stage)) = next else {
            bump(&mut self.counts.skipped, "NO_STAGE");
            return Ok(None);
        };
        let Some(terms) = self.compute_terms(step, card.side, card.scenario_tf)? else {
            bump(&mut self.counts.skipped, "NO_SLIP");
            return Ok(None);
        };
        let multipliers = build_multipliers(step.scenario, card.alignment, card.rank);
        let r0_plan = compute_r0_plan(equity, self.policy.r_fraction, multipliers)
            .map_err(|error| refuse(error.to_string()))?;
        let intent_hash = canonical_digest(
            "crypto.v3.perf.campaign.intent",
            &(card.card_id, *stage, step.decision_at.0),
        )?;
        let request = CapitalRequest::try_from(CapitalRequestFields {
            campaign_id: CampaignId(card.card_id.0),
            layer_id: LayerId(index as u64 + 1),
            symbol: step.symbol,
            side: card.side,
            risk_fraction: self.policy.r_fraction,
            multipliers,
            stage_fraction: self.reservation.stage_share(*stage),
            limit_px: ctx.gate.order_limit,
            emergency_px: ctx.gate.emergency_px,
            intent_hash,
            requested_at: step.decision_at,
        });
        let Ok(request) = request else {
            bump(&mut self.counts.skipped, "REQUEST_INVALID");
            return Ok(None);
        };
        Ok(Some(CardRequest {
            request,
            stage: *stage,
            terms,
            r0_plan,
        }))
    }

    /// `size_stage` then `evaluate_feasibility` of the single-leg position; the allocation
    /// candidate and its facts, or a skip / denial count.
    fn size_candidate(
        &mut self,
        step: &StepView<'_>,
        ctx: &CardContext<'_>,
        card_request: CardRequest,
    ) -> Result<Option<(AllocationCandidate, Pending)>, ReplayError> {
        let (card, request, terms) = (ctx.card, card_request.request, card_request.terms);
        let thresholds = step.scenario.gate_thresholds(card.alignment);
        let input = StageSizingInput::from_request(
            &request,
            card_request.r0_plan,
            ctx.gate.t1_near,
            terms,
            thresholds,
            &self.spec,
        );
        let sized = match size_stage_with(&input, &self.sizing, card.thesis_px)
            .map_err(|error| refuse(error.to_string()))?
        {
            StageSizing::Sized(sized) => sized,
            StageSizing::Skipped(skip) => {
                bump(&mut self.counts.skipped, &name_variant(&skip));
                return Ok(None);
            }
        };
        self.counts.sized += 1;
        let leg = PositionLeg {
            px: request.limit_px,
            qty: sized.qty,
        };
        let position = IsolatedPosition::from_legs(card.side, &[leg])
            .map_err(|error| refuse(error.to_string()))?;
        let verdict = evaluate_feasibility(&FeasibilityInput {
            position,
            emergency: request.emergency_px,
            stress_slip: terms.slip,
            a_s: ctx.anchor.a,
            fees: step.scenario.fees,
            spec: &self.spec,
            table: &self.table,
            policy: &self.policy,
        })
        .map_err(|error| refuse(error.to_string()))?;
        let grant = match verdict {
            FeasibilityVerdict::Feasible(grant) => grant,
            FeasibilityVerdict::Denied(denial) => {
                bump(&mut self.counts.feasibility_denied, &name_variant(&denial));
                return Ok(None);
            }
        };
        let interval = card
            .scenario_tf
            .fixed_interval()
            .ok_or_else(|| refuse("sTF interval".into()))?;
        let facts = Pending {
            stage: card_request.stage,
            planned: card.stages.clone(),
            r0_plan: card_request.r0_plan,
            sized,
            expected_fees: grant.margin_claim.expected_fees,
            grant_expiry: step
                .decision_at
                .checked_add(interval)
                .map_err(|error| refuse(error.to_string()))?,
            stress_slip: terms.slip,
            a_s: ctx.anchor.a,
        };
        let candidate = AllocationCandidate::for_card(card, request, sized.qty, grant.margin_claim);
        Ok(Some((candidate, facts)))
    }

    /// The book's pricing rule for a card side (module docs); `None` without an ATR.
    fn compute_terms(
        &self,
        step: &StepView<'_>,
        side: crypto_domain::symbol::Side,
        stf: crypto_domain::time::Tf,
    ) -> Result<Option<CostTerms>, ReplayError> {
        let policy = step.scenario;
        let inputs = SlipInputs {
            spread_p95: None,
            atr_1m: step.costs.atr_1m,
            atr_5m: step.costs.atr_5m,
        };
        let Some(slip) = estimate_slip(inputs, policy.slip).map_err(|e| refuse(e.to_string()))?
        else {
            return Ok(None);
        };
        let interval = stf
            .fixed_interval()
            .ok_or_else(|| refuse("sTF interval".into()))?;
        let bars = policy
            .expected_hold_bars
            .read(stf)
            .ok_or_else(|| refuse("sTF hold".into()))?;
        let hold = interval
            .checked_mul(i64::from(bars))
            .map_err(|e| refuse(e.to_string()))?;
        // `StepView::costs` carries the context's funding only while FUNDING is READY (PLAN I38-a).
        let fund = estimate_fund_rate(
            side,
            step.costs.funding_per_interval,
            hold,
            policy.funding_fallback,
            policy.funding_interval,
        )
        .map_err(|e| refuse(e.to_string()))?;
        Ok(Some(CostTerms {
            fees: policy.fees,
            slip: slip.slip,
            fund_rate: fund.fund_rate,
        }))
    }
}
