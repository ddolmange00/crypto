---
type: session_result
status: done
date: 2026-07-16
tags: [crypto, entry, own-level, zone-funnel-removed]
---

# Session — zone_scenario 강제귀속 폐기 → own-level 유일 진입

## Priority Snapshot

- **✅ 완료:** 라이브 enqueue 가 `build_ownlevel_scenario` 만 사용 (zone funnel 분기 삭제)
- **✅ fire 라벨:** `engine_name` = 원엔진 (구 ZoneScenario 학습 격리 폐기)
- **코드 가드:** risk/kill/mainnet 경로 무변경 — 큐·확증·executor 게이트 유지
- **S0:** 없음

## Why

대표님: zone 하나로 전략 좌표를 계속 삼키는 구조를 지우라.

## Changed files

| 파일 | 내용 |
|---|---|
| `trade/strategy/scenario/pipeline.py` | `maybe_enqueue`: signal 필수 + own-level only; `CRYPTO_OWNLEVEL_ENTRY_ENABLED` dual path 삭제 |
| `trade/strategy/scenario/zone_scenario.py` | `build_ownlevel_scenario` docstring = 라이브 유일 빌더 |
| `trade/strategy/scenario/fire.py` | engine_name=원엔진; sl_basis own_level/structural; reason 문구 |
| `trade/strategy/engine_profile.py` | 주석 정합 |
| `trade/entry/executor.py` · `duplicate_position_guard.py` | 레거시 ZoneScenario + ScenarioFire leg2 허용 |
| tests | ownlevel enqueue pin · fire/strategy_opinion/r3 갱신 |

## Not deleted (의도)

- `build_zone_scenario` 함수/파일: **observe·백테·유닛 테스트** 잔존. 라이브 enqueue 는 호출 0.
- scenario **queue/watcher/confirm** 유지 (도면 대기·확증·coid 멱등). 제거 대상은 “zone S/R 강제 좌표 재작성”뿐.

## Tests

```
pytest tests/test_ownlevel_enqueue_default.py tests/test_ownlevel_scenario.py \
  tests/test_scenario_fire.py tests/test_scenario_strategy_opinion_a_d1.py \
  tests/test_paper_resting_persistence.py::test_r3... tests/test_scenario_pipeline.py
→ PASS
```

## Ops note

- 봇 **재시작** 후 신규 enqueue 부터 own-level. 디스크에 남은 구 zone 큐 레코드는 소진까지 레거시 fire 가능.
- 체결 로그 `note` 가 `ZoneScenario` 대신 **TrendPullback 등 원엔진명**으로 보임.

## Deferred

- `build_zone_scenario` 본체 dead-code 축소 / observe-only 격리
- 대시보드: 활성 매매 심볼 집중 관찰 보드
- per-engine 구조 SL 품질 (k×ATR 엔진 개선)
