# Session 2026-05-26 12:08 KST - IMP-118 BreakEven Fee/Slippage-Aware Secured Offset

## Priority Snapshot

- **✅ 완료/정상**: IMP-118 (BE fee/slippage-aware secured offset) 코드 완료, default OFF. 41 IMP-061 suite + 127 회귀 + safety + prompt drift + ledger audit 모두 PASS.
- **⚠️ 중요 문제/리스크**: 없음. 현재 운영 봇(PID 72840)에는 미적용 — `CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=0` 기본값 + 재시작 권한 미요청.
- **⛔ 차단/대표님 결정 필요**: 활성화 토글(`.env` 또는 환경변수)과 PID 72840 재시작은 대표님 명시 승인이 필요한 영역.
- **➡️ 다음 단계**: P0-2 (multi-TF ATR blend), P0-4 (TRAIL action consumer), P0-5 (_pyramid_add merge_addon_entry 통합) 중 선택.

---

1. Work goal:
주인님이 지적한 "BE가 수수료 생각 안 한 본절로스로 걸리고 한 틱에 계속 본절로스 걸린다"는 현상을 자연스럽게(하드코딩 없이 변동성·수수료·노이즈 인지) 해결한다. 5단계 IMP 표준 프로세스로 진행하되 default OFF로 안전 도입한다.

2. Files inspected:
- `engine/execute/execution/breakeven_r.py` (line 92 — `position.stop_loss = position.entry_price` 수수료 미고려 본절 이동)
- `engine/execute/execution/persona_classifier.py` (페르소나 4분기, SCALP_REVERT TP1<SL 구조 확인)
- `engine/infra/backtest/simulator.py:358-359, 372-373` (동일 BE 결함 시뮬레이터에도 존재)
- `engine/risk/risk/tp_policy.py` (move_to_be_at_tp1=True 거의 모든 페르소나 기본값)
- `config/settings.py:80-81, 206-209, 336-337` (fee_rate / slippage_bps SSOT + validate + env load)
- `tests/test_imp061_breakeven_r.py` (기존 20 단위테스트)
- `scripts/llm_entry_param_analytics.py:218-348` (matching 알고리즘 진단 — P0-3 별도 결론)
- `data/ai_native_entry_params.jsonl` (810 records, side/entry_price 필드 누락 확인)

3. Files changed:
- `engine/execute/execution/breakeven_r.py` — `compute_be_offset`, `fee_aware_enabled` 신규 함수 + `apply_breakeven_r` 분기 수정
- `tests/test_imp061_breakeven_r.py` — IMP-BE-AWARE 섹션 21 신규 단위테스트 추가
- `pipeline/improvements/REGISTRY.md` — IMP-118 항목 등록 (IMP-061 다음 라인)
- `pipeline/results/session_20260526_1208_imp118_be_fee_aware.md` (본 파일)
- `pipeline/improvements/PHASE_STATUS.md` (Imported Session Results 한 줄 추가 예정)

4. Implementation summary:
- IMP-061 OFF면 IMP-118 호출 자체가 없으므로 영향 0.
- IMP-061 ON & IMP-118 OFF (default) → offset=0 fallback → 기존 정확 entry BE 동작 보존.
- IMP-061 ON & IMP-118 ON → `apply_breakeven_r`가 `compute_be_offset()`로 offset 산출:
  - fee_offset = (2·fee_rate + 2·slippage_pct) · entry · CRYPTO_BREAKEVEN_FEE_BUFFER_MULT
  - r_offset = CRYPTO_BREAKEVEN_BUFFER_R · initial_risk_dist
  - 최종 offset = max(fee_offset, r_offset)
  - LONG: SL = entry + offset (익절 방향) / SHORT: SL = entry − offset
- 모든 env (`CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED`, `CRYPTO_BREAKEVEN_BUFFER_R`, `CRYPTO_BREAKEVEN_FEE_BUFFER_MULT`)는 default OFF 또는 보수값.
- backtest simulator.py BE 동일 결함은 본 IMP에서 변경하지 않음 (별도 follow-up — runtime/backtest 일관성 회복은 default ON 결정 후 동시 작업 권장).

5. Tests run and exact results:
- `python3 -m pytest tests/test_imp061_breakeven_r.py -v` — **41 PASS** (기존 20 + 신규 21).
- `python3 -m pytest tests/test_imp061_breakeven_r.py tests/test_position_monitor.py tests/test_executor.py tests/test_imp087_persona_router.py tests/test_imp101_position_adoption.py tests/test_imp088_pyramiding.py tests/test_executor_exit_integration.py -q` — **127 PASS** (회귀 0).
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/breakeven_r.py tests/test_imp061_breakeven_r.py` — **PASS**.
- `python3 scripts/prompt_drift_audit.py` — **PASS**.
- `python3 scripts/crypto_ledger_audit.py --json` — **open_positions=0, all issues=0**.
- Smoke 실증 (real BTC/ETH 가격대):
  - BTC: entry=77000 / SL=76800 (risk_dist=200) → fee_offset 77 > r_offset 40 → SL=77077.
  - ETH SHORT: entry=2000 / SL=2050 (risk_dist=50) → r_offset 10 > fee_offset 2 → SL=1990.
  - 두 케이스 모두 자연스러운 동작 (짧은 SL = 수수료 dominate, 긴 SL = R buffer dominate).

6. Risk/safety checks:
- `.env`, credential, API key, endpoint URL, broker adapter, live/mainnet flag, risk-gate bypass, kill-switch behavior, order-endpoint policy 모두 미변경.
- Binance mainnet 영구 차단 정책 유지.
- Default OFF 도입으로 활성화는 명시적 env 토글 필요.
- IMP-061 (BE-R) OFF 시 본 IMP 영향 0 — 독립 토글.
- 현재 운영 PID 72840에 미반영 (재시작 권한 미요청).
- 회귀 0 (모든 기존 IMP-061 동작 보존).

7. Checks before next task:
- 만약 활성화 결정 시: `.env` 추가 → `CRYPTO_BREAKEVEN_R_ENABLED=1` (IMP-061 dependency) + `CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=1` → PID 72840 재시작 → 다음 5건 BE-trigger 거래의 SL 값이 entry±offset인지 trade_log로 검증.
- backtest simulator (engine/infra/backtest/simulator.py:358-359, 372-373)의 동일 결함은 별도 follow-up — runtime/backtest 일관성 위해 default ON 결정 전후로 묶어서 적용 권장.
- 권장 검증 기준: 다음 10건 BE-trigger 거래의 평균 R-multiple ≥ +0.05R (한틱 본절로스 사라짐 증거).

8. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL. 본 IMP는 BE 안전성/자연성 강화이며 LLM evidence 누적과는 독립.
- Phase 4 PARTIAL — backtest simulator 동일 결함 follow-up 시 영향.
- Phase 5 PARTIAL — 영향 없음.
- 신규 IMP-118 등록 (REGISTRY 기존 IMP-061 옆).

9. Ideas found:
- 별도 P0 항목 후보: P0-2 (multi-TF ATR blend in persona_classifier.classify_persona), P0-4 (TRAIL_LOOSE/TIGHT action consumer wiring in chandelier_stop or advisory 격하), P0-5 (`_pyramid_add()` merge_addon_entry 통합), P0-3 분리 (entry_params journal에 linked_trade_id schema 추가).

10. Applied now:
- IMP-118 코드 구현 + 21 단위테스트 + REGISTRY 등록.
- 회귀 / safety / prompt drift / ledger audit 전수 통과.
- 5단계 IMP 표준 프로세스 (1·2·3·4·5) 모두 완료 (백테스트 검증은 default OFF 안전성 우선으로 paper 모니터링 단계로 이연).

11. Deferred to phase:
- Phase 4: backtest simulator.py BE 동일 결함 적용 (runtime/backtest 일관성).
- Phase 3: 다음 P0 (multi-TF ATR blend / TRAIL wiring / pyramid add-on 통합 / entry_params schema).
- Phase 6: 활성화 후 30~50 페어 누적으로 R-multiple 평균 개선 측정.

12. Blocked items requiring 대표님 decision:
- 활성화 토글 (`CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=1`)과 PID 72840 재시작 시점은 대표님 승인 영역.

13. Roles/agents used:
- Lead/Researcher: P0-3 진단 (entry_params schema 한계 확인) → IMP-118로 우선순위 재배치.
- Lead/Coder: breakeven_r.py 보강 + 단위테스트 작성.
- Lead/QA: 회귀 127건 + safety + prompt drift + ledger 전수 검증.
- Lead/Documentation: REGISTRY 등록 + 본 세션 결과 저장.
