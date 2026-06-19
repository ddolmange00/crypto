# Session Result - Phase Roadmap Rebuild

## Work goal

Rebuild the remaining Phase roadmap from the actual `/Users/ljm/CRYPTO_PROJECT`
hierarchy instead of only renumbering the old mixed `Phase 2C` / `Registry Phase
8/9` labels.

## Changed files

- `pipeline/improvements/PHASE_STATUS.md`: replaced the old mixed-number board with the v2 Phase roadmap and current work queue.
- `pipeline/improvements/PHASE_FILE_INDEX.md`: updated the authority order, current v2 phases, and legacy label mapping.
- `pipeline/improvements/README.md`: updated the improvements folder's current execution order to v2.
- `AGENTS.md`: clarified that remaining-phase answers must use the v2 board and legacy labels must be mapped.
- `README.md`: removed stale `--mode` and virtual execution examples that no longer match `main.py`.
- `bot.py`: removed stale `--mode paper` docstring example; `bot.py` is Binance virtual/testnet pinned.
- `config/settings.py`: corrected the settings docstring so it reflects `load_settings()` defaulting to `binance_virtual`.

## Summary

Created a clean Phase v2 sequence:

- Phase 0: runtime safety and testnet baseline - DONE.
- Phase 1: entry signal, tier, risk, and logging foundation - DONE.
- Phase 2: policy evidence and tier quality - ACTIVE.
- Phase 3: LLM dynamic position manager operationalization - PARTIAL.
- Phase 4: backtest/shadow fidelity and validation pipeline - PARTIAL.
- Phase 5: execution hardening and exchange-native protection - PARTIAL.
- Phase 6: data-driven self-evolution and policy tuning - BLOCKED.
- Phase 7: cleanup, API adoption, and deferred infrastructure - DEFERRED.

The immediate next task is now unambiguous: Phase 2-C, major-alt per-symbol
quality logger.

## Tests run and result

- Command: `python3 -m py_compile bot.py config/settings.py`
- Result: passed.
- Command: `python3 -m pytest tests/test_p0_1_testnet_first_policy.py tests/test_main_cli.py -q`
- Result: passed, 7 tests.
- Command: `rg -n "Phase 2C|Registry Phase 8|Registry Phase 9|Phase 9 Entry|Phase 8 Hook|--mode paper|--mode binance_virtual|--paper-execute|--binance-virtual-execute|Paper is the default|default paper" ...`
- Result: only intentional legacy-mapping references remain; stale CLI examples and stale settings docstring text were removed.

## Remaining concerns

- Phase 3 is only partial: the LLM position hook exists, but same/opposite signal score cache is not connected from `bot.py`.
- Phase 4 is only partial: backtest queue and nightly consumer exist, but actual subprocess execution/result parsing is still stubbed.
- Phase 5 is only partial: Binance virtual execution and reconciliation exist, but exchange-native STOP/TP protective order sync is not implemented.
- Phase 6 remains blocked until usable paired trade data exists and Phase 4/5 validation is complete.

## Checks before next task

- Start with `pipeline/improvements/PHASE_STATUS.md`.
- For Phase 2-C inspect `engine/learn/review/trade_logger.py`, `bot.py`, `engine/execute/execution/position_monitor.py`, and `engine/decide/signal/tier_classifier.py`.
- Do not mark Phase 2-C complete without persisted logger schema tests for `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, and `BNBUSDT`.
- Keep Binance mainnet/live blocked and stock-side files out of scope.

## Phase impact

- Phase affected: all remaining phases.
- Status change: old mixed labels superseded by v2 roadmap.
- Evidence: inspected project hierarchy, key execution/LLM/backtest/tier modules, current tests, and saved Phase 2-A/2-B session results.

## Ideas found

- Add a Phase 3 TP/SL outcome analytics item so LLM SL/TP changes can be measured against later MFE/MAE and realized outcome.
- Add a Phase 5 exchange-native protective order sync item because local SL/TP mutation alone is not enough for robust testnet operation.
- Add a doc cleanup guard because stale CLI examples were still present after `main.py` and `bot.py` became `binance_virtual` pinned.

## Applied now

- Rebuilt the active Phase board into v2.
- Imported old labels into an explicit legacy mapping table.
- Removed stale `--mode paper` / old execution examples from startup docs.
- Corrected the settings docstring about runtime default mode.

## Deferred to phase

- Deferred idea: LLM same/opposite signal score cache.
- Target Phase: Phase 3-A.
- Reason for deferral: requires runtime hook work beyond roadmap cleanup.

- Deferred idea: simulator `alt_gate` integration.
- Target Phase: Phase 4-A.
- Reason for deferral: changes backtest semantics and needs targeted tests.

- Deferred idea: exchange-native STOP/TP protective order sync.
- Target Phase: Phase 5-A.
- Reason for deferral: requires Binance virtual order-type design and reconciliation tests.

## Notes for PHASE_STATUS.md update

- Active Phase is Phase 2 - Policy evidence and tier quality.
- Immediate next task is Phase 2-C - major-alt per-symbol quality logger.
- Legacy labels must not be used directly; map through `Legacy Phase Mapping`.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
