# Phase DONE — 완료 항목 로그 (CRYPTO_PROJECT)

> phase 3분류 중 *완료 기록*(append-only). 보드=[PROGRESS](PROGRESS.md) · 디테일=[DETAIL](DETAIL.md).
> 완료 = 코드+pytest(+가능 시 codex/deep-review) 검증된 것만. 날짜·근거 1줄.

## 5컴포넌트 업그레이드 캠페인 — ① 시장분석(Observe) (2026-06-19, /loop 자율)
> SSOT: [UPGRADE_MASTER_PLAN.md](../UPGRADE_MASTER_PLAN.md) · 엔진: [flow/01_observe_market/structure.md](../../../flow/01_observe_market/structure.md) · 설계: [MARKET_ANALYSIS_OBSERVE_REDESIGN.md](../MARKET_ANALYSIS_OBSERVE_REDESIGN.md).

| 항목 | 완료일 | 검증 | 커밋 |
|---|---|---|---|
| 4-패널 이론종합 → A' 결합 설계 SSOT | 06-19 | 문헌 prior(0-A) | — |
| 토대 effective_breadth(BR_eff/N_eff/shrunk_ic/conviction) | 06-19 | 22 PASS(순수) | 2df1295 |
| 슬라이스 A: cross_engine_confluence √N_eff 승격 | 06-19 | 회귀 PASS(observe) | 2df1295 |
| 슬라이스 B: zone_score ZoneStrength 가중합 | 06-19 | 108 PASS, Claude+Codex 독립검수(S2 적발→보완) | 808138c |

## 7계층 뼈대 정리 P1~P8+P7 (2026-06-19)
> 지도 SSOT: [ARCHITECTURE_MAP_2026-06-17.md](../../../docs/architecture/ARCHITECTURE_MAP_2026-06-17.md). 증거: pipeline/results/session_20260619_p8_filesplit.md.

| 항목 | 완료일 | 검증 |
|---|---|---|
| P1~P6 계층 재배치(market_context·grade·thesis·manage·scenario 신설, 순환 4 제거) | 06-19 | byte-identical·회귀0·Codex S0/S1=0 |
| P8 bot.py 분해 (5740→1030줄, 9 모듈) | 06-19 | 회귀0·Codex(잠복결함 2건 적발·수정) |
| P7 event_position_reducer risk→execution 의존역전(IoC) | 06-19 | byte-identical·Codex-safety S0/S1=0 |

## 문서/효율 정리 (2026-06-19)
| 항목 | 완료일·커밋 |
|---|---|
| CLAUDE.md 961→281줄 무손실(§4 env→ENV_FLAGS_HISTORY, §0→digest) | 06-19 a48e415 |
| 권한 71 죽은literal→25 일반화 패턴 + 보고서 종류폴더(reports/superseded) + X-likes running 병합 | 06-19 5a372aa |
| 2계층 문서구조(전역 phase + 엔진별 README) + 엔진 인덱스 | 06-19 |

## 매매시스템 재설계 (2026-06-14, /loop 자율구현)
> ⚠️ 전부 **미커밋·봇 재시작 전 라이브 미반영**(working tree). 커밋·재시작은 대표님 지시 시. 상세=[SYSTEM_REBUILD_EXECUTION_PLAN.md §8](../SYSTEM_REBUILD_EXECUTION_PLAN.md).

| 항목 | 완료일 | 검증 |
|---|---|---|
| D1~D6 결정 해소 + §주제교차 차용지침 통합 | 06-14 | 계획서 §5/§9 |
| Phase 1-1 stop_floor zone carve-out (ADA SL/TP 붕괴 #1원인) | 06-14 | pytest + **Codex S0/S1=0** |
| Phase 1-2 regime_side_gate 원엔진 polarity (역추세 우회 봉합) | 06-14 | pytest + **Codex S0/S1=0** |
| Phase 1-1b zone 최소 SL 거리 가드 | 06-14 | pytest + self-review |
| Phase 1-6 fired≠filled 분리 | 06-14 | pytest + deep-review |
| Phase 1.5-S1 ThesisBuilder 골격(미배선) | 06-14 | pytest(12) |
| Phase 1.5-S2 rec 운반(ADA 처방 배관 완성) | 06-14 | pytest + deep-review |
| **게이트 S1 수정**(fired_legs dispatch→fill revert) | 06-14 | pytest(deep-review repro 2건) + 5축 self-review |
| S2 fire-time sub-floor 가드 | 06-14 | pytest |
| S2 empty-engine 가드 + doc-lie 3건 교정 | 06-14 | pytest |
| 관리체계: ops/ 외부시스템 폴더(대시보드·텔레그램) | 06-14 | docs |

검증 산출: 회귀 전수 PASS(매 섹터). deep-review(32에이전트) 게이트 S1 해소. 잔존 S2~4·S3~5(defer 가능, S0/S1=0).

## 기존 완료 (기존 완료(구 PHASE_STATUS 활성보드 — 은퇴, 상세는 git 이력))
방어/관측 기능 다수 ON(EQS·TrapRisk·MSS·분봉·A/B/C시나리오 observe 등) — 상세 [phase/PROGRESS.md](PROGRESS.md) §Activation Board(🟢 활성) + §Imported Session Results.
