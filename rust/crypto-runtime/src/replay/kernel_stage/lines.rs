//! Line schemas of `replay --stage kernel` (`super` module docs): one run header per
//! `(symbol, window)`, one account line per KST calendar day, one line per closed campaign, one
//! summary per run. Decision-relevant values are integers or e8 / e16 fixed-point decimal strings
//! (ARCHITECTURE §5-1); no wall time in the file (the same manifest over the same lake gives
//! identical bytes).
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const RUN_SCHEMA: &str = "crypto.v3.kernel_replay.run.v1";
pub const DAY_SCHEMA: &str = "crypto.v3.kernel_replay.day.v1";
pub const CAMPAIGN_SCHEMA: &str = "crypto.v3.kernel_replay.campaign.v1";
pub const SUMMARY_SCHEMA: &str = "crypto.v3.kernel_replay.summary.v1";
pub const FUNNEL_SCHEMA: &str = "crypto.v3.kernel_replay.funnel.v1";

/// Run header: identity and the fixed account setting of one standalone run.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct RunLine {
    pub schema: &'static str,
    pub run_id: String,
    /// `<run_id>/<symbol>/<from>`; every other line of the run carries it.
    pub run_name: String,
    pub venue: &'static str,
    pub symbol: String,
    pub from_us: i64,
    pub to_us: i64,
    pub history_start_us: i64,
    pub stfs: Vec<String>,
    pub trend_bars: u32,
    /// The fill arm the kernel books in replay (`super` module docs).
    pub arm: &'static str,
    pub equity_init_e16: String,
    pub run_key: String,
    pub fingerprint_digest: String,
    pub tape_hash: String,
    pub package_set_hash: String,
    pub config_hash: String,
    /// R07-a grid row (`--grid`, `crate::config::ablation::grid`); `None` = the §12 baseline
    /// policies without a grid selection.
    pub grid_row: Option<u8>,
    /// Combined config hash of the grid row's effective policies
    /// (`crate::config::check::compute_arm_config_hash`), the identity frozen in
    /// `config/v3/r07a_grid.v1.json`.
    pub grid_config_hash: Option<String>,
    pub engine_version: String,
    pub capability_mask_hash: String,
    /// `(capability, state)` pairs (`replay::kernel_identity::build_capability_mask`).
    pub capability_mask: Vec<(String, String)>,
    /// `WHOLE` or `MONTHLY` (`super::TapeChunking`).
    pub tape_chunking: &'static str,
    pub chunks: u64,
    pub steps: u64,
}

/// The account at one KST midnight (15:00:00Z), marked to the last confirmed 1m close at or
/// before that instant (PIT: the bar's `available_at` = its close = the barrier).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DayLine {
    pub schema: &'static str,
    pub run_name: String,
    pub symbol: String,
    /// KST calendar date `YYYY-MM-DD` that begins at `at_us`.
    pub kst_date: String,
    pub at_us: i64,
    /// Steps applied before this mark (0 = the window start, nothing applied).
    pub steps_done: u64,
    /// Last 1m close at or before `at_us`; `None` = no bar of the symbol yet.
    pub mark_e8: Option<i64>,
    /// `wallet + unrealized at mark`; `None` when inventory is open and no mark exists (never 0).
    pub equity_e16: Option<String>,
    /// `init + realized − fees − funding` (no unrealized).
    pub wallet_e16: String,
    /// Σ realized price PnL of every campaign (closed and open).
    pub realized_e16: String,
    /// Σ unrealized price PnL of the open inventory at `mark_e8`; `None` without a mark.
    pub unrealized_e16: Option<String>,
    pub fees_e16: String,
    /// Σ signed funding booked so far (paid > 0; `kernel::funding`).
    pub funding_e16: String,
    /// Funding settlements booked so far, and of them the canon-fallback ones (funding MISSING).
    pub funding_settlements: u64,
    pub funding_fallback_settlements: u64,
    /// Net open inventory, long positive, short negative.
    pub open_qty_e8: i64,
    pub open_campaigns: u64,
    /// Equity at mark ≤ 0 at this or an earlier mark (terminal ruin; `super` module docs).
    pub bankrupt: bool,
    /// Campaigns closed with `MARGIN` so far.
    pub margin_exits: u64,
    /// Fills booked so far.
    pub fills: u64,
}

/// One closed campaign (`CampaignClosed`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct CampaignLine {
    pub schema: &'static str,
    pub run_name: String,
    pub symbol: String,
    pub campaign_id: Value,
    pub side: Value,
    pub stf: Value,
    pub alignment: Value,
    pub rank: Value,
    /// First fill (`CampaignOpened`); `None` = closed without a fill.
    pub opened_at_us: Option<i64>,
    pub closed_at_us: i64,
    pub exit: Value,
    /// Realized price PnL before fees and funding.
    pub realized_e16: String,
    pub fees_e16: String,
    /// Σ signed funding booked on the campaign (`CampaignClosed` payload `funding_e16`).
    pub funding_e16: String,
    pub funding_settlements: u64,
    pub funding_fallback_settlements: u64,
    /// `realized − fees − funding`.
    pub net_e16: String,
    pub r0_plan_e16: String,
    /// `net / R0_plan` in e8 (the plan-R multiple, truncated toward zero); `None` without a plan.
    pub r_plan_e8: Option<i64>,
    pub filled: bool,
    /// PYRAMID layers filled (`CampaignBudget::adds_filled`).
    pub pyramid_layers: u64,
    /// BUILD stages filled (diagnostic, `account` module docs "Campaign trail").
    pub stages_filled: Option<Value>,
    /// The entry card as pinned at the first reservation (diagnostic).
    pub card: Option<Value>,
    /// The campaign's orders, fills, protection and management rows in chain order (diagnostic).
    pub trail: Vec<Value>,
}

/// Summary of one run (followed by its funnel).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SummaryLine {
    #[serde(skip_deserializing, default = "summary_schema")]
    pub schema: &'static str,
    pub run_name: String,
    pub symbol: String,
    pub run_key: String,
    pub decision_hash: String,
    pub transitions: u64,
    pub steps: u64,
    /// KST midnight lines written.
    pub days: u64,
    pub campaigns_closed: u64,
    pub campaigns_filled: u64,
    pub fills: u64,
    /// PYRAMID orders posted and PYRAMID layer fills (`layer_kind` PYRAMID on the payloads).
    pub pyramids_posted: u64,
    pub pyramids_filled: u64,
    pub fees_e16: String,
    /// Σ signed funding of the run (paid > 0), and the settlements it came from.
    pub funding_e16: String,
    pub funding_settlements: u64,
    pub funding_fallback_settlements: u64,
    /// Σ `|px × qty|` of every fill (turnover; divide by `equity_init` for the ratio).
    pub turnover_notional_e16: String,
    /// Equity at mark at the window end (`None` as `DayLine::equity_e16`).
    pub final_equity_e16: Option<String>,
    pub bankrupt: bool,
    pub quarantined: Vec<String>,
}

fn summary_schema() -> &'static str {
    SUMMARY_SCHEMA
}

/// The run's funnel (why-not drops, stage reasons, transition kinds) after the summary: the
/// ladder's diagnosis of where cards and triggers stop (`crate::funnel::FunnelReport`).
#[derive(Debug, Clone, Serialize)]
pub struct FunnelLine {
    pub schema: &'static str,
    pub run_name: String,
    pub symbol: String,
    pub funnel: crate::funnel::FunnelReport,
}
