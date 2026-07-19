---
type: session_result
date: 2026-07-19
slice: 42e (stops version CAS + payoff 계산기 — MF3 partial/runner)
component: 08_manage, 01_observe(indicators organ), 02_levels(query)
tags: [crypto, flow_v3, manage, payoff, trail, cas, stop-loss]
---

# 슬라이스 42e — stops version CAS + payoff 순수 계산기 ("winner 크게"의 실체)

## [원인/목표]
42 판정 스파인에서 payoff를 실제로 움직이는 층이 0이었다(HOLD_RUNNER=no-op HOLD 붕괴 — V2 payoff<1·MFE capture 50% 병의 근본). 42e = MF3 중 stops CAS(Goal §4.2 4항)와 payoff 계산기(트레일·BE·scale-out)를 순수 계층으로 구현. 소비 배선은 42f~42h.

## [수정 내용]
- `manage/stops.py`: `apply_stop_update` version CAS — `expected_position_version` 불일치=stale_version 거부(무쓰기)·no_improvement no-op(churn 방지)·bool version 거부·finiteness 선검증(경로일관). `enforce_no_retreat` 불변 유지.
- `manage/payoff.py` 신설: `PayoffConfig`(LevelConfig 패턴 전 필드 검증) · `runner_trail_stop`(구조 앵커 = latest-swing(보호측)×VPVR major(kinds-filtered 최근접) 중 타이트한 쪽, **구조 0개면 ATR 유효해도 None** = k×ATR 고립 트레일 코드상 불가(anti-idea 강제), buffer=ATR×mult×conviction_scale(delta→[0.6,1.4] 선형), no-retreat 전 경로, LONG/SHORT 완전 미러) · `breakeven_stop`(bars_held<3=None bar-0 억제·0수량 가드·이익 중+개선일 때만) · `tp1_scaleout_fraction`(delta +1→0.3/0→0.5/−1→0.7 구간별 선형 단조 — 확신 높을수록 runner 크게).
- `observe/indicators.py` organ: `wilder_atr`(pattern_primitives 정본 의미 채택 — period≥2·비양수→None) + `confirmed_swing_lows/highs`(좌우 k봉 strict 확정 — 최신 k봉 pivot 불가=무lookahead 테스트 lock). `strategy/pattern_primitives.py` 로컬 wilder_atr **삭제→re-export**(SSOT 단일화, identity 검증·무기 ~10개 무회귀).
- `levels/query.py`: `nearest_support/resistance`에 `kinds` 필터 파라미터(기본 None=하위호환) — "최근접 major" 의도 복원(minor 레벨이 사이에 껴도 major 채택).
- `manage/conviction.py`: `Conviction.__post_init__` fail-closed 검증(NaN/|delta|>1 생성 거부 — 42d 계약 보강).

## [영향 범위]
순수 계산기 계층만 — resolver/service/classifier/priority/llm 불변, 소비자 0(배선=42f~42h). V2 `trade/**` 무접촉. 무기 소비 wilder_atr 의미 byte-동일(재수출).

## [검증 결과]
- `PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade` → **1558 passed in 17.81s** (베이스라인 1474 → 1차 구현 +57 → 검수 봉합 +27, 회귀 0). lead 직접 재실행 인용.
- arch: `rg 'submit_order|Broker|risk_submit' 00_auto_trade/src/auto_trade/manage` = 0건. IO/env 접근 0.
- 2렌즈 REFUTE: **grok(모델-독립)** + **quant-reviewer(opus)** — 둘 다 S0/S1=0, 핵심 수식(Wilder ATR 손계산 일치·pivot 무lookahead range 경계·no-retreat 무후퇴 경로·미러 2R−long 대칭·CAS) 독립 교차 "반증 실패(정확)".
- findings 3분류: accepted S2 5건(NaN fail-open·0수량 BE·wilder_atr 이원화(quant가 기존 pattern_primitives:225 발견)·VPVR nearest-then-filter 의도이탈·앵커 규칙 미명문화) + S3 4건 — **전부 봉합**. rejected 0. uncertain→lead 판정 1건: swing 앵커 latest-시간 의미 **유지**(깨진 구조 대응=classifier 소관·no-retreat가 후퇴 차단·price-nearest는 고대 pivot 앵커링 위험) — docstring 명문화+repro 테스트 lock.

## [남은 위험 요소]
- **42f 배선 계약 2건 (plan §MF3에 명시)**: ①payoff/indicators에 넘기는 candles = closed-bar 슬라이스 필수(ATR은 마지막 봉 소비·pivot은 미완봉 유입 시 repaint = lookahead-class) ②모든 stop 후보는 `apply_stop_update` CAS 깔때기 경유(우회 시 stale write 가드 소실). 42f 검수 체크 항목.
- MF3 잔여 2항(능동 조기컷 arming·survival/regret decomposition) = **M9 이관**(09 원장 소비 배선 선행 필요 — 42e에서 못 닫음, 사유 plan 명시).
- `PositionSnapshot.position_version`이 bool 허용(ports.py) — S3 defer(상류 생산자는 int, stops.py에서 strict 거부로 실해 0).
