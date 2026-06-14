# CRYPTO_PROJECT — TARGET ARCHITECTURE (북극성 SSOT)

> 대표님 비전(2026-06-14, "Final Trading Architecture") + Claude/deep-review 현실대조 + 대표님 정제 결정을 통합한 **목표 아키텍처**.
> 실행 로그·섹터 진행은 `SYSTEM_REBUILD_EXECUTION_PLAN.md`. 현재 Phase 권위는 `PHASE_STATUS.md`.
> 이름 주의: 매매 시스템 = **CRYPTO_PROJECT**(대표님이 "STOCKBOT V3"로 부른 것). STOCKBOT_V3는 대시보드 호스트일 뿐.

## 0. 핵심 철학
시장은 *신호*가 아니라 **위치(Location) + 맥락(Context)**으로 움직인다. 신호는 진입 이유가 아니라 **최종 방아쇠(Trigger)**다.
시스템 = **"좋은 위치를 먼저 찾고, 시나리오·논리를 만들고, EV·EQS를 통과한 거래만 Trigger 확인 시 진입"**.

## 1. 최종 흐름 (hard–soft–hard 샌드위치)
```
🔒 Tradeability        (상단 HARD — 지금 거래할 시장인가? FOMC/세션/stand_down/vol-of-vol)
   ↓
   Observe             (Macro 4h/1d · Positioning · 단기 1~15m — 추세·구조·S/R·차트패턴)
   ↓
   Scenario A/B/C      (확률 = 검증 study 실현율, 직관 아님)
   ↓
   Thesis  (Layer A=Entry / Layer B=Position)   ← ⭐ A/B 분리가 Thesis-Exit 의 열쇠
   ↓
🎚️ SOFT QUALITY SCORE  (중단 SOFT — EQS·EV·Positioning·regime-quality 가산/감산, 과차단 방지)
   ↓
   Zone → Trigger      (좋은 자리 먼저 존재 → 도달 시 1·2차)
   ↓
🔒 Order               (하단 HARD — kill_switch·risk·duplicate·실거래차단 = 불가침 최종게이트)
   ↓
   Dynamic Management  (구조 SL/trail · zone TP · promotion · **Thesis Invalidation = Layer B 무효화 청산**)
   ↓
   Learning            (Feature×조건 net-R cohort → IC>0 만 강화)
```

### 설계 불변 (3대 원칙)
1. **hard–soft–hard:** 안전·정책(Tradeability 상단 + kill/risk 하단)은 **HARD**, 품질·확신(중단)은 **SOFT score**. 안전을 score 로 녹이면 안 됨(높은 EQS 가 kill_switch 이기면 안 됨).
2. **Feature → IC → Calibration → 그다음 Score** (Score 는 *마지막*). 데이터 없는 가중합성 = conviction AUC 0.49 재방. 각 feature 의 **단독 net-R 변별(IC)** 측정 → IC>0 만 결합.
3. **Thesis-Exit 는 Layer B(보유 논리) 무효화만** — **구조 무효화**(4H MSS flip·major S/R lost·liquidity thesis broken·macro regime change)만 사유. ❌금지: RSI·MACD·5m 풀백·거래량 감소(=Noise Exit, 과거 TIME_STOP 함정 [[feedback_early_exit_opportunity_cost]]).

### Layer A vs Layer B (대표님 통찰 2026-06-14)
| | Entry Thesis (A) | Position Thesis (B) |
|---|---|---|
| 질문 | 왜 *들어갔나* | 왜 *들고 있나* |
| 예 | 4H 저항 거부 | 4H 하락 구조 유지 |
| 수명 | 진입 시 소비 | 보유 내내 |
| 감시 주체 | (진입 게이트) | **Thesis-Exit** |
→ A/B 미분리 시 "진입근거 사라졌다"고 트리거 소비 즉시 청산하는 버그. ThesisBuilder 가 진입 시 **invalidation_conditions(=B)**를 함께 발행하고 position_monitor 가 매틱 검사.

## 2. 현실 상태 지도 (실코드 대조 2026-06-14, 5-에이전트 + flow-verify)
- ✅ **LIVE 게이트:** EMA 다중TF 추세 + regime 방향(block_long/short) · zone S/R 진입좌표 · zone WATCH→APPROACH→ENTER_1/2 자동발주(저널 leg1 199·leg2 29) · 시그널=방향만(geometry는 S/R) · executor 풀게이트(kill/dup/fee/SEQ/regime_side/risk) · **D3 Worst-Pocket veto(방금 배선, 배포대기)**.
- 🟡 **observe(계측만):** 통합 구조맵(btc_multitf_state)·통합 zone_map·단기TF 추세·Scenario 확률·EQS·EV·MSS·eligibility·청산맵(레버리지 추정).
- 🔴 **미배선/약함:** Tradeability 통합 상태값(조각은 존재)·Thesis-Invalidation Exit(position_monitor 훅 0)·볼밴(거시경로 부재)·진짜 청산맵(실시간 OI).
→ **격차 = "설계"가 아니라 "enforce + 캘리브레이션".** 대부분 코드로 존재, observe 단계.

## 3. 구현 우선순위 (대표님 확정 2026-06-14)
```
1. Hard Veto (ADA 방지) = D3 Worst-Pocket Eliminator      ✅ 구현완료(배포대기)
2. Tradeability State 통합 (흩어진 상위차단 → 단일 상태값)   ← 다음
3. Thesis Exit (Layer B 구조무효화 청산)
4. Feature별 IC 측정 (Feature Registry)
5. EQS 생성 (IC>0 feature 만 가중)
6. EV 생성 (확률 forward 캘리브 후)
7. Score Engine (최종 통합)
```
- **1~3 = 즉시 수익곡선 영향**(자해 제거 + 논리 청산). **4~7 = 데이터 누적 필요** → 캘리브 데이터는 *지금 병렬 observe 수집*, enforce 는 나중.
- ❌ **EQS→EV→Score 를 먼저 만들지 말 것.** `Feature → IC → Calibration → EQS → EV → Score` 순서 엄수(원칙 2).

## 4. 안전 불변 (불가침)
실거래 절대차단(paper/testnet only) · kill_switch should_block 우회 금지 · 심볼 제한 · codex_required 영역(order/risk/sizing/liquidation/SL/portfolio/broker/gate/learning) 변경 시 Codex|deep-review S0/S1 게이트.
