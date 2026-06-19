---
type: reference
title: "진입 관리·주문 실행 (타이밍·메이커/테이커·슬리피지) — GitHub 자료 수집"
topic: entry_execution
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/entry_execution]
---

# 진입 관리·주문 실행 (타이밍·메이커/테이커·슬리피지) — GitHub 핫 자료

> **요약**: 우리 봇은 메이커 진입(post-only/GTX crossing 가드 `maker_entry.py`), 주문 lifecycle(`pending_maker_*`), reduce-only STOP/TP, 슬리피지 orderbook-walk(`slippage_model.walk_order_book` = limit-order-book의 impact-curve와 동형), 비용 SSOT(`cost_model`), ghost-drop reconciliation(`external_close_accounting` + `position_adopter`), 2-pass 진입 상태머신(`scenario_queue`: WATCH→APPROACH→ENTER + runaway/TTL abort)을 이미 손으로 구현해 보유 수준이 높다. 진짜 새로 훔칠 가치는 (1) hftbacktest의 큐포지션 기반 체결확률 모델(우리 `maker_fill_simulator`는 봉-기반 touch/through 근사에 머묾 — fill-rate 편향 캘리브레이션 레퍼런스), (2) order-book imbalance→reservation price→inventory skew 공식으로 maker 진입 limit을 동적 skew(현재 `maker_entry`는 best_bid/ask 고정 부착, imbalance는 `orderbook.py`에 있으나 진입가에 미연결), (3) microprice/impact-curve(bps) 정량 슬리피지·toxic-fill 역선택 진단이다. nautilus의 reconciliation 의미론은 대조 검증용. VWAP/TWAP/POV 시간-슬라이싱 실행 스케줄러는 우리에 없으나(우리는 ladder 2-leg + MARKET 단발 위주) 소형 진입 규모상 우선순위 낮음. passivbot의 마틴게일 더블다운은 파산선-사수 정책 위반으로 차용 금지.

## ⭐ 먼저 볼 것
- **nkaz001/hftbacktest** — 큐포지션 기반 체결확률 모델로 우리 봉-기반 `maker_fill_simulator`의 fill-rate 편향을 캘리브레이션할 최우선 레퍼런스.
- **mansoor-mamnoon/limit-order-book** — microprice·impact-curve(bps)·VWAP/TWAP/POV 슬라이싱으로 우리 `slippage_model`·`price_metrics` 슬리피지 진단을 정량 보강.
- **AymenCode/Avellaneda-Stoikov-Market-Making** — reservation price·optimal spread 공식을 교과서적 파이썬으로 흡수, `maker_entry`의 inventory/imbalance 기반 동적 skew 도입 1차 학습.
- **nautechsystems/nautilus_trader** — LiveExecutionEngine reconciliation 의미론으로 우리 ghost-drop 회계 갭을 대조 검증.

## 📦 자료 목록

### 1. [nkaz001/hftbacktest](https://github.com/nkaz001/hftbacktest) — ~4.2k ✅
- **분류**: framework
- **한줄**: Rust+Python 고빈도/마켓메이킹 백테스트 엔진. 지정가 주문의 큐 포지션·피드/주문 레이턴시·L2/L3 호가 복원까지 모델링하는 업계 최고 수준의 체결 시뮬레이터.
- **핵심 기법**: 주문 큐 포지션 인지 체결 모델(power probability queue model, 파라미터 2~3), 피드 레이턴시 + 주문 레이턴시 분리 모델(provided model 또는 custom), L2 Market-By-Price / L3 Market-By-Order 풀 호가북 재구성, reservation price = mid + c1·alpha(order book imbalance), inventory skew = fair - skew·normalized_position, order book imbalance 알파(롤링 표준화된 ∑Q_bid - ∑Q_ask), grid trading + queue-position 최적화 GLFT/risk-skew 마켓메이킹 예제, Numba JIT 파이썬 경로(Binance/Bybit 실데이터 예제)
- **우리 프로젝트**: **적용가능** → `scripts/maker_fill_simulator.py · engine/execute/execution/maker_entry.py`
  - `maker_fill_simulator.py:13-19` 가 메인넷 1m 봉의 'touch/through' 근사로만 fill 판정 — hftbacktest의 큐포지션 power-probability 모델 같은 큐-인지 체결확률은 미보유(grep 결과 queue_position/microprice 없음). 봉모델 fill-rate 편향 캘리브레이션 레퍼런스로 훔칠 가치 있음. · 우리 봇의 maker_entry.py / slippage_model.py / cost_model.py / trigger_price.py가 '메이커 주문이 실제로 체결되는가'를 추정-기반으로 다루는데, hftbacktest의 큐포지션 기반 체결확률 모델은 우리 maker_fill_study(메모리 project_maker_fill_study)의 봉-모델보다 정밀한 fill 확률 추정 레퍼런스. imbalance→reservation price→inventory skew 공식은 우리 regime_side_gate/scenario_fire의 진입 가격 결정 로직에 직접 이식 가능.

### 2. [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) — ~23.5k ✅
- **분류**: framework
- **한줄**: Rust-native, 이벤트 기반 production-grade 멀티-venue 트레이딩 엔진(파이썬 엣지). 결정론적 연구↔라이브 패리티 + 라이브 execution reconciliation이 강점.
- **핵심 기법**: Execution reconciliation(외부 거래소 주문/포지션 상태를 내부 이벤트 상태와 정합 — LiveExecutionEngine 전용), Time-in-force: IOC/FOK/GTC/GTD/DAY/AT_THE_OPEN/AT_THE_CLOSE, execution instructions: post-only/reduce-only/iceberg, contingency orders: OCO/OUO/OTO(One-Cancels/Triggers-Other), 결정론적 event-driven 아키텍처로 백테↔라이브 코드 무변경 패리티, REST/WebSocket 모듈러 어댑터(CEX/DEX 통합)
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/external_close_accounting.py · engine/execute/execution/position_adopter.py · engine/execute/execution/binance_virtual.py(reconcile) · engine/execute/execution/pending_maker_lifecycle.py`
  - `external_close_accounting.py:1-24` 가 ghost-drop(native STOP·외부 청산)을 userTrades SSOT로 회계 정합하는 reconciliation을 이미 직접 구현. post-only(GTX)·reduce-only·STOP_MARKET/TAKE_PROFIT_MARKET도 binance_virtual에 보유. 미보유=OCO/OTO/iceberg·IOC/FOK/GTD(grep 없음) → 의미론 대조·표준화 레퍼런스로 부분 가치. · 우리 봇의 external_close_accounting.py / position_adopter.py / reconcile_runtime(거래소 native STOP·외부 청산 정합)이 직접 손으로 구현한 reconciliation을, nautilus의 LiveExecutionEngine reconciliation 설계와 대조하면 ghost-drop 회계(메모리 CRYPTO_GHOST_DROP_ACCOUNTING) 갭 보강 레퍼런스가 됨. OCO/OTO/iceberg/post-only 주문 의미론은 우리 pending_maker_lifecycle 표준화 참고용. 23.5k별·2026-06-08 릴리스로 가장 활발.

### 3. [enarjord/passivbot](https://github.com/enarjord/passivbot) — ~2k ✅
- **분류**: framework
- **한줄**: Bybit/Binance/OKX/Hyperliquid 등 영구선물용 maker-only 그리드 마켓메이커 봇(Python+Rust). 지정가 주문 lifecycle과 트레일링 진입/청산이 핵심.
- **핵심 기법**: maker-only 지정가 그리드(taker 회피, 메이커 수수료/리베이트 활용), trailing entry(가격이 임계 돌파 후 지정% 되돌림 대기 → 진입), 동적 close order 재가격(갱신된 평균 진입가 기준 TP markup 재계산), Rust orchestrator로 live↔backtest 주문 계획 일관성, wallet exposure limit / unstucking(손실 포지션 점진 실현), forager(동적 시장 선택)
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/pending_maker_lifecycle.py · engine/execute/execution/pending_maker_finalizer.py · engine/execute/execution/scenario_queue.py · engine/execute/execution/pullback_queue.py`
  - maker-only lifecycle은 pending_maker_*로, trailing entry(임계 돌파 후 되돌림 대기)는 pullback_queue.py(k×R 되돌림 target)와 scenario_queue.py(WATCH→APPROACH→ENTER + runaway abort)로 이미 보유. trailing-entry 미세조정 패턴만 차용 여지. ⚠️마틴게일 더블다운은 파산선-사수 정책 위반→차용 금지 영역. · 우리 봇이 pending_maker_submit/finalizer/cancel/lifecycle로 메이커 주문 생애주기를 직접 구현한 만큼, passivbot의 maker-only lifecycle + trailing entry(임계 돌파 후 되돌림 대기) 패턴은 우리 entry_reprice.py / pullback_queue.py / scenario_queue.py의 진입 타이밍 로직과 직접 비교·차용 가능. 단 passivbot의 마틴게일 더블다운은 우리 정책(파산선 사수)과 충돌 → 차용 금지 영역. 2026-05 릴리스로 활발.

### 4. [javifalces/HFTFramework](https://github.com/javifalces/HFTFramework) — ~296 ✅
- **분류**: paper-impl
- **한줄**: Avellaneda-Stoikov 마켓메이킹을 심층강화학습으로 개선한 연구 프레임워크(논문 'Alpha-AS' 구현). L2 틱 백테스트가 라이브 코드와 동일.
- **핵심 기법**: Alpha-AS-1/2: 신경망이 가격을 직접 정하지 않고 risk aversion(γ) 파라미터만 튜닝, A-S 초기 파라미터를 유전 알고리즘으로 최적화, random forest 피처 중요도 기반 state 설계, L2 틱 데이터 백테스트(라이브와 동일 코드베이스 = 패리티), BTC-USD 30일 데이터로 검증
- **우리 프로젝트**: **검토필요** → `engine/execute/execution/regime_side_gate.py · engine/execute/execution/over_extension_gate.py · engine/decide/signal/engine_profile.py(conviction)`
  - '가격을 직접 정하지 말고 risk-aversion 파라미터만 적응 조정' 통찰은 우리 conviction→sizing/게이트 적응화 설계와 인접하나, Java 기반(파이썬 2.7%)이라 직접 이식 불가 + 우리 conviction은 AUC≈0.49로 변별력 미확보 상태(메모리 project_conviction_uninformative) → 적용가치 모호, 설계패턴만 추가조사 필요. · 우리 봇의 regime_side_gate / over_extension_gate가 '얼마나 공격적으로 진입할지'를 게이트로 다루는데, HFTFramework의 핵심 통찰(가격을 직접 정하지 말고 risk aversion 파라미터만 적응 조정)은 우리 conviction→sizing 또는 maker 스프레드 적응화의 설계 패턴 참고. 주의: Java 기반(파이썬 비중 2.7%)이라 직접 코드 이식보다는 알고리즘/공식·state-action-reward 설계 차용. 296별·활발.

### 5. [CodingNoob234/deribit-marketmaker-rest](https://github.com/CodingNoob234/deribit-marketmaker-rest) — ~22 ✅
- **분류**: paper-impl
- **한줄**: Avellaneda-Stoikov + gradient boosting(LightGBM)으로 변동성·방향성을 예측해 스프레드 폭과 quote skew를 동적 조정하는 Deribit 마켓메이커(REST).
- **핵심 기법**: LightGBM 변동성 예측 모델 → A-S 스프레드 폭 입력, gradient boosted 방향성 예측 → quote skew(fair value 대비 비대칭), data collection → feature engineering → model train → backtest → live 파이프라인, Deribit REST 주문 발주
- **우리 프로젝트**: **검토필요** → `engine/observe/scanner|analysis(funding/OI/LSR/CVD/taker_flow) · scripts/maker_fill_simulator.py`
  - 'ML 예측→A-S 스프레드/skew 입력' 아키텍처는 참고가치 있으나, 개발자가 toxic-fill로 unprofitable 명시 → 우리에겐 코드보다 '메이커는 informed flow에 역선택당한다'는 교훈이 maker_fill_simulator.py:5-9의 adverse-selection 검증과 직결되는 1차 가치. 별 22로 코드 빈약. · 우리 봇이 funding/OI/LSR/CVD/taker_flow 등 마이크로구조 신호를 이미 수집(engine/observe/scanner|analysis)하는데, 이 repo의 'ML 예측을 A-S 공식의 스프레드/skew 입력으로 연결'하는 아키텍처는 우리 신호→진입가격(maker_entry trigger_price) 매핑 패턴 참고. 단 개발자가 '현 설정은 unprofitable(타거래소 모니터링 부재로 toxic fill)'이라 명시 → 교훈(메이커는 informed flow에 역선택당함)이 오히려 우리 maker_fill_study의 toxic-fill 리스크 검증에 유용. 별 22로 작음, 코드보다 설계·교훈 가치.

### 6. [mansoor-mamnoon/limit-order-book](https://github.com/mansoor-mamnoon/limit-order-book) — ~62 ✅
- **분류**: library
- **한줄**: C++ 코어 + Python SDK 고성능 호가북 엔진. VWAP/TWAP/POV/Iceberg 실행 스케줄러와 마이크로구조 분석(임밸런스·임팩트 곡선)을 함께 제공.
- **핵심 기법**: VWAP(관측 거래량 가중)/TWAP(균등)/POV(목표 참여율, 거래량 미가용 시 TWAP 폴백) 슬라이싱 스케줄러, Iceberg 숨김 슬라이스 재충전, POST_ONLY + STP(self-trade prevention) 플래그, 마이크로구조: microprice(거래량가중 mid)·L1/top-10 imbalance·impact curve(거래크기 버킷별 미래 mid 이동 bps)·Parkinson/Garman-Klass 실현변동성·signed-trade autocorrelation, FIFO per-price-level 매칭·결정론적 스냅샷/리플레이
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/slippage_model.py(walk_order_book) · engine/observe/analysis/orderbook.py(compute_weighted_imbalance) · engine/observe/analysis/vwap.py`
  - `slippage_model.walk_order_book(L141~)` 가 호가북 walk로 평균체결가/slippage_bps를 이미 산출(impact 곡선 동형). 하지만 microprice(거래량가중 mid)·impact-curve를 bps로 정량화하는 진단·VWAP/TWAP/POV 시간슬라이싱 실행 스케줄러는 미보유(grep: microprice/TWAP/POV 실행코드 없음 — vwap.py는 시그널 지표용). · 우리 봇 cost_model.py / slippage_model.py / price_metrics.py / price_divergence.py가 다루는 슬리피지·임팩트를, 이 repo의 impact curve(거래크기→미래 mid 이동 bps)와 microprice 계산으로 정량 보강 가능. VWAP/TWAP/POV 슬라이싱은 우리가 단일 진입 위주라 미보유 → 대형 진입 분할(ladder_plan.py 확장) 시 직접 참고. 별 62로 작지만 실행 알고리즘 코드가 구체적이고 검증가능(SHA256 재현성).

### 7. [AymenCode/Avellaneda-Stoikov-Market-Making](https://github.com/AymenCode/Avellaneda-Stoikov-Market-Making) — unknown ⚠️미검증
- **분류**: paper-impl
- **한줄**: Avellaneda–Stoikov 확률제어 모델의 깔끔한 파이썬 구현 + 몬테카를로 시뮬레이션(주문흐름·인벤토리 동역학·리스크 분석·모델 확장).
- **핵심 기법**: A-S reservation price 및 optimal bid-ask spread 폐형해, 주문흐름/인벤토리 동역학 몬테카를로 시뮬, risk aversion(γ) 민감도 분석(γ→0이면 공격적 quote), execution risk / inventory risk 분리 분석
- **우리 프로젝트**: **적용가능** → `engine/execute/execution/maker_entry.py · engine/execute/execution/regime_side_gate.py · engine/observe/analysis/orderbook.py`
  - `maker_entry.compute_maker_entry_price(L69~)`는 best_bid/ask에 고정 부착(offset_ticks만)일 뿐 inventory(포지션 heat)·imbalance 기반 reservation-price skew가 없음. orderbook.py에 compute_weighted_imbalance는 있으나 진입가 산정에 미연결 → A-S reservation price/optimal spread 공식 도입 1차 학습 가치(코드 작아 빠른 흡수). · Avellaneda-Stoikov의 reservation price·optimal spread 공식을 교과서적으로 읽기 좋은 파이썬 구현. 우리 maker_entry.py가 진입 지정가를 정할 때 'inventory(현 포지션 heat)에 따라 quote를 skew'하는 reservation-price 개념을 도입할지 검토하는 1차 학습 자료. 코드 규모 작아 빠르게 흡수 가능. 별수는 unverified(WebFetch 미수행, 검색 스니펫 기반).

### 8. [StateOfTheArt-quant/awesome-high-frequency-trading](https://github.com/StateOfTheArt-quant/awesome-high-frequency-trading) — ~152 ✅
- **분류**: awesome-list
- **한줄**: 마켓 마이크로구조 + 실행 알고리즘 학술 자료(책·강의·논문·연구자) 큐레이션. '1. Market Microstructure and Algorithmic Trading (Execution)' 섹션 중심.
- **핵심 기법**: 거래비용·슬리피지 이론, 최적 실행 알고리즘(Almgren-Chriss 등) + VWAP 벤치마킹/실행품질 분석, 호가북 동역학·시장 분절·HFT, U Chicago/CMU/UIUC 실행전략 강의·J.P. Morgan AI Research 등 기관 자료
- **우리 프로젝트**: **적용가능** → `engine/execute/execution/cost_model.py · engine/execute/execution/slippage_model.py · engine/execute/execution/triple_barrier.py`
  - 우리 cost_model/slippage_model/triple_barrier는 공식 구현은 있으나 Almgren-Chriss 최적실행·VWAP 실행품질 등 '왜 이 공식인가'의 이론 1차출처가 코드주석에 없음 → 큐레이션 리스트가 이론 근거 보강용으로 유용(코드 아닌 reference 가치). · 우리 봇의 cost_model/slippage_model/triple_barrier가 '얼마에 체결되고 얼마 손해보는가'를 다루는 이론적 근거를 잡을 때, 이 리스트의 Almgren-Chriss(최적 실행)·VWAP 실행품질 자료가 출발점. 코드보다 '왜 이 공식인가'의 1차 출처. 별 152로 작지만 실행 전용 큐레이션이라 신호 높음.

### 9. [jesse-ai/jesse](https://github.com/jesse-ai/jesse) — ~8k ✅
- **분류**: framework
- **한줄**: 널리 쓰이는 파이썬 크립토 트레이딩 프레임워크. lookahead 없는 백테스트 + 부분체결 + 시장/지정/스톱 주문 자동 선택이 강점.
- **핵심 기법**: 주문 타입 자동 선택(market/limit/stop) — 진입가가 현재가보다 유리하면 limit, 아니면 market, partial fills(다중 주문 진입/청산), TP/SL 동시 설정 + 포트폴리오 사이징 유틸(size_to_qty), look-ahead bias 없는 백테스트·멀티 TF/심볼
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/executor.py(maker_entry 배선 L1136·L1243) · engine/execute/execution/scenario_fire.py · engine/execute/execution/low_vol_entry_gate.py`
  - `executor.py`가 maker_entry_enabled로 maker(post-only LIMIT)/taker(MARKET) 분기를 이미 배선(submit_post_only_limit_and_reserve). 단 jesse의 '진입가 유불리에 따른 order-type 자동선택'은 per-engine flag(maker_entry_engine_enabled) 방식과 달라 단순화 레퍼런스로 부분 가치. lookahead-free 부분체결 회계는 exit_accounting.py 대조용. · 우리 봇의 executor.py가 진입 시 maker(limit)/taker(market)를 결정하는데, jesse의 '진입가 유불리에 따른 주문타입 자동 선택' 패턴은 우리 maker_entry vs 즉시 진입 결정 로직(low_vol_entry_gate/entry_distance_floor)의 단순화 레퍼런스. partial fill 회계는 우리 partial_exit.py/exit_accounting.py 대조용. 슬리피지/메이커 수수료 세부는 README에 불명확(코드 확인 필요) → 보조 참고.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | nkaz001/hftbacktest | 적용가능 | `scripts/maker_fill_simulator.py · engine/execute/execution/maker_entry.py` | `maker_fill_simulator.py:13-19` 가 메인넷 1m 봉의 'touch/through' 근사로만 fill 판정 — hftbacktest의 큐포지션 power-probability 모델 같은 큐-인지 체결확률은 미보유(grep 결과 queue_position/microprice 없음). 봉모델 fill-rate 편향 캘리브레이션 레퍼런스로 훔칠 가치 있음. |
| 2 | nautechsystems/nautilus_trader | 부분보유 | `engine/execute/execution/external_close_accounting.py · engine/execute/execution/position_adopter.py · engine/execute/execution/binance_virtual.py(reconcile) · engine/execute/execution/pending_maker_lifecycle.py` | `external_close_accounting.py:1-24` 가 ghost-drop(native STOP·외부 청산)을 userTrades SSOT로 회계 정합하는 reconciliation을 이미 직접 구현. post-only(GTX)·reduce-only·STOP_MARKET/TAKE_PROFIT_MARKET도 binance_virtual에 보유. 미보유=OCO/OTO/iceberg·IOC/FOK/GTD(grep 없음) → 의미론 대조·표준화 레퍼런스로 부분 가치. |
| 3 | enarjord/passivbot | 부분보유 | `engine/execute/execution/pending_maker_lifecycle.py · engine/execute/execution/pending_maker_finalizer.py · engine/execute/execution/scenario_queue.py · engine/execute/execution/pullback_queue.py` | maker-only lifecycle은 pending_maker_*로, trailing entry(임계 돌파 후 되돌림 대기)는 pullback_queue.py(k×R 되돌림 target)와 scenario_queue.py(WATCH→APPROACH→ENTER + runaway abort)로 이미 보유. trailing-entry 미세조정 패턴만 차용 여지. ⚠️마틴게일 더블다운은 파산선-사수 정책 위반→차용 금지 영역. |
| 4 | javifalces/HFTFramework | 검토필요 | `engine/execute/execution/regime_side_gate.py · engine/execute/execution/over_extension_gate.py · engine/decide/signal/engine_profile.py(conviction)` | '가격을 직접 정하지 말고 risk-aversion 파라미터만 적응 조정' 통찰은 우리 conviction→sizing/게이트 적응화 설계와 인접하나, Java 기반(파이썬 2.7%)이라 직접 이식 불가 + 우리 conviction은 AUC≈0.49로 변별력 미확보 상태(메모리 project_conviction_uninformative) → 적용가치 모호, 설계패턴만 추가조사 필요. |
| 5 | CodingNoob234/deribit-marketmaker-rest | 검토필요 | `engine/observe/scanner|analysis(funding/OI/LSR/CVD/taker_flow) · scripts/maker_fill_simulator.py` | 'ML 예측→A-S 스프레드/skew 입력' 아키텍처는 참고가치 있으나, 개발자가 toxic-fill로 unprofitable 명시 → 우리에겐 코드보다 '메이커는 informed flow에 역선택당한다'는 교훈이 maker_fill_simulator.py:5-9의 adverse-selection 검증과 직결되는 1차 가치. 별 22로 코드 빈약. |
| 6 | mansoor-mamnoon/limit-order-book | 부분보유 | `engine/execute/execution/slippage_model.py(walk_order_book) · engine/observe/analysis/orderbook.py(compute_weighted_imbalance) · engine/observe/analysis/vwap.py` | `slippage_model.walk_order_book(L141~)` 가 호가북 walk로 평균체결가/slippage_bps를 이미 산출(impact 곡선 동형). 하지만 microprice(거래량가중 mid)·impact-curve를 bps로 정량화하는 진단·VWAP/TWAP/POV 시간슬라이싱 실행 스케줄러는 미보유(grep: microprice/TWAP/POV 실행코드 없음 — vwap.py는 시그널 지표용). |
| 7 | AymenCode/Avellaneda-Stoikov-Market-Making | 적용가능 | `engine/execute/execution/maker_entry.py · engine/execute/execution/regime_side_gate.py · engine/observe/analysis/orderbook.py` | `maker_entry.compute_maker_entry_price(L69~)`는 best_bid/ask에 고정 부착(offset_ticks만)일 뿐 inventory(포지션 heat)·imbalance 기반 reservation-price skew가 없음. orderbook.py에 compute_weighted_imbalance는 있으나 진입가 산정에 미연결 → A-S reservation price/optimal spread 공식 도입 1차 학습 가치(코드 작아 빠른 흡수). |
| 8 | StateOfTheArt-quant/awesome-high-frequency-trading | 적용가능 | `engine/execute/execution/cost_model.py · engine/execute/execution/slippage_model.py · engine/execute/execution/triple_barrier.py` | 우리 cost_model/slippage_model/triple_barrier는 공식 구현은 있으나 Almgren-Chriss 최적실행·VWAP 실행품질 등 '왜 이 공식인가'의 이론 1차출처가 코드주석에 없음 → 큐레이션 리스트가 이론 근거 보강용으로 유용(코드 아닌 reference 가치). |
| 9 | jesse-ai/jesse | 부분보유 | `engine/execute/execution/executor.py(maker_entry 배선 L1136·L1243) · engine/execute/execution/scenario_fire.py · engine/execute/execution/low_vol_entry_gate.py` | `executor.py`가 maker_entry_enabled로 maker(post-only LIMIT)/taker(MARKET) 분기를 이미 배선(submit_post_only_limit_and_reserve). 단 jesse의 '진입가 유불리에 따른 order-type 자동선택'은 per-engine flag(maker_entry_engine_enabled) 방식과 달라 단순화 레퍼런스로 부분 가치. lookahead-free 부분체결 회계는 exit_accounting.py 대조용. |

## 📝 메모
- **미검증 항목**: `AymenCode/Avellaneda-Stoikov-Market-Making` 은 별수 unverified(WebFetch 미수행, 검색 스니펫 기반) — 제목에 ⚠️미검증 표시. 나머지 8개는 verified=true.
- **차용 금지(정책 충돌)**: passivbot의 마틴게일 더블다운은 우리 파산선-사수 정책 위반 → 차용 금지 영역.
- **toxic-fill 교훈**: deribit-marketmaker-rest 개발자가 현 설정 unprofitable(타거래소 모니터링 부재로 toxic fill)이라 명시 → "메이커는 informed flow에 역선택당함" 교훈이 우리 maker_fill_study의 toxic-fill 리스크 검증에 직결.
- **우선순위 낮음**: VWAP/TWAP/POV 시간-슬라이싱 실행 스케줄러는 우리에 없으나(ladder 2-leg + MARKET 단발 위주) 소형 진입 규모상 우선순위 낮음 — 대형 진입 분할(ladder_plan.py 확장) 시점에 재검토.
