# Session 결과 — IMP-349 시그널 엔진 풀 캐싱 + scan 직렬화 락 (2026-06-04)

- Date: 2026-06-04 KST
- Mode: 실코드 수정 (signal infra, blast radius 큼 → Codex 설계+구현 2라운드 검증)
- Goal: 최초 진단 P1/S2 — `_run_scan_once` 가 매 scan 엔진 풀 재생성 → stateful 엔진 state 리셋 버그.

## 근본 원인 (confirmed live, 0-A)

- `bot.py::_run_scan_once()` 가 매 scan(~15s) **전체 엔진 리스트(base 18 + optional)를 새 인스턴스로 재생성**.
- `HTFSwingFailureEngine._last_4h_ts`(같은 4h 직전봉 재발화 방지 쿨다운)가 **매 scan 리셋 → live 무력화**.
  포지션이 같은 4h 봉 내 청산되면 duplicate_position_guard 도 안 막아 **같은 셋업 재진입(체인 누적)** 위험.
- 부수: "Optional engines enabled" + "Preset 적용" 로그가 매 scan 출력 → **689× 스팸**.
- AlBrooks(`second_entry_engine`)는 이미 `_state` 싱글톤으로 state 보존(선례) — 다른 stateful 엔진만 누락.

## 변경 (`bot.py`, flag `CRYPTO_SIGNAL_ENGINE_POOL_REUSE` default ON)

1. `BotState.signal_engine_pool`(풀 1회 빌드 캐시) + `last_preset_log_sig`(로그 dedup) 필드.
2. `_scan_execution_lock` + `_signal_engine_pool_reuse_enabled()`.
3. `_run_scan_once_impl`(기존 본문): 엔진 풀을 `_build_signal_engine_pool()` 클로저로 빌드, reuse ON 시 `_state.signal_engine_pool` 에 1회 캐시(`_state_lock` 하)·재사용 → HTF 쿨다운 등 state 보존(AlBrooks 패턴). "enabled" 로그는 빌드 1회만. preset 로그는 시그니처 변경 시에만(스팸 차단).
4. `_run_scan_once(*, try_lock=False)` 래퍼: `_scan_execution_lock` 직렬화 — 데몬=blocking, 수동 /scan=try_lock(busy 시 skip, Telegram 메인스레드 블로킹 방지). try/finally 무조건 release.
5. `handle_scan`→`try_lock=True`, `_scan_loop`→blocking.

## 검증

- 신규 `tests/test_imp349_engine_pool_reuse.py` 5(플래그 파싱·wrapper delegate·try_lock skip·blocking wait) + `test_htf_swing_failure_signal` HTF same-instance 쿨다운 1 + source-string 테스트 2건 갱신(`_run_scan_once`→`_run_scan_once_impl`).
- 전체 `pytest tests/ -q` → **3364 passed, 0 failed**. `safety_invariant_check` PASS. py_compile OK.

## Codex 검증 (xhigh, thread 019e91ee)

- 설계 리뷰: full pool cache + scan lock + BotState 명시 필드 endorse. stateful 완전성(스캔 풀의 cross-scan state=HTF 뿐; AlBrooks 별도 캐시; Tier1/Regime 별 트랙)·reverse risk(stale market cache 없음, env 파라미터는 빌드시 고정→재시작 필요 문서화)·AlBrooks 식별자 의존 없음·preset 선택 stateless 확인. S0/S1=0.
- 구현 확인: deadlock 없음(`_build_signal_engine_pool` 이 `_state_lock` 재진입 안 함), 순차 락(중첩 없음), wrapper release 정확. **accepted S0/S1 잔존 NO**.
- S2(수용): env 엔진 파라미터/optional 멤버십이 프로세스 생존 동안 고정(재시작 필요) → 문서화. S3: source-string 테스트 갱신 완료.

## 활성화 / 롤백

- default ON(버그 수정). 롤백 `.env CRYPTO_SIGNAL_ENGINE_POOL_REUSE=0`(매 scan 재생성=기존 동작).
- ⚠️ ON 상태에서 `.env` 엔진 파라미터 변경은 **재시작** 필요(엔진 __init__ 고정). 
- ⚠️ **봇 재시작 필요**(현 PID 8695 pre-IMP-349). 재시작 후 관측: "Optional engines enabled"/"Preset 적용" 로그가 **scan마다 반복되지 않고 1회/변경시만** 출력되면 풀 캐싱 정상.

## Phase 영향

- signal 위생(엔진 state 정합) 토대 강화 — 학습(IMP-347 net-R cohort)에 들어가는 시그널 품질 정합에도 기여.
- 최초 진단(session_20260604_0811_system_hierarchy_evaluation 후속)의 P1/S2 항목 해소.
