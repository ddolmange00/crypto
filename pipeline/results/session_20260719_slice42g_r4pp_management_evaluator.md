---
type: session_result
date: 2026-07-19
slice: 42g (06 R4'' evaluate_management_intent — ADD 단일 관문)
component: 06_risk, 08_manage(digest SSOT)
tags: [crypto, flow_v3, risk, blended, add, r4pp, sizing]
---

# 슬라이스 42g — 06 R4'' 관리 intent 평가자 (blended 재승인)

## [원인/목표]
구조확정 2의 리스크-증가 반쪽 `(05|08)→06 승인 필수→07`에서 08발 ADD가 통과할 06 관문이 MISSING(risk/engine.py는 entry-only). 42i(불타기/2차진입)의 블로커.

## [수정 내용]
- `risk/sizing.py` 신설: entry/add 공유 min-combine 골격 추출(`resolve_leg_sizing`) — entry 거동 **bit-identical**(2렌즈 교차 확정: grok 실행 대조 qty 18.000000000000007 일치·quant 손계산 재현·exact-value 스위트 GREEN).
- `risk/management.py` 신설: `evaluate_management_intent(intent, position, edge, feasibility, portfolio, bracket, limits, now)` — deny 전수 누적(kill_entries(ADD=리스크-증가라 kill 차단·REDUCE 레인과 정반대)·만료·digest·cell_key·debt·unknown·leg 소비·stale version·무보호·no_addable) + **blended 5불변식**:
  1. **단일 레버리지**: add leverage = position.leverage 상속·pin(safe_lev 초과=deny) — 이질 IM 단순합 false-allow 봉합(grok 수치: 기존 20x+add 1x 합산이면 통과하나 통합 20x면 −645<399 거부).
  2. **worst-fill 기준가**: LONG=band_high·SHORT=band_low 거리로 qty 산출 — 어느 체결가든 risk≤예산(midpoint는 +20% 초과 가능했음).
  3. **밴드 전체 stop 클리어런스**: LONG stop<band_low·SHORT stop>band_high(mid 검사 제거).
  4. **blended risk가 per-trade R 소유**: 기존 open risk(qty×|entry−stop|)를 trade/group 예산에서 차감 — 같은 시나리오 ADD의 R 재장전 봉합. 부수 도리: 트레일/BE로 기존 risk 줄면 add 예산 자연 해제(Turtle 시퀀싱이 회계로 구현).
  5. **context↔portfolio 정합 게이트**: same-symbol/side 포지션 실재+qty·leverage isclose, 불일치=deny(팬텀 포지션 fail-closed).
- `risk/models.py`: `OpenPositionContext` 신설(risk-소유 — 08 재사용 안 함, 사유: 06 필요 필드(consumed_leg_ids·unknown_order_count·leverage) 상이 + 결합면 최소화. manage import는 ManageIntent 1개, 순환 없음).
- digest SSOT 통일: `manage/intent.py`에 `canonical_add_intent_payload`+`manage_intent_payload_digest` 단일화 — 생산/검증 수기 dict 2벌 제거, 공백 id 정규화 drift(quant 적발) 소멸.

## [영향 범위]
06 순수 평가자 + manage digest 단일화. entry evaluator 거동 불변(exact-value 스위트가 증인). 소비 배선=42h. app/effect_store 무접촉.

## [검증 결과]
- lead 직접: `pytest tests/auto_trade` → **1664 passed in 16.48s**(1635→1차 +20→봉합 +9, 회귀 0) · `safety_invariant_check --paths manage risk execute` **PASS** · risk arch grep 0.
- 2렌즈 REFUTE: **S0=0**. grok(모델-독립·실행 probe)이 blended 산술 S1 5건 적발(전부 "add를 크게 승인" fail-open 방향) — 전부 봉합. quant는 산식 자체(MM=stop/avg 재검·SHORT 대칭·cap 단일 차감)는 정확 판정 + latent 4건(레버리지 posting 계약·이중 소스·digest 정규화 drift·42h literal-0) 적발 — 봉합/계약 명시.
- 렌즈 상충 2건 lead 판정: ①마진 합산=실환경(심볼당 단일 레버) 기준 S1 확정 ②group 재장전=Goal §4.3 "blended 전체 재승인"이 coder docstring override.

## [남은 위험 요소]
- **42h 배선 계약(management.py docstring 명시)**: ①resolved.initial_margin/leverage를 실제 격리 담보로 게시(재레버 금지) ②OpenPositionContext·portfolio 동일 durable 소스에서 조립 ③consumed_leg_ids/unknown_order_count는 실 reconcile 산출(리터럴 0 금지).
- S3 defer: RiskApproval.leverage 주석 int vs ADD float 값(런타임 무해) · post-sizing deny 단일 사유(entry 패턴 유지).
