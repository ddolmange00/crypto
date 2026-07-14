---
type: research
status: active
updated: 2026-07-05
component: entry
tags: [crypto, entry, research]
---

# 07_entry — 자료조사·근거

> 진입 결정·게이트·발주(EV·순노출·등급·사이징·broker)의 설계 근거. 실코드·문헌·백테 근거 누적.
> ★★review_priority(order-path·사이징·broker) — findings=실코드 대조 후 채택(0-A).

## 발주·브로커 안전 invariant (execute/execution 감사 — 코드증명)
- ⭐**mainnet 실거래누수 0(3중 게이트)**: allowlist=`("https://demo-fapi.binance.com",)`(settings.py:14) → settings.validate·broker `__init__`·client `__init__` 전부 raise. `_base_url` init 후 불변. production=`BinanceFuturesVirtualBroker(settings)`. mainnet `fapi.binance.com` 참조는 전부 공개 GET 마켓데이터(klines/funding/OI/ticker — 정책 허용), 주문/서명 0.
- **킬스위치 우위**: broker=게이트 로직 0(dumb execution). 전 발주가 `evaluate_order`/`submit_order_with_risk_gate` 상류 경유. `.submit_order(` 전수(executor.py:967 직전 evaluate_order:949·risk_submit.py:67·event_reduce None-branch=유일 raw, ALL_BLOCK fix).
- **방향 hard-veto 0(도리#1)**: regime_side(veto 제거·품질점수만)·over_extension(observe)·support_resistance(setup 방향=도리 SSOT)·reversal_entry(추세전환 setup-invalidation quality veto, 지지반등롱 carve-out).
- **paper 회계 부호**: long realized=(fill−entry)·qty·short=(entry−fill)·qty 정확. fee·평단가중·부분청산·one-way preflight 정확.
- **precision**: apply_lot_size ROUND_FLOOR(qty up 불가), reduce_only qty 인플레 불가.

## order execution SOTA (exa: Deribit·BitMEX/Nautilus)
- **post-only(GTX)**: 크로스 시 price-slide 또는 reject mode. CRYPTO `post_only=True`→`timeInForce=GTX`(binance_virtual.py:1557), 현재 GTX-reject를 REJECTED로 collapse(reason 구분 없음=telemetry 아이디어).
- ⭐**client_order_id 멱등**: 동일 coid 재제출=duplicate reject(Binance `-4116`). idempotent replay 보장 아님 → 재시도 시 coid 재사용해야 중복체결 차단. → coid 멱등 S1 수정안 근거.
- **partial fill**: 누적체결 보존, realized 회계=executedQty 기준.

## scale-in / 진입실행 SOTA (exa: Pomegra·NexusFi·QuantStrategy)
- **legging-in**: 풀포지션 tranche 분할(3~4개 적정), 기술레벨 앵커, 첫 tranche=probe.
- ⭐**constant-maximum-loss**(NexusFi): tranche 추가마다 stop 타이트닝→총위험 budget 이하 → averaging-down blowup 방지 = 프로젝트 `leg_risk_budget.py` Σrisk=budget 불변식과 동일(SOTA가 기존 토대 검증).
- ⚠️ SOTA 주류=add to winners(위로 추가), 대표님 leg2=지지선 풀백 아래로 추가 → **SL이 leg2 아래일 때만 scale-in(아니면 물타기)**. 프로젝트 setup 철학(지지롱/저항숏)에 정합.
- **partial-fill 함정**: leg2 일부만 체결→따라가지 말고 작은 포지션 수용(leg1-only 관리).
- → **blended-평단 RR 게이트**는 scale-in 문헌에 grounding. novel=평단 RR로 *게이트 통과*(fill≈0 치료). 설계 SSOT=`ENTRY_ORDER_REDESIGN.md §7`.

## 등급→사이징 SOTA + §a grounding (exa 2026-06-28)
- 등급=edge 검증도 proxy. 고등급=검증된 큰 edge→큰 Kelly 분수, 저등급=노이즈→작은 분수. **소표본 shrinkage**(James-Stein: 등급별 edge를 글로벌 prior로 축소)로 소표본 노이즈의 사이즈 증폭 차단.
- ⭐**G1 심층해부**(2026-06-29): analysis_score base=`confluence.analyze_snapshot`(score=50+weighted_score×12+bias×0.35, "롱 기준")=**방향-편향 점수**. 역추세(하락장 롱) 셋업은 weighted_score 음수로 50−47≈3 붕괴→funnel 6~34. 절대 cutoff 64를 방향점수에 걸면=**사실상 directional veto(도리#1 위반이 채점에 매립)**. → 분위수 등급 + side-neutral cond_sat 권위가 정답.

## SEQ 진입품질 근거 (seq_quality.py — risk 폴더 거주하나 진입품질 본질)
- SEQ 4-mode(ENTER_NOW/ENTER_LIMIT/QUEUE_PULLBACK/SKIP): 발화 후 시간 경과 + 가격 드리프트 + RVOL + 실시간 R:R 4축 분기. 학술: Heston-Korajczyk-Sadka(2010) 모멘텀 처음 30분 최강→age 감쇠. Volume Dry-Up(RVOL 압축)=풀백 진입 핵심 필터. "얇은 추격"(가격↑+RVOL<1.0)=기관 매수 없는 스파이크→QUEUE.
- ⚠️ [[project_seq_rr_gate_lock]]: 게이트 문턱(1.5/2.0)≥설계 천장(1.5R)이 QUEUE_PULLBACK 마진락 원인 — RR 하드컷 폐지→EV 개편의 직접 동기.

## Codex 독립검수 findings (누적)
- facade blended-RR 설계 S1 5건(thread 019eebc5): leg분할 미배선(F2+F3 원자 필수)·leg1-only 손절 실재·duplicate carve-out 좁게·학습 오염차단(planned vs actual)·born_pct 유지.
- coid 멱등(thread 019eec9d, 2패스): deterministic coid seed=scenario_id 단독(decision_id 변동성 제외), reconcile MARKET 전용(LIMIT maker leg2 orphan 방지). pytest 5617 PASS.

## 미해결·후속 (order-path=codex_required + 2-lens REFUTE)
- RR 하드컷 폐지→EV 개편(승률×RR) — order-path·사이징, 2-lens REFUTE.
- 분위수 등급 경계·n 임계·shrinkage 계수 = funnel 데이터 정합(0-A, design-first-data-last).
- coid 멱등 대표님 sign-off 대기.
- 심볼당 방향 충돌 순노출 조정 신설.
- duplicate-guard fail-direction 통일 · post-only reject telemetry · slippage walk-aware size cap(Stage-2).

## 2026-07-05 — 외부 SOTA 교차검증: EV 프레임워크·shrinkage 정본 대조 (전면 감사 자료조사 트랙)

- **EV 게이트 정본 정합**: `Expectancy = 승률×평균이익 − 패율×평균손실`(Van Tharp 정본). "EV≤0 이면 어떤 사이징·규율로도 수익 불가" = EV>0 이 사이징보다 상위 필요조건. 승률 단독 무의미 — **승률×RR 이 축**(우리 EV Stage-1 축과 동일). 표본 최소 30, 명료하려면 100~200 거래. 출처: [Van Tharp expectancy](https://vantharpinstitute.com/tharp-think-trading-concepts/) · [승률×RR 상호작용](https://journalplus.co/learn/guides/win-rate-vs-risk-reward/).
- ⭐**shrinkage 식 = Bühlmann credibility 와 정확 동형**: 우리 `prior+(raw−prior)·n/(n+k)` 는 Bühlmann Z=n/(n+k)(k=EPV/VHM) 그 자체이며 Beta-Binomial 후행평균과 같은 것의 두 얼굴 — Bailey(1950)·Mayerson(1964)이 베이지안 정확해임을 증명한 확립 정본(임의 발명 아님). **k 는 임의 튜닝이 아니라 EPV/VHM(셋업내분산/셋업간분산)으로 이론 정박 가능** → Stage-2 k 산정의 이론 경로(커밋 8fa632f 방향 재확인). 출처: [Bühlmann 정본(openacttexts)](https://openacttexts.github.io/Loss-Data-Analytics/ChapCredibility.html) · [CAS 스터디노트](https://thecasinstitute.org/wp-content/uploads/2019/01/Exam-3-Study-Note-Credibility01162019.pdf) · [Beta-Binomial priors](https://optimumsportsperformance.com/blog/using-beta-binomial-regression-to-set-priors-for-different-sample-sizes/).
- **fill 모델 경고(외부합의 → probe 대상)**: limit 주문은 **adverse selection**("fill and be killed" — 질 주문은 잘 채워지고 이길 주문은 안 채워짐)으로 touch-fill 가정 백테/페이퍼 승률이 체계적 과대평가. → PaperBroker resting LIMIT touch vs penetration probe(plan.md P2)의 직접 근거. perp funding = 월 수 % carry → EV 게이트 funding-drag 반영 여부 probe. 출처: [arXiv 2407.16527](https://arxiv.org/pdf/2407.16527) · [arXiv 2502.18625](https://arxiv.org/pdf/2502.18625).
