# Session Result — P1 market_context cycle cleanup

- owner intent: execute P1 from `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md` in-place, behavior-preserving, without changing order/risk/runtime policy.
- researched: `project_brain/CHARTER.md`, `project_brain/MISSION.md`, `project_brain/AUTHORITY.md`, `project_brain/state/STATUS.md`, latest journal, `project_brain/engine/LOOP.md`, `project_brain/engine/POLICY.md`, `project_brain/engine/APPROVAL.md`, `pipeline/SESSION_EXECUTION_FLOW.md`, `pipeline/improvements/PHASE_STATUS.md`, target architecture map, target modules, and import consumers.
- preflight: `python3 scripts/aibrain_validate_state.py` PASS; `python3 scripts/aibrain_manifest.py --verify` PASS; no pre-existing `project_brain/state/locks/project.lock`.
- RED: `python3 -m pytest tests/test_market_context_contract.py -q` failed because `engine.observe.market_context` did not exist and `analysis` imported target contracts from `engine.decide.signal`.
- changed: added neutral `engine/observe/market_context/{tier.py,micro_score.py,sector.py}` and legacy wrappers at `engine/decide/signal/tier_classifier.py`, `engine/decide/signal/tiered_micro_scorer.py`, `engine/decide/signal/alt_specific/sector_map.py`.
- changed: updated `engine/observe/analysis/confluence.py` and `engine/observe/analysis/relative_strength.py` to import market-context contracts directly.
- changed: added neutral `engine/decide/grade/seq_thresholds.py`; updated `engine/decide/signal/seq_quality.py` and `engine/observe/analysis/entry_quality_score.py` to share the same SEQ RR threshold constants without `analysis -> signal` import.
- verified: `python3 -m pytest tests/test_market_context_contract.py tests/test_tiered_micro_scorer.py tests/test_relative_strength.py tests/test_alt_score.py tests/test_entry_quality_score.py tests/test_seq_quality.py -q` PASS.
- verified: `rg -n "from engine\\.signal\\.(tier_classifier|tiered_micro_scorer|seq_quality|alt_specific\\.sector_map)|import engine\\.signal\\.(tier_classifier|tiered_micro_scorer|seq_quality|alt_specific\\.sector_map)" engine/observe/analysis -g '*.py'` returned no matches.
- verified: `python3 -m py_compile engine/observe/market_context/__init__.py engine/observe/market_context/tier.py engine/observe/market_context/micro_score.py engine/observe/market_context/sector.py engine/decide/grade/__init__.py engine/decide/grade/seq_thresholds.py engine/decide/signal/tier_classifier.py engine/decide/signal/tiered_micro_scorer.py engine/decide/signal/alt_specific/sector_map.py engine/decide/signal/seq_quality.py engine/observe/analysis/confluence.py engine/observe/analysis/relative_strength.py engine/observe/analysis/entry_quality_score.py` PASS.
- verified: `python3 -m pytest tests/test_ws_gate_observe.py tests/test_zone_aux_gates.py tests/test_tier_entry_filter.py tests/test_engine_profile.py tests/test_thesis_builder.py tests/test_zone_scenario.py -q` PASS.
- verified: `python3 -c 'import bot, main'` PASS.
- verified: `python3 scripts/safety_invariant_check.py --paths ...` PASS.
- verified: `python3 -m pytest tests/ -q` exit 0.
- safety: no `.env`, broker, risk engine, order path, kill switch, or mainnet/live execution changes.
- rollback: revert this P1 diff; legacy wrappers mean callers can temporarily keep `engine.decide.signal.*` imports while `analysis` can be switched back if needed.
- phase impact: P1 in the architecture map is complete; P2 remains next.
