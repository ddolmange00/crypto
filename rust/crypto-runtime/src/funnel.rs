//! Funnel identity of a run (PLAN I32 C80-08; STRATEGY §10 EVID-01 퍼널 `관측 적격 → 셋업 → 시나리오 →
//! 트리거 → 경제성·용량 → 승인 → 체결 → 보호·관리 → 종결`; review VER-11 "관측 적격 = Σ 단계별 탈락 +
//! 종결 + 진행 중").
//!
//! Unit = one structural opportunity the book evaluated: a creation candidate that became a
//! why-not record (dropped at the scenario stage, by reason) or a card (`ScenarioCreated`). A card
//! is closed by its terminal revision (EXPIRED · INVALIDATED · REPLACED, or a lifecycle that is no
//! longer ARMED / TRIGGERED) and otherwise in progress. Identity checked per run:
//! `observed = Σ dropped + closed + in_progress`, with the per-card invariants (created once,
//! closed at most once, never closed before created) and the cross-check `in_progress` = the
//! books' open cards at the end.
//!
//! Stages after the card (trigger, economics/capacity, approval, effect, fill) are attempts on an
//! open card, not units: their rejection / waiting reasons are counted per stage
//! ([`FunnelLedger::stage_reasons`]) with the campaign counts, and never enter the identity.
//! D-86 (engine v64) side-slot reasons: `trigger:` / `approval:` `SYMBOL_SIDE_OPEN` (a campaign of
//! the side has filled) · `SIDE_UNFILLED_CAP` · `SIDE_ZONE_OVERLAP`, `approval:SIDE_PENDING_RISK_CAP`
//! (needs the sized `R0_plan`), `fill:SIBLING_LIQ_INFEASIBLE` (a waiting sibling's leg re-certified
//! on the joint liquidation line after another campaign of the side filled; codes owned by
//! `kernel::level_ban`).
//!
//! **Daily entry frequency (D-67, a monitor, never a gate).** Each step is booked on the KST
//! calendar day of the minute it closes (`at − 1 µs`): campaigns opened and cards created for every
//! day of the run, and the day's blocks (`scenario:<reason>` creation refusals plus `stage:reason`
//! attempts) for the last [`DAILY_BLOCK_DAYS`] days. The report lists every day with
//! `entries < DAILY_ENTRY_TARGET_MIN` flagged and its largest blocks, the cause report D-67 requires
//! of the shadow daily report.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::num::Ts;
use crypto_domain::scenario::ScenarioLifecycle;
use crypto_domain::transition::DurableTransitionKind as K;
use serde::Serialize;

use crate::chain::DurableTransition;
use crate::kernel::campaign::StepDrops;
use crate::kernel::symbol::SymbolStepOut;
use crate::replay::kernel_stage::account::{KST_OFFSET_US, US_PER_DAY, format_kst_date};

pub mod snapshot;
pub use snapshot::FunnelLedgerSnapshot;

/// D-67: expected entries per KST day over the traded symbols, lower end of 15~30 (STRATEGY §1 목표
/// 산술: 일 10% at 1% risk = 10R a day — a count of R per day, not per symbol, so D-84 taking BNB
/// out of trading leaves it at 15; 정민님 2026-10-20 "권장대로", replacing the 10-19 draft of 12).
/// A day below it carries its block causes in the report and on the live readmodel
/// (`whynot` `DAILY_ENTRY`).
pub const DAILY_ENTRY_TARGET_MIN: u64 = 15;
/// D-67: days whose block reasons are kept (opened / created counts keep every day). One month
/// covers the daily report and a weekly review; `# unverified initial`.
pub const DAILY_BLOCK_DAYS: usize = 31;
/// D-67: blocks listed per day in the report, largest first.
pub const DAILY_TOP_BLOCKS: usize = 6;

/// Funnel of a run so far (module docs).
#[derive(Debug, Clone, Default)]
pub struct FunnelLedger {
    dropped: BTreeMap<String, u64>,
    created: BTreeSet<String>,
    closed: BTreeSet<String>,
    violations: Vec<String>,
    stage_reasons: BTreeMap<(String, String), u64>,
    kinds: BTreeMap<String, u64>,
    /// D-67: KST day index → campaigns opened that day.
    daily_opened: BTreeMap<i64, u64>,
    /// D-67: KST day index → cards created that day.
    daily_cards: BTreeMap<i64, u64>,
    /// D-67: KST day index → `stage:reason` blocks of that day (last [`DAILY_BLOCK_DAYS`] days).
    daily_blocks: BTreeMap<i64, BTreeMap<String, u64>>,
}

/// One KST day of the D-67 frequency monitor.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DailyFunnelRow {
    /// `YYYY-MM-DD` (KST).
    pub day: String,
    /// Campaigns opened (= entries).
    pub entries: u64,
    pub cards_created: u64,
    /// A later day exists in the run (the day is over).
    pub complete: bool,
    /// `entries < DAILY_ENTRY_TARGET_MIN`.
    pub below_target: bool,
    /// Largest blocks of the day (`stage:reason`, count); empty outside the kept window.
    pub top_blocks: Vec<(String, u64)>,
}

/// KST day index of the minute closing at `at`.
fn kst_day_of_close(at: Ts) -> i64 {
    (at.0 - 1 + KST_OFFSET_US).div_euclid(US_PER_DAY)
}

/// The identity report (C80-08).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FunnelReport {
    pub observed_eligible: u64,
    pub dropped: BTreeMap<String, u64>,
    pub dropped_total: u64,
    pub closed: u64,
    pub in_progress: u64,
    pub identity_holds: bool,
    /// `in_progress` equals the books' open cards (`None` when not checked).
    pub open_cards_match: Option<bool>,
    pub violations: Vec<String>,
    /// Attempts on open cards by stage and reason (not units).
    pub stage_reasons: BTreeMap<String, u64>,
    /// Durable transitions of the run by kind.
    pub transitions: BTreeMap<String, u64>,
    /// D-67 target (entries per KST day).
    pub daily_entry_target_min: u64,
    /// D-67: complete days below the target.
    pub days_below_target: u64,
    /// D-67: every KST day of the run, oldest first.
    pub daily: Vec<DailyFunnelRow>,
}

fn is_terminal(lifecycle: ScenarioLifecycle) -> bool {
    !matches!(
        lifecycle,
        ScenarioLifecycle::Armed | ScenarioLifecycle::Triggered
    )
}

impl FunnelLedger {
    /// One step at `at`: the book's why-not records and revisions, the ⑨ ⑩ drops, the
    /// transitions, and the D-67 day buckets.
    pub fn record_step(
        &mut self,
        at: Ts,
        transitions: &[DurableTransition],
        outs: &[SymbolStepOut],
        drops: &StepDrops,
    ) {
        let day = kst_day_of_close(at);
        self.daily_opened.entry(day).or_insert(0);
        self.daily_cards.entry(day).or_insert(0);
        let mut blocks: BTreeMap<String, u64> = BTreeMap::new();
        for out in outs {
            for line in &out.funnel {
                let key = format!("scenario:{}", line.reason);
                *blocks.entry(key.clone()).or_insert(0) += 1;
                *self.dropped.entry(key).or_insert(0) += 1;
            }
            for line in &out.revisions {
                let card = line.card_id.clone();
                if line.revision_kind == crypto_domain::scenario::ScenarioRevisionKind::Created {
                    *self.daily_cards.entry(day).or_insert(0) += 1;
                    if !self.created.insert(card.clone()) {
                        self.violations.push(format!("card {card} created twice"));
                    }
                } else if !self.created.contains(&card) {
                    self.violations
                        .push(format!("card {card} revised before created"));
                }
                if is_terminal(line.lifecycle) && !self.closed.insert(card.clone()) {
                    self.violations.push(format!("card {card} closed twice"));
                }
            }
        }
        for ((stage, reason), count) in drops {
            *self
                .stage_reasons
                .entry((stage.clone(), reason.clone()))
                .or_insert(0) += count;
            *blocks.entry(format!("{stage}:{reason}")).or_insert(0) += count;
        }
        for transition in transitions {
            let name = format!("{:?}", transition.kind);
            *self.kinds.entry(name).or_insert(0) += 1;
            if transition.kind == K::CampaignOpened {
                *self
                    .stage_reasons
                    .entry(("campaign".to_string(), "OPENED".to_string()))
                    .or_insert(0) += 1;
                *self.daily_opened.entry(day).or_insert(0) += 1;
            }
        }
        if !blocks.is_empty() {
            let bucket = self.daily_blocks.entry(day).or_default();
            for (key, count) in blocks {
                *bucket.entry(key).or_insert(0) += count;
            }
        }
        while self.daily_blocks.len() > DAILY_BLOCK_DAYS {
            self.daily_blocks.pop_first();
        }
    }

    /// D-67 rows, oldest first (module docs).
    fn build_daily_rows(&self) -> Vec<DailyFunnelRow> {
        self.build_daily_rows_from(0)
    }

    /// D-67 rows of the last `days` KST days, oldest first: the live readmodel's bounded window
    /// (the ledger keeps every day's counts; the projection never lists more than `days`).
    pub fn build_recent_daily_rows(&self, days: usize) -> Vec<DailyFunnelRow> {
        self.build_daily_rows_from(self.daily_opened.len().saturating_sub(days))
    }

    /// D-67: complete KST days of the run below [`DAILY_ENTRY_TARGET_MIN`] (the report's
    /// `days_below_target`, every day of the run).
    pub fn count_days_below_target(&self) -> u64 {
        let last = self.daily_opened.keys().next_back().copied();
        self.daily_opened
            .iter()
            .filter(|(day, entries)| {
                last.is_some_and(|last| **day < last) && **entries < DAILY_ENTRY_TARGET_MIN
            })
            .count() as u64
    }

    fn build_daily_rows_from(&self, skip: usize) -> Vec<DailyFunnelRow> {
        let last = self.daily_opened.keys().next_back().copied();
        self.daily_opened
            .iter()
            .skip(skip)
            .map(|(&day, &entries)| {
                let mut top_blocks: Vec<(String, u64)> = self
                    .daily_blocks
                    .get(&day)
                    .map(|bucket| bucket.iter().map(|(k, v)| (k.clone(), *v)).collect())
                    .unwrap_or_default();
                top_blocks.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
                top_blocks.truncate(DAILY_TOP_BLOCKS);
                DailyFunnelRow {
                    day: format_kst_date(Ts(day * US_PER_DAY - KST_OFFSET_US))
                        .unwrap_or_else(|_| format!("kst-day-{day}")),
                    entries,
                    cards_created: self.daily_cards.get(&day).copied().unwrap_or(0),
                    complete: last.is_some_and(|last| day < last),
                    below_target: entries < DAILY_ENTRY_TARGET_MIN,
                    top_blocks,
                }
            })
            .collect()
    }

    pub fn stage_reasons(&self) -> &BTreeMap<(String, String), u64> {
        &self.stage_reasons
    }

    /// Original creation refusals, separately counted from attempts on existing cards.
    pub fn creation_refusals(&self) -> &BTreeMap<String, u64> {
        &self.dropped
    }

    /// The identity report; `open_cards` = the books' open cards now (cross-check).
    pub fn build_report(&self, open_cards: Option<u64>) -> FunnelReport {
        let dropped_total: u64 = self.dropped.values().sum();
        let observed = dropped_total + self.created.len() as u64;
        let closed = self.closed.len() as u64;
        let in_progress = self.created.difference(&self.closed).count() as u64;
        let mut violations = self.violations.clone();
        for card in self.closed.difference(&self.created) {
            violations.push(format!("card {card} closed but never created"));
        }
        let daily = self.build_daily_rows();
        let days_below_target = daily
            .iter()
            .filter(|row| row.complete && row.below_target)
            .count() as u64;
        FunnelReport {
            observed_eligible: observed,
            dropped: self.dropped.clone(),
            dropped_total,
            closed,
            in_progress,
            identity_holds: observed == dropped_total + closed + in_progress
                && violations.is_empty(),
            open_cards_match: open_cards.map(|open| open == in_progress),
            violations,
            stage_reasons: self
                .stage_reasons
                .iter()
                .map(|((stage, reason), count)| (format!("{stage}:{reason}"), *count))
                .collect(),
            transitions: self.kinds.clone(),
            daily_entry_target_min: DAILY_ENTRY_TARGET_MIN,
            days_below_target,
            daily,
        }
    }
}
