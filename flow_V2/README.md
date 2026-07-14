---
type: board
status: active
updated: 2026-07-14
tags: [crypto, flow_v2, trade-rebuild, campaign, ssot]
---

# flow_V2/ — trade/ 재구축 캠페인 기록 SSOT

> **목적(대표님 2026-07-11):** whitepaper/ 목차를 물리 코드 트리 `trade/`로 물질화하는 재구축 캠페인의 **단계별 리서치·계획·완료 기록**을 누적한다. 구 `flow/`는 engine/ 시대 문서 — 컴포넌트가 trade/로 이주 완료되는 시점에 해당 flow/ 문서는 은퇴(tombstone)한다.
> 설계 기준서 = `whitepaper/`(고정 스냅샷, 2026-07-10 Grok 검수 S0=0). 살아있는 컴포넌트 설계 = 이주 완료 후 `trade/<comp>/DESIGN.md`.

## 문서 역할 (대표님 2026-07-14 — 헷갈리면 여기)

| 층 | 파일 | 내용 |
|---|---|---|
| **엔진 전체 설계 인덱스** | **[`ENGINE_DESIGN_INDEX.md`](ENGINE_DESIGN_INDEX.md)** | 캠페인 우선순위 · 폴더 지도 — **엔진 작업 시작 시 1순위** |
| **엔진 설계+작업 큐** | **[`ENGINE_DESIGN_INDEX.md`](ENGINE_DESIGN_INDEX.md)** (§3 캠페인 · **§8 Track 전표**) | 실행 큐 포함 통합 SSOT |
| Phase 큰 주제 | `pipeline/board/phase/PROGRESS.md` | 텔레그램·알파·Wave 같은 **프로젝트급** 주제만 |
| 시스템 map | **`SYSTEM_FLOW_MAP.md`** | 단일경로·안전·P0~P6 (구 `flow/` 이전) |
| 구 flow 아카이브 | `_legacy_from_flow/` | 01~10·infra 원본 읽기 전용 |
| 이 README | (본 파일) | Wave 재구축 **이력·규칙** (완료 서사) |
| `01_`…`08_/` | plan/research/result | **세부 근거** (슬라이스 증거·장문) |

## 한눈에 보기 (플로우맵 · 라이브 오버레이)

| 파일 | 용도 |
|---|---|
| **`PIPELINE_FLOW_MAP.html`** | 매매 파이프라인 상세 맵 (10단계 클릭 · 전략→시나리오 SVG · **라이브 큐/포지션/퍼널 오버레이**). 이 폴더 단계 문서와 같이 열기. |
| **`live_overlay_snapshot.json`** | read-only 스냅샷 (`scenario_queue` · `position_state` · cooldown · funnel tail · paper). |
| 갱신 명령 | `python3 scripts/viz/export_pipeline_overlay.py --embed` (봇/주문 경로 무변경) |

```bash
# 스냅샷 갱신 후 브라우저로 열기
python3 scripts/viz/export_pipeline_overlay.py --embed
open flow_V2/PIPELINE_FLOW_MAP.html
# 또는 로컬 서버에서 상대경로 fetch
# python3 -m http.server 8765  # repo root
# open http://127.0.0.1:8765/flow_V2/PIPELINE_FLOW_MAP.html
```

권위 문서 아님. 설계 SSOT = `flow_V2/SYSTEM_FLOW_MAP.md`, 진행 = `pipeline/board/phase/PROGRESS.md`. 아키텍처 사본 = `docs/architecture/trading_pipeline_diagram.html`.

## 캠페인 3대 규칙 (대표님 2026-07-11 확정)

1. **매 단계 리서치 필수 (opus 실행)** — 외부 자료조사(investigate 하니스: fan-out→정독→적대 교차검증→인용) + 내부 코드 지형(researcher: file:line 전수 지도) **이중트랙 병렬**. 백서 §2-2 기조사분은 중복 재조사하지 않고 갭만 보강.
2. **무비판 복사 금지** — 기존 파일을 "비슷한 기능이네" 하고 그대로 가져오지 않는다. 기존 알고리즘의 보완점·부족한 점을 진단하고 **개선판으로 변형해 안착**한다. 단 실사고 봉합 자국(미세 불변식·carve-out·멱등 가드)은 유실 금지 — research.md가 전수 목록화하고 plan.md가 보존/개선을 명시 판정한다.
3. **단계별 기록 누적** — 각 단계 폴더에 `research.md`(조사) → `plan.md`(계약·슬라이스·검증) → `result.md`(완료된 모습·검증 출력·잔여) 3파일. 다음 세션이 그 지점에서 이어받는다.
4. **dead-end 금지(배선 의무, 대표님 2026-07-11)** — 새로 산출하는 레벨·신호·데이터는 소비 전략/엔진이 같은 wave 안에 배선되거나 배선 슬라이스가 명시 등록돼야 한다. 상시 observe-only 신설 금지. **검증은 페이퍼 섀도우 실매매 + 전략 단위 on/off·성적표·suppression으로**(신설 엔진 = 전략R scout 0.25× 자동 흡수 온보딩). 오프라인 게이트(Park-Irwin)는 전략 OFF로 격리 불가능한 **공통 인프라 층위**(전 전략 공유 anchor·사이징 load-bearing)에만 적용한다. 상세 = `02_levels/plan.md` D10.

## 이행 도리 (whitepaper README 승계)

- **도리 B — 전면 교체:** 검증(pytest·오프라인 백테·replay·2-lens REFUTE)은 **교체 전 오프라인**에서 완료 → trade/에 개선판 안착 + 구 engine/ 경로 **같은 슬라이스에서 삭제**(이중 거주 0, 이행 플래그 잔존 0). 관측-병행(record-only/shadow) 이행 금지.
- **안전코어 = 제약, 개선 대상 아님:** kill_switch(fail-CLOSED/OPEN 비대칭)·broker mainnet 3중 게이트·`evaluate_order` 단일 초크포인트·SL no-retreat ratchet은 **byte-identical 이주만** 허용.
- **불변식 I1~I8**(whitepaper/00_overview.md §4) 전 단계 서두 재확인.
- 거동 변경 파라미터는 백서 게이트(Park-Irwin: 비용 포함·OOS·랜덤레벨 대조) 통과 전 load-bearing 금지.

## 단계 지도 (번호 = whitepaper 파일 번호 정렬)

| 단계 | 백서 | trade/ 목적지 | 성격 | 상태 |
|---|---|---|---|---|
| **02_levels** | 02_levels.md | `trade/levels/` | **Wave 1** — 4폴더 산재 11모듈 단일화 + 빗각 전략 라이브 | 🟢 **완료**(2026-07-11, 8커밋 b9c076b~c48b761 · pytest 6306 EXIT=0 · deep-review 41에이전트 S0/S1=0 · 기록=`02_levels/result.md`) |
| 03_strategy_scenario | 03_strategy_scenario.md | `trade/strategy/` | Wave 2 — 엔진 계약·mixing·9셀 매트릭스·시나리오 + 수익레버 #1·#2·#4 + 이관분(F-1·H-7·vwap/liq 배선) | 🟢 **완료**(2026-07-12) — S1~S4(이주) · S5 e2c01b2(⭐레버#2) · S6 9aabb13+ec8fc09(grok 3중검수) · S7 4ecc717(TP2 enter1 앵커, research 방향예측 반증) · S8 b2501b2(⭐레버#1 즉시진입 STOP — 게이트 정상 작동) · **S9 검수 2채널 완료**: indie(deepseek-r1-24k, 구체주장 전건 rejected) + deep-review(46에이전트, S1 ladder-cap-bypass 등) → 보완 **a4194a5** + quant REFUTE → **S0/S1 잔존 0**. pytest 6402 EXIT=0. defer 배정 = `03_strategy_scenario/result.md` §S9 표. ⚠️등록: style 3엔진·count-ladder 판정·RangeBundle 발화빈도 |
| 04_entry | 04_entry.md | `trade/entry/` | Wave 3 — EV·등급·사이징·OrderRequest seam | 🟢 **완료**(2026-07-12, E1~E8) — 이주 12모듈+단일 Kelly(E6)+cost_R 통합(E3)+via-negativa(E7)+knob 은퇴(E8-a). 판정 종결 2건(E4 un-gate 유지·E5 calibrate 기각). 기록 = `04_entry/result.md`, 설계 = `trade/entry/DESIGN.md` |
| 06_manage | 06_manage.md | `trade/manage/` | Wave 3 — 5초 관리 루프 | 🟢 **완료**(2026-07-12, M-A~M-F) — 이주 21모듈+4상태 classify_state SSOT(M-B, ⭐골든마스터 260/260×3)+승격 태그(M-E)+이원화 제거(M-D). 판정 종결 2건(M-C floor 기각·M-B2 재제한 기각/no-op). 기록 = `06_manage/result.md`, 설계 = `trade/manage/DESIGN.md` |
| 07_learn | 07_learn.md | `trade/learn/` | Wave 4 — 되먹임 (최중검수, learning-loop S0 규율) | 🟢 **완료**(2026-07-12, L-A~L-H 8커밋 + 검수배치 A/B/C 928c0a9·bb4ba6c·69181dd) — 40모듈 이주·keying 정합·venue dual-blast 분리·WFA lookahead 방어확인(S0=0)·freq-kill 원자화. 기록=`07_learn/result.md`+`pipeline/results/session_20260712_w4_review_batches.md` |
| 01_observation | 01_observation.md | `trade/observe/` | Wave 5 — [틀] 수집 계층 이주(개서 최소) | 🟢 **완료**(2026-07-13, S4 30e123c+S5 46483d0 — 87파일 AST 87/87·engine/observe 소멸) |
| 05_risk | 05_risk.md | `trade/risk/` | Wave 5 — [틀·안전코어] byte-identical 이주 | 🟢 **완료**(2026-07-13, S3 c3467e2 — kill_switch BYTE-IDENTICAL·16파일·engine/risk 소멸) |
| 08_infra_ops | 08_infra_ops.md | `trade/execute/`·`trade/infra/` | Wave 5 — [틀·안전코어] byte-identical 이주 + engine/ 소멸 + W3 crash-window 흡수 | 🟢 **완료**(2026-07-13, S1~S9 8d54805~710c2d9 — **engine/ rmdir + 삭제-pin**·crash-window 4건 봉합(S6b c64ea36 2-lens S0/S1=0)·paper_broker/kill_switch BYTE-IDENTICAL. 기록=`08_infra_ops/result.md`(Wave 5 통합)) |
| F2_backtest_parity | 00 §5-1 축 H | `trade/infra/backtest` | Wave 1~2 병행 — 거동 교체 검증의 선결 인프라 | ⚪ 대기 |
| **알파 팩토리(post-rebuild)** | — | `trade/strategy/engines/` | **재구축 완주 후 상시 루프(대표님 2026-07-11)**: 진입 전략 알파 조사→구체화→플러그인 구현·등재→검수(2-lens+grok)→배선→페이퍼 성적으로 기존 전략 보완/OFF — 신규 생산+기존 업그레이드 반복 | ⚪ Wave 2~5 완주 후 개시 |

상태 어휘: ⚪ 대기 · 🔵 리서치 · 🟡 계획 · 🟠 구현 · 🟢 완료(result.md + 검증 출력 존재 시에만).

## 잔여 등록 (deep-review Wave 1 pass, 2026-07-11 — 전부 이주 이전부터 존재한 latent, S0/S1=0)

| # | finding (S2 이상) | 배정 |
|---|---|---|
| R-1 | paper resting 재시작 귀속 유실 | 🟢 **완료** b680408 — 영속+부팅 복원, 체결→재시작→FILLED pin |
| R-2 | resting 증거금 미예약 + scout 봉쇄 침식 + kill-resting race | 🟢 **완료** 9131d33 — pending_resting_margin 예약(자기예약 이중계상 F1 제거)·scout 폴백(+validator)·TTL 창 봉합·kill 취소 pin. 2-lens REFUTE S0/S1=0 |
| R-3 | 큐잉 경로 무음 except | 🟢 **완료** b680408 — warning 로깅(거동 불변) |
| R-4 | codec 미등록 short-key 오복원·iter 크래시 · 'floor' 라벨 이중 스탬퍼 분리 | Wave 4(07_learn — 학습층 이주와 함께, codec 스키마 변경은 단독 수정이 오히려 이원화 위험) |
| R-5 | trendline ATR 채널 자기확장·long 선평가 편향(S3) · F-2' 혼합 신선도 창 발화율 · venue registry 공유 태깅 | 페이퍼 성적표/재기동 로그 **관측 데이터 필요**(선결) — 축적 후 판정 |

Wave 1 자체 파일의 채택 findings(무터치 발화·hvn 절단·내부 carve-out·wrong-side 가드·문서 정합·테스트 핀)는 S6 마감 배치에서 수정 완료 처리. zstr 값-동일성은 lead A/B probe 실측으로 확정(5,184 조합 동일, 불일치=생산불가 2h TF뿐 — flow_V2/02_levels/result.md).

## 검증 게이트 (전 단계 공통)

- 구조 이주 포함 슬라이스: `python3 -m pytest tests/ -q` 전체 PASS + 변경 모듈 import 검증 + 구 경로 참조 grep 0건.
- 거동 변경 슬라이스: 위 + 오프라인 백테/replay 근거 + 2-lens REFUTE(safety-auditor + quant-reviewer, S0=0) — review_priority 영역은 `/deep-review` + `/indie-review` 가산.
- 완료 선언은 result.md에 검증 명령 출력 인용이 있을 때만.
