# Session 결과 — IMP-351 아키텍처 정리 (대형 파일 분할, 점진) (2026-06-04)

- Date: 2026-06-04 KST
- Mode: behavior-preserving 리팩터 (코드 이동만, 로직 변경 0). 주인님 명시 승인 하 진행(CLAUDE.md 0-C 예외).
- Goal: 비대 파일(bot.py 4518 등) 분할로 파일 크기↓ + import 경계 명료화. 계획서 `/Users/ljm/.claude/plans/velvety-swinging-moler.md`.

## 설계 (Codex gpt-structure 감사 후 확정)

- 5 phase, **안전→위험 순**: Phase 1 bot_state → 2 dashboard → 3 trade_logger → 4 bot handlers → 5 binance_virtual(최고위험·마지막).
- **재export shim**: 이동 후 원본에서 `from new import X` → 기존 import/attribute 보존.
- **⛔ shim 함정(Codex S1)**: monkeypatch 대상·함수내 global lookup은 shim이 보존 못 함 → 이동 전 monkeypatch 맵 작성, patch 표적 심볼은 원본 유지/테스트 갱신.
- **보류(별 pass)**: 메가함수 내부 분해(`_run_scan_once_impl` 1100줄·`_monitor_loop`·broker stateful·main) — 안전 불변식 밀집·통합커버리지 의존 → 고위험.

## Preflight 완료

- monkeypatch 맵: `bot._state`(객체 attribute patch — identity 보존되면 안전), `bot._scan_execution_lock`/`_run_scan_once_impl`(이동 안 함), dashboard `_MARK_PRICE_CACHE`/`urlopen`(유지), `trade_logger._load`/`_LOG_PATH`(유지), `binance_virtual.time.sleep`(Phase 5 테스트 갱신).
- `global _state` 재할당 없음, 외부 모듈의 bot global import 없음 확인.

## Phase 1 — bot_state.py ✅ 완료·검증

- 신규 `bot_state.py`(94줄): `BotState` dataclass + `_state` 싱글톤 + `_state_lock`·`_scan_execution_lock` + 공유캐시(`_last_snapshots`·`_entry_param_decision_ts_*` +락) + accessor(`_remember/_consume_entry_param_decision`). engine.time_utils만 의존(no cycle).
- `bot.py`: 위 정의 제거 → `from bot_state import (...)` 재export. 미사용 `from dataclasses import dataclass, field` 제거. bot.py **4518→4458**.
- **검증**: `bot._state is bot_state._state`=True, 락 identity 동일, BotState/accessor 재export 확인. 성공기준 5 테스트(imp349·track_a/b·price_authority·valuation) PASS → 전체 **3370 passed/0 failed**. **봇 재시작 부팅 정상**(PID 15090, 0 에러, execute=True).
- 위험: 낮음(싱글톤 identity 보존, 행동변경 0).

## Phase 2~5 — 대기 (집중 후속)

- 2 dashboard(표시전용, 저위험), 3 trade_logger(저위험), 4 bot handlers/routers(중위험·최대 LOC감소), 5 binance_virtual(최고위험).
- 각 phase: 이동+재export → 전체 회귀 3370 유지 → (bot 변경시) 재시작 부팅 → Codex 구조감사 게이트.
- **권고**: 각 phase는 컨텍스트 가벼운 집중 세션에서 1개씩(리팩터 오류 위험 최소화 = "나중에 오류 안 나게"). 계획서에 phase별 상세·patch 주의 심볼 명시됨.

## 롤백

- 파일 분할(git 미사용): 역병합 = 신규 모듈 내용을 원본에 되돌리고 import 제거. behavior-preserving라 회귀 게이트가 안전망.

## Phase 영향

- 7-Q observability/유지보수 토대. 런타임 행동 무변경(플래그 없음). bot_state.py 가 향후 bot.py 분할(Phase 4)의 키스톤.
