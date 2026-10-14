// Generated from crypto-domain schemas; edit the schema and regenerate.

export interface AssetsRow {
  key: string
  symbol?: string | null
  kind?: string | null
  tf?: string | null
  price_e8?: string | null
  last_close_us?: number | null
  open_cards?: number | null
  status?: string | null
  open_time_us?: number | null
  open_e8?: string | null
  high_e8?: string | null
  low_e8?: string | null
  close_e8?: string | null
  volume_e8?: string | null
  price_basis?: string | null
  price_as_of_us?: number | null
}

export interface CampaignsRow {
  key: string
  symbol?: string | null
  side?: string | null
  tf?: string | null
  qty_e8?: string | null
  average_e8?: string | null
  realtime_stop_e8?: string | null
  close_stop_e8?: string | null
  realized_e16?: string | null
  fees_e16?: string | null
  funding_e16?: string | null
  package_id?: string | null
  package_version?: string | null
  recipe?: string | null
  status?: string | null
  management_reason?: string | null
  opened_at_us?: number | null
  source_ref?: string | null
  content_hash?: string | null
  ir_hash?: string | null
  registry_generation?: number | null
  card_revision?: number | null
  technical_status?: string | null
  economic_status?: string | null
  kind?: string | null
  campaign_id?: string | null
  ordinal?: number | null
  event_at_us?: number | null
  event?: string | null
  reason?: string | null
  net_e16?: string | null
  unrealized_e16?: string | null
  equity_delta_e16?: string | null
  mark_e8?: string | null
  layer_id?: string | null
  layer_kind?: string | null
  filled_qty_e8?: string | null
  filled_risk_e16?: string | null
  entry_notional_e16?: string | null
  open_basis_e16?: string | null
  entry_average_e8?: string | null
  funding_rate_e8?: string | null
  notional_e16?: string | null
  funding_basis?: string | null
  price_e8?: string | null
  stop_version?: number | null
  from_revision?: number | null
  to_revision?: number | null
  management_revision?: number | null
  target_lo_e8?: string | null
  target_hi_e8?: string | null
  target_reached?: boolean | null
  thesis_dead?: boolean | null
  thesis_risk_active?: boolean | null
  thesis_phase?: string | null
  thesis_source?: string | null
  last_proof_at_us?: number | null
  leverage?: number | null
  history_scope?: string | null
  pending_stop_e8?: string | null
  pending_stop_from_us?: number | null
  card_id?: string | null
}

export interface CapabilityRow {
  key: string
  symbol?: string | null
  capability?: string | null
  state?: string | null
  as_of_us?: number | null
  reason?: string | null
}

export interface CapitalRow {
  key: string
  symbol?: string | null
  campaign_id?: string | null
  planned_risk_e16?: string | null
  filled_risk_e16?: string | null
  realized_e16?: string | null
  fees_e16?: string | null
  funding_e16?: string | null
  status?: string | null
  kind?: string | null
  reservation_id?: string | null
  layer_id?: string | null
  layer_kind?: string | null
  outstanding_risk_e16?: string | null
  reserved_risk_e16?: string | null
  cost_spent_e16?: string | null
  cost_budget_e16?: string | null
  margin_e16?: string | null
  expected_fees_e16?: string | null
  claim_total_e16?: string | null
  equity_e16?: string | null
  net_e16?: string | null
  unrealized_e16?: string | null
  notional_e16?: string | null
  qty_e8?: string | null
  mark_e8?: string | null
  ordinal?: number | null
  source_ref?: string | null
}

export interface CardbookRow {
  key: string
  symbol?: string | null
  side?: string | null
  tf?: string | null
  variant?: string | null
  status?: string | null
  package_id?: string | null
  package_version?: string | null
  recipe?: string | null
  source_ref?: string | null
  content_hash?: string | null
  ir_hash?: string | null
  registry_generation?: number | null
  card_revision?: number | null
  technical_status?: string | null
  economic_status?: string | null
  kind?: string | null
  card_id?: string | null
  ordinal?: number | null
  stage?: string | null
  filled?: boolean | null
  anchor_kind?: string | null
  entry_e8?: string | null
  lo_e8?: string | null
  hi_e8?: string | null
  order_limit_e8?: string | null
  thesis_e8?: string | null
  emergency_e8?: string | null
  t1_e8?: string | null
  t2_e8?: string | null
  t2_kind?: string | null
  net_room_e8?: string | null
  cost_e16?: string | null
  risk_unit_e16?: string | null
  room_verdict?: string | null
  trigger_source?: string | null
  creation_source?: string | null
  ttl_deadline_us?: number | null
  created_at_us?: number | null
  revised_at_us?: number | null
  alignment?: string | null
  rank?: string | null
  t1_fraction_e8?: string | null
  runner_fraction_e8?: string | null
  size_mult_e8?: string | null
  promote_allowed?: boolean | null
  entry_allowed?: boolean | null
  review_at_us?: number | null
  review_valid_until_us?: number | null
  campaign_id?: string | null
  plan_scope?: string | null
  ttl_bars?: number | null
  reason?: string | null
}

export interface DerivsRow {
  key: string
  symbol?: string | null
  kind?: string | null
  value?: string | null
  available_at_us?: number | null
  provenance?: string | null
  status?: string | null
  reason?: string | null
  price_e8?: string | null
  qty_e8?: string | null
  value_e8?: string | null
  secondary_e8?: string | null
  rate_e8?: string | null
  percentile_e8?: string | null
  source_at_us?: number | null
  received_at_us?: number | null
  admitted_cut_us?: number | null
  source_ref?: string | null
  tf?: string | null
  ordinal?: number | null
  taker_buy_e8?: string | null
  taker_sell_e8?: string | null
  first_trade_id?: string | null
  last_trade_id?: string | null
  assessed_at_us?: number | null
  epoch_us?: number | null
  lo_e8?: string | null
  hi_e8?: string | null
  long_liq_e8?: string | null
  short_liq_e8?: string | null
  bucket_width_e8?: string | null
  intervals?: number | null
  intervals_with_oi?: number | null
  intervals_with_venue?: number | null
  total_rows?: number | null
  visible_rows?: number | null
  evidence_fed?: boolean | null
  scope?: string | null
  direction?: string | null
  complete?: boolean | null
  venues_expected?: string | null
  venues_present?: string | null
  funding_venues?: string | null
}

export interface HealthRow {
  key: string
  kind?: string | null
  state?: string | null
  value?: string | null
  reason?: string | null
  as_of_us?: number | null
  kill_epoch?: number | null
  authority_mode?: string | null
  run_key?: string | null
  decision_hash?: string | null
  registry_generation?: number | null
  technical_status?: string | null
  economic_status?: string | null
  used_bytes?: string | null
  cap_bytes?: string | null
  watermark?: string | null
  heartbeat_us?: number | null
  observed_at_us?: number | null
  zone_as_of_us?: number | null
  free_observed_at_us?: number | null
  zone_every_us?: number | null
  free_every_us?: number | null
  free_bytes?: string | null
  db_bytes?: string | null
  wal_bytes?: string | null
  wal_alarm?: boolean | null
  wal_degraded?: boolean | null
  attempts?: string | null
  busy_attempts?: string | null
  failed_attempts?: string | null
  last_attempt_us?: number | null
  last_success_us?: number | null
  failure_since_us?: number | null
  wal_busy?: boolean | null
  wal_frames?: string | null
  checkpointed_frames?: string | null
  applied_inbox_seq?: string | null
  writes?: string | null
  last_published_cut_us?: number | null
  history_scope?: string | null
  evicted_receipts?: string | null
  inbox_seq?: string | null
  nonce?: string | null
  command?: string | null
  requested_by?: string | null
  requested_at_us?: number | null
  operator_reason?: string | null
  confirmed_cut_us?: number | null
  receipt_detail?: string | null
  mode_changed?: boolean | null
  before_inbox_seq?: string | null
  cut_authority_before?: string | null
  cut_authority_after?: string | null
  cut_epoch_before?: string | null
  cut_epoch_after?: string | null
  applied_authority_mode?: string | null
  applied_kill_epoch?: string | null
  confirmed_chain_seq?: string | null
  confirmed_decision_hash?: string | null
  source_event_id?: string | null
  source_payload_hash?: string | null
  source_received_at_us?: number | null
  source_available_at_us?: number | null
  source_ingest_seq?: string | null
  tape_first_seq?: string | null
  tape_last_seq?: string | null
  tape_content_digest?: string | null
  tape_prefix_digest?: string | null
  source_ref?: string | null
  transport_seq?: string | null
  command_id?: string | null
  request_hash?: string | null
  submitted_at_us?: number | null
  expected_generation?: string | null
  expected_kill_epoch?: string | null
  activation_applied_at_us?: number | null
  activation_generation?: string | null
  activation_verdict?: string | null
  active_hash?: string | null
  before_registry_generation?: string | null
  package_id?: string | null
  package_version?: string | null
  content_hash?: string | null
  ir_hash?: string | null
  priority?: string | null
  symbols?: string | null
  scenario_tfs?: string | null
}

export interface InterpretationRow {
  key: string
  symbol?: string | null
  kind?: string | null
  statement?: string | null
  source_ref?: string | null
  status?: string | null
  reason?: string | null
  available_at_us?: number | null
  provenance?: string | null
  card_id?: string | null
  stance?: string | null
  scope?: string | null
  axis?: string | null
  series?: string | null
  event?: string | null
  risk?: string | null
  direction?: string | null
  horizon?: string | null
  policy_tone?: string | null
  model?: string | null
  prompt_version?: string | null
  input_hash?: string | null
  evidence_quote?: string | null
  affected_symbols?: string | null
  instrument_ids?: string | null
  confidence_e8?: string | null
  value_e8?: string | null
  z_e8?: string | null
  dollar_change_bp?: string | null
  rates_change_bp?: string | null
  source_at_us?: number | null
  assessed_at_us?: number | null
  generated_at_us?: number | null
  expires_at_us?: number | null
  release_at_us?: number | null
  coverage_start_us?: number | null
  coverage_end_us?: number | null
  window_start_us?: number | null
  window_end_us?: number | null
  segment?: number | null
  ordinal?: number | null
  magnitude?: number | null
  above_trend?: boolean | null
  dollar_stress?: boolean | null
  rates_stress?: boolean | null
  evidence_fed?: boolean | null
}

export interface MapRow {
  key: string
  symbol?: string | null
  tf?: string | null
  view_id?: string | null
  phase?: string | null
  lo_e8?: string | null
  hi_e8?: string | null
  source_ref?: string | null
  grade?: string | null
  blocking?: boolean | null
  relative_position?: string | null
  kind?: string | null
  direction?: string | null
  health?: string | null
  maturity?: string | null
  hazard?: string | null
  map_bias?: string | null
  map_bias_source?: string | null
  flow?: string | null
  near_major?: boolean | null
  room_up_atr_e8?: string | null
  room_down_atr_e8?: string | null
  available_at_us?: number | null
  valid_until_us?: number | null
  status?: string | null
  reason?: string | null
  top_tf?: string | null
  members_mo1?: number | null
  members_w1?: number | null
  members_d1?: number | null
  members_h4?: number | null
  members_h1?: number | null
  swing_pivots?: number | null
  period_levels?: number | null
  volume_nodes?: number | null
}

export interface OrdersRow {
  key: string
  symbol?: string | null
  campaign_id?: string | null
  side?: string | null
  qty_e8?: string | null
  limit_e8?: string | null
  state?: string | null
  reduce_only?: boolean | null
  created_at_us?: number | null
  package_id?: string | null
  package_version?: string | null
  source_ref?: string | null
  kind?: string | null
  intent_hash?: string | null
  layer_id?: string | null
  reservation_id?: string | null
  pending_cancel?: boolean | null
  consumed_fills?: number | null
  fill_price_e8?: string | null
  fee_e16?: string | null
  filled_at_us?: number | null
  late?: boolean | null
  arm?: string | null
  ordinal?: number | null
  card_id?: string | null
  grant_qty_e8?: string | null
  current_target_e8?: string | null
  booked_qty_e8?: string | null
  remaining_qty_e8?: string | null
  unfilled_qty_e8?: string | null
  original_emergency_e8?: string | null
  original_u_e8?: string | null
  current_emergency_e8?: string | null
  current_u_e8?: string | null
  original_leverage?: number | null
  execution_terms_basis?: string | null
  execution_certified_at_us?: number | null
  reason?: string | null
}

export interface ReplayRow {
  key: string
  run_key?: string | null
  state?: string | null
  steps?: number | null
  decision_hash?: string | null
  reason?: string | null
}

export interface WhynotRow {
  key: string
  symbol?: string | null
  package_id?: string | null
  recipe?: string | null
  reason?: string | null
  at_us?: number | null
  source_ref?: string | null
  kind?: string | null
  card_id?: string | null
  campaign_id?: string | null
  stage?: string | null
  ordinal?: number | null
  reference?: string | null
  truth?: string | null
  issue?: string | null
  available_at_us?: number | null
  valid_until_us?: number | null
  count?: number | null
  entry_allowed?: boolean | null
  plan_scope?: string | null
  stance?: string | null
  provenance?: string | null
  tf?: string | null
  evaluation_ref?: string | null
  candidate_ref?: string | null
  evaluation_state?: string | null
  track_id?: string | null
  view_id?: string | null
  candidate_kind?: string | null
  package_version?: string | null
  content_hash?: string | null
  ir_hash?: string | null
  registry_generation?: number | null
  package_pin?: string | null
  omitted?: number | null
  created_count?: number | null
  late?: boolean | null
  gapped?: boolean | null
  entry_e8?: string | null
  emergency_e8?: string | null
  t1_e8?: string | null
  risk_e16?: string | null
  cost_e16?: string | null
  net_room_e8?: string | null
  room_verdict?: string | null
}

export interface ReadmodelRows {
  assets: AssetsRow
  campaigns: CampaignsRow
  capability: CapabilityRow
  capital: CapitalRow
  cardbook: CardbookRow
  derivs: DerivsRow
  health: HealthRow
  interpretation: InterpretationRow
  map: MapRow
  orders: OrdersRow
  replay: ReplayRow
  whynot: WhynotRow
}

export const AXES = ["assets","campaigns","capability","capital","cardbook","derivs","health","interpretation","map","orders","replay","whynot"] as const
export type Axis = typeof AXES[number]
