---
type: task
status: active
updated: 2026-07-18
component: 00_app, 04_scenario, 05_entry, 10_infra
tags: [crypto, flow_v3, stage3, slice34, I-3b, scenario-store, watch-loop, dispatch-brief]
---

# 슬라이스 브리프 — I-3b: ScenarioStore + watch 루프 (scan→영속→watch_leg 배선)

> 근거 = I-3 researcher 계약 맵(태스크 로그·세션결과 slice33). 전 요소 기존 패턴 재사용 — 신규 발명 0.

## 구현
1. **ScenarioStore(sqlite)**: `infra/`에 신설(effect_store 패턴 미러 — BEGIN IMMEDIATE·CAS rowcount==1). 스키마: scenarios(candidate 직렬화·created_at·expires_at·status) + scenario_legs((scenario_id, leg_id) **UNIQUE**·**revision CAS**(`P07:213-215` 계약 — reduce_leg의 +1 단조와 정합)·LegRuntime 직렬화 — `seen_event_ids` FrozenSet 직렬화(무한증가 주의: TTL 만료 시 행 삭제로 상한)). TTL reaper = `reap_expired_reservations`(`effect_store.py:678-728`) 패턴.
2. **scan→store write**: `app/scan.py`의 materialized candidate 카운트-후-폐기 지점(:239 부근)에서 store.write(candidate) — 중복 삽입=UNIQUE 충돌 시 기존 유지(replay-safe). ScanReport에 stored 카운트.
3. **watch 루프**: `app/`에 watch tick 함수(CadencedLoop/LoopPolicy 재사용 — 총 배선은 I-4, 여기선 tick 함수+단위 조립): store 조회(active·미만료)→**watch_leg 호출 시 freshness 3종(now/monotonic_now/mark_freshness_policy) 주입 의무**(I-3a 이관 — 미주입 경로 금지, FreshnessPolicy는 observe 기존 정책 재사용)→결과 반영: NOOP/DEFER=무변경, EVENT=reduce_leg→CAS write(충돌=재조회 skip — at-least-once 안전), INTENT=**방출 목록으로 반환까지**(prepare 호출은 I-3c — 경계 주석). 만료=reaper.
4. 재무장 cap release: 현 상태기에 ARMED 재진입 없음(researcher 확인) — 도입 금지, 주석으로 I-3c+ 이관.

## 안전·경계
mutation/주문/risk 경로 무접촉(INTENT 방출까지 — read+store만). env 토글 0. watch 루프 cadence 다이얼 = NUMERIC_TUNING_KEYS 패턴(app.watch_interval_seconds).

## TDD·완료
RED: UNIQUE 충돌 replay-safe·revision CAS(경합 시 rowcount 0→skip)·TTL reaper·freshness 3종 주입 강제(미주입 raise 경로 테스트)·EVENT 반영→재조회 일관·INTENT 방출·seen_event_ids 왕복 직렬화. 완료 = pytest tests/auto_trade EXIT 0·compileall·safety(risk/execute/infra). git commit 금지. 0-A STOP = ScenarioCandidate 직렬화가 frozen 계약을 보존 못 할 때.
