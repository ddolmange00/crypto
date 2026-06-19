## Work goal

대표님 지시: 기능을 더 추가하기 전에 기존 env 토글이 알고리즘/주문/리스크 경로를 분산시키는지 정리한다. 이번 slice 는 cleanup plan Task 3 으로, `.env` 의 `CRYPTO_*` key 를 값 없이 key 이름 기준으로 분류하고 permanent method toggle 후보를 식별한다.

## Scope and privacy

- `.env` 값은 보고서에 기록하지 않았다.
- 추출 대상은 key 이름과 코드 consumer 경로뿐이다.
- `.env` 값 변경, credential 변경, runtime restart, broker/order/risk 코드 변경은 하지 않았다.

## Commands and evidence

- `.env` `CRYPTO_*` key count:
  - `awk -F= '/^CRYPTO_[A-Z0-9_]+[[:space:]]*=/{gsub(/[[:space:]]/,"",$1); print $1}' .env | sort -u | wc -l`
  - Result: 170.
- Code/source `CRYPTO_*` key-name count:
  - `rg -o "CRYPTO_[A-Z0-9_]+" bot.py engine config scripts tests -g '*.py' -g '*.yaml' -g '*.yml' -g '*.json' | sed 's/^.*:CRYPTO_/CRYPTO_/' | sort -u | wc -l`
  - Result: 887 unique key-like names in inspected source/comment/test scope.
- `.env` keys not found by name in inspected code/source:
  - `comm -23 <(.env key list) <(source key list)`
  - Result: none.
- `.env` keys found by name in inspected code/source:
  - Result: 170.
- Method-toggle search:
  - `.env` key-only search: 117 keys matched `(MODE|ENABLED|GATE|BROKER|EXECUTE|ORDER|RISK)`.
  - Source search: `rg -n "CRYPTO_.*(MODE|ENABLED|GATE|BROKER|EXECUTE|ORDER|RISK)" bot.py engine config scripts -g '*.py'`
  - Result: 646 source/comment/test lines.

## Primary category inventory

The categories below are primary intent buckets. Some keys span multiple concerns; those are handled again in the serious-toggle table.

### Runtime Mode / Venue / Data Feed - 18

- `CRYPTO_BG_RECONCILE_ENABLED`
- `CRYPTO_BG_RECONCILE_INTERVAL_SEC`
- `CRYPTO_BROKER`
- `CRYPTO_LOW_TF_CANDLES_ENABLED`
- `CRYPTO_MTF_ALLOWED_SYMBOLS`
- `CRYPTO_NEWS_FEED_ENABLED`
- `CRYPTO_NEWS_FEED_LIMIT`
- `CRYPTO_NEWS_FEED_TTL_SEC`
- `CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC`
- `CRYPTO_NEWS_REFRESH_MIN_IMPACT`
- `CRYPTO_PRICE_AUTHORITY`
- `CRYPTO_REGIME_CACHE_TTL_SEC`
- `CRYPTO_REGIME_OFF_PRESET`
- `CRYPTO_SCAN_ERROR_THRESHOLD`
- `CRYPTO_TRADING_MODE`
- `CRYPTO_UNIVERSE_TIER`
- `CRYPTO_USER_STREAM_ENABLED`
- `CRYPTO_WS_SCALP_ENABLED`

Disposition: keep, but `CRYPTO_TRADING_MODE`, `CRYPTO_BROKER`, and `CRYPTO_PRICE_AUTHORITY` need explicit runtime-policy documentation because they are not ordinary feature toggles.

### Safety / Risk / Execution Policy - 57

- `CRYPTO_ADOPTION_ENABLED`
- `CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE`
- `CRYPTO_BREAKEVEN_BUFFER_R`
- `CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED`
- `CRYPTO_BREAKEVEN_FEE_BUFFER_MULT`
- `CRYPTO_BREAKEVEN_R_ENABLED`
- `CRYPTO_BREAKEVEN_R_MULTIPLE`
- `CRYPTO_CORRELATION_GUARD_ENABLED`
- `CRYPTO_D8_DYNAMIC_LIMITS_ENABLED`
- `CRYPTO_DRAWDOWN_DAMPER_ENABLED`
- `CRYPTO_DUPLICATE_GUARD_ENABLED`
- `CRYPTO_EVENT_GATE_ENABLED`
- `CRYPTO_EVENT_POST_BUFFER_H`
- `CRYPTO_EVENT_PRE_BUFFER_H`
- `CRYPTO_EVENT_REDUCE_ENABLED`
- `CRYPTO_EVENT_REDUCE_MINUTES_BEFORE`
- `CRYPTO_EVENT_REDUCE_MIN_IMPACT`
- `CRYPTO_EVENT_REDUCE_PCT`
- `CRYPTO_EVENT_SIZE_MULT`
- `CRYPTO_EVENT_VOL_WINDOW_H`
- `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS`
- `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED`
- `CRYPTO_EXIT_VOL_CHANDELIER_MODE`
- `CRYPTO_EXIT_VOL_MAXHOLD_MODE`
- `CRYPTO_EXIT_VOL_PARTIAL_MODE`
- `CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED`
- `CRYPTO_GATE_MODE`
- `CRYPTO_KELLY_ENABLED`
- `CRYPTO_LADDER_ENTRY_ENABLED`
- `CRYPTO_MAX_LOSS_R_CAP`
- `CRYPTO_MAX_PORTFOLIO_HEAT`
- `CRYPTO_ORPHAN_AUTO_CLOSE`
- `CRYPTO_POLICY_SHADOW_BLOCKED_ENABLED`
- `CRYPTO_PROMOTION_FLOOR_MIN_R`
- `CRYPTO_PROMOTION_REQUIRE_TREND_FLIP`
- `CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED`
- `CRYPTO_PULLBACK_QUEUE_ENABLED`
- `CRYPTO_REGIME_ENGINE_GATE_MODE`
- `CRYPTO_REVERSAL_ENTRY_GATE_CONFIRMED_ONLY`
- `CRYPTO_REVERSAL_ENTRY_GATE_MIN_CONF`
- `CRYPTO_REVERSE_EXIT_ENABLED`
- `CRYPTO_REVERSE_EXIT_MIN_SCORE`
- `CRYPTO_REVERSE_EXIT_PCT`
- `CRYPTO_SCALP_PROMOTION_GUARD_MODE`
- `CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED`
- `CRYPTO_SMALL_ALT_VOL_GATE_ENABLED`
- `CRYPTO_SMALL_ALT_VOL_MIN_RVOL`
- `CRYPTO_SR_ENTRY_GATE_MIN_STRENGTH`
- `CRYPTO_SR_ENTRY_GATE_PROXIMITY_PCT`
- `CRYPTO_TB_EXTEND_ON_PROOF`
- `CRYPTO_TB_FILL_GRACE_ENABLED`
- `CRYPTO_TB_FILL_GRACE_MIN`
- `CRYPTO_TB_PER_ENGINE_ENABLED`
- `CRYPTO_TB_PROOF_R`
- `CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED`
- `CRYPTO_VOL_OF_VOL_FREEZE_MODE`
- `CRYPTO_VOL_TARGET_SIZING_MODE`

Disposition: keep for rollback/effect separation, but do not treat these as strategy toggles. They should be documented as policy/risk controls with owner modules and activation evidence.

### Strategy Opinion / Signal Inclusion - 58

- `CRYPTO_ADX_TIER_FILTER_ENABLED`
- `CRYPTO_AINC_GEMINI_MODEL_SCENARIO`
- `CRYPTO_AINC_MODEL_SCENARIO`
- `CRYPTO_AINC_PROVIDER_SCENARIO`
- `CRYPTO_ALMA_STOCH_ENABLED`
- `CRYPTO_BASIS_EXTREME_FADE_ENABLED`
- `CRYPTO_BASIS_WIRING_ENABLED`
- `CRYPTO_CHART_ASC_TRIANGLE_ENABLED`
- `CRYPTO_CHART_BEAR_FLAG_ENABLED`
- `CRYPTO_CHART_BULL_FLAG_ENABLED`
- `CRYPTO_CHART_CUP_HANDLE_ENABLED`
- `CRYPTO_CHART_DESC_TRIANGLE_ENABLED`
- `CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED`
- `CRYPTO_CHART_DOUBLE_TOP_ENABLED`
- `CRYPTO_CHART_FALLING_WEDGE_ENABLED`
- `CRYPTO_CHART_HNS_ENABLED`
- `CRYPTO_CHART_INV_HNS_ENABLED`
- `CRYPTO_CHART_RANGE_BREAKOUT_ENABLED`
- `CRYPTO_CHART_RISING_WEDGE_ENABLED`
- `CRYPTO_CHART_SYM_TRIANGLE_ENABLED`
- `CRYPTO_CONFLUENCE_BOOST_MODE`
- `CRYPTO_CROWDED_SQUEEZE_ENABLED`
- `CRYPTO_DONCHIAN_VOLUME_ENABLED`
- `CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED`
- `CRYPTO_EQS_OBSERVE_ENABLED`
- `CRYPTO_FEAR_GREED_ENABLED`
- `CRYPTO_HTF_SWING_FAILURE_ENABLED`
- `CRYPTO_KELTNER_RSI_ENABLED`
- `CRYPTO_LIQUIDITY_GAP_ENABLED`
- `CRYPTO_LIQ_TRAP_OBSERVE_ENABLED`
- `CRYPTO_LONG_SHORT_RATIO_ENABLED`
- `CRYPTO_LSR_FLAT_FUNDING_ENABLED`
- `CRYPTO_MICROSTRUCTURE_ENABLED`
- `CRYPTO_MSS_OBSERVE_ENABLED`
- `CRYPTO_MTF_MIN_CONFLUENCE`
- `CRYPTO_MTF_SWING_ENABLED`
- `CRYPTO_MULTI_TF_ENABLED`
- `CRYPTO_NAKED_POC_ENABLED`
- `CRYPTO_PERSONA_MTF_BLEND_ENABLED`
- `CRYPTO_PERSONA_MTF_BLEND_FACTOR`
- `CRYPTO_PERSONA_PRESERVE_MIN_SCORE`
- `CRYPTO_PERSONA_PRESERVE_SWING_ENABLED`
- `CRYPTO_PERSONA_ROUTER_ENABLED`
- `CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED`
- `CRYPTO_REGIME_SWITCHING_ENABLED`
- `CRYPTO_RSI_TIER_FILTER_ENABLED`
- `CRYPTO_RS_ENABLED`
- `CRYPTO_RS_LOOKBACK_BARS`
- `CRYPTO_RVOL_TOD_ENABLED`
- `CRYPTO_SCENARIO_COORD_OBSERVE`
- `CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED`
- `CRYPTO_SEQ_ENABLED`
- `CRYPTO_SESSION_DYNAMIC_ENABLED`
- `CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED`
- `CRYPTO_VOL_STATE_ENABLED`
- `CRYPTO_VWAP_BAND_REVERSION_ENABLED`
- `CRYPTO_VWAP_SCORE_ENABLED`
- `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED`

Disposition: optional engine flags are now better handled by `_CRYPTO_OPTIONAL_ENGINE_SPECS`. The remaining signal/feature flags should be promoted into the fixed strategy-opinion contract, not allowed to create alternate order paths.

### Observe / Shadow / Learning - 6

- `CRYPTO_AINC_REVIEW_MODE`
- `CRYPTO_AINC_SC_N_SAMPLES`
- `CRYPTO_AINC_SC_TEMPERATURE`
- `CRYPTO_MFE_PATH_OBSERVER_ENABLED`
- `CRYPTO_MFE_PATH_THROTTLE_SEC`
- `CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED`

Disposition: keep as observe/shadow/learning controls. Promotion to enforcement must remain tied to phase evidence and sample floors.

### Diagnostics / Timing / Refresh - 8

- `CRYPTO_AINC_ENTRY_PARAMS_COOLDOWN_SEC`
- `CRYPTO_AINC_NEWS_CONTEXT_ENABLED`
- `CRYPTO_AINC_NEWS_LIMIT`
- `CRYPTO_AINC_OLLAMA_KEEP_ALIVE`
- `CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC`
- `CRYPTO_AINC_TIMEOUT_SEC`
- `CRYPTO_LLM_TIMEOUT_SEC`
- `CRYPTO_NEWS_FORCE_REFRESH_MODE`

Disposition: keep as operational/diagnostic configuration.

### LLM / Provider / AI-Native Config - 17

- `CRYPTO_AINC_ASYNC_LLM_ENABLED`
- `CRYPTO_AINC_DRY_RUN`
- `CRYPTO_AINC_GEMINI_MODEL_POSITION_MANAGER`
- `CRYPTO_AINC_GEMINI_MODEL_REALTIME_A`
- `CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED`
- `CRYPTO_AINC_MODEL_POSITION_MANAGER`
- `CRYPTO_AINC_MODEL_REALTIME_A`
- `CRYPTO_AINC_MODEL_REALTIME_B`
- `CRYPTO_AINC_MODEL_UNIVERSE`
- `CRYPTO_AINC_POSITION_MGR_HOOK`
- `CRYPTO_AINC_PROVIDER_POSITION_MANAGER`
- `CRYPTO_AINC_PROVIDER_REALTIME_A`
- `CRYPTO_LLM_ENABLED`
- `CRYPTO_LLM_ENTRY_PC_ENABLED`
- `CRYPTO_LLM_EXIT_SANITY_ENABLED`
- `CRYPTO_LLM_MODEL`
- `CRYPTO_LLM_OLLAMA_URL`

Disposition: keep. These are provider/AI controls, but any hook that can affect position management must stay downstream of fixed risk/execution gates.

### Other Runtime Behavior Params - 6

- `CRYPTO_AI_NATIVE_ENABLED`
- `CRYPTO_DYNAMIC_SLIPPAGE_ENABLED`
- `CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED`
- `CRYPTO_GRADE_SIZING_ENABLED`
- `CRYPTO_PHASE_2D_MIN_RVOL`
- `CRYPTO_PHASE_2D_MIN_RVOL_SHORT`

Disposition: split these in the next cleanup pass. `CRYPTO_DYNAMIC_SLIPPAGE_ENABLED`, `CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED`, and `CRYPTO_GRADE_SIZING_ENABLED` are execution/risk policy toggles, not strategy-opinion toggles.

## Serious toggle dispositions

| Key | Evidence | Risk | Disposition |
|---|---|---|---|
| `CRYPTO_TRADING_MODE` | `config/trading_modes.py` states one env var drives many downstream vars; `bot.py` logs it. | High architecture influence: mode can inject risk caps, safety toggles, edge toggles, sizing, adoption/persona/addon settings. | Keep, but treat as runtime policy profile, not feature toggle. Next cleanup should create/point to a mode-policy registry document and tests that enumerate downstream vars. |
| `CRYPTO_GATE_MODE` | `engine/execute/execution/gate_policy.py` switches legacy vs data_gen and can classify blocked fee/SEQ/alt cases as execute/shadow/drop. | High behavior influence: can change testnet execution eligibility. | Keep only as gate-policy mode with explicit allowed values and validation. Do not add more gate modes via scattered env flags. |
| `CRYPTO_BROKER` | `bot.py`, `crypto_ledger_audit.py`, dashboard venue helpers, and ledger venue helpers read it. | Venue/runtime boundary. Wrong value can affect paper vs binance_virtual state interpretation. | Keep as required runtime boundary. Do not merge into strategy toggles. |
| `CRYPTO_PRICE_AUTHORITY` | `bot.py` reads and may set `mainnet_public` for paper. | Price-source boundary. | Keep with venue docs; not a cleanup deletion candidate. |
| `CRYPTO_ORPHAN_AUTO_CLOSE` | `engine/learn/review/orphan_closer.py` says this alone is advisory; apply/confirm gates are required for actual close. | Potential ledger mutation if companion apply/confirm gates are introduced. | Keep guarded. Do not auto-enable companion apply/confirm without explicit approval. |
| `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED` | `engine/execute/execution/binance_virtual.py` owns exchange-native disaster stop setting. | Execution safety guard. | Keep. This is safety rollback/control, not strategy. |
| `CRYPTO_DUPLICATE_GUARD_ENABLED` | `engine/risk/risk/duplicate_position_guard.py` can disable duplicate position guard. | S0/S1 if accidentally disabled in active runtime. | Keep but flag as non-negotiable safety rail; any change requires explicit safety review. |
| `CRYPTO_CORRELATION_GUARD_ENABLED` | `engine/risk/risk/correlation_guard.py` can disable correlation guard. | Portfolio concentration risk. | Keep but classify as risk rail, not strategy. |
| `CRYPTO_KELLY_ENABLED` | `engine/risk/risk/kelly_sizing.py` falls back when disabled. | Sizing behavior changes. | Keep as risk/sizing policy; next cleanup should document sample-floor/activation evidence. |
| `CRYPTO_VOL_TARGET_SIZING_MODE` | `engine/risk/risk/vol_target_sizing.py` supports off/observe/enforce; enforce is downside-only unless separate size-up flag. | Sizing behavior changes; WS path coverage gap is documented in code. | Keep as observe/enforce policy. Do not merge with strategy-opinion flags. |
| `CRYPTO_D8_DYNAMIC_LIMITS_ENABLED` | `engine/risk/risk/regime_limits.py` dynamic limits are tighten-only by default. | Portfolio limits behavior. | Keep as risk policy with observe/enforce evidence. |
| `CRYPTO_EVENT_GATE_ENABLED` / `CRYPTO_EVENT_REDUCE_ENABLED` | `engine/execute/execution/executor.py` and `engine/risk/risk/event_position_reducer.py` consume event gate/reducer controls. | Risk and position management behavior. | Keep as event-risk controls. |
| `CRYPTO_REVERSE_EXIT_ENABLED` | `bot.py` and `engine/execute/execution/reverse_exit.py` use it; trading mode profiles also set it. | Exit behavior changes. | Keep but centralize under exit-policy registry or docs; not a strategy inclusion flag. |
| `CRYPTO_LADDER_ENTRY_ENABLED` | `engine/execute/execution/ladder_plan.py` says plan generation only; separate execute flag is default-off in code. | Can become order-topology risk if execute path is enabled later. | Keep default gated; next cleanup should track plan vs execute as separate lifecycle. |
| `CRYPTO_GRADE_SIZING_ENABLED` | `config/trading_modes.py` and `engine/execute/execution/grade_sizing.py` consume it. | Sizing behavior changes. | Keep as sizing policy; centralize with other risk multipliers. |
| `CRYPTO_DYNAMIC_SLIPPAGE_ENABLED` | `engine/execute/execution/slippage_model.py` says explicit toggle enables dynamic slippage. | Execution price modeling behavior. | Keep as execution policy. |
| `CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED` | `engine/execute/execution/dynamic_tp_reanchor.py` says explicit toggle enables TP2 re-anchor. | Exit target behavior. | Keep as manage/exit policy. |

## Root-cause finding

No `.env` `CRYPTO_*` key is currently an obvious orphan in the inspected scope. The root problem is not "too many unused keys"; it is that env keys encode several different architectural meanings:

- runtime boundary: broker, venue, price authority
- non-negotiable safety rail: duplicate/correlation/kill/exchange stop
- observe/enforce experiment: regime, vol target, scenario, evolution
- strategy-opinion inclusion: optional engines and signal producers
- execution/manage policy: reverse exit, ladder, grade sizing, slippage, TP re-anchor
- provider/diagnostics: LLM, news, dashboard, timeout

This confirms 대표님's concern: if all of these are treated as simple ON/OFF feature toggles, future agents will keep creating parallel methods instead of strengthening one fixed `Observe -> Scenario -> Thesis -> RiskGate -> Execution -> Manage -> Learning` chain.

## Recommended next cleanup target

Task 4 should not start by splitting arbitrary large files. First create a small policy metadata registry for serious env keys:

- `runtime_boundary`: `CRYPTO_BROKER`, `CRYPTO_PRICE_AUTHORITY`, `CRYPTO_TRADING_MODE`
- `risk_rail`: duplicate/correlation/event/exchange/disaster/kill-style controls
- `observe_enforce_policy`: gate mode, D8, vol target, regime, scenario, self-evolution
- `strategy_opinion_inclusion`: optional engine flags already represented by `_CRYPTO_OPTIONAL_ENGINE_SPECS`
- `manage_policy`: reverse exit, ladder, grade sizing, dynamic slippage, TP2 re-anchor

Acceptance test for that next slice: every serious env key above has an owner module, category, allowed values where applicable, and safety disposition. Strategy flags must remain opinion inclusion only and must not create broker/order/risk alternate paths.

## Phase impact

- Phase affected: R7 cleanup / observability / governance.
- Status change: none.
- Runtime behavior changed: no.

## Rollback

This was read-only inventory plus a result document and plan update. Rollback is to remove this result file and revert the Task 3 checkbox update in `docs/superpowers/plans/2026-06-16-system-cleanup.md`. No runtime, `.env`, broker, risk, or order state was changed.
