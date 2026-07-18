---
type: session_result
date: 2026-07-18
slice: stage2-27 (H2c RF3 판정)
component: 03_strategy, 01_observe
tags: [crypto, flow_v3, stage2, RF3, crowd-fade, rolling-z, verdict]
---

# Stage 2 슬라이스 27 — H2c RF3 판정: READY (3전제 해소 확정)

## [원인/목표]
RF3_crowd_fade_scalp는 H2 분할에서 3전제(①topLSR allowlist ②stateful rolling-z 아키텍처 ③crowd/taker 생산자) 미해소로 보류. targeted researcher 실측(legacy 의미론·API 표면·재유도 가능성) 기반 lead 판정.

## [실측 요지]
- RF3 = **군중·스마트머니 괴리 fade**: div=ln(crowd_LSR/top_LSR), robust z=(div−median)/(MAD·1.4826), 창 288버킷(24h)·min_samples 20·|z|≥2.0·div·z 동부호, taker 공격자 전환 게이트, non-panic, 반전캔들. legacy=`crowd_fade_signal.py`·`positioning.py:111-135`·`divergence_baseline.py`.
- API: `/futures/data/topLongShortPositionRatio` 무인증 GET·limit max 500·30일 보존 — **1콜로 창 전체(288) 확보 가능**. legacy warmstart(limit=500)·percentile(매호출 288 fetch→순수 재계산 라이브 운용)이 선례.
- V3 allowlist 부재분 = 이 path **1개뿐**. crowd LSR·taker는 O2(슬라이스 19) 기생산·RF6/RF4가 소비 검증(슬라이스 20).

## [lead 판정 5건]
| # | 판정 | 근거 |
|---|---|---|
| 1 | **rolling-z = bounded-window 재유도**(store 신설 없음): 매 프레임 global+top 히스토리 2콜 → `rows[:-1]`=baseline·`rows[-1]`=현재로 순수 재계산 — legacy "record 전 zscore" lookahead 규율의 stateless 재현 | naked_poc 순수 재유도 패턴 동형·legacy percentile 라이브 선례·API 1콜 창 확보 |
| 2 | **소유 층 = observe 파생 스칼라 2필드**(`crowd_top_divergence`·`crowd_top_divergence_z`, Observed[float]·NUMBER·event_time=최신 버킷 timestamp): 시리즈 계약 신설 기각(FieldValueKind 확장+quality NaN 검사 우회 latent — via-negativa), detector 소비=RF6 StrategyFieldRequirement 패턴 복제 | "값=observe/판정=strategy" 경계 — z=정규화 값(V2 market_state_score 계열), 방향 판정은 detector(div 부호) |
| 3 | z 의미론 편차 수용: legacy distinct-dedup은 15s 스캔의 버킷 중복 문제라 버킷 시계열에선 소멸 — raw 분포가 더 정직. MAD 축소→z 과대 방향 편차는 주석 문서화, 임계 2.0 계승(재캘리브레이션=페이퍼 실측 후 — 0-A 임계 발명 금지) | researcher 편차 분석 |
| 4 | 창 288(24h)·min_samples 20·z 2.0 = legacy 계승 다이얼. min_samples 미달/top 필드 부재 → 파생 필드 UNKNOWN/absent → requirements fail-closed | 30일 보존·500 limit 내 |
| 5 | panic 게이트 = RF 가족 `_BLOCKED_OVERLAYS` 패턴·taker/파생 필드 freshness = RF6 계열 다이얼(5m 버킷 event 600s/receive 180s). 호출 예산(+2콜/심볼/프레임, 1000req/5min 내)은 Stage 3 transport 스케줄 소관 — 이관 | RF4/RF6 선례 |

**결론: 3전제 전부 해소 — H2c 구현 착수(슬라이스 28: producer 확장 + RF3 무기, 로스터 18 ACTIVE 목표).**

## [남은 위험 요소 / 이관]
- 호출 예산 스케줄(Stage 3 transport)·z 분포 편차의 실발화율(페이퍼 관찰)·창≤30일 보존 제약(창 상향 시 재검토).
