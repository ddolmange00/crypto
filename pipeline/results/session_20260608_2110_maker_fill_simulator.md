# 메이커 체결률 시뮬레이터 — 1m 스캘프 엣지가 maker 진입에서 살아남나 (2026-06-08)

> 주인님 지시: "테스트넷은 호가가 너무 얇아 1m 구현이 의미있나 / 진짜 돈 소액 넣어 실거래 뚫어봐야하나?"
> → 답: **실거래 불필요.** 메인넷-가격 2yr 1m 봉(체결모델) + 메인넷 공개 aggTrades(trade-level
> 캘리브레이션)로 깨끗이 답이 나온다. 실거래 차단 정책(§2) 위반 0 (주문 0, 공개 GET read-only).

## 산출물
- `scripts/maker_fill_simulator.py` — Phase1(2yr 봉 체결모델) + Phase2(메인넷 aggTrades trade-level 캘리브레이션).
  - 동일 신호셋에 (A) taker 즉시진입 vs (B) maker post-only limit 비교. maker_entry.compute_maker_entry_price(offset0=조인)과 정합.
  - 체결모델: through(low<L 뚫음=보수) / touch(low≤L=낙관). offset_bps 로 L 위치(0=터치, +면 더 아래/위).
  - 역선택 진단(taker-basis split), forward first-touch TP/SL(high/low, 동봉 SL우선 보수).

## 핵심 결과 (n=9643 신호, BTC+ETH+SOL, 2yr 1m, mode=meanrev)

### 1. maker 는 bleed 를 *일관되게* 줄인다 (단 엣지 창출은 아님)
- 전 72개 grid 조합에서 Δport(maker−taker) **전부 양수**(min +0.0053%, 보수 fill-bar 포함 후).
- 대표값: offset0/touch Δ+0.014%, offset2bps/through(보수) Δ+0.004~+0.015%/signal.
- 출처: **수수료 절감**(taker 0.08% RT → maker 0.06%) + **진입가 개선**(dip-fill/offset). 역선택 hindsight 아님(Codex 검증).

### 2. 그러나 raw 1m 이벤트는 +EV 엣지가 *아니다*
- taker net −0.057~−0.076%/tr, maker net|filled −0.043~−0.072%/tr — **둘 다 음수**.
- maker 우위 = **loss-censoring + fee reduction**이지 edge creation 이 아님(Codex S3). 기저가 −EV 라 "덜 들어감"이 좋아 보일 뿐.
- = 직전 mean_reversion_scalp_study 결론("mean-rev=thin, momentum=anti-edge")과 정합.

### 3. 역선택(adverse selection) 실재 — 정량화 (taker-basis split)
- 미체결 신호 forward(+0.27~0.44%) ≫ 체결 신호 forward(−0.03~+0.02%). **메이커는 좋은 건(급등 runner)을 놓치고 평범/나쁜 것만 체결.**
- offset↑/through 일수록 체결률↓ + 역선택↑(체결분이 음수). 그래도 fee+가격개선이 net 우위 유지(저offset 고fill 구간).

### 4. Phase2 trade-level 캘리브레이션 = 봉 모델 무편향 확인
- SOL 3.00h, n=40 anchors: **trade-level fill 75.0% == bar-model fill 75.0%** (편향 0.0%p). BTC n=11 도 72.7%==72.7%.
- → 봉-터치 모델이 실 trade-level 체결률을 충실 재현. **메인넷-가격 봉이 유효 proxy = 실거래 불요.**

## Codex 적대검증 (xhigh, /codex-quant) — accepted/rejected
- **S1 accepted (수정완료)**: forward_outcome 이 maker fill-bar same-bar SL/TP 누락(SL872 vs TP620) → maker 낙관편향. → `include_entry_bar` 로 maker 만 봉 f 포함(보수). 재실행 방향 유지.
- **S2 accepted (수정완료)**: 역선택 출력 좌표 혼합(missed=taker좌표, filled=maker좌표). → 전부 taker-basis split 로 통일.
- **S2 rejected-as-bug**: "dip-entry hindsight" — 코드상 없음. limit·TTL 신호직후 고정, maker_fill 은 *첫* future touch 만 반환. i+H 고정 변형도 Δ+0.023% 유지 → maker 우위 realizable.
- **S2 accepted (문서화)**: touch=fill 낙관/through=보수(bound). L=close≈mid vs runtime best_bid 근사(가격은 낙관, fill 은 low 사용=보수 상쇄). bps offset tick-round 생략.
- **S3**: fee 0.02/0.04 프로젝트 기본 일치. pooled n=9643 은 독립 아님(75 symbol-month 중 7셀 maker Δ 음수 — 대체로 양수지 보편 아님).
- **잔존 S0/S1 = 0.** (S1 2건 모두 수정.) headline 결론 SAFE.

## 함의 / 다음
- **make-or-break 는 maker 체결 메커닉이 아니라 신호 selectivity.** 1m 일반 이벤트는 엣지 없음 → maker 로 못 살림.
- 경로: ① 선별 필터(anticipatory 2-factor flow / over_extension) observe → ② **선별된 subset 이 본 harness(메인넷-가격)에서 +EV 인지 검증** → ③ 그 위에 maker 진입 stack(공짜 bleed 감소). ②가 +EV 나오기 전엔 실거래 자금 투입 금지.
- 실거래 소액 투입 질문 → **현 단계 불요**(데이터가 이미 "일반 1m=−EV" 를 말함; 선별 subset +EV 입증이 선행조건).
