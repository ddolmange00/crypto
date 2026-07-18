---
type: task
status: active
updated: 2026-07-18
component: 00_app, 01_observe
tags: [crypto, flow_v3, stage3, slice32, I-2, scan-pipeline, dispatch-brief]
---

# 슬라이스 브리프 — I-2: ScanPipeline 조립 (프로덕션 call-site 신설)

> 실측 SSOT = researcher I-2 계약 맵(태스크 로그). lead 판정: ScanReport 신설·situation_hint=spec.family 재사용·ScenarioStore/watch 루프=I-3·I-4 이관·deadline 수정.

## 구현 (의존 전부 실존 — A-목록 + 판정)
1. **klines fetch 메서드**(`observe/sources/binance_rest.py` 가산): `KLINES_PATH` GET(symbol·interval·limit) → `klines_to_candles` — 등급화·429/418 CooldownRequired 발화는 소스 소유(기존 필드 메서드 패턴). TF별 limit 다이얼(H1=264 — L2 요구 하한·M15/M5/M3/H4 = 무기 최대 요구+여유, manifest 실측으로 산정 주석).
2. **snapshot call-site**(신규 — `observe/` 또는 `app/` 배치 판단): 심볼 1개에 대해 ①klines 5 TF fetch→변환 ②필드 producer 6종 호출(mark/funding/OI/LSR/taker/topLSR+파생 divergence 쌍) ③**O5 `classify_market_conditions` 호출 — 배선 계약 3건 엄수**(입력=watermark-절단 H1만·고정 길이 창(264)·funding=fraction. conditions.py docstring "Wiring contract" 절이 SSOT) ④builder `FieldRequirement` 튜플 구성 + **WEAPON_OWNED_FRESHNESS_FIELDS assert**(binance_rest.py:81-93 의무 — 5필드 required 등록 금지 가드) ⑤`build_symbol_snapshot`(captured_at/monotonic 단일 시계·tick당 1 watermark).
3. **ScanPipelinePort concrete**(`app/` 신설): snapshot→`build_level_book(LevelConfig)`→`StrategyEvaluator(assembly.detectors)` per active spec(`situation_hint=spec.family` — lead 판정: 신규 필드 금지)→CANDIDATE만 `materialize_scenario(assembly.blueprint_registry)`. 산출 = **ScanReport**(frozen dataclass 신설 — 심볼별 snapshot 상태·opinion/abstain 수·materialized/DEFER/REJECT 카운트·disqualifier 상위·에러 문자열. `run_scan -> Any`를 ScanReport로 좁힘). **시나리오 적재(store)는 하지 않음** — ScenarioStore/watch 루프 배선=I-3·I-4 이관(mutation 단일경로·X9와 결합 — 주석 명시).
4. **스케줄러 부품**: 심볼 순차/bounded 동시 + `CooldownRetryPolicy` 소비 sleep 루프(+2콜 예산 주석 — 1000req/5min 내) + 동기 transport의 asyncio 브리지(`run_in_executor` — run_scan이 async이므로). 한 심볼 실패 격리(전체 tick 생존).
5. **TickContext deadline 수정**(`app/runtime.py:87-89`): `deadline_monotonic=started`(즉시 만료 버그) → `started + scan_timeout` — timeout·interval을 `NUMERIC_TUNING_KEYS` 확장(app.scan_interval_seconds·app.scan_timeout_seconds — O5 다이얼 패턴·bounds).
6. 네트워크 실호출 테스트 금지 — fake transport(RecordingTransport 패턴) end-to-end: fake 응답→snapshot→opinion→materialize→ScanReport 전 경로 1회 통과 테스트(전략 1개 발화 픽스처).

## 경계·안전
- 실발주·서명 0(read-only GET — transport allowlist가 강제). execute/risk 로직 무접촉(run_scan은 materialize까지 — EntryIntent/06/07 경로는 I-3). 기존 무기·organ·producer 로직 무변경(가산·조립만).
- V2 무접촉. env 토글 신설 0.

## TDD·완료
RED: WEAPON_OWNED assert(5필드 등록 시 raise)·O5 배선 계약(미절단 캔들 전달 시 O5 가드 raise 전파)·ScanReport 카운트 정합·심볼 실패 격리·deadline 수정·fake end-to-end. 완료 = pytest tests/auto_trade EXIT 0·compileall·safety(risk/execute/infra). git commit 금지. 0-A STOP = 계약 표현 불가·판정 모순 시.
