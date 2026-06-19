# Session Result - 2026-05-28 10:49 KST - Scalp Gate Relaxation

**Priority Snapshot**

- **완료/정상**: 단타 진입 빈도 회복을 위해 BTC/major/small scalp entry floor와 micro hard-block 기준을 완화했고, `binance_virtual` 봇을 재시작해 새 설정을 로드했다.
- **중요 문제/리스크**: 최종 리스크 엔진, kill switch, duplicate guard, exchange precision/notional checks, Binance mainnet block은 변경하지 않았다. 완화는 후보 통과율을 높이는 변경이며 수익성 개선은 이후 체결/성과 데이터로 검증해야 한다.
- **차단/대표님 결정 필요**: 없음.
- **다음 단계**: 30-60분 런타임에서 `[alt_gate]`, `[micro_gate]`, filled/not-filled, rejected reason 비율을 다시 집계하고, 실제 진입 증가와 손실률 변화를 같이 확인한다.

1. Work goal:
   - 단타 기능이 지나치게 보수적으로 동작해 신규 진입 수가 급감한 문제를 완화한다.
   - 리스크/킬스위치/중복/거래소 제약은 우회하지 않는다.

2. Changed files:
   - `engine/decide/signal/tiered_micro_scorer.py`
   - `config/profiles/tier_thresholds.yaml`
   - `.env`
   - `tests/test_tiered_micro_scorer.py`
   - `tests/test_tier_policy_resolver.py`
   - `pipeline/results/session_20260528_1049_scalp_gate_relaxation.md`

3. Summary:
   - BTC/major micro hard-block을 약한 역방향에도 즉시 차단하던 구조에서 강한 역방향만 차단하도록 완화했다.
     - BTC OBI hard-block default: effective `0.60`.
     - Major OBI hard-block default: effective `0.60`.
     - Major TFI confirmation default: `0.45`.
     - Env override keys added: `CRYPTO_MICRO_HARD_BLOCK_BTC_OBI`, `CRYPTO_MICRO_HARD_BLOCK_MAJOR_OBI`, `CRYPTO_MICRO_HARD_BLOCK_MAJOR_TFI`.
   - Scalp grade floor 완화:
     - BTC on `50 -> 48`, neutral `55 -> 50`.
     - Major on `52 -> 50`, neutral `58 -> 52`.
     - Small on `60 -> 55`, neutral `65 -> 58`.
   - Runtime small-alt RVOL floor 완화:
     - `CRYPTO_SMALL_ALT_VOL_MIN_RVOL=1.5 -> 1.2`.
     - `CRYPTO_PHASE_2D_MIN_RVOL=1.2` 추가.
   - Bot restart:
     - 기존 PID 23705 종료 과정에서 SIGTERM 미응답 후 SIGKILL 정리.
     - 새 PID 24992 시작, `binance_virtual`, execute=True, 단일 프로세스.
   - Post-restart short observation:
     - Boot audit OK.
     - Ledger audit issue 0.
     - Small-alt log now shows `min 1.20x`, proving runtime loaded the relaxed RVOL floor.
     - ETH passed through to `[AINC-ENTRY] applied`; DOGE/LINK/ADA remained blocked because current RVOL was only 0.12-0.20x.

4. Tests run and result:
   - `python3 -m py_compile engine/decide/signal/tiered_micro_scorer.py engine/infra/policy/tier_policy_resolver.py bot.py tests/test_tiered_micro_scorer.py tests/test_tier_policy_resolver.py tests/test_phase_2d_small_alt_hard_gate.py`
     - PASS
   - `python3 -m pytest tests/test_tiered_micro_scorer.py tests/test_tier_policy_resolver.py tests/test_phase_2d_small_alt_hard_gate.py -q`
     - PASS, 60 passed
   - `python3 scripts/safety_invariant_check.py --paths engine/decide/signal/tiered_micro_scorer.py config/profiles/tier_thresholds.yaml .env tests/test_tiered_micro_scorer.py tests/test_tier_policy_resolver.py`
     - PASS
   - `python3 scripts/crypto_ledger_audit.py --json`
     - PASS, total_trades=155, open_positions=0, all issue counts 0
   - `python3 scripts/phase_3r_validate.py --json`
     - verdict=`partial`
     - single process true, PID 24992, post-patch process true, ledger clean true, readiness controls ready true
     - entry/secured-BE/TRAIL evidence not yet seen because restart was fresh and no new filled entry cycle had occurred

5. Checks before next task:
   - Re-check logs after enough scans:
     - `rg -n "\\[alt_gate\\]|\\[micro_gate\\]|not filled|execute failed|FILLED|rejected" /tmp/cryptobot.out reports/binance_virtual_orders.jsonl`
   - If rejects increase, inspect margin/quantity/precision before further threshold loosening.
   - Do not lower RVOL below 1.2 without evidence; current 0.12-0.20x small-alt RVOL is too thin for meaningful scalping.

6. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - This improves Phase 3 evidence collection opportunity by raising candidate throughput.
   - No Phase completion was claimed.

7. Ideas found:
   - Add a read-only gate-rate report that compares candidate count, gate block count, filled count, and rejected count per hour after threshold changes.

8. Applied now:
   - Scalp entry thresholds relaxed.
   - Micro hard-block thresholds relaxed with env override knobs.
   - Runtime RVOL floor relaxed and loaded by restart.
   - Regression and safety checks passed.

9. Deferred to phase:
   - Phase 7-Q / observability: hourly gate-rate report.
   - Phase 3/4: evaluate actual win rate and net-R impact after enough post-change trades.

10. Blocked items requiring 대표님 decision:
   - None.

