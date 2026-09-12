# User document extracted in document order

[P001] CryptoTrader Desk

[P002] 데이터 기반 시나리오·익스포저 제어형암호화폐 자동매매 의사결정 아키텍처

[P003] Design Research Paper / System Architecture Proposal

[P004] 문서 유형

[P005] 개념 설계 및 검증 프레임워크

[P006] 대상 시스템

[P007] CryptoTrader Desk · paper-shadow 자동매매

[P008] 작성 기준

[P009] 2026-09-11 세션 설계 종합

[P010] 검증 상태

[P011] 성능 미검증 · 제안 아키텍처

[P012] 주의: 본 문서는 실거래 수익성을 입증한 연구 결과가 아니라, 데이터 기반 자동매매 시스템의 설계 가설과 검증 계획을 정리한 연구·개발 문서이다.

[P013] 초록

[P014] 본 문서는 24시간 연속 운영되는 암호화폐 선물 paper-shadow 자동매매 데스크를 대상으로, 다원적 시장 데이터 수집 결과를 단일 방향 신호로 축약하지 않고 시장 상태, 시나리오, 전략 허용 범위, 분할 진입 캠페인, 목표 익스포저 및 포지션 관리로 계층화하는 의사결정 아키텍처를 제안한다. 기존의 단일 신호 기반 매매는 상위 시간대 추세와 단기 반등·전환이 충돌할 때 과도한 방향 필터링 또는 빈번한 역추세 손실을 유발할 수 있으며, 분할 진입에서는 주문 단위 위험보상비가 전체 캠페인의 손익 구조를 제대로 표현하지 못한다. 이를 해결하기 위해 본 설계는 Trend Strength와 Reversal Pressure를 독립 축으로 유지하고, Primary / Countertrend / Reversal 시나리오를 동시에 추적하며, 상위 시간대는 거래 방향을 금지하는 필터가 아니라 진입 문턱과 리스크 배수를 조정하는 환경 변수로 사용한다. 또한 단일 Trade 개념을 Campaign–Inventory–Layer 구조로 확장하여 Scout, Confirmation, Conviction 단계의 분할 진입과 부분청산·재진입·헤지를 동일 캠페인 안에서 관리한다. 포지션 의사결정은 Scenario Distribution에서 산출된 Target Exposure와 실제 Net/Gross Exposure의 차이를 줄이는 제어 문제로 재정의한다. 위험관리는 Campaign Risk Budget, Gross Risk, Net Directional Risk, Margin Usage, Liquidation Buffer를 독립 제약으로 관리하며, 추가 진입은 단순 가격 하락이 아니라 새로운 evidence, 시나리오 유효성, 예상 캠페인 가치, 잔여 리스크 예산의 동시 충족 시에만 허용한다. UI 측면에서는 브리핑·관찰·자동매매·백테스트·자가발전의 5개 업무 축을 유지하면서 Evidence Scoreboard, Counter-Evidence, Data Freshness, Evidence Change Timeline, Scenario Distribution, Exposure Ladder, Campaign State를 핵심 시각 요소로 제시한다. 마지막으로 본 설계가 실제 우위를 갖는지 검증하기 위한 calibration, walk-forward, regime-conditioned backtest, execution-cost, Monte Carlo 및 shadow-live 검증 프레임워크를 제안한다.

[P015] 주요어: 암호화폐 자동매매, 시나리오 엔진, 멀티타임프레임, 익스포저 제어, 분할 진입, 캠페인 리스크, 인벤토리 관리, Evidence Engine, Trading Dashboard

[P016] 목차

[P017] 1. 서론

[P018] 2. 문제 정의와 설계 목표

[P019] 3. 전체 의사결정 계층

[P020] 4. Evidence Engine과 Market State

[P021] 5. 멀티타임프레임·전환 탐지

[P022] 6. 시나리오 엔진과 전략 라우팅

[P023] 7. Campaign·Inventory·Layer 기반 분할 진입

[P024] 8. Target Exposure와 양방향 인벤토리 제어

[P025] 9. RR·기대값·증거금·리스크 고도화

[P026] 10. 포지션 상태기계와 청산/재진입

[P027] 11. UI/UX 정보 구조와 핵심 위젯

[P028] 12. 검증 프레임워크

[P029] 13. 한계와 실패 모드

[P030] 14. 향후 연구 과제

[P031] 15. 결론

[P032] 부록 A. 핵심 데이터 스키마

[P033] 부록 B. 의사코드

[P034] 부록 C. 화면별 권장 위젯

[P035] 1. 서론

[P036] 암호화폐 선물시장은 24시간 연속 거래되고 가격, 파생 포지셔닝, 미시구조, 온체인 자금 흐름, 거시경제 이벤트가 동시에 상호작용한다. 사람이 모든 신호를 지속적으로 관찰하기 어렵기 때문에 자동화의 가치는 단순 주문 실행보다 “시장 상태를 지속적으로 재평가하고 포지션 노출을 조절하는 것”에 있다.

[P037] 기존 규칙 기반 자동매매는 대체로 하나의 전략이 하나의 진입 신호와 하나의 손절·익절 규칙을 가진다. 그러나 실제 운용에서는 4시간봉 하락 추세 안에서 15분봉 반등이 발생하고, 동일 방향 포지션도 1차·2차·3차로 나누어 진입하며, 부분청산 후 재진입이 반복된다. 이러한 행동을 단일 Trade 객체로 설명하면 전략, 시나리오, 주문, 포지션 관리의 책임이 뒤엉킨다.

[P038] 본 연구의 목적은 이러한 복합 의사결정을 명시적 계층으로 분리하여, 데이터가 직접 주문을 발화하지 않고 시장 상태와 시나리오를 거쳐 목표 익스포저와 캠페인 관리로 연결되는 구조를 정의하는 것이다.

[P039] 2. 문제 정의와 설계 목표

[P040] 2.1 핵심 문제

[P041] 상위 시간대 하락을 이유로 숏만 허용하면 단기 반등과 초기 전환을 놓칠 수 있다.

[P042] 롱/숏 “확률”이 통계적으로 calibration되지 않은 상태에서 승률처럼 해석될 위험이 있다.

[P043] 분할 진입에서는 1차 주문의 RR과 전체 평균단가 기준 RR이 서로 다른 결과를 만든다.

[P044] 양방향 포지션은 Net Exposure가 작아 보여도 Gross Exposure, 증거금 및 수수료 위험이 커질 수 있다.

[P045] 데이터 소스별 갱신 주기가 달라 동일 스냅샷으로 보이지만 실제로는 시점이 어긋날 수 있다.

[P046] 시각화가 데이터의 양을 늘리는 방향으로만 발전하면 “지금 무엇을 해야 하는가”가 더 불명확해진다.

[P047] 2.2 설계 목표

[P048] 1. 원천 데이터, feature, evidence, market state, scenario, setup, trigger, campaign, position management를 명확히 분리한다.

[P049] 2. 상위 시간대는 방향 금지 필터가 아니라 전략 허용 강도와 risk multiplier를 조절하는 환경 변수로 사용한다.

[P050] 3. 추세 지속, 역추세 반등, 추세 전환을 동시에 추적하고 상태 전환에 hysteresis를 둔다.

[P051] 4. 분할 진입을 평균단가 개선이 아닌 독립 evidence에 의해 승인되는 Position Layer로 정의한다.

[P052] 5. 주문별 RR에서 Campaign RR과 scenario-weighted expected value로 확장한다.

[P053] 6. UI는 위쪽에 판단, 중간에 근거, 아래쪽에 원천 데이터를 배치하여 즉시성·검증가능성을 동시에 확보한다.

[P054] 3. 전체 의사결정 계층

[P055] 그림 1. 제안된 계층형 의사결정 구조

[P056] RAW DATA   ↓FEATURE / EVIDENCE   ↓MARKET STATE   ↓TREND STRENGTH + REVERSAL PRESSURE   ↓SCENARIO DISTRIBUTION   ↓STRATEGY ROUTER   ↓SETUP → ARMED → TRIGGER   ↓TARGET EXPOSURE   ↓CAMPAIGN / INVENTORY LAYERS   ↓RISK & MARGIN CONTROLLER   ↓EXECUTION → MANAGEMENT → REVIEW

[P057] 이 구조에서 데이터는 주문을 직접 생성하지 않는다. Market State와 Scenario는 무엇을 예상하는지를, Strategy Router는 어떤 유형의 거래를 허용하는지를, Setup/Trigger는 언제 발화할지를, Target Exposure는 어느 정도의 방향 노출을 원하는지를, Campaign Controller는 그 노출을 어떤 주문 조합으로 구현할지를 담당한다.

[P058] 계층

[P059] 책임

[P060] 직접 주문 권한

[P061] Evidence

[P062] 관측값을 방향·강도·신뢰도로 변환

[P063] 없음

[P064] Market State

[P065] 레짐·변동성·유동성·이벤트 상태 요약

[P066] 없음

[P067] Scenario

[P068] 가능한 미래 경로와 무효화 조건 정의

[P069] 없음

[P070] Strategy Router

[P071] 시나리오별 전략 허용/차단

[P072] 없음

[P073] Setup/Trigger

[P074] 실제 진입 가능 조건과 발화 시점 판단

[P075] 조건부

[P076] Target Exposure

[P077] 목표 순노출 결정

[P078] 없음

[P079] Campaign

[P080] Layer 추가/축소/헤지/청산 계획

[P081] 있음

[P082] Risk Engine

[P083] 최대손실·증거금·킬스위치 제약

[P084] 거부권

[P085] 4. Evidence Engine과 Market State

[P086] 4.1 Evidence 범주

[P087] 범주

[P088] 대표 데이터

[P089] 해석 예

[P090] 가격 구조

[P091] HH/HL, LH/LL, 지지·저항, VWAP

[P092] 하방 구조 유지/구조 전환

[P093] 파생

[P094] OI, Funding, Basis, Long/Short

[P095] 신규 숏 유입, 과열, 숏커버

[P096] 체결/호가

[P097] CVD, aggressive buy/sell, depth, spread

[P098] 실제 공격 체결 방향과 유동성

[P099] 청산

[P100] Liquidation cluster/velocity

[P101] 레버리지 집중 구간과 변동성 가속 위험

[P102] 온체인

[P103] 거래소 순유입, stablecoin flow

[P104] 잠재 매도·매수 여력

[P105] 고래

[P106] 대형지갑 노출 변화

[P107] 대규모 포지셔닝 변화

[P108] 거시/뉴스

[P109] CPI, FOMC, NFP, 규제 뉴스

[P110] 이벤트 전후 신뢰도·사이즈 조정

[P111] 4.2 방향 점수와 반대 증거

[P112] 단일 롱/숏 점수는 설명력은 좋지만 전환기에 위험하다. 따라서 Directional Evidence와 Counter-Evidence를 동시에 계산한다. 예를 들어 숏 우위 상태에서도 Spot CVD 반등, bid depth 증가, failed breakdown과 같은 반대 증거를 별도 패널에 노출한다.

[P113] DirectionalScore = Σ (w_i × normalized_evidence_i × freshness_i × quality_i)CounterEvidenceScore = Σ (w_j × opposing_evidence_j × freshness_j × quality_j)

[P114] 중요한 원칙은 score 자체를 승률로 부르지 않는 것이다. 통계적 calibration 이전에는 “확률” 대신 evidence share 또는 scenario weight라는 용어가 안전하다.

[P115] 5. 멀티타임프레임·전환 탐지

[P116] 5.1 시간대별 역할

[P117] 시간대

[P118] 주요 역할

[P119] 예시

[P120] 4H

[P121] Regime

[P122] 상승/하락/박스/Transition

[P123] 1H

[P124] Structure

[P125] 구조 유지·붕괴·reclaim

[P126] 15m

[P127] Setup

[P128] pullback, breakout, divergence

[P129] 5m

[P130] Trigger

[P131] 체결 확인, retest, CVD/OI confirmation

[P132] 1m/틱

[P133] Execution 보조

[P134] spread, depth, slippage, order state

[P135] 멀티타임프레임은 다수결이 아니라 역할 분담으로 해석한다. 4H bearish, 1H bearish, 15m bullish, 5m bullish이면 “하락 레짐 내 단기 반등”으로 읽고, 1H 구조 전환과 15m higher-low가 동반되면 “전환 후보”로 격상한다.

[P136] 5.2 Trend Strength와 Reversal Pressure

[P137] TrendStrength ∈ [-1, +1]ReversalPressure ∈ [-1, +1]예: TrendStrength = -0.74 (bearish)    ReversalPressure = +0.58 (bullish)

[P138] 두 축을 분리하면 4시간 하락장에서 롱을 완전히 차단하지 않으면서도, Countertrend Long에는 더 높은 진입 임계값과 낮은 risk multiplier를 적용할 수 있다.

[P139] 5.3 Transition Regime과 Hysteresis

[P140] 레짐은 TREND_UP, TREND_DOWN, RANGE, TRANSITION, EVENT와 같이 구분한다. Transition은 이전 추세가 약화되었지만 반대 추세가 아직 확정되지 않은 상태다. 진입과 해제 임계값을 다르게 두는 hysteresis는 점수의 작은 진동에 따라 시나리오가 반복적으로 뒤집히는 현상을 줄인다.

[P141] SHORT activation > 0.60SHORT maintain   > 0.48SHORT invalidate < 0.40

[P142] 6. 시나리오 엔진과 전략 라우팅

[P143] 6.1 동시에 유지되는 시나리오

[P144] 시나리오

[P145] 정의

[P146] 대표 전략

[P147] Primary / Continuation

[P148] 현재 레짐의 추세 지속

[P149] breakdown, pullback continuation

[P150] Countertrend

[P151] 상위 레짐 반대의 단기 반등/되돌림

[P152] sweep-reclaim, divergence rebound

[P153] Reversal

[P154] 상위 구조 자체의 전환

[P155] structure break + retest, failed continuation

[P156] Range / No-trade

[P157] 방향 우위 미약·압축

[P158] mean reversion 또는 관망

[P159] 시나리오는 On/Off보다 weight distribution으로 관리하는 것이 유리하다. 예를 들어 Continuation 0.55, Countertrend 0.28, Reversal 0.17에서, failed breakdown과 spot CVD reversal이 발생하면 0.34 / 0.36 / 0.30처럼 질량이 이동할 수 있다.

[P160] 6.2 Scenario State Lifecycle

[P161] WATCHING → ACTIVE → TRIGGERABLE → COMPLETED                ↘ INVALID / EXPIRED

[P162] 각 시나리오는 생성 시각, 유효 기간, 무효화 조건, 필요한 데이터 신선도, 허용 전략 목록을 가진다. 오래된 시나리오가 자동으로 살아남지 않도록 expiry를 명시한다.

[P163] 6.3 Strategy Router

[P164] if scenario == bearish_continuation:    enable = [breakdown_short, retest_short, momentum_short]elif scenario == failed_breakdown:    enable = [reclaim_long, sweep_reversal_long]elif scenario == range:    enable = [mean_reversion] or NO_TRADE

[P165] 7. Campaign·Inventory·Layer 기반 분할 진입

[P166] 7.1 Trade에서 Campaign으로

[P167] 분할 진입, 부분청산, 재진입, 헤지를 하나의 단일 Trade로 표현하면 의사결정 원인을 잃기 쉽다. 본 설계는 상위 객체인 Campaign을 두고 내부에 다수의 Position Layer와 Exit/Reduce event를 포함한다.

[P168] CAMPAIGN├─ Layer 1: SCOUT├─ Layer 2: CONFIRMATION├─ Layer 3: CONVICTION├─ Partial Reduce├─ Re-add├─ Hedge└─ Final Exit

[P169] 7.2 추가 진입의 원칙

[P170] 추가 진입은 손실 확대나 평균단가 개선을 이유로 발생해서는 안 된다. 가격이 불리하게 움직였더라도 새로운 evidence가 시나리오를 강화하고, 해당 Layer 전용 setup이 충족되며, 잔여 risk budget과 margin buffer가 충분할 때만 승인한다.

[P171] LayerAddAllowed =    price_zone_reachedAND scenario_validAND new_evidence_confirmedAND campaign_risk_remaining > 0AND margin_buffer_healthyAND expected_campaign_value > threshold

[P172] 7.3 Layer 역할

[P173] Layer

[P174] 의미

[P175] 예시 Risk Allocation

[P176] 특징

[P177] Scout

[P178] 탐색적 초기 노출

[P179] 20%

[P180] 확신 낮음, 빠른 취소 가능

[P181] Confirmation

[P182] 시나리오 강화 후 추가

[P183] 30%

[P184] 새 evidence 필요

[P185] Conviction

[P186] 구조 확인 후 핵심 노출

[P187] 50%

[P188] 가장 강한 조건, 추가 후 FULL 가능

[P189] 위 배분은 예시이며 고정 규칙이 아니다. 중요한 것은 Layer가 가격 거리만으로 자동 발화되지 않는다는 점이다.

[P190] 8. Target Exposure와 양방향 인벤토리 제어

[P191] 8.1 매수/매도 신호에서 목표 노출로

[P192] 대표적인 단일 주문 기반 시스템은 BUY 또는 SELL을 출력한다. 본 설계는 Scenario Distribution을 Target Exposure로 변환한다. Target Exposure는 -1(강한 숏)에서 +1(강한 롱) 사이의 목표 순방향 노출로 정의할 수 있다.

[P193] TargetExposure = f(ScenarioWeights, TrendStrength, ReversalPressure, Volatility, EventRisk)

[P194] 예를 들어 Current Exposure가 +0.15이고 Target Exposure가 -0.35이면 시스템의 과제는 “숏 주문 하나를 낸다”가 아니라 +0.15에서 -0.35로 안전하게 이동하는 것이다. 이는 롱 축소, 숏 추가, 또는 두 행동의 조합으로 구현될 수 있다.

[P195] 8.2 Gross와 Net 분리

[P196] Gross Exposure = |Long Notional| + |Short Notional|Net Exposure   = Long Notional - Short Notional

[P197] 양방향 포지션은 Net이 0에 가까워도 Gross가 크면 증거금, 수수료, funding, liquidation buffer가 악화될 수 있다. 따라서 Gross Exposure, Net Exposure, Margin Used, Free Margin을 모두 별도로 제한해야 한다.

[P198] 8.3 Deadband와 Churn 억제

[P199] Target Exposure가 작은 폭으로 변할 때마다 주문을 재조정하면 overtrading이 발생한다. 따라서 Current와 Target의 차이가 일정 deadband를 넘을 때만 rebalance한다.

[P200] if abs(TargetExposure - CurrentExposure) < RebalanceThreshold:    HOLD

[P201] 9. RR·기대값·증거금·리스크 고도화

[P202] 9.1 Campaign RR

[P203] 분할 진입에서는 주문별 RR보다 전체 캠페인의 가중평균 진입가와 무효화 가격을 기준으로 한 Campaign RR이 중요하다. 그러나 “추가 진입을 하면 평균단가가 좋아진다”는 이유만으로 분할을 정당화해서는 안 된다.

[P204] WeightedEntry = Σ(q_k × p_k) / Σq_kCampaignRisk = |WeightedEntry - Invalidation| × TotalQtyCampaignReward = |Target - WeightedEntry| × TotalQtyCampaignRR = CampaignReward / CampaignRisk

[P205] 9.2 Scenario-weighted Expected Campaign Value

[P206] ECV = Σ_s [ P(s) × PnL_s ] - Fees - Slippage - Funding - HedgeCost

[P207] 여기서 P(s)는 calibration된 확률이 확보되기 전까지 scenario weight로 취급해야 하며, 실제 확률처럼 해석해서는 안 된다. 따라서 초기 단계에서는 ECV를 상대 점수로 사용하고, 장기 검증 후 확률적 EV로 승격하는 것이 적절하다.

[P208] 9.3 Risk Budget

[P209] Max Campaign Loss ≤ Campaign Risk BudgetMax Gross Risk ≤ Gross Risk LimitMax Net Directional Risk ≤ Net Risk LimitMargin Usage ≤ Margin CapLiquidation Distance ≥ Minimum Buffer

[P210] 9.4 Margin Pool

[P211] Pool

[P212] 역할

[P213] 주의사항

[P214] Active Margin

[P215] 현재 체결된 포지션 유지

[P216] 실제 사용 증거금

[P217] Reserved Margin

[P218] 사전에 승인된 향후 Layer를 위한 여유

[P219] 물타기 자금이 아님

[P220] Emergency Buffer

[P221] 급변·슬리피지·강제청산 방지

[P222] 일반 전략이 사용하지 못하도록 보호

[P223] 10. 포지션 상태기계와 청산/재진입

[P224] FLAT → SCOUT → BUILDING → FULL → HARVESTING → REDUCING → FLAT                  ↘ HEDGED                  ↘ INVALIDATED → EMERGENCY_EXIT

[P225] 상태별로 허용 행동을 제한한다. 예를 들어 FULL에서는 신규 add를 금지하고 reduce-only로 제한할 수 있으며, INVALIDATED에서는 모든 신규 Layer를 차단한다. HARVESTING에서는 TP ladder와 조건부 re-add만 허용한다.

[P226] 상태

[P227] 허용 행동

[P228] 금지 행동

[P229] SCOUT

[P230] Add, Exit, Small Hedge

[P231] 무제한 확대

[P232] BUILDING

[P233] Evidence 기반 Add, Partial Reduce

[P234] Budget 초과 Add

[P235] FULL

[P236] Reduce, Hedge, Exit

[P237] 신규 Add

[P238] HARVESTING

[P239] TP, Trailing, 조건부 Re-add

[P240] 무근거 재진입

[P241] INVALIDATED

[P242] Exit, Emergency Hedge

[P243] Add, Hold 강제

[P244] EMERGENCY_EXIT

[P245] Reduce-only / close

[P246] 모든 신규 위험

[P247] 11. UI/UX 정보 구조와 핵심 위젯

[P248] 11.1 전체 IA

[P249] 페이지

[P250] 핵심 질문

[P251] 주요 위젯

[P252] 브리핑

[P253] 시장과 봇이 지금 어떤 상태인가?

[P254] 시장 요약, KPI, 공포탐욕, macro, 포지션, 자동매매 상태

[P255] 관찰

[P256] 이 심볼의 방향·근거·전환 위험은?

[P257] Evidence Scoreboard, Scenario, Chart, Microstructure, Data Meaning

[P258] 자동매매

[P259] 어떤 Campaign이 왜 발화/차단되었나?

[P260] State machine, Campaign layers, Block reason, PnL

[P261] 백테스트

[P262] 이 설계가 과거·구간별로 유효했나?

[P263] 조건 검증, 성과, 비용, 비교 실험

[P264] 자가발전

[P265] 어떤 feature/전략을 수정할 가치가 있나?

[P266] 오류 패턴, drift, 실험 후보, 개선 로그

[P267] 11.2 관찰 화면의 시각 계층

[P268] [판단]Trend / Reversal / Scenario Distribution / Current State[행동]Trigger / Invalidation / Target / RR / Target Exposure[근거]Evidence Scoreboard / Counter-Evidence / Change Timeline[원천]Chart / OI / Funding / CVD / Liquidation / Flow / News / Freshness

[P269] 11.3 반드시 추가할 위젯

[P270] Evidence Change Timeline: NEUTRAL→SHORT 또는 SHORT→TRANSITION 변화를 일으킨 원인을 시간순으로 표시.

[P271] Counter-Evidence: 현재 주된 판단을 반박하는 데이터만 모아서 confirmation bias를 줄임.

[P272] Data Freshness: snapshot 기준 시각과 각 소스의 지연·STALE 여부를 표시.

[P273] Scenario Distribution: Continuation / Countertrend / Reversal / Range의 상대 강도.

[P274] Exposure Ladder: Target Exposure와 Current Exposure를 동일 축에 표시.

[P275] Campaign Card: 현재 State, Layer별 진입가·수량·역할·잔여 Risk Budget, 평균단가, invalidation.

[P276] Blocked Add Reason: 추가 진입이 거절된 이유를 리스크/증거/이벤트/유동성으로 명확히 표시.

[P277] 11.4 화면 밀도 원칙

[P278] 전문적인 대시보드는 데이터를 많이 보여주는 것이 아니라 판단에 필요한 정보를 우선순위대로 압축한다. 브리핑 상단은 “시장상태 + 자동매매 상태”, 관찰 상단은 “방향/시나리오/트리거”, 자동매매 상단은 “Campaign/Exposure/Risk”를 우선한다. 상세 원천은 스크롤 아래에 배치해 검증 가능성을 유지한다.

[P279] 12. 검증 프레임워크

[P280] 12.1 검증 순서

[P281] 1. Feature correctness: 각 원천 데이터와 feature 계산이 시점 정합성을 만족하는지 검증.

[P282] 2. Evidence stability: 지표 noise가 score를 과도하게 흔드는지 확인.

[P283] 3. Scenario calibration: 각 scenario weight 구간별 실제 이후 경로 빈도를 비교.

[P284] 4. Strategy-conditioned backtest: 동일 전략을 regime·scenario별로 분리하여 기대값을 측정.

[P285] 5. Campaign simulation: Layer 체결, partial exit, re-add, hedge를 포함한 event-driven backtest 수행.

[P286] 6. Execution-cost test: maker/taker fee, slippage, funding, latency를 반영.

[P287] 7. Monte Carlo / bootstrap: 거래 순서와 체결 비용 불확실성에 대한 risk-of-ruin 확인.

[P288] 8. Shadow-live: 실시간 데이터로 신호·상태 변화·가상 체결을 기록하고 백테스트와 비교.

[P289] 12.2 핵심 지표

[P290] 분류

[P291] 권장 지표

[P292] 방향/시나리오

[P293] Calibration error, Brier score(확률화 후), transition detection lag

[P294] 전략

[P295] Expectancy, win rate, avg R, profit factor, regime-conditioned expectancy

[P296] Campaign

[P297] Campaign EV, Layer contribution, add-after-loss frequency, max campaign loss

[P298] Exposure

[P299] target tracking error, churn, gross/net exposure utilization

[P300] 리스크

[P301] MDD, risk-of-ruin, margin utilization, liquidation buffer breaches

[P302] 실행

[P303] fee drag, slippage, fill ratio, latency cost

[P304] 12.3 A/B 비교의 예

[P305] 실험

[P306] A

[P307] B

[P308] 검증 질문

[P309] HTF 필터

[P310] 4H 반대방향 완전 차단

[P311] HTF risk multiplier

[P312] 반등 수익 포착과 MDD의 균형?

[P313] 진입

[P314] 단일 진입

[P315] 3-Layer campaign

[P316] EV와 tail loss가 개선되는가?

[P317] 방향

[P318] 단일 Long/Short score

[P319] Trend+Reversal 2축

[P320] 전환기 손실·지연이 줄어드는가?

[P321] 포지션

[P322] Order-based

[P323] Target Exposure control

[P324] churn 대비 수익이 개선되는가?

[P325] 13. 한계와 실패 모드

[P326] 시나리오 weight가 검증되지 않은 상태에서 확률로 오인될 수 있다.

[P327] 분할 진입은 구조적으로 평균단가 개선을 유혹하므로 martingale으로 변질될 위험이 있다.

[P328] 양방향 inventory는 Net이 작아도 Gross 비용과 증거금 압박이 증가할 수 있다.

[P329] 데이터 공급자의 지연 또는 결측이 Evidence Engine 전체를 왜곡할 수 있다.

[P330] Transition regime이 과민하면 churn이 증가하고, 둔감하면 전환을 늦게 포착한다.

[P331] 캠페인 단위 EV가 좋아 보여도 체결비용과 funding을 포함하면 실제 기대값이 소멸할 수 있다.

[P332] 복잡한 계층은 디버깅 가능성이 낮아질 수 있으므로 모든 상태 변화에는 원인 코드와 snapshot을 저장해야 한다.

[P333] 13.1 안전 설계 원칙

[P334] 1. 추가 진입은 손실이 아니라 새로운 evidence에 의해 발생한다.

[P335] 2. Campaign 최대손실은 첫 진입 전에 상한이 결정된다.

[P336] 3. 추가 진입할수록 잔여 Risk Budget은 감소한다.

[P337] 4. Invalidation 이후에는 자동 Add를 금지한다.

[P338] 5. Risk Engine은 Strategy/Scenario보다 상위의 최종 거부권을 가진다.

[P339] 6. 실거래 전 shadow-live와 사고 재현 테스트를 통과해야 한다.

[P340] 14. 향후 연구 과제

[P341] Scenario weight calibration과 확률화: reliability diagram, isotonic/logistic calibration 비교.

[P342] Adaptive Target Exposure 함수: 단순 선형 가중치, rule-based controller, contextual bandit의 비교.

[P343] Campaign Layer 정책 최적화: 고정 3단계와 evidence-adaptive layer 수 비교.

[P344] Gross/Net exposure 제어가 fee drag와 MDD에 미치는 영향 분석.

[P345] Spot/Perp divergence, liquidation velocity, anchored VWAP, volume profile/HVN-LVN의 추가 feature 가치 검증.

[P346] 뉴스/거시 이벤트의 event-risk multiplier 설계와 발표 전후 cooldown 최적화.

[P347] Data freshness penalty와 stale-data kill rule이 오탐에 미치는 영향 검증.

[P348] 설명가능성: 각 주문에 SCOUT/CONFIRM/ADD/HEDGE/REDUCE/TP/EXIT 목적 코드를 강제하여 사후 분석 자동화.

[P349] 15. 결론

[P350] 본 설계의 핵심은 “데이터가 곧 주문이 되지 않게 하는 것”이다. 데이터는 Evidence로 정규화되고, Evidence는 Market State와 Trend/Reversal 두 축으로 압축되며, Scenario Distribution이 가능한 미래 경로를 표현한다. Strategy Router는 각 시나리오에 맞는 전략만 허용하고, Setup/Trigger가 실제 발화 조건을 결정한다. 이후 시스템은 단순 BUY/SELL 신호가 아니라 Target Exposure를 산출하며, Campaign Controller가 Scout/Confirmation/Conviction Layer, 부분청산, 재진입, 헤지를 이용해 실제 노출을 목표값으로 이동시킨다.

[P351] 이 접근은 4시간 하락장에서도 반등과 전환을 다룰 수 있고, 1·2·3차 분할 진입을 단순 물타기가 아닌 evidence 기반 포지션 구축으로 정의할 수 있으며, 양방향 inventory를 Gross/Net 위험과 함께 관리할 수 있다는 장점이 있다. 반면 구조가 복잡하므로 calibration, 비용 반영, 상태 이력, 데이터 신선도, risk budget 검증이 필수적이다. 따라서 향후 구현 우선순위는 새로운 전략 수를 늘리는 것이 아니라 MarketState→Scenario→TargetExposure→Campaign→RiskController의 데이터 모델과 상태계약을 먼저 고정하고, 그 위에 UI와 backtest/shadow-live 검증 루프를 구축하는 것이다.

[P352] 부록 A. 핵심 데이터 스키마

[P353] A.1 MarketState

[P354] MarketState {  as_of, symbol, regime, trend_strength, reversal_pressure,  volatility_state, liquidity_state, event_risk,  evidence_summary[], counter_evidence[], freshness}

[P355] A.2 Scenario

[P356] Scenario {  scenario_id, type, weight, status, created_at, expires_at,  conditions[], invalidation[], allowed_strategies[],  evidence_refs[]}

[P357] A.3 Campaign

[P358] Campaign {  campaign_id, symbol, side_or_mode, state, target_exposure,  current_exposure, risk_budget, risk_used, margin_reserved,  invalidation, layers[], exits[], hedge_events[], pnl}

[P359] A.4 Position Layer

[P360] Layer {  layer_id, role: SCOUT|CONFIRM|CONVICTION,  setup_ref, trigger_ref, price, qty, risk_alloc,  status, evidence_snapshot, created_at}

[P361] 부록 B. 의사코드

[P362] snapshot = collect_market_snapshot(symbol)features = feature_engine(snapshot)evidence = evidence_engine(features)state = market_state_engine(evidence)scenarios = scenario_engine(state)strategies = strategy_router(scenarios, state)setups = detect_setups(strategies, snapshot)target = exposure_controller(state, scenarios, portfolio)for setup in setups:    if setup.triggered:        proposal = campaign_controller.propose(setup, target)        if risk_engine.approve(proposal):            execution_engine.execute(proposal)campaign_controller.manage_open_campaigns(snapshot, state, scenarios)

[P363] 부록 C. 화면별 권장 위젯

[P364] 화면

[P365] 상단 즉시판단

[P366] 중단 근거

[P367] 하단 검증

[P368] 브리핑

[P369] 시장 레짐, Fear&Greed, 이벤트, 봇 상태

[P370] 크립토/매크로/파생, 보유 포지션, 운용 funnel

[P371] 고래, 자금흐름, 뉴스, 원천 상태

[P372] 관찰

[P373] Trend/Reversal, Scenario Distribution, Trigger/Invalidation

[P374] 차트, Microstructure, Evidence/Counter-Evidence, Exposure Ladder

[P375] Liquidation, On-chain, MTF, Freshness, AI 메모

[P376] 자동매매

[P377] Campaign State, Target vs Current Exposure, Risk Budget

[P378] Layer별 진입/부분청산/차단 사유, 주문 상태

[P379] 거래 복기, 비용, rejected opportunity

[P380] 백테스트

[P381] 실험 조건, 상태, 핵심 성과

[P382] regime/scenario별 지표, layer contribution

[P383] 비교 실험, report, 재현성 메타데이터

[P384] 문서 상태

[P385] 본 문서는 구현 전 설계 고정 및 연구 가설 정의를 위한 초안이다. 실제 파라미터, 임계값, scenario weight, risk multiplier, Layer 배분, exposure 함수는 백테스트와 shadow-live 검증 전까지 예시값으로 취급해야 한다.
