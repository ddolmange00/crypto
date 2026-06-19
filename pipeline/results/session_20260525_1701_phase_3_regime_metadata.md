# Phase 3 Regime Metadata Standardization

1. Work goal:
Continue Phase 3 by standardizing regime-change metadata so future AI Native
TP/SL actions can be attributed not only by action type, but also by the market
regime and regime shift present when the action was chosen.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `engine/learn/ai_native/schemas.py`
- `engine/learn/ai_native/scenario_analyzer.py`
- `engine/learn/ai_native/context_builder.py`
- `engine/learn/ai_native/orchestrator.py`
- `engine/learn/ai_native/action_executor.py`
- `scripts/llm_tp_sl_outcome_analytics.py`
- `tests/test_imp201_scenario_analyzer.py`
- `tests/test_imp200_schemas.py`
- `tests/test_imp203_llm_reviewer.py`
- `tests/test_imp203_action_executor.py`
- `tests/test_imp208_orchestrator.py`
- `tests/test_llm_tp_sl_outcome_analytics.py`

3. Files changed:
- `engine/learn/ai_native/schemas.py`
- `engine/learn/ai_native/scenario_analyzer.py`
- `engine/learn/ai_native/context_builder.py`
- `engine/learn/ai_native/orchestrator.py`
- `engine/learn/ai_native/action_executor.py`
- `scripts/llm_tp_sl_outcome_analytics.py`
- `tests/test_imp201_scenario_analyzer.py`
- `tests/test_imp200_schemas.py`
- `tests/test_imp203_llm_reviewer.py`
- `tests/test_imp203_action_executor.py`
- `tests/test_imp208_orchestrator.py`
- `tests/test_llm_tp_sl_outcome_analytics.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260525_1701_phase_3_regime_metadata.md`

4. Summary of implementation:
Added standardized regime metadata to `MarketContext` and optional action
`context_meta` to `LLMReviewResponse`.

`scenario_analyzer` now normalizes optional LLM `regime_metadata` fields into
this structure:

- `current`
- `previous`
- `changed`
- `change_type`
- `confidence`
- `source`
- `scenario`
- `scenario_confidence`

When the LLM omits regime metadata, the analyzer derives a conservative regime
from the scenario label. `context_builder` includes the metadata in the LLM
prompt. `orchestrator` attaches deterministic context metadata to each
LLMReviewResponse before execution, and `ActionExecutor` writes that metadata to
the action journal under `context_meta`.

`llm_tp_sl_outcome_analytics.py` now groups action outcomes by both action and
regime. Existing historical journal rows without `context_meta` safely fall
back to `regime=unknown`.

5. Tests run:
- `python3 -m py_compile engine/learn/ai_native/schemas.py engine/learn/ai_native/scenario_analyzer.py engine/learn/ai_native/context_builder.py engine/learn/ai_native/orchestrator.py engine/learn/ai_native/action_executor.py scripts/llm_tp_sl_outcome_analytics.py tests/test_imp201_scenario_analyzer.py tests/test_imp200_schemas.py tests/test_imp203_llm_reviewer.py tests/test_imp203_action_executor.py tests/test_imp208_orchestrator.py tests/test_llm_tp_sl_outcome_analytics.py`
- `python3 -m pytest tests/test_imp201_scenario_analyzer.py tests/test_imp200_schemas.py tests/test_imp203_llm_reviewer.py tests/test_imp203_action_executor.py tests/test_imp208_orchestrator.py tests/test_llm_tp_sl_outcome_analytics.py -q`
- `python3 scripts/llm_tp_sl_outcome_analytics.py --json --max-rows 5`
- `python3 scripts/ai_native_shadow_readiness.py --json`
- `python3 scripts/safety_invariant_check.py --paths engine/learn/ai_native/schemas.py engine/learn/ai_native/scenario_analyzer.py engine/learn/ai_native/context_builder.py engine/learn/ai_native/orchestrator.py engine/learn/ai_native/action_executor.py scripts/llm_tp_sl_outcome_analytics.py tests/test_imp201_scenario_analyzer.py tests/test_imp200_schemas.py tests/test_imp203_llm_reviewer.py tests/test_imp203_action_executor.py tests/test_imp208_orchestrator.py tests/test_llm_tp_sl_outcome_analytics.py pipeline/improvements/PHASE_STATUS.md`
- `python3 scripts/prompt_drift_audit.py`

6. Exact test results:
- `py_compile`: passed
- `pytest`: passed, 148 selected tests
- `llm_tp_sl_outcome_analytics.py --json --max-rows 5`: passed; current
  historical rows are grouped as `TIGHTEN_SL|unknown` and
  `TRAIL_LOOSE|unknown` because they predate `context_meta`.
- `ai_native_shadow_readiness.py --json`: passed; active evidence mode is
  `binance_virtual_applied`, controls/runtime prerequisites are ready, and the
  current management-action evidence is 13/30 applied testnet records. Phase 3
  evidence floor is not met yet.
- `safety_invariant_check`: `PASS`
- `prompt_drift_audit`: `PASS`

7. Risk/safety checks:
- No `.env`, credential, endpoint, broker submit behavior, risk gate, duplicate
  guard, kill switch, or live/mainnet path changed.
- Action execution authority is unchanged. The change only carries deterministic
  context metadata into prompts, journal records, and read-only analytics.
- Historical journal compatibility was verified against current local
  `data/ai_native_actions.jsonl`.

8. Checks before next task:
- Re-run `python3 scripts/ai_native_shadow_readiness.py --json` before judging
  Phase 3 evidence because the current record count can change while the
  `binance_virtual` runtime is active.
- Verify new action journal rows include `context_meta.regime_metadata` before
  using regime-grouped analytics for conclusions.
- Use `python3 scripts/llm_tp_sl_outcome_analytics.py --json` after more
  `binance_virtual_applied` management-action rows accumulate.

9. Phase impact:
Phase 3 remains ACTIVE/PARTIAL. Regime-change metadata standardization is now
implemented and tested. The remaining Phase 3 gate is enough fresh management
action evidence and outcome history.

10. Ideas found:
None.

11. Applied now:
- Standardized `MarketContext.regime_metadata`.
- Added `LLMReviewResponse.context_meta` and journal propagation.
- Added regime grouping to TP/SL outcome analytics.
- Updated Phase board wording so regime metadata is no longer listed as a
  missing Phase 3 item.

12. Deferred items and target Phase:
- Phase 3: collect at least 30 management-action evidence records in the active
  evidence mode and enough close outcomes to review by action and regime.
- Phase 3: review whether the scenario prompt needs stricter `regime_metadata`
  required-key enforcement after local model JSON validity is measured.

13. Blocked items requiring 대표님 decision:
- None for this implementation.

14. Roles used:
- Researcher: local pass inspected Phase board, scenario analyzer, context
  builder, orchestrator, ActionExecutor, and existing tests.
- Coder: local implementation updated schema, prompt context, journal metadata,
  analytics grouping, and tests.
- Execution/Safety Reviewer: local pass verified the change carries metadata
  only and does not alter order/risk execution authority.
- QA: local targeted tests, py_compile, safety invariant, prompt drift, and
  current-log analytics smoke check.
- Documentation Curator: local Phase board and session-result update.
