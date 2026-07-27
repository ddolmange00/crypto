# session_20260727 — 전담팀 S3: 레벨-터치 판단층 (층1 봉합 1차)

- **커밋**: `0280e401` (22 files, +1011/−187) · **배포**: 봇 재시작 PID 2111 (08:47 S7 배포분 PID 29003 → S3 배포분 2111)
- **설계 SSOT**: `01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md` §3.4 · §8.2 S3
- **캠페인 위치**: 전담팀 S1✅ S2✅ S7✅ **S3✅** — 잔여 S4(다음)·S5·S6·S8·S9·S10
- **세션 특이사항**: 이전 세션(화면 유실)에서 인수. 그 세션은 S7 커밋+배포까지 완료 후 유휴 상태였고 정상 종료시킴(PID 96370).

## [원인]
1층 직결 레벨-터치 2건(설계 §3.3): ①`PROFIT_BARRIER_REJECTION` — 거절 사실만 보고 즉시 뱅크(접근의 성격 미반영, 5년 연구가 82%/69% 돌파로 측정한 panic 셀에서 승자 연속 상승을 버림) ②레거시 `TP1_REACHED` — 순수 가격 터치가 판단 0으로 P3 PARTIAL("어디 닿으면 딱"의 원형).

## [수정 내용]
- `manage/service.py`: `classify_approach_character(htf_candles(H1), side)` 순수 호출 → barrier read 주입. H1-only lock(연구 TF 제약: 1h/일 69% vs intraday ~31-35%).
- `manage/barrier_facts.py`: `BarrierRejectionRead` — **관측(rejection_observed)/판정(bank_suppressed_by) 분리**. 억제 조건 = panic+predicts=break+thesis_aligned+face 일치 **∧ 배리어 지평 ≥ H1**(`level_horizon_seconds` SSOT 재사용 — 새 상수 0). 결측(None: 21봉 미만·RSI 불가)=현행 거동.
- `manage/priority.py`: `TP1_REACHED` P3 PARTIAL_EXIT → **P4 HOLD**. 소비자 전수 재배선(carve-out 일반화·tp1_consumed 마커는 suppressed 게이트로 존속·docstring 6곳).
- 소비자 3곳이 fact 존재 아닌 **관측**을 소비: 트레일 `structure_caution`·`pyramid_blocked_by_adverse_context`(PYRAMID+SECONDARY 끝물 배제).
- 저널: `barrier_bank_suppressed` sparse 키(content, digest 내) — 억제 코호트의 유일한 durable 흔적.
- 테스트: 신규 ~50건(억제 매트릭스·H1 lock·M3-blindness·21봉 abstain·SHORT organ-real E2E·low-TF 배리어 코호트 배제·관측/판정 분리·H1 주입 계약·slack 티어 보존) + 기존 74건 이식(TP1 드라이버 → REGIME_TRANSITION/SCENARIO_EXPIRED, opus 일꾼 — 원 계약 보존).

## [영향 범위]
manage 층 판정만(stop_loss_logic review_priority). P0/P1·kill·no-retreat·sizing 불변(3채널 검수 확인). 라이브 TP1 영향 ~0(18무기 전부 exit_policy 선언).

## [검증 결과]
- `PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q -o addopts=` → **4892 passed** EXIT=0 (커밋 전 실측 인용).
- 3채널 REFUTE: safety-auditor(opus) · quant-reviewer(opus) · grok(모델독립) — **S0=0 · S1=0**.
- 채택 S2 전건 같은 슬라이스 봉합: ①억제 tick 트레일 wide 티어 확장(safety) ②억제 tick SECONDARY add 게이트 해제(safety) ③억제 저널 침묵/sensor-off(3채널 합류) ④저TF 배리어 코호트 밖 적용(quant) ⑤H1 주입이 reversal 다이얼에 결합(quant) ⑥SHORT E2E 부재(quant+grok).
- 반박 실패(=안전 계약 성립 확인): 억제≠스탑 완화·후퇴 0 / lookahead 0(`_validate_closed_bars` 상속) / 결측 오염 0 / TP1 강등 후에도 레거시 포지션 보호·청산 수단 잔존(SCENARIO_EXPIRED·TIME_BUDGET·STRUCTURAL_INVALIDATION·resting SL) / P4 HOLD가 트레일 TIGHTEN을 누르지 않음(ACTION_RISK_ORDER 6<7).

## [남은 위험 요소]
- **S2 uncertain(3채널 공통 최대 리스크)**: 연구 셀은 P(break|panic 접근)이고 **거절봉 실현을 조건으로 하지 않는다** — P(break|panic∧rejection-bar)는 미측정. 억제가 손해면 저널 `barrier_bank_suppressed` 코호트 × 후속 방향으로 사후 판정 가능(이번 슬라이스가 그 계측을 배선). 표본 축적 후 lead가 판독.
- 접근 organ은 특정 배리어에 공간 바인딩되지 않음(전역 H1 read — grok S2). H1+ 지평 게이트로 부분 완화, 완전 바인딩은 배리어-지평 정합 별도 슬라이스(§8.4)와 함께.
- 억제 해제 후 지연 뱅크(더 나쁜 가격) 경로는 설계상 의도이나 실측 미확인(safety uncertain).
- organ `speed==0 → resistance` 미세 비대칭(grok NIT — 보수 방향이라 방치)·A6 detector 15m 사용(§9 관측 항목 기등재).

## 다음
S4 실현 액션 판단층(ADVERSE/REVERSAL conviction_action + EXHAUSTION/BREAKEVEN charter 문턱·tier 조건부, S2 의존 충족) → S8은 S4+S7 후.
