# Session Result - TP/SL Data Reliability Analysis

## Priority Snapshot

- **✅ 완료/정상:** Current trade-log evidence supports 대표님의 concern: most historical results were produced before the entry-distance floor was active in runtime.
- **⚠️ 중요 문제/리스크:** The current trade dataset is weak for strategy/LLM performance evaluation because TP/SL distances were often below the later deterministic floor and many closed pairs lack usable PnL/R outcome fields.
- **확인된 한계와 개선방안:** Current data can diagnose the tight TP/SL problem, but it should not be used for promotion, policy tuning, or algorithm ranking. Phase 3 should collect fresh post-floor trades after the network/kill-switch issue is resolved; Phase 6 tuning must wait for enough post-fix paired outcomes.
- **⛔ 차단/대표님 결정 필요:** None for this read-only analysis. Runtime evidence collection remains blocked by current network/kill-switch conditions from the latest restart report.
- **➡️ 다음 단계:** Treat pre-floor performance as contaminated, then collect and label post-floor samples separately once `all_block` is resolved.

1. Work goal:
   - Analyze whether historical trade data is reliable when many TP/SL levels were likely too tight.

2. Files inspected:
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/results/session_20260526_0416_entry_distance_floor.md`
   - `pipeline/results/session_20260526_1025_runtime_restart_verification.md`
   - `data/trade_log.json`
   - `data/ai_native_entry_params.jsonl`
   - `data/ai_native_actions.jsonl`
   - `scripts/llm_entry_param_analytics.py`
   - `scripts/llm_tp_sl_outcome_analytics.py`

3. Files changed:
   - `pipeline/results/session_20260526_1100_tp_sl_data_reliability.md`

4. Analysis summary:
   - Trade log has 131 records forming 55 closed entry/exit pairs.
   - All 55 entries have SL/TP fields.
   - Post-entry-distance-floor runtime entries: 0.
   - Therefore the current performance dataset is effectively pre-floor runtime evidence.
   - Later deterministic floor target is approximately:
     - SL minimum distance: 0.20%
     - TP1 minimum distance: 0.30%
     - TP2 minimum distance: 0.45%
   - Historical distance distribution:
     - Median SL distance: 0.2577%
     - Median TP1 distance: 0.2517%
     - Median TP2 distance: 0.4646%
   - Tightness counts:
     - SL below 0.20%: 22/55
     - TP1 below 0.30%: 36/55
     - TP2 below 0.45%: 26/55
     - SL/TP1/TP2 all below floor: 22/55
   - Outcome completeness:
     - 55 closed pairs exist.
     - Only 28 pairs have usable `pnl_pct` and `r_multiple`.
     - `full_close`: 38 total, 27 with usable outcome.
     - `partial_close`: 5 total, 0 with usable outcome.
     - `orphan_auto_close`: 12 total, 1 with usable outcome.
   - Cost/tightness distortion:
     - 7/28 usable outcomes have negative `pnl_pct` but positive `r_multiple`, meaning favorable price movement was still net negative after costs or logging formula differences.
     - This is a direct warning that tight TP/SL distances make net performance and R metrics unstable.

5. Bucketed outcome read:
   - `all_tight`: 22 pairs, 12 usable outcomes, 0 wins, avg PnL -0.0875%, avg R +0.0792.
   - `partial_tight`: 14 pairs, 6 usable outcomes, 0 wins, avg PnL -0.1109%, avg R -0.1136.
   - `floor_ok`: 19 pairs, 10 usable outcomes, 2 wins, avg PnL -0.1735%, avg R -0.2465.
   - This does not prove wider floors are worse; sample sizes are small, data is mixed across regimes/engines, and all rows are still pre-floor runtime. It only shows that the current dataset is not clean enough for ranking.

6. Signal-level read:
   - `Scalp3m`: 23 closed pairs, median SL distance 0.2055%, all-tight ratio 47.8%, win rate 0.0% on usable outcomes.
   - `Scalp1m`: 8 closed pairs, median SL distance 0.0393%, all-tight ratio 87.5%, win rate 0.0% on usable outcomes.
   - `TrendPullback`: 10 closed pairs, median SL distance 0.4670%, all-tight ratio 0.0%, win rate 10.0% on usable outcomes.
   - The strongest reliability warning is around scalp-style entries, especially `Scalp1m`.

7. AI Native / LLM evidence read:
   - `llm_entry_param_analytics.py --json --max-rows 5`:
     - 810 decisions.
     - 629 `applied=true`.
     - 656 parsed/available responses.
     - 154 `llm_unavailable`.
     - Only 1 matched closed outcome.
     - 628 applied rows remain unmatched to new/add-on entries.
   - This means the entry-parameter journal is mostly useful for latency/schema/apply-rate diagnostics, not outcome scoring yet.
   - `llm_tp_sl_outcome_analytics.py --json --max-rows 5`:
     - 27 management actions analyzed.
     - 24 closed matches.
     - 3 unmatched.
     - Issues empty.
   - Management-action evidence is more attributable than entry-parameter evidence, but still mixed with pre-floor trade behavior.

8. Tests and commands run:
   - `python3 scripts/session_bootstrap.py` - PASS.
   - `python3 scripts/task_packet.py --goal "Analyze whether historical trade data is reliable given tight TP/SL distances" --paths data/trade_log.json data/ai_native_entry_params.jsonl data/ai_native_actions.jsonl scripts/llm_entry_param_analytics.py scripts/llm_tp_sl_outcome_analytics.py pipeline/improvements/PHASE_STATUS.md` - PASS.
   - `python3 scripts/crypto_ledger_audit.py --json` - PASS; 131 total trade records, 0 open positions, all issue counts 0.
   - `python3 scripts/llm_tp_sl_outcome_analytics.py --json --max-rows 5` - PASS; issues empty.
   - `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` - PASS; issues empty.
   - Custom read-only trade-log analysis - PASS.

9. Risk/safety checks:
   - No runtime process was started, stopped, or restarted.
   - No `.env`, broker adapter, endpoint, risk gate, kill switch, order path, or credential was changed.
   - No Binance network/API call was required for this analysis.
   - Mainnet/live execution remains blocked.

10. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - Current historical data should be classified as diagnostic pre-floor evidence, not promotion evidence.
   - Entry-distance floor still needs post-restart, post-kill-switch-reset runtime entry evidence.

11. Ideas found:
   - Add a read-only data-quality label to future analytics: `pre_floor`, `post_floor`, `tight_all`, `partial_tight`, `floor_ok`, and `outcome_complete`.
   - Consider excluding `partial_close`, `orphan_auto_close`, and PnL/R sign-mismatch rows from any future performance ranking unless a separate reconciliation pass validates them.

12. Applied now:
   - Completed read-only reliability classification and saved this result.

13. Deferred to phase:
   - Phase 3: collect fresh post-floor `binance_virtual` entry samples after the current network/kill-switch issue is resolved.
   - Phase 3: verify `[ENTRY-FLOOR]` logs and trade-log SL/TP distances on the next new entry.
   - Phase 6: do not tune policy, thresholds, or LLM TP/SL weights from this pre-floor mixed dataset.

14. Blocked items requiring 대표님 decision:
   - None for analysis.
   - Any controlled kill-switch reset or runtime evidence collection remains a separate explicit approval decision.
