//! Read-only projection wire contract. Economic integers remain exact decimal strings in JSON.
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

pub const AXES: [&str; 13] = [
    "assets",
    "map",
    "derivs",
    "interpretation",
    "cardbook",
    "whynot",
    "capital",
    "orders",
    "campaigns",
    "replay",
    "capability",
    "health",
    "breakout",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ColumnType {
    Text,
    Integer,
    Unsigned,
    Boolean,
}

#[derive(Debug, Clone, Copy)]
pub struct Column {
    pub name: &'static str,
    pub kind: ColumnType,
}

const fn text(name: &'static str) -> Column {
    Column {
        name,
        kind: ColumnType::Text,
    }
}
const fn integer(name: &'static str) -> Column {
    Column {
        name,
        kind: ColumnType::Integer,
    }
}
const fn unsigned(name: &'static str) -> Column {
    Column {
        name,
        kind: ColumnType::Unsigned,
    }
}
const fn boolean(name: &'static str) -> Column {
    Column {
        name,
        kind: ColumnType::Boolean,
    }
}

/// The same column definitions drive file validation and the JSON-schema mirror.
pub fn columns(axis: &str) -> Option<&'static [Column]> {
    Some(match axis {
        "assets" => ASSETS,
        "map" => MAP,
        "derivs" => DERIVS,
        "interpretation" => INTERPRETATION,
        "cardbook" => CARDBOOK,
        "whynot" => WHYNOT,
        "capital" => CAPITAL,
        "orders" => ORDERS,
        "campaigns" => CAMPAIGNS,
        "replay" => REPLAY,
        "capability" => CAPABILITY,
        "health" => HEALTH,
        "breakout" => BREAKOUT,
        _ => return None,
    })
}

const ASSETS: &[Column] = &[
    text("key"),
    text("symbol"),
    text("kind"),
    text("tf"),
    text("price_e8"),
    integer("last_close_us"),
    unsigned("open_cards"),
    text("status"),
    integer("open_time_us"),
    text("open_e8"),
    text("high_e8"),
    text("low_e8"),
    text("close_e8"),
    text("volume_e8"),
    text("price_basis"),
    integer("price_as_of_us"),
];
/// Append-only: the surface still reads the original 8-, 11-, 26- and 35-column generations
/// (missing attributes surface as null). `kind` = VIEW (level view) | TREND (the lane's
/// last trend observation; null in older files = VIEW) | `OVERLAY_<LINE>` (D-70). The strength
/// columns (engine v60, `crypto_map::views::ViewStrength`) are VIEW-only: the highest member TF,
/// members per map TF and per source class — display facts, never a gate. `members_m15`
/// (2026-10-19) = 15m members, non-zero only on a 15m lane's view (D-50).
const MAP: &[Column] = &[
    text("key"),
    text("symbol"),
    text("tf"),
    text("view_id"),
    text("phase"),
    text("lo_e8"),
    text("hi_e8"),
    text("source_ref"),
    text("grade"),
    boolean("blocking"),
    text("relative_position"),
    text("kind"),
    text("direction"),
    text("health"),
    text("maturity"),
    text("hazard"),
    text("map_bias"),
    text("map_bias_source"),
    text("flow"),
    boolean("near_major"),
    text("room_up_atr_e8"),
    text("room_down_atr_e8"),
    integer("available_at_us"),
    integer("valid_until_us"),
    text("status"),
    text("reason"),
    text("top_tf"),
    integer("members_mo1"),
    integer("members_w1"),
    integer("members_d1"),
    integer("members_h4"),
    integer("members_h1"),
    integer("swing_pivots"),
    integer("period_levels"),
    integer("volume_nodes"),
    integer("members_m15"),
];
const DERIVS: &[Column] = &[
    text("key"),
    text("symbol"),
    text("kind"),
    text("value"),
    integer("available_at_us"),
    text("provenance"),
    text("status"),
    text("reason"),
    text("price_e8"),
    text("qty_e8"),
    text("value_e8"),
    text("secondary_e8"),
    text("rate_e8"),
    text("percentile_e8"),
    integer("source_at_us"),
    integer("received_at_us"),
    integer("admitted_cut_us"),
    text("source_ref"),
    text("tf"),
    unsigned("ordinal"),
    text("taker_buy_e8"),
    text("taker_sell_e8"),
    text("first_trade_id"),
    text("last_trade_id"),
    integer("assessed_at_us"),
    integer("epoch_us"),
    text("lo_e8"),
    text("hi_e8"),
    text("long_liq_e8"),
    text("short_liq_e8"),
    text("bucket_width_e8"),
    unsigned("intervals"),
    unsigned("intervals_with_oi"),
    unsigned("intervals_with_venue"),
    unsigned("total_rows"),
    unsigned("visible_rows"),
    boolean("evidence_fed"),
    text("scope"),
    text("direction"),
    boolean("complete"),
    text("venues_expected"),
    text("venues_present"),
    text("funding_venues"),
];
const INTERPRETATION: &[Column] = &[
    text("key"),
    text("symbol"),
    text("kind"),
    text("statement"),
    text("source_ref"),
    text("status"),
    text("reason"),
    integer("available_at_us"),
    text("provenance"),
    text("card_id"),
    text("stance"),
    text("scope"),
    text("axis"),
    text("series"),
    text("event"),
    text("risk"),
    text("direction"),
    text("horizon"),
    text("policy_tone"),
    text("model"),
    text("prompt_version"),
    text("input_hash"),
    text("evidence_quote"),
    text("affected_symbols"),
    text("instrument_ids"),
    text("confidence_e8"),
    text("value_e8"),
    text("z_e8"),
    text("dollar_change_bp"),
    text("rates_change_bp"),
    integer("source_at_us"),
    integer("assessed_at_us"),
    integer("generated_at_us"),
    integer("expires_at_us"),
    integer("release_at_us"),
    integer("coverage_start_us"),
    integer("coverage_end_us"),
    integer("window_start_us"),
    integer("window_end_us"),
    unsigned("segment"),
    unsigned("ordinal"),
    unsigned("magnitude"),
    boolean("above_trend"),
    boolean("dollar_stress"),
    boolean("rates_stress"),
    boolean("evidence_fed"),
];
const CARDBOOK: &[Column] = &[
    text("key"),
    text("symbol"),
    text("side"),
    text("tf"),
    text("variant"),
    text("status"),
    text("package_id"),
    text("package_version"),
    text("recipe"),
    text("source_ref"),
    text("content_hash"),
    text("ir_hash"),
    unsigned("registry_generation"),
    unsigned("card_revision"),
    text("technical_status"),
    text("economic_status"),
    text("kind"),
    text("card_id"),
    unsigned("ordinal"),
    text("stage"),
    boolean("filled"),
    text("anchor_kind"),
    text("entry_e8"),
    text("lo_e8"),
    text("hi_e8"),
    text("order_limit_e8"),
    text("thesis_e8"),
    text("emergency_e8"),
    text("t1_e8"),
    text("t2_e8"),
    text("t2_kind"),
    text("net_room_e8"),
    text("cost_e16"),
    text("risk_unit_e16"),
    text("room_verdict"),
    text("trigger_source"),
    text("creation_source"),
    integer("ttl_deadline_us"),
    integer("created_at_us"),
    integer("revised_at_us"),
    text("alignment"),
    text("rank"),
    text("t1_fraction_e8"),
    text("runner_fraction_e8"),
    text("size_mult_e8"),
    boolean("promote_allowed"),
    boolean("entry_allowed"),
    integer("review_at_us"),
    integer("review_valid_until_us"),
    text("campaign_id"),
    text("plan_scope"),
    unsigned("ttl_bars"),
    text("reason"),
    // 2026-10-19 (D-71 · D-74), SUMMARY rows only. `anchor_line` = the overlay line the card
    // pinned (null for a structure zone), `score_*` = the card's last entry-score reading of this
    // process (null before one, with the score off, and after a restart until the next one).
    text("anchor_line"),
    text("score_playbook"),
    text("score_regime"),
    text("score_p_e8"),
    text("score_expected_r_e8"),
    text("score_grade"),
    text("score_features"),
    text("score_stage"),
    boolean("score_enter"),
    integer("score_at_us"),
];
const WHYNOT: &[Column] = &[
    text("key"),
    text("symbol"),
    text("package_id"),
    text("recipe"),
    text("reason"),
    integer("at_us"),
    text("source_ref"),
    text("kind"),
    text("card_id"),
    text("campaign_id"),
    text("stage"),
    unsigned("ordinal"),
    text("reference"),
    text("truth"),
    text("issue"),
    integer("available_at_us"),
    integer("valid_until_us"),
    unsigned("count"),
    boolean("entry_allowed"),
    text("plan_scope"),
    text("stance"),
    text("provenance"),
    text("tf"),
    text("evaluation_ref"),
    text("candidate_ref"),
    text("evaluation_state"),
    text("track_id"),
    text("view_id"),
    text("candidate_kind"),
    text("package_version"),
    text("content_hash"),
    text("ir_hash"),
    unsigned("registry_generation"),
    text("package_pin"),
    unsigned("omitted"),
    unsigned("created_count"),
    boolean("late"),
    boolean("gapped"),
    text("entry_e8"),
    text("emergency_e8"),
    text("t1_e8"),
    text("risk_e16"),
    text("cost_e16"),
    text("net_room_e8"),
    text("room_verdict"),
    // 2026-10-19 D-67 `DAILY_ENTRY` rows (one per KST day, last `DAILY_BLOCK_DAYS`) and the
    // `DAILY_ENTRY_SUMMARY` row.
    text("day_kst"),
    unsigned("entries"),
    unsigned("cards_created"),
    unsigned("target_min"),
    boolean("below_target"),
    boolean("day_complete"),
    text("top_blocks"),
];
const CAPITAL: &[Column] = &[
    text("key"),
    text("symbol"),
    text("campaign_id"),
    text("planned_risk_e16"),
    text("filled_risk_e16"),
    text("realized_e16"),
    text("fees_e16"),
    text("funding_e16"),
    text("status"),
    text("kind"),
    text("reservation_id"),
    text("layer_id"),
    text("layer_kind"),
    text("outstanding_risk_e16"),
    text("reserved_risk_e16"),
    text("cost_spent_e16"),
    text("cost_budget_e16"),
    text("margin_e16"),
    text("expected_fees_e16"),
    text("claim_total_e16"),
    text("equity_e16"),
    text("net_e16"),
    text("unrealized_e16"),
    text("notional_e16"),
    text("qty_e8"),
    text("mark_e8"),
    unsigned("ordinal"),
    text("source_ref"),
    // 2026-10-19 `PERFORMANCE` rows (closed campaigns, per package and `ALL`) and the `EXPOSURE`
    // row (open inventory at the mark).
    text("package_id"),
    unsigned("trades"),
    unsigned("wins"),
    unsigned("losses"),
    text("win_rate_e8"),
    text("profit_factor_e8"),
    text("expectancy_e16"),
    text("gross_profit_e16"),
    text("gross_loss_e16"),
    text("long_exposure_e16"),
    text("short_exposure_e16"),
    text("net_exposure_e16"),
    text("gross_exposure_e16"),
];
/// TERDIEN V3 breakout lane (session 20261026 §40): `kind` = ORDER (waiting stop-buy) | OPEN |
/// CLOSED (the last closed trades the decision state keeps) | SUMMARY (closed trades since the
/// lane started). Prices e8, money e16, R and rates e8, all decimal strings; `path` and
/// `add_points` are JSON `[[minute_us, px_e8], …]` text.
const BREAKOUT: &[Column] = &[
    text("key"),
    text("kind"),
    text("symbol"),
    text("id"),
    text("status"),
    integer("t_box_us"),
    integer("box_t0_us"),
    text("box_hi_e8"),
    text("box_lo_e8"),
    text("trigger_e8"),
    text("cancel_e8"),
    text("stop_e8"),
    text("line_e8"),
    text("entry_e8"),
    text("exit_e8"),
    text("mark_e8"),
    text("why"),
    unsigned("adds"),
    text("qty_e8"),
    text("realized_e16"),
    text("fees_e16"),
    text("risk_money_e16"),
    text("r_e8"),
    text("research_r_e8"),
    text("risk_e8"),
    integer("btc_t1"),
    integer("t_fill_us"),
    integer("t_exit_us"),
    integer("t_expire_us"),
    boolean("breakeven"),
    text("path"),
    text("add_points"),
    integer("started_at_us"),
    unsigned("trades"),
    unsigned("wins"),
    text("avg_r_e8"),
    text("t_stat_e8"),
    text("equity_e16"),
];
const ORDERS: &[Column] = &[
    text("key"),
    text("symbol"),
    text("campaign_id"),
    text("side"),
    text("qty_e8"),
    text("limit_e8"),
    text("state"),
    boolean("reduce_only"),
    integer("created_at_us"),
    text("package_id"),
    text("package_version"),
    text("source_ref"),
    text("kind"),
    text("intent_hash"),
    text("layer_id"),
    text("reservation_id"),
    boolean("pending_cancel"),
    unsigned("consumed_fills"),
    text("fill_price_e8"),
    text("fee_e16"),
    integer("filled_at_us"),
    boolean("late"),
    text("arm"),
    unsigned("ordinal"),
    text("card_id"),
    text("grant_qty_e8"),
    text("current_target_e8"),
    text("booked_qty_e8"),
    text("remaining_qty_e8"),
    text("unfilled_qty_e8"),
    text("original_emergency_e8"),
    text("original_u_e8"),
    text("current_emergency_e8"),
    text("current_u_e8"),
    unsigned("original_leverage"),
    text("execution_terms_basis"),
    integer("execution_certified_at_us"),
    text("reason"),
];
const CAMPAIGNS: &[Column] = &[
    text("key"),
    text("symbol"),
    text("side"),
    text("tf"),
    text("qty_e8"),
    text("average_e8"),
    text("realtime_stop_e8"),
    text("close_stop_e8"),
    text("realized_e16"),
    text("fees_e16"),
    text("funding_e16"),
    text("package_id"),
    text("package_version"),
    text("recipe"),
    text("status"),
    text("management_reason"),
    integer("opened_at_us"),
    text("source_ref"),
    text("content_hash"),
    text("ir_hash"),
    unsigned("registry_generation"),
    unsigned("card_revision"),
    text("technical_status"),
    text("economic_status"),
    text("kind"),
    text("campaign_id"),
    unsigned("ordinal"),
    integer("event_at_us"),
    text("event"),
    text("reason"),
    text("net_e16"),
    text("unrealized_e16"),
    text("equity_delta_e16"),
    text("mark_e8"),
    text("layer_id"),
    text("layer_kind"),
    text("filled_qty_e8"),
    text("filled_risk_e16"),
    text("entry_notional_e16"),
    text("open_basis_e16"),
    text("entry_average_e8"),
    text("funding_rate_e8"),
    text("notional_e16"),
    text("funding_basis"),
    text("price_e8"),
    unsigned("stop_version"),
    unsigned("from_revision"),
    unsigned("to_revision"),
    unsigned("management_revision"),
    text("target_lo_e8"),
    text("target_hi_e8"),
    boolean("target_reached"),
    boolean("thesis_dead"),
    boolean("thesis_risk_active"),
    text("thesis_phase"),
    text("thesis_source"),
    integer("last_proof_at_us"),
    unsigned("leverage"),
    text("history_scope"),
    text("pending_stop_e8"),
    integer("pending_stop_from_us"),
    text("card_id"),
];
const REPLAY: &[Column] = &[
    text("key"),
    text("run_key"),
    text("state"),
    unsigned("steps"),
    text("decision_hash"),
    text("reason"),
];
const CAPABILITY: &[Column] = &[
    text("key"),
    text("symbol"),
    text("capability"),
    text("state"),
    integer("as_of_us"),
    text("reason"),
];
const HEALTH: &[Column] = &[
    text("key"),
    text("kind"),
    text("state"),
    text("value"),
    text("reason"),
    integer("as_of_us"),
    unsigned("kill_epoch"),
    text("authority_mode"),
    text("run_key"),
    text("decision_hash"),
    unsigned("registry_generation"),
    text("technical_status"),
    text("economic_status"),
    text("used_bytes"),
    text("cap_bytes"),
    text("watermark"),
    integer("heartbeat_us"),
    integer("observed_at_us"),
    integer("zone_as_of_us"),
    integer("free_observed_at_us"),
    integer("zone_every_us"),
    integer("free_every_us"),
    text("free_bytes"),
    text("db_bytes"),
    text("wal_bytes"),
    boolean("wal_alarm"),
    boolean("wal_degraded"),
    text("attempts"),
    text("busy_attempts"),
    text("failed_attempts"),
    integer("last_attempt_us"),
    integer("last_success_us"),
    integer("failure_since_us"),
    boolean("wal_busy"),
    text("wal_frames"),
    text("checkpointed_frames"),
    text("applied_inbox_seq"),
    text("writes"),
    integer("last_published_cut_us"),
    text("history_scope"),
    text("evicted_receipts"),
    text("inbox_seq"),
    text("nonce"),
    text("command"),
    text("requested_by"),
    integer("requested_at_us"),
    text("operator_reason"),
    integer("confirmed_cut_us"),
    text("receipt_detail"),
    boolean("mode_changed"),
    text("before_inbox_seq"),
    text("cut_authority_before"),
    text("cut_authority_after"),
    text("cut_epoch_before"),
    text("cut_epoch_after"),
    text("applied_authority_mode"),
    text("applied_kill_epoch"),
    text("confirmed_chain_seq"),
    text("confirmed_decision_hash"),
    text("source_event_id"),
    text("source_payload_hash"),
    integer("source_received_at_us"),
    integer("source_available_at_us"),
    text("source_ingest_seq"),
    text("tape_first_seq"),
    text("tape_last_seq"),
    text("tape_content_digest"),
    text("tape_prefix_digest"),
    text("source_ref"),
    text("transport_seq"),
    text("command_id"),
    text("request_hash"),
    integer("submitted_at_us"),
    text("expected_generation"),
    text("expected_kill_epoch"),
    integer("activation_applied_at_us"),
    text("activation_generation"),
    text("activation_verdict"),
    text("active_hash"),
    text("before_registry_generation"),
    text("package_id"),
    text("package_version"),
    text("content_hash"),
    text("ir_hash"),
    text("priority"),
    text("symbols"),
    text("scenario_tfs"),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ReadModelState {
    Ready,
    Empty,
    Stale,
    Unsupported,
}

impl ReadModelState {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Ready => "READY",
            Self::Empty => "EMPTY",
            Self::Stale => "STALE",
            Self::Unsupported => "UNSUPPORTED",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxisProjection {
    pub axis: String,
    pub as_of_us: i64,
    pub state: ReadModelState,
    pub reason_codes: Vec<String>,
    pub policy_fingerprint: String,
    pub ledger_ref: String,
    pub rows: Vec<Map<String, Value>>,
}

impl AxisProjection {
    pub fn validate(&self, max_rows: usize, max_text_bytes: usize) -> Result<(), String> {
        let definition = columns(&self.axis).ok_or("unknown readmodel axis")?;
        if self.rows.len() > max_rows
            || self.as_of_us < 0
            || self.policy_fingerprint.is_empty()
            || self.ledger_ref.is_empty()
        {
            return Err("readmodel metadata/row budget invalid".into());
        }
        if matches!(
            self.state,
            ReadModelState::Unsupported | ReadModelState::Stale
        ) && self.reason_codes.is_empty()
        {
            return Err("non-ready readmodel requires explicit reason".into());
        }
        if self.state == ReadModelState::Empty && !self.rows.is_empty() {
            return Err("EMPTY readmodel contains rows".into());
        }
        let mut keys = std::collections::BTreeSet::new();
        let mut text_bytes =
            self.axis.len() + self.policy_fingerprint.len() + self.ledger_ref.len();
        for reason in &self.reason_codes {
            text_bytes = text_bytes
                .checked_add(reason.len())
                .ok_or("readmodel text overflow")?;
        }
        for row in &self.rows {
            let key = row
                .get("key")
                .and_then(Value::as_str)
                .filter(|key| !key.is_empty())
                .ok_or("readmodel row key missing")?;
            if !keys.insert(key) {
                return Err("duplicate readmodel row key".into());
            }
            for (name, value) in row {
                let column = definition
                    .iter()
                    .find(|column| column.name == name)
                    .ok_or("unknown readmodel column")?;
                let valid = value.is_null()
                    || match column.kind {
                        ColumnType::Text => value.is_string(),
                        ColumnType::Integer => value.as_i64().is_some(),
                        ColumnType::Unsigned => value.as_u64().is_some(),
                        ColumnType::Boolean => value.is_boolean(),
                    };
                if !valid {
                    return Err(format!("readmodel column type differs: {name}"));
                }
                text_bytes = text_bytes
                    .checked_add(name.len() + value.as_str().map_or(0, str::len))
                    .ok_or("readmodel text overflow")?;
            }
        }
        if text_bytes > max_text_bytes {
            return Err("readmodel text budget exceeded".into());
        }
        Ok(())
    }
}
