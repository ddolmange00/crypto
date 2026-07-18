---
type: session_result
date: 2026-07-18
slice: stage3-34 (I-3b)
component: 00_app, 04_scenario, 10_infra
tags: [crypto, flow_v3, stage3, I-3b, scenario-store, watch-loop]
---

# Stage 3 슬라이스 34 — I-3b: ScenarioStore(sqlite) + watch tick

## [원인/목표]
I-3 조립 갭 7곳 중 ①scan→영속 ②영속→watch 배선. scan은 materialized candidate를 카운트 후 폐기하던 상태.

## [수정 내용]
- `infra/scenario_store.py` 신설: SqliteScenarioStore(effect_store 패턴 — BEGIN IMMEDIATE·rowcount==1 CAS·TTL reaper) + frozen 계약 코덱(byte-round-trip). (scenario_id, leg_id) UNIQUE·revision CAS(+1 단조 reduce_leg 정합).
- `app/watch.py` 신설: `run_scenario_watch_tick` — store 조회→watch_leg(**freshness 3종 required 강제** — I-3a 이관 이행)→EVENT=reduce_leg→CAS(충돌=skip at-least-once)→INTENT=CAS 성공 시만 방출 목록 반환(prepare 호출은 I-3c 경계).
- scan→store write(MATERIALIZED 분기·INSERT OR IGNORE)·`app.watch_interval_seconds` 다이얼 등록.
- 검수 보완 5건: ①per-leg 예외 격리+역행 스냅샷 DEFER(틱 붕괴 봉합) ②codec fields() 커버리지 테스트 ③revision 컬럼↔JSON 정합 assert ④"replay-safe=intra-frame 한정" 문서 정직화+active 수 관측성 ⑤intent 비원자 seam 이관 주석.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0** — 직렬화 byte-보존(양 렌즈)·CAS 정확히-1회 적용·INTENT 이중 방출 반례 실패·트랜잭션 원자성·freshness 우회 0·스레드 안전(20-thread 실검증) 전부 확인. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **scenario_id가 frame_id 포함 → 교차틱 dedup no-op → 지속 셋업의 시나리오 누적+intent 반복 방출**(증폭 — 다운스트림 미dedup 시 S1급) | quant #1(최우선) | **accepted → I-3c 1급 판정 이관** | 셋업 frame-독립 정체성=04 설계 사안(즉석 dedup 발명=정당한 2번째 셋업 과차단 위험 — 기각). I-3c에서 06 symbol/cluster cap 최후 방어선 확인 포함 판정. 이번 보완=문서 정직화+관측성(④) |
| 2 | 시간-역행 스냅샷 → reduce_leg ValueError → 틱 전체 붕괴(앞선 CAS 커밋된 채) | grok S1·quant #2 수렴 | accepted | 보완 ① per-leg 격리+역행 DEFER 이중 방어 |
| 3 | INTENT_EMITTED 커밋↔intent 소비 비원자(크래시 시 소실 — fail-closed 진입 누락) | quant #3 | accepted latent → **이관(I-3c durable 소비 seam 의무)** | 보완 ⑤ 주석 |
| 4 | codec 신규 defaulted 필드 조용한 손실 | quant #4·grok S3 | accepted | 보완 ② fields() 전수 잠금 |
| 5 | revision 이중 저장 정합 미검증(silent stuck leg) | grok S2·quant S3 | accepted | 보완 ③ 읽기 assert |
| 6 | IGNORE가 다른 내용 은폐 주장 | grok S2 vs quant REJECT | **quant 채택(기각)** — 같은 id⇒같은 내용(digest 유도) | #1 판정에 흡수. TTL 연장 불가·파손 self-heal 불능은 기록 |
| 7 | 직렬화·CAS·원자성·freshness·만료 경계·스레드 | 양 렌즈 REFUTE 시도 | **REJECTED(전부 성립)** | — |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관 — I-3c 1급 판정·의무]
- **셋업 frame-독립 정체성/dedup 판정(#1)**: intent 증폭 구조의 근본 — 06 cap 방어선 확인+store 키잉 vs 다운스트림 dedup 택일.
- **intent durable 소비 seam(#3)**·fee producer·event_id 스킴·ExecutionFeasibility 생산자(기왕 이관).
- CAS 실동시성(스레드 contention) 테스트·스키마 버전 훅·status dead 컬럼 정리 = 후속.
