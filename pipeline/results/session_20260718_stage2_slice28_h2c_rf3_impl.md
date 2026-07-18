---
type: session_result
date: 2026-07-18
slice: stage2-28 (H2c 구현)
component: 01_observe, 03_strategy, 04_scenario
tags: [crypto, flow_v3, stage2, RF3, crowd-fade, divergence-z, topLSR]
---

# Stage 2 슬라이스 28 — H2c 구현: topLSR·파생 z 생산자 + RF3_crowd_fade_scalp (로스터 18 ACTIVE — H2 완주)

## [원인/목표]
슬라이스 27 판정(READY — rolling-z=bounded-window 재유도·observe 파생 스칼라 소유)의 구현. 로스터 마지막 무기.

## [수정 내용]
- **Part A(observe 가산)**: `_PUBLIC_REST_PATHS`에 topLongShortPositionRatio(공개 무인증 GET) + `top_long_short_ratio_field`(기존 `_latest_row_field` 재사용) + **파생 2필드** `crowd_top_divergence`/`crowd_top_divergence_z` — 히스토리 2콜(limit 288)→공통 버킷 join→timestamp 정렬→`rows[:-1]` baseline·`rows[-1]` 현재(legacy "record 전 zscore" stateless 재현). robust z = `positioning.py:111-144` byte-이식(median/MAD·1.4826). atomic pair(6개 exit 경로 전부 양 필드 동시 생산/폐기). 기존 5필드 무변경.
- **Part B**: `weapons/RF3_crowd_fade_scalp/` — |z|≥2.0 ∧ div·z 동부호(div>0→SHORT/div<0→LONG fade), taker 전환 게이트(<1/>1·==1 중립), 반전캔들(`directional_reversal_pattern` — legacy도 도지·인사이드바 제외라 FULL parity), BOTH sides. blueprint = RF fade 패턴.
- 검수 보완 3건: ①**SL wick-aware floor 계승**(legacy `fade_sl_tp` 전문 — max/min(entry±1.3ATR, wick±0.1ATR)) ②received_time 보수화(두 응답 중 이른 clock=min — receive-age 확대 방향, coder가 lead 지시의 방향 오류 교정) ③median-shift 동부호 skip end-to-end 테스트 + 미완결-버킷 semantics docstring 고정.
- 로스터 **18 ACTIVE — H2a/b/c 전부 완주**(전략층 하베스트 캠페인 종결, BM7만 실측-기반 보류).

## [영향 범위]
observe 가산 + 무기 1패키지 + allowlist 1path + 로스터 테스트 5파일 + 신규 테스트. execute/risk/기존 무기·기존 5필드 무접촉(git diff 237+/1−).

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0** — lookahead 전 벡터 반증 실패(정렬→슬라이스·공통 join·future-skew·baseline strictly-prior), robust z 손계산 독립 재계산 일치(2.023472278429786), 발화 부등호 표 FULL parity. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | 파생 z lookahead(baseline 오염·off-by-one·미래 버킷·wire 순서) | 양 렌즈 최중점 REFUTE | **REJECTED(방어 성립)** | 정렬 후 슬라이스·future 버킷은 sort상 [-1]로 가 skew 가드에 걸림·유니크 ts |
| 2 | 미완결 진행 버킷이 current로 z 발화 | grok S2 vs **quant REJECTED** | **lead: quant 채택(변경 없음)** | ratio row=시점 스냅샷 — legacy 런타임(record 전 zscore)·O2 필드층 규약 정합. closed-only는 legacy 이탈+5분 지연. docstring 고정(보완 ③b)·z 수렴 노이즈=페이퍼 관찰 |
| 3 | SL wick 확장 항 미계승(리스크 거리 축소) | grok S2·quant S2 수렴 | **accepted** | 보완 ① legacy 전문 계승 |
| 4 | received_time top-clock only(receive-age 낙관) | quant S3 | accepted | 보완 ② 이른(min) clock — receive-age 확대 방향 |
| 5 | dedup 부재 → MAD 축소·\|z\| 상향 편차(임계 2.0 과민 가능) | 양 렌즈 | accepted-as-documented | 판정 3(슬라이스 27) — 재캘리브레이션=페이퍼 실측 후 |
| 6 | producer→detector 동부호 skip end-to-end 미테스트 | quant | accepted | 보완 ③a |
| 7 | 파생 필드 collector 미배선 → RF3 라이브 dead-path(fail-closed ABSTAIN) | 양 렌즈 | accepted latent → **이관(Stage 3)** | 파생 2필드+topLSR은 CORE 5필드 세트 밖 — snapshot 배선·호출 예산(+2콜) Stage 3 transport 명시 |
| 8 | z parity·발화 부등호·atomic pair·allowlist 무서명 | 양 렌즈 검증 | **통과** | — |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관]
- **(#7) 파생 필드 snapshot 배선**(Stage 3 — M5/H4 producer와 함께 명시 목록): 배선 전 RF3=fail-closed dormant.
- z 임계 2.0 분포 편차(#5)·미완결 버킷 수렴 노이즈(#2) = 페이퍼 관찰.
- 호출 예산(+2콜/심볼/프레임, 1000req/5min 내) = Stage 3 transport 스케줄.
