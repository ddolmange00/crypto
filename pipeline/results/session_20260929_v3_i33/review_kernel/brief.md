# 커널 v6~v8 독립 검수 브리프 (읽기 전용, 수정 금지)

범위: git `fcf8b893~1..816dd40e` 중 `rust/crypto-runtime/src/kernel/**`, `rust/crypto-runtime/src/replay/kernel_stage/**`,
`rust/crypto-runtime/src/replay/kernel_run.rs`, `python/src/crypto_research/ladder_daily.py` (+5.1k줄).
내용: ① `replay --stage kernel`(월 스트리밍 Tape, 심볼별 $10k 격리, KST 자정 평가자산) ② 펀딩 정산(kernel/funding.rs)
③ 관리 사실 배선(manage/facts.rs·checkpoint.rs·advance.rs: R12 checkpoint, R3 증거금, R10 게이트, R7, THESIS_DEGRADE,
PULLBACK_RESUME, PROMOTE, R17, T97 더 깊은 스윕 E 재계산) ④ PYRAMID 주문 게시(entry/pyramid.rs) ⑤ 일 로그수익 하한(ladder_daily.py).
정본: STRATEGY.md §6 MGMT-00~07, §8 RISK-00, §9 EXEC-00, §10 EVID-00, §12 PARAM-00; AGENTS.md §1·§3·§8.

## 우선 확인 (S0 = 즉시 차단)
1. 룩어헤드: 펀딩 정산 시각·요율, 증거금 재검사 mark, R7 상위 TF 구조, 스윕 E 재계산, PULLBACK/PROMOTE 사실, KST 자정 평가자산 mark가
   결정 시각 이후 데이터를 쓰는가. 월 스트리밍 경계에서 상태·입력이 새거나 누락되는가.
2. 위험 증가 경로: PYRAMID가 BUILD와 같은 단일 경로(approve_risk_increase·kill epoch·중복 가드)만 지나는가, 두 번째 주문 경로가 생겼는가,
   kill 래치에서 증가가 막히는가, 위험 축소(EXIT/REDUCE)는 막히지 않는가, SL no-retreat·reduce-only가 유지되는가.
3. 회계: 펀딩 부호(롱 지불)·반올림·중복 정산, Wallet/Equity 항등식, 비용 예산(κ) 이중 차감, fallback 0.01 %/8h 적용 조건.
4. 정본 위반: checkpoint(REDUCE 1회 뒤 EXIT), R17 REPLAN 대상 T, MGMT-03 "NEUTRAL은 PROMOTE 전 PYRAMID 0", 층 한도
   add_risk_r 0.5 × R_filled × 0.5^(n−1), PYRAMID time box ① 3 / ② 1 sTF봉, 증가 차단(R7/R9/R10/R18)이 감축까지 막지 않는가.
   특히 BTC 2024에서 `trigger:MANAGE_INCREASE_BLOCKED` 1,769회 — 과차단(정본보다 넓은 차단)인지 판정.
5. 통계: ladder_daily의 ℓ_d 분모(전 KST 달력일), stationary bootstrap·Politis-White 블록 길이 구현, α 0.0125 단측 하한 방향, 파산 처리.
6. 결정성: 같은 입력 → 같은 decision_hash, 월 스트리밍 = 한 번 실행.

## 출력 형식
finding마다: 등급(S0/S1/S2/S3) · 파일:줄 · 결함 한 문장 · 구체적 실패 시나리오(입력→잘못된 결과) · 근거 코드 인용.
문제 없는 항목은 "확인 범위: …, 결함 미발견" 한 줄. 추정은 추정으로 표시.
