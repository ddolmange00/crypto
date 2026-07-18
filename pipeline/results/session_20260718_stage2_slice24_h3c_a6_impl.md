---
type: session_result
date: 2026-07-18
slice: stage2-24 (H3c 구현)
component: 03_strategy, 04_scenario, weapons
tags: [crypto, flow_v3, stage2, A6, H3c, H4, approach-character]
---

# Stage 2 슬라이스 24 — H3c 구현: A6_breakdown_short_swing (+ organ 2종·H4 최초 선언)

## [원인/목표]
슬라이스 23 설계 패스(판정 10건, e523f00)의 구현 — legacy 다게이트 숏 엔진의 V3 이식.

## [수정 내용]
- organ 가산(`pattern_primitives.py` +197/삭제 0): `ApproachCharacter`/`classify_approach_character`(접근성격 — RSI14·6봉 speed·vol_ratio 0-포함 mean, panic/orderly/neutral + thesis_aligned), `ShortBounceVolState`/`short_bounce_vol_state`(vol-decay healthy).
- `weapons/A6_breakdown_short_swing/`: SHORT 단방향(C1 선례), 단일 STRUCTURE detector — 게이트 체인 7단(funding>+0.0005 차단·1h close>EMA20 차단·15m 데드캣 pullback≤1.00%∧close<EMA20·RSI<30 차단·4h 강상승 차단·setup(healthy OR SHORT 패턴)·orderly(panic-저항∧unaligned만 차단)). **이식 제외 4건(score·1d·divergence·strong_buy) 미이식 grep 확인(양 렌즈).**
- **H4 CandleRequirement 최초 선언**(freshness 14400s=1봉·부재 fail-closed 증명) — producer 실공급=Stage 3 이관, **그때까지 A6는 프로덕션 발화 0(의도된 dormant)**.
- funding = field_requirements(RF4 선례)·legacy 방향 유지(독트린 역방향 인지 주석).
- SL 다이얼 = **1.50×ATR** — coder가 설계 초안 1.80과 YAML 실측 모순을 escalate → lead 1차 출처 확인으로 1.50 확정(1.80=off 셀·fallback 오기 주석. 설계 SSOT 정정 완료).
- 검수 보완 4건: ①**SL 앵커 번역** — stop = 깨진 레벨(EMA20)+1.50×ATR(아래 판정 1) ②deep-break FIRE→MATERIALIZED 회귀 테스트 ③RSI 게이트 테스트 픽스처 50봉 수정 ④orderly 주석 정정. 로스터 **16 ACTIVE**.

## [영향 범위]
V3 트리 한정: organ 가산 + 무기 1패키지 + 로스터 테스트 4파일 + 신규 테스트 1파일. execute/risk/infra/기존 무기 무접촉.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0**, 게이트 체인 부등호·organ 수식 전항 parity 손계산 확정(quant), 이식 제외 4건 grep 확인(양 렌즈). 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **깊은 이탈(depth≥1.5ATR) detector 발화 후 blueprint 조용한 REJECT** — 구현자 "도달 불가" 주장 반증(grok 실재현) | grok S1·quant는 fail-closed 정상으로 분류 | **accepted(설계 결함)** | lead 판정: stop 앵커를 깨진 레벨(EMA20)+1.5ATR로 번역(legacy 불변식="진입 기준 1.5ATR 거리", V3 진입=retest of EMA20. A6 스탑=순수 진입-상대 버퍼라 재앵커=의미 보존 — 구조 스탑인 BM2와 구별). 보완 ①② |
| 2 | RSI 게이트 테스트 거짓위안(픽스처 47봉 → bars-부족 경로로 통과, RSI 경로 실커버 0) | quant S2 | accepted | 보완 ③ |
| 3 | orderly 게이트 "도달 불가·RSI 선차단" 주장 | 양 렌즈 부분 REFUTE(support-panic은 애초에 비차단 대상·resistance-panic은 기하적 희귀일 뿐 불가능 증명 아님) | accepted(주석 결함) | 보완 ④ — 게이트 코드 자체는 legacy 충실 이식·무해 방어벨트(판정 #6 유지) |
| 4 | SL-ATR prior-window vs legacy trigger-포함 | 양 렌즈 S2/S3 | accepted-as-intended | RF1 규율 — docstring 공개 완료 |
| 5 | RSI None: legacy 통과 vs V3 차단 | 양 렌즈 S3 | accepted-as-intended | 50봉 하한에서 도달 불가·fail-closed 방향 |
| 6 | H4 미공급 → A6 프로덕션 발화 0 | quant S2 latent | accepted-as-intended | Stage 3 배선 이관(명시 주석) |
| 7 | `near_ema_from_below` 명명 과대(실제 대칭 abs) | quant S3 | 기록 | legacy도 abs — 명명만 |
| 8 | 게이트 체인·organ 수식·SL 1.50·H4 freshness parity | 양 렌즈 | **FULL 확인** | — |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관]
- **H4 producer**(Stage 3 — M5와 함께): 공급 전 A6 dormant.
- 페이퍼 관찰: SL 재앵커의 실 RR 변화(shallow 케이스에서 legacy보다 소폭 넓은 스탑)·funding 방향(#7 설계)·strong_buy/도지·인사이드바 제외의 발화 집합 변화.
- H4 stale 단위 테스트(공용 게이트 의존— grok NIT)·orderly 게이트 실발동률 = 페이퍼 관찰.
