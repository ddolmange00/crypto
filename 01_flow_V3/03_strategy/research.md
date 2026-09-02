---
type: research
status: active
updated: 2026-07-16
component: 03_strategy
tags: [crypto, flow_v3, strategy, detector, confluence]
authority: implementation research
---

# 03_strategy 자료조사

> 조사일: 2026-07-16
> 범위: V3 Goal/PLAN, `trade/strategy/**`, `bot_app` 소비부, 관련 테스트, 학술·공식·공개 구현 검색.
> 목표: 전략을 독립 주문기로 두지 않고, 각 전략이 정확히 하나의 Scenario Blueprint에 연결되는 구조화 의견 생산자로 만든다.

## 0. Codex ground-up 재조사 (2026-07-30)

### 0.1 current-tree census와 권위 상태

- `assemble_weapons()` 실측은 **19 ACTIVE strategy / 30 detector / 19 blueprint / disabled 0**이다. 이는 현재
  production assembly의 exact census이며, historical migration manifest의 33 strategy/57 engine universe와 다른 집합이다.
  33/57은 legacy 처분 원장이지 current roster completeness 숫자가 아니다.
- 현행 production 경로는 `app/scan.py`의 pinned same-frame `SymbolSnapshot+LevelBook` → `DetectionContext` →
  `StrategyEvaluator` → side별 `StrategyOpinion` → `scenario.materialize_scenario` → candidate store로 실제 배선돼 있다.
- `StrategyOpinion`은 메모리 객체로만 존재하고 durable store/codec/publication/ref는 inspected
  `00_auto_trade/src`, `tests/auto_trade` scope에서 찾지 못했다. disposition journal은 opinion ID·detection count·group score·
  reason·scenario/input ID만 보존하므로 full detection facts/anchors/invalidation의 semantic replay 근거가 아니다.
- 03 Goal/plan의 33 roster, `grade|confluence_score|capital_prior_hints`, 중앙 `scenario.blueprints` 경로, 미배선 문구는
  current code와 충돌한다. 현행 model/test는 `group_scores`만 허용하고 grade/confluence 필드를 명시적으로 금지한다.

### 0.2 보존할 현행 자산

- frozen `SignalDetection`/`StrategyOpinion`, typed `StrategySpec`, exact strategy↔blueprint registry, required-field/candle
  gate, evidence-group same-group max, explicit CANDIDATE/ABSTAIN, per-weapon failure isolation과 cell disposition journal은 보존 가치가 있다.
- 19개 weapon package의 물리적 colocation은 weapon 단위 조직으로 보존할 수 있다. 다만 같은 폴더에 있다는 사실이
  detector·blueprint·trigger/invalidation의 semantic owner가 모두 03이라는 뜻은 아니다.
- inspected strategy/detector code에서 broker/order/signing/credential/network 호출은 발견되지 않았다. blueprint의 entry/stop/target
  계산과 entry evaluator import는 04/05 역할 코드이며 03 detector authority로 분류하지 않는다.

### 0.3 accepted contract gaps

1. `WeaponManifest`가 03 spec/detector뿐 아니라 04 blueprint object와 05 trigger/invalidation callable map을 소유하고
   composition이 이를 직접 executable registry로 주입한다. shipped callable의 주문 side effect는 찾지 못했지만 임의 callable
   capability가 03-owned manifest를 통해 05에서 실행될 수 있어 opinion-only 불변식이 구조적으로 봉인되지 않았다.
2. `SignalDetection`은 `expires_at >= observed_at`만 검사하고 evaluator cutoff보다 미래인 `observed_at`, micro-anchor
   `confirmed_at`, nested fact availability를 중앙 차단하지 않는다. current detector exploit은 찾지 못했지만 future detection이
   candidate가 될 수 있는 잠재 lookahead S0다.
3. current `DetectionContext`와 04 materializer는 raw in-memory `LevelBook`/`SymbolSnapshot`을 공유한다. D02 approved target의
   committed publication/query/hit ref와 actual-used closure가 Opinion identity에 없다.
4. `facts`는 top-level mapping만 proxy라 nested mutable object가 사후 변이될 수 있다. current deterministic hash test는
   same-process permutation만 증명하며 cross-process/TZ/locale/hashseed golden parity는 보증하지 않는다.
5. detector object 선언의 detector ID/evidence group과 반환 `SignalDetection`의 detector ID/evidence group을 evaluator가 대조하지
   않는다. owner strategy만 간접 검사되어 evidence attribution spoof가 가능하다.
6. materializer의 anchor check는 declared kind presence만 확인하고 blueprint actual-used geometry/ref와 연결하지 않는다. 04가
   full snapshot/book을 다시 읽을 수 있어 03 evidence 밖 데이터가 도면 권위로 들어갈 수 있다.
7. unsupported side를 current denominator에서 ABSTAIN으로 넣고, arbitrary detector failure는 app ERROR/no-opinion으로 둔다.
   NOT_APPLICABLE·ABSTAIN·FAILED를 분리하지 않으면 opportunity denominator가 roster shape에 따라 왜곡된다.
8. `RuntimeConfig.strategy_ids`는 subset validation만 하고 inclusion filter가 아니다. 실제 inclusion은 manifest
   `StrategyState.ACTIVE`이므로 이름과 작동이 충돌하는 이중 권위 표면이다.
9. watcher는 materialization 후 새로 활성화된 overlay를 재검증하지 않는다고 명시한다. D03은 birth predicate ID/version/fact refs를
   영속 전달하고, D05가 그 선언만 fresh PIT facts로 재검증해야 하며 strategy 재실행으로 우회하면 안 된다.

### 0.4 외부 조사 상태와 처분

- agent-reach doctor는 두 번 모두 제한 시간 내 backend 결과를 반환하지 않았다.
- Exa direct는 `mcp.exa.ai ENOTFOUND`, Jina/공식 문서 fetch와 native web route도 응답 본문 0으로 실패했다.
- 따라서 이번 D03-01은 current repository와 기존 `research.md`의 이미 기록된 학술 근거만 사용한다. 외부 최신성 주장은
  새로 추가하지 않으며, 검색 실패를 설계 근거가 있는 것처럼 위장하지 않는다.

### 0.5 D03-01 결론

03은 폴더나 weapon 전체가 아니라 **pinned market/structure facts를 전략별 방향 가설로 해석해 immutable assessment를 발행하는
semantic role**이다. D03 target은 `D01/D02 pinned refs → deterministic StrategyAssessmentPublication → D04 exact blueprint admission`을
권위 경계로 삼고, 04/05 callable·risk/order/effect capability를 03 manifest에서 제거해야 한다. current 19/30/19는 baseline
census이며 target roster cardinality는 sealed manifest exact set에서 생성한다.

## 1. 조사 결론

대표님이 원하는 “전략과 시나리오 1:1”은 단순한 이름 매핑이 아니다. 다음 네 계약이 동시에 성립해야 한다.

1. `StrategySpec.strategy_id`와 `ScenarioBlueprint.owner_strategy_id`가 전단사다.
2. detector는 사실 탐지와 무효화 의미만 내고 entry/SL/TP/qty/order를 확정하지 않는다.
3. 전략 ON/OFF는 registry inclusion만 바꾸며 pipeline, risk, broker, manager 경로는 바꾸지 않는다.
4. 여러 전략이 동시에 candidate여도 03이 임의로 주문하지 않고, 04 완성 geometry와 비용후 edge를 본 Arbiter가 `SELECT|DEFER|FLAT`을 결정한다.

따라서 03의 산출물은 “진입 신호”가 아니라 `StrategyOpinion(CANDIDATE|ABSTAIN)`이다. 공격성은 후보를 많이 내는 데서가 아니라, 각 전략의 고유 구조가 명확하고 비용후 edge가 확인된 기회에만 위험 예산을 집중하는 데서 나온다.

## 2. 로컬 사실 확인

### 2.1 현재 자산

- `trade/strategy/strategies.py`와 `families/*/roster.py`에 전략 roster와 detector 묶음이 있다.
- `trade/strategy/engines/*`에는 trend, breakout, sweep, mean-reversion, momentum, derivatives/flow 계열 탐지 로직이 넓게 존재한다.
- 현재 registry의 consensus는 hard K-of-N을 이미 폐기하고 연속 multiplier 방향을 일부 가진다.
- `trade/strategy/scenario/strategy_builder_map.py`는 33개 strategy를 builder family에 매핑한다.

### 2.2 확인된 구조 결함

- 현재 builder map은 전략마다 preferred 하나와 allowed 여러 개를 두므로 1:1이 아니다.
- unknown strategy는 제한 없음으로 통과하고 family 미확정도 통과하여 fail-open이다.
- 일부 detector는 `entry_price`, `stop_loss`, `take_profit`을 직접 산출하고 entry-system facade가 이를 scenario로 복사한다.
- scenario pipeline 안에 executor 호출이 있어 strategy/scenario와 execution 소유권이 섞인다.
- roster state 외 plugin env도 candidate 포함을 바꿔 inclusion authority가 이중화되어 있다.
- V3 Goal에는 단일 탐지 금지와 hard K-of-N 폐기가 동시에 적혀 있었다.
- 현재 `00_auto_trade/src/auto_trade/`에는 strategy package와 `ScenarioBlueprint` 구현이 없다.

## 3. 외부 자료에서 채택한 원리

### 3.1 선택적 예측과 abstention

Selective prediction 연구는 불확실하거나 비용 대비 신뢰할 수 없는 경우 예측을 거부하는 명시적 abstention을 모델의 일부로 다룬다. 이 프로젝트에서는 “약한 매수” 대신 `ABSTAIN`을 first-class output으로 두는 근거가 된다. 다만 confidence가 distribution shift에서 올바르게 정렬된다는 보장은 없으므로 grade 하나만으로 진입하거나 size를 키우지 않는다.

- Selective Prediction via Training Dynamics, arXiv:2205.13532.
- Conformal Selective Prediction with General Risk Control, arXiv:2603.24704. 최신 연구이므로 아이디어 참고이며 운영 보장은 별도 검증한다.

### 3.2 regime-aware experts와 상관 중복

금융 시계열은 regime별 최적 문맥과 정책이 다를 수 있으나, expert 입력이 겹치면 단순 합산이 중복 노이즈를 증폭한다. 따라서 detector 수가 아니라 직교 evidence group별 연속 요약과 상관 감쇠가 필요하다. regime는 전략을 강제 선택하는 단일 라벨이 아니라 condition/overlay와 함께 evidence로 들어간다.

- RAVEN: Regime-Aware Variable-context Expert Network, arXiv:2606.24062. expert redundancy를 명시적으로 감쇠하는 아이디어만 채택한다.
- FR-LUX, arXiv:2510.02986. regime 조건과 거래비용을 함께 다루지만 RL 정책 자체는 현재 범위에 도입하지 않는다.

### 3.3 multiple testing과 경제적 edge

전략·파라미터를 많이 시험할수록 우연한 고성과가 선택될 확률이 커진다. confluence grade나 backtest Sharpe는 경제적 edge 증명이 아니다. Trial ledger, PBO/DSR, purged walk-forward, 비용후 LCB는 09의 AcceptanceSpec으로 분리하고 03은 연구 중인 detector를 운영 edge로 가장하지 않는다.

- Bailey et al., The Probability of Backtest Overfitting, SSRN 2326253.
- Bailey and Lopez de Prado, The Deflated Sharpe Ratio, SSRN 2460551.

### 3.4 소셜·공개 코드 조사 처분

Twitter 검색에서는 높은 Sharpe·모든 regime 적응·AI 전략 생성 같은 주장이 다수였으나 재현 가능한 primary evidence가 부족했다. GitHub code 검색도 strategy↔scenario 전단사에 바로 쓸 수 있는 검증된 거래 계약을 찾지 못했다. 둘은 “unknown fail-open, 과최적화, 전략 ID 귀속” 검증 질문을 만드는 데만 사용하고 수치·알고리즘은 채택하지 않는다.

## 4. 최종 도메인 계약

### 4.1 StrategySpec

```text
StrategySpec
  strategy_id             immutable full name
  family, style
  detector_ids            1..N, unique
  blueprint_id            exactly one, unique across strategies
  required_evidence       per-strategy semantic requirements
  allowed_regimes         conditions, not pipeline modes
  state                   ACTIVE|DISABLED_MAINTENANCE
  parameter_schema        tunable numeric values only
```

`state`가 OFF여도 다른 매매 시스템으로 돌아가지 않는다. 그 전략의 opinion만 registry output에서 제외된다.

### 4.2 SignalDetection

```text
SignalDetection
  detector_id, strategy_id, symbol, side
  evidence_group
  strength, reliability
  observed_at, expires_at, frame_id
  facts, reason, disqualifiers
  anchor_hints[level_id]
  invalidation_hint
```

금지 필드: entry price, stop price, TP price, qty, leverage, order type, broker/executor callback.

### 4.3 StrategyOpinion

```text
StrategyOpinion
  opinion_id, strategy_id, blueprint_id, frame_id
  symbol, side, style, situation_hint
  detections
  group_scores
  evidence_breadth_eff
  confluence_score, grade
  anchor_hints, invalidation_intent
  reason, disqualifiers
  disposition: CANDIDATE|ABSTAIN
```

`grade`는 설명 bucket이다. `CANDIDATE`도 주문 승인이 아니다.

### 4.4 6개 evidence group

1. `STRUCTURE`: swing, pattern, level interaction.
2. `VOLUME_FLOW`: volume, CVD, taker flow, absorption.
3. `TREND_MOMENTUM`: trend alignment, momentum, volatility expansion/contraction.
4. `POSITIONING_SENTIMENT`: funding, OI, basis, crowd, liquidation pressure.
5. `CROSS_ASSET_MACRO`: BTC lead, correlation/contagion, event/macro context.
6. `EXECUTION_LIQUIDITY`: spread, depth, gap, adverse-selection proxy.

같은 group의 여러 detector는 표를 여러 개 얻지 않는다. `group_score = max(reliability-adjusted strength)`를 기본으로 하고, 향후 09 calibration이 검증한 방식만 교체한다.

## 5. 1:1 Blueprint 규칙

- registry startup에서 strategy ID와 blueprint ID의 양방향 uniqueness를 검사한다.
- unknown strategy/blueprint는 startup 또는 candidate materialization에서 hard reject한다.
- 하나의 generic builder가 여러 전략의 좌표를 임의로 바꾸는 방식은 금지한다.
- 코드 재사용은 Blueprint의 shared geometry primitive로만 한다. 최종 Blueprint ID와 규칙은 전략별 고유하다.
- detector가 다른 situation을 감지해도 다른 Blueprint로 우회하지 않는다. 해당 전략의 Blueprint가 그 사건을 표현할 수 없으면 `ABSTAIN`이다.

## 6. Opportunity arbitration 경계

03은 모든 활성 전략의 candidate/abstain을 생산한다. 04는 각 candidate를 고유 Blueprint로 완성하고 비용·capacity를 포함할 수 있는 geometry를 만든다. 이후 Arbiter가 conservative net edge LCB, data quality, marginal portfolio heat, correlation cluster, shared liquidity/capacity, 같은 symbol 반대 방향과 thesis 중복을 비교한다. 출력은 `SELECT_ONE|SELECT_SET|DEFER|FLAT`이며 이 비교 전에 grade만으로 큰 size를 정하지 않는다.

### 6.1 파일럿 6 detector 수식 조사와 채택 (2026-07-16)

**Primary evidence**

- Moskowitz·Ooi·Pedersen, *Time Series Momentum*, JFE 2012,
  DOI `10.1016/j.jfineco.2011.11.003`: 여러 futures 자산에서 자기 과거수익의 지속성을 보고했다.
  이는 `A_pullback_swing`의 느린 H1 방향 prior를 지지하지만, 논문의 월 단위 horizon을 15분 진입 수치로
  직접 이식할 근거는 아니다.
- Marshall·Nguyen·Visaltanachoti, *Time-Series Momentum versus Moving Average Trading Rules*,
  SSRN `2225551`: 이동평균 규칙과 time-series momentum의 관계 및 신호 시점 차이를 비교한다. 따라서
  fast/slow EMA는 방향 evidence로만 쓰고, 눌림 사건 자체는 별도 closed-bar level reclaim으로 요구한다.
- Blume·Easley·O'Hara, *Market Statistics and Technical Analysis: The Role of Volume*, Journal of
  Finance 1994, DOI `10.1111/j.1540-6261.1994.tb04424.x`: volume sequence가 가격만으로 알 수 없는
  정보 품질을 담을 수 있음을 보인다. 다만 volume→후속수익의 보편 임계는 증명하지 않으므로
  `B_breakout_day`에서 volume은 독립 진입기가 아닌 break/retest의 보조 evidence로만 사용한다.
- Cont·Kukanov·Stoikov, *The Price Impact of Order Book Events*, Journal of Financial Econometrics,
  DOI `10.1093/jjfinec/nbt003`: 단기 가격변화는 단순 거래량보다 order-flow imbalance와 depth에 더
  안정적으로 연결된다. 현재 public OHLCV 파일럿은 median-volume ratio를 초기 prior로 쓰되, 향후 01의
  coherent OFI/depth가 준비되면 `VOLUME_FLOW`와 `EXECUTION_LIQUIDITY` detector를 그 typed fact로
  교체하고 09 AcceptanceSpec에서 별도 검증해야 한다.
- Ponzi·Lillo·Mantegna, *Market reaction to temporary liquidity crises and the permanent market impact*,
  arXiv `physics/0608032`: 급격한 spread 변화 뒤 유동성과 가격의 완화가 서로 다른 속도로 진행됨을
  보고한다. 이는 단순 wick만으로 반전을 선언하지 않고 range-edge 침투 뒤 **closed reclaim + rejection
  quality**를 분리 확인하는 설계를 지지한다.

**채택한 사건 정의**

| 전략 | STRUCTURE detector | 독립 quality detector | 초기 숫자 prior |
|---|---|---|---|
| A pullback | M15이 해당 support/resistance를 접촉하고 다음 완결봉이 우호측으로 reclaim | H1 EMA20/EMA50 방향 일치와 종가 위치 | level tolerance 0.3%, frame age 900s |
| B breakout | 완결봉이 level을 넘은 뒤 다음 봉이 같은 level을 재시험하고 우호측 종가 유지 | break 봉 volume / 직전 20봉 median volume | ratio 1.5, retest tolerance 0.3%, 종가 확장 최대 2% |
| S sweep | range edge를 0.1~4.0% 침투한 뒤 다음 완결봉이 zone 우호측으로 reclaim | sweep volume ratio + 방향성 rejection wick + 후속 volume 감쇠 | volume 1.5, wick 0.45 |

위 값은 **이론 초기 prior이지 수익 보장값이 아니다**. detector는 long/short mirror를 모두 구현하지만
성과 귀속은 09에서 side별 cell로 분리한다. 어떤 detector도 entry/SL/TP/qty를 만들지 않으며 anchor는
`Level.id`, invalidation은 의미 문자열만 전달한다.

**적대 검수 반영:** 초기 구현은 긴 pullback wick이 먼 support까지 anchor로 추가하고, breakout 종가가
멀수록 acceptance 점수를 올리며, 04 pullback blueprint가 opinion anchor를 무시하는 결함이 있었다. 현재는
pullback 종가가 padded zone 안에 있어야 하고, breakout은 retest 접촉 정밀도를 보상하면서 2% 초과 chase를
거부하며, 세 Blueprint 모두 opinion의 정확한 `Level.id` 하나만 소비한다. sweep 후보는 최대 침투깊이가 아니라
level strength/uncertainty와 reclaim 근접도로 정렬한다. detector numeric 설정 오류는 typed
`DetectorConfigurationError`로 격리해 explicit ABSTAIN하며 그 원인도 opinion identity에 결합한다.
04의 breakout Blueprint는 exact ID 일치만 신뢰하지 않는다. long은 anchor resistance의 상단이 현재 mark
아래에 있고 short은 anchor support의 하단이 현재 mark 위에 있어 실제 방향별 돌파가 끝났는지 다시 검사한다.
미돌파 미래 레벨은 일반 geometry `ValueError`까지 흘리지 않고 `opinion_anchor_not_broken`으로 typed reject한다.

**독립 재검수:** Grok 적대검수 1차에서 wrong-level pullback, breakout chase 보상, anchor 무시, sweep 깊이
편향, 설정 예외 누수, dead branch를 발견했고 모두 코드·반례 테스트로 수용해 수정했다. 2차 재검수에서는
앞의 6건이 해소됐음을 확인했고 미돌파 breakout anchor 한 건만 S2로 남겼다. 해당 건도 long/short 반례를
추가해 typed reject로 보완했다. 이 판정은 파일럿 3개 범위이며 전체 33개 전략의 품질 판정이 아니다.

## 7. 기존 자산 처분

### 7.1 S7 전수 inventory와 이식 판정 (2026-07-16)

실행 import와 모든 family roster 대조 결과 legacy 선언은 **정확히 33개**다. `ACTIVE=32`,
`DISABLED_MAINTENANCE=1`이며 ACTIVE 중 하나인 `R_research`는 엔진 없는 catchall이다. 57개 implemented/live
engine class를 전수 분류한 상세 근거는 `pipeline/results/strategy_roster_audit_20260716.md`와
`pipeline/results/session_20260716_flow_v3_s7_adversarial_architecture_audit.md`에 보존한다.

- legacy engine을 그대로 V3 pure detector로 이식할 수 있는 경우는 0개다. 전부 좌표가 포함된
  `TradeSignal`을 만들거나 mutable event state·risk/entry helper·network client·env 중 하나 이상과 결합한다.
- 목표 관계는 `strategy 1 : detector N : Blueprint 1`이다. 33 strategy와 57 engine을 1:1로 복사하지 않는다.
- `R_research` catchall은 thesis와 anchor가 없어 고유 Blueprint를 만들 수 없다. unknown 흡수로 parity를
  만족시켜서는 안 되며 남는 engine은 명시 owner를 새로 정하거나 제거한다.
- FVG, trendline, pattern neckline, Elliott wave, band, book gap, GEX/max-pain, prior-stop은 현재 02
  `LevelKind`와 string `anchor_hints`만으로 재현할 수 없다. provenance와 as-of를 가진 frozen typed
  micro-anchor union이 선행돼야 한다.
- `B_breakout_day`는 session/channel/pattern neckline 중 하나를 요구하므로 `one_of` alternative anchor와
  `all_of` mandatory anchor를 구분해야 한다.
- WS liquidation/OBI/funding과 prior-stop 재진입은 detector 내부 mutable state가 아니라 01의 versioned causal
  event/fact로 투영해야 replay가 결정적이다.
- 공개 endpoint descriptor 존재는 typed coherent field가 wired됐다는 증거가 아니다. spot CVD,
  Fear & Greed, Deribit GEX/max-pain은 현재 V3 fact producer가 확인되지 않았다.

### 7.2 선행 계약 구현 결과 (2026-07-16)

- `strategy/migration_manifest.py`가 legacy 33 strategy와 57 engine을 명시적으로 고정한다. 테스트에서 현재
  legacy registry와 exact set parity를 대조하며, 중복 strategy/engine, 다중 owner, 누락 owner를 거부한다.
  `TrendInitiation`은 유일한 owner 미지정 engine으로 `OWNER_REQUIRED`, `R_research`는 Blueprint 없는
  `REJECTED_CATCHALL`로 기록했다. 파일럿 3개도 `PILOT_IMPLEMENTED`일 뿐 full migration으로 승격하지 않았다.
- `StrategySpec`은 supported side, allowed regime, field source/type/event-age/receive-age와 candle timeframe/
  minimum-bars/max-close-age/gap-policy를 typed requirement로 가진다. requirement 실패 시 detector를 실행하지
  않고 양 side 모두 명시적 `ABSTAIN`을 반환한다.
- strategy-owned `MicroAnchor`는 ID, kind, symbol, role, ordered band, owner strategy, frame, source,
  observed/confirmed/expiry를 보존한다. detection에서 opinion까지 동일 anchor provenance가 유지되고, anchor
  payload와 confirmation time은 opinion identity에 포함된다. 동일 anchor의 반복 evidence는 deduplicate하고
  같은 ID의 상충 payload와 stale anchor는 fail-closed한다.
- 04의 `AnchorContract(all_of, one_of)`가 mandatory anchor와 alternative anchor를 분리한다. materializer는
  02 LevelBook kind와 03 typed micro-anchor kind를 함께 검사한다. 다만 이 단계는 기반 계약이며 FVG 등 나머지
  전략의 실제 detector와 micro-anchor 전용 Blueprint materialization은 아직 구현되지 않았다.
- 현재 candle minimum은 spec의 정적 값이다. detector의 numeric lookback을 env/config로 늘릴 때 minimum-bars가
  함께 증가해야 한다. 이를 위해 `CandleRequirement.lookback_parameter + lookback_offset` 계약을 추가했고,
  lookback이 정수·양수인지 spec 생성 시 검증하며 실행 전 실제 최소 봉 수를 동적으로 계산한다.

### 7.3 L1 FVG reclaim 첫 원자 이관 (2026-07-16)

레거시 `FVGSignal`의 유효 자산은 3봉 imbalance와 midpoint reclaim predicate뿐이다. env inclusion,
`analyze_snapshot`, ATR SL, TP/RR, `TradeSignal` 생성은 각각 registry/01·03/04/06 경계를 침범하므로 이식하지
않았다. 신규 `FVGReclaimDetector`는 다음 causal 순서를 강제한다.

1. gap은 trigger 봉보다 먼저 완전히 닫힌 3개 봉으로 확정한다. 현재 trigger 봉을 gap confirmation에 쓰지 않는다.
2. bullish gap은 `after.low > before.high`, bearish gap은 `after.high < before.low`의 strict non-overlap이다.
3. gap 확정 이후 trigger 직전까지 far edge를 종가로 관통한 gap은 폐기한다.
4. trigger 폐쇄봉이 midpoint를 touch하고 유리한 쪽에서 종가를 마감한 경우만 evidence를 만든다.
5. ID/kind/band/side-role/frame/owner/source/confirmed-at/expiry가 있는 FVG `MicroAnchor`만 04로 전달한다.

freshness는 **far edge 종가 관통 기준**이다. 중간 wick만 far edge를 넘은 경우는 자동 폐기하지 않으며, 이
정책은 레거시 의미를 유지한 이론값이다. wick-fill 폐기로 바꾸려면 별도 AcceptanceSpec/replay 근거가 필요하다.

외부 조사에서 ICT/FVG 명칭 자체의 crypto 순이익을 입증하는 강한 학술 근거는 확인하지 못했다. 대규모
crypto candlestick 연구는 일부 폐쇄봉 패턴의 예측력을 보고하지만 FVG를 직접 검증한 결과가 아니므로 일반
패턴 근거로만 취급한다. 최신 crypto microstructure 연구는 약한 단기 신호가 purged 검증과 실제 수수료에서
쉽게 소멸하고 asset 간 전이도 약하다고 보고한다. 따라서 L1의 `MIGRATED`는 계약·semantic rewrite 완료를
뜻할 뿐 수익성 검증 완료가 아니다. 비용후 edge/capacity 승인은 04/09의 locked validation을 별도로 통과해야 한다.
V3 기본 lookback은 15분봉 8개로, legacy 50개와 behavioral parity가 아니다. detector/Blueprint 계약의 완전한
semantic rewrite이며 8/50 중 어느 쪽도 수익 최적값으로 간주하지 않는다. reliability와 anchor expiry도 숫자
parameter로 노출했지만 현재 0.72/4시간은 이론 초기값이고 Stage 2 AcceptanceSpec 대상이다.

- Moser and Brauneis, *Intraday price forecasts using candlestick patterns in cryptocurrency markets*, 2026.
- *Microstructure alpha: hierarchical learning and cross-asset transfer in cryptocurrency markets*, Frontiers in Blockchain, 2026.

### 7.4 L3 trendline bounce 원자 이관 (2026-07-16)

추세선은 수평 LevelBook 항목이 아니라 시간축에 따라 좌표가 움직이는 strategy-owned dynamic structure다.
따라서 `MicroAnchor.band` 현재값만 저장하는 방식은 replay할 수 없어 `TrendlineGeometry`를 추가했다.

```text
TrendlineGeometry
  timeframe
  slope_log_per_bar, intercept_log
  fit_bars, projected_bar_index
  touch_count
  tolerance_price, atr_at_confirmation
  swing_width, minimum_touches, slope_steps, fit_tolerance_atr
```

- trigger 봉을 완전히 제외한 과거 `lookback` 폐쇄봉만 log(price) 공간에서 fit한다.
- swing pivot은 좌우 `swing_width`가 모두 닫힌 후에만 확정한다.
- support는 선이 모든 low 이하, resistance는 모든 high 이상이 되도록 intercept를 hard constrain한다.
- 연속 접촉봉은 하나의 touch cluster로 계산한다.
- trigger 봉은 fit된 선의 다음 index projection 중심에서 `abs(extreme-line) <= touch_tolerance`인 bounded
  touch, 방향성 종가 이탈, volume expansion만 검사한다. 깊게 관통한 뒤 종가만 회복한 봉은 bounce가 아니다.
- support long은 비음수 slope, resistance short은 비양수 slope만 허용한다.
- slope/intercept/projection/touches/tolerance/ATR와 fit 설정은 opinion identity에 포함된다. 같은 현재
  band라도 동적 geometry나 산출 설정이 다르면 다른 opinion이다.
- `anchor_id` fingerprint도 전체 geometry와 fit 설정을 묶는다. `confirmed_at`은 bounce 시각이 아니라
  trigger 직전 fit horizon 종료시각이며, detection facts의 `bounce_bar_close_time`이 실제 반등 폐쇄봉 시각이다.

legacy `trade/levels/sources/trendline.py`를 V3 runtime에서 import하지 않는다. 두 구현을 장기 병행하는 것이
목표가 아니라 V3 causal 계약으로 독립 재작성한 뒤 cutover에서 legacy producer를 삭제하는 순서다. 따라서
legacy 수치 parity를 완료조건으로 삼지 않고 V3 envelope/right-confirmation/replay golden vector를 권위로
삼는다. legacy와 달라진 의미는 manifest에 `REWRITTEN`으로 남긴다.

외부 연구에서 swing 기반 support/resistance feature가 일부 모델의 성능을 높인 사례는 확인되지만, 이는
L3의 constrained trendline bounce와 crypto 비용후 수익을 직접 검증한 결과가 아니다. 기술적 규칙은 거래비용,
data snooping, 기간별 성능 붕괴를 반영하면 수익이 약해지는 연구도 반복된다. 따라서 현재 pivot width=3,
touch=3, fit tolerance=0.5 ATR, trigger tolerance=0.1 ATR, reclaim=0.25 ATR, volume=1.2배는 모두 Stage 1
이론 초기값이며, 09의 randomized-level baseline·purged OOS·비용후 AcceptanceSpec 전에는 경제적 edge로
간주하지 않는다.

- Ni et al., *Support Resistance Levels towards Profitability in Intelligent Algorithmic Trading Models*, Mathematics 2022, 10(20), 3888.
- Bajgrowicz and Scaillet, *Technical trading revisited: False discoveries, persistence tests, and transaction costs*, Journal of Financial Economics, 2012.

전체 roster를 placeholder ACTIVE spec으로 먼저 등록하지 않는다. required fields, anchor, Blueprint, detector와
replay fixture가 완성된 strategy만 registry에 원자적으로 추가한다.

### 7.5 L2 naked POC migration decision (2026-07-16)

L2는 current composite POC 반등 전략이 아니라 **아직 touch되지 않은 완료 UTC daily profile POC 방향으로의
회귀**다. 02의 typed `NakedPocFact(UNTOUCHED)`가 없으면 detector 내부에서 rolling profile을 재계산하지 않고
ABSTAIN한다. POC 위/아래는 side가 아니라 중립 좌표이며, current mark가 POC 아래이고 폐쇄 M15 bullish
reversal이면 long-toward-POC, 반대면 short다. 접근거리는 ATR 정규화하되 이미 POC band에 진입했거나 너무
멀면 abstain한다. legacy confluence/env/ATR SL/2R TP는 이식하지 않는다.

NPOC fact와 반전 setup의 수명은 분리한다. UTC daily NPOC는 touch/unknown/expiry 전까지 유지되지만, 이를
향한 M15 반전 detection은 해당 폐쇄봉 다음 15분만 유효하다. 만료된 detection/Scenario를 연장하거나 재무장하지
않고, 같은 NPOC가 계속 untouched라면 이후 **새로 폐쇄된 반전봉**에서 detector를 다시 실행해 새 evidence와
새 Scenario revision을 만들어야 한다. `age_sessions`는 누락 없는 UTC daily 경계의 경과 수이며 중간 H1 gap은
나이 계산으로 우회하지 않고 fact 전체를 `UNKNOWN`으로 만든다.

NPOC target은 진입 방향별 support/resistance가 아니라 중립적인 auction node이므로 micro-anchor role은
`NODE`로 고정한다. 반전 entry band는 candle body 전체를 보존하되 `mid`는 기하중앙이 아니라 주문 후보를
평가할 폐쇄 확인가격(close)이다. 이는 source에 명시해 이후 소비자가 mid-body로 오독하지 않게 한다. L2는
현재 구조 evidence 하나만 직접 생산하며, 존재하지 않는 volume/flow 확인을 합성해 confluence를 부풀리지
않는다. 추가 증거는 별도 causal detector와 입력 계약이 실제로 완성될 때만 결합한다.

### 7.6 L4 native 3m mean-reversion rewrite decision (2026-07-16)

legacy `Scalp3m`은 native 3m이 없으면 15m을 조용히 대체하고, trigger를 포함해 움직인 BB/RSI에서 side를
고른 뒤 ATR SL과 1.5R/2.5R TP까지 detector가 직접 산출한다. 이는 timeframe 정체성, 03/04 소유권,
전략↔시나리오 1:1 계약을 모두 흐린다. V3는 legacy 수치 parity가 아니라 다음 의미로 재작성한다.

1. Binance가 공식 지원하는 native `3m` closed kline만 허용한다. 15m fallback은 없다.
2. RANGE primary regime만 허용하고 `VOL_SHOCK`, `LIQUIDITY_DROUGHT`, `LIQUIDATION_CASCADE`,
   `DERIVATIVE_DISLOCATION`, `CONTAGION`, `EVENT_WINDOW`, degraded overlay에서는 abstain한다.
3. trigger 직전 20개 폐쇄봉의 population-standard-deviation BB를 동결한다. trigger 봉은 envelope를
   움직이지 않고, wick가 outer band를 관통한 뒤 body가 band 내부로 닫히는 closed rejection만 본다.
4. Wilder RSI는 극단 상태 확인, prior Wilder ATR은 trigger shock 정규화와 04 noise buffer provenance에만
   쓴다. RSI 자체로 바닥/천장을 선언하지 않는다.
5. `BOLLINGER_ENVELOPE + REJECTION_BODY + PRIOR_STOP` 세 micro-anchor만 내보낸다. SL/TP/order/env는 03에
   없다. setup TTL은 두 M3 봉(6분)이며 만료 후 새 closed rejection이 필요하다.

학술 결과는 crypto intraday에 momentum과 reversal이 모두 존재하며 jump, FOMC, liquidity에 따라 패턴이
바뀐다고 보고한다. Bitcoin 1~15분 음의 자기상관은 bid-ask bounce와 microstructure일 수 있어 쉽게
수익화 가능한 비효율 증거가 아니고, 더 긴 1~4시간 결과를 3분 전략에 전이할 수도 없다. 공개된 2026-07-13
BTCUSDT 3분 RSI+BB 예시는 -6.97%를 보고해 단순 indicator 조합의 수익 보장을 직접 반증한다. 따라서 현재
BB(20,2), RSI(14,30/70), wick 0.30, trigger range 2.5 ATR, 최대 동일방향 연속봉 5,
stop buffer 0.15 ATR은 Stage 1 이론 초기값일 뿐이며,
spread/impact/adverse-selection을 포함한 09 AcceptanceSpec 전에는 edge가 아니다.

- Binance, *Kline/Candlestick Streams*: `3m` interval과 closed flag `x`를 공식 제공.
  https://developers.binance.com/docs/derivatives/coin-margined-futures/websocket-market-streams/Kline-Candlestick-Streams
- Wen et al. (2022), *Intraday return predictability in the cryptocurrency markets: Momentum, reversal, or both*.
  https://ideas.repec.org/a/eee/ecofin/v62y2022ics1062940822000833.html
- De Nicola (2021), *On the Intraday Behavior of Bitcoin*.
  https://doi.org/10.5195/ledger.2021.213
- *Trading volume and liquidity provision in cryptocurrency markets* (short-term reversal premium is
  liquidity/activity-dependent; daily cross-sectional evidence, not 3m validation).
  https://doi.org/10.1016/j.jbankfin.2022.106547
- *Up or down? Short-term reversal, momentum, and liquidity effects in cryptocurrency markets* (large liquid
  coins can differ from illiquid-coin reversal results; daily evidence).
  https://doi.org/10.1016/j.irfa.2021.101908
- CoinQuant, *BTC Mean Reversion Strategy 3 Minute Backtest Results* (negative example, authority 아님).
  https://www.coinquant.ai/strategies/btc-mean-reversion-3m-backtest

Twitter/실무 검색은 “RSI extreme 즉시 fade 금지, 구조 확인과 비용 필요”라는 아이디어를 반복했지만 검증된
성과 근거가 아니므로 수치 채택에는 사용하지 않았다. GitHub 검색 결과도 대부분 교육용/미검증 bot이어서
architecture나 default authority로 기각했다.

외부 교차조사에서 order-flow imbalance와 depth는 초단기 price-impact 정보라는 근거가 있었지만, 단순 OBI나
raw volume은 absorption/exhaustion과 informed continuation을 구분하지 못한다. 현재 V3 01 snapshot에 해당
causal exhaustion fact가 없으므로 L4 안에서 가짜 volume confirmation을 만들지 않는다. 대신 04/07은 공식
Binance sequence 규칙으로 유지된 local book, current spread, size-conditioned depth impact, partial fill,
latency/adverse-selection markout을 사용해 mean까지 남은 gross distance가 비용을 이기는지 판정해야 한다.

- Binance, *How to manage a local order book correctly*.
  https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly
- Coin Metrics, *Slippage* (방법론 참고; 거래소 실행 권위 아님).
  https://gitbook-docs.coinmetrics.io/market-data/market-data-overview/liquidity/slippage

검증 설계는 1/2/3/5 M3 bar first-passage와 decision 이후 markout, symbol×side×regime×liquidity cell,
maximum holding horizon 이상의 purge/embargo, nested walk-forward, block bootstrap, DSR/PBO, BH-FDR를 요구한다.
same-bar close 체결, random CV, spread 0, 자동 grid 평균단가, 소셜/GitHub backtest 수익률은 전부 기각한다.

구현 후 QA에서 발견된 persistent band-walk 반례는 trigger 직전 동일방향 연속 close 수를 typed parameter로
제한해 흡수했다. 이는 RANGE 분류만으로 국소 band-walk를 완전히 배제할 수 없기 때문이다. 또한 full parameter
fingerprint와 trigger OHLC/timeframe/time을 detection facts와 anchor identity에 묶어 같은 frame에서 threshold
교정이 일어나면 새 opinion identity를 만들게 했다. 단 이 구현 완료는 StrategySpec→detector→Blueprint→05
watcher의 코드 계약 완료를 뜻하며, public M3 collector→normalized snapshot production composition은 아직
01/10 통합 대상이다. 따라서 L4를 runtime-operational 또는 수익 검증 완료로 표현하지 않는다.

### 7.7 BM1 controlled momentum-burst semantic rewrite (2026-07-16)

legacy `MomentumBurstSignalEngine`은 H1 EMA20/50, M15 MACD histogram zero-cross, stochastic K/D cross,
ADX/DMI, 거래량을 한 함수에서 계산한 뒤 `analyze_snapshot`, threshold resolver, ATR 손절, resolver RR 목표,
fee floor와 `TradeSignal`까지 만든다. producer 조사에서 forming-bar drop은 legacy env로 우회 가능했고, 거래량
평균은 trigger 자신을 포함한다. 이 구조는 causal closure, 03/04 좌표 소유권, env 없는 단일 경로를 모두
위반하므로 adapter가 아니라 semantic rewrite로 처분한다.

외부 근거는 BM1을 "검증된 수익 전략"으로 만들 만큼 강하지 않다.

- Shen, Urquhart and Wang의 Bitcoin intraday time-series momentum은 고거래량·고변동 session에서 예측력이
  강해졌다고 보고하지만, exchange/session opening half-hour가 later half-hour를 예측하는 설계다. 임의 M15
  MACD/Stoch/ADX 동시발화를 직접 검증한 결과가 아니므로 **volume-conditioned continuation 가설**만 채택한다.
- Barucci, Giuffra Moncayo and Marazzina(2023)는 crypto 고빈도 order flow와 return 관계가 pair/venue/frequency에
  따라 다르고, 고빈도 trend-following과 저빈도 contrarian 거동이 공존함을 보인다. raw candle volume은 signed
  order flow가 아니므로 방향 증거로 오독하지 않고 별도 `VOLUME_FLOW` quality evidence로만 사용한다.
- Pindza(2026)는 Binance spot/perpetual의 3백만 개 이상 minute 관측에서 microstructure feature의 약한 정보는
  확인했지만 purged walk-forward와 현실 수수료 후 어떤 전략도 살아남지 못했다고 보고한다. BM1도 gross
  indicator confluence나 등급을 sizing 근거로 쓰지 않고 04/09의 비용후 LCB 전에는 edge pending이다.
- Binance kline stream은 현재 봉을 반복 갱신하며 `k.x`로 폐쇄 여부를 제공한다. BM1은 normalized snapshot에
  들어온 exact-duration/aligned **closed M15/H1**만 소비하며 legacy forming-bar 선택권을 이식하지 않는다.

Twitter/X와 GitHub 검색은 volume spike, retest, measured move, MACD/ADX 조합을 반복했지만 대부분 홍보성
차트 판독 또는 검증 없는 indicator code였다. 수치·성과·architecture 권위로 전부 기각했다. 유효한 아이디어는
"발화 종가 추격 대신 bounded retest를 기다린다"는 반례 설계뿐이며, 이것도 학술 edge가 아니라 execution
discipline으로 채택한다.

V3 BM1의 확정 계약은 다음과 같다.

1. H1 EMA alignment와 M15 strict MACD zero-cross + strict stochastic K/D cross + neutral K + ADX/DMI를
   하나의 `TREND_MOMENTUM` detector로 묶는다. stochastic은 slow K=`SMA(raw K, smooth_k)`, slow
   D=`SMA(slow K, smooth_d)`를 모두 실제 계산에 사용한다. 상관된 지표를 네 개의 독립 vote로 부풀리지 않는다.
2. `VOLUME_FLOW` detector는 trigger 직전 20개 양수 closed M15 volume의 median을 동결한다. trigger volume은
   baseline에서 제외한다. RVOL `[2,5]`는 legacy parity나 최적값이 아니라 low-participation과 climax 양쪽을
   자르는 Stage 1 prior다.
3. controlled impulse shape는 pre-trigger 3봉 origin을 폐쇄한 뒤 그 범위를 종가로 이탈하고, trigger body
   `>=0.60`, prior ATR range `[1.0,3.5]`, counter-wick `<=0.25`인 경우다. `VOL_SHOCK`를 포함한 모든 overlay는
   별도 전략 소관이므로 BM1은 abstain한다.
4. `IMPULSE_ORIGIN`, `IMPULSE_LEG`, `PRIOR_STOP`, `MEASURED_MOVE` 네 anchor는 source bar, OHLC, ATR,
   전체 parameter fingerprint와 30분 setup TTL을 identity에 묶는다. `PRIOR_STOP`의 Stage 1 초기 noise
   buffer는 Goal과 일치하는 prior ATR 0.25이며, entry/qty/leverage/order는 내보내지 않는다.
5. long/short는 같은 수치 prior로 시작하지만 09 AcceptanceSpec에서 side별 독립 cell로 검증한다. 어느 방향도
   env lock하지 않으며 수익성이 입증됐다고 표기하지 않는다.

독립 검수에서 slow stochastic D smoothing 미사용, 허용 H1 이력이 slow EMA보다 짧을 때의 index 위험,
watcher의 malformed M15 cadence 수용, `TriggerSpec.max_wait_seconds` 미집행, Goal 대비 stop buffer 불일치를
accepted로 판정했다. 계산식·설정 검증·공용 cadence validator·leg deadline을 각각 근본 계약에 반영했으며,
ADX golden vector와 default `StrategyEvaluator` exact detector 검증을 추가했다.

MACD/Stochastic/ADX는 이미 폐쇄된 impulse trigger 봉을 포함해 confirmation을 계산한다. RVOL baseline과
ATR/origin은 trigger를 제외한다. 두 의미를 섞어 "모든 indicator trigger-excluded"라고 표현하지 않는다.

기존 파일 처분은 명시적이다. `momentum_burst_signal.py`의 indicator 수학은 golden vector로만 참고하고
`TradeSignal`/resolver/confluence/ATR-RR 좌표는 폐기한다. `zone_scenario._build_impulse`의 trigger-excluded RVOL,
climax cap, counter-wick, shallow retest, measured move 아이디어는 typed 계약으로 재작성한다. legacy BM1
roster/scan/entry/scenario/backtest caller는 production composition과 open-state migration이 끝난 cutover에서
동시에 삭제하며 env dual runtime은 만들지 않는다.

- Shen, Urquhart, Wang, *Bitcoin intraday time-series momentum*, Financial Review 57(2), 2022.
  https://doi.org/10.1111/fire.12290
- Barucci, Giuffra Moncayo, Marazzina, *Market impact and efficiency in cryptoassets markets*, Digital Finance 5, 2023.
  https://doi.org/10.1007/s42521-023-00095-9
- Pindza, *Microstructure alpha: hierarchical learning and cross-asset transfer in cryptocurrency markets*,
  Frontiers in Blockchain 9, 2026. https://doi.org/10.3389/fbloc.2026.1811716
- Binance, *Kline/Candlestick Streams*.
  https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Kline-Candlestick-Streams

| 자산 | 현재 상태 | V3 처분 |
|---|---|---|
| `trade/strategy/strategies.py` | roster/consensus 일부 구현 | 전략 ID와 detector 소속 하베스트, V3 typed registry로 재작성 |
| `trade/strategy/families/*` | 33 전략 분류 존재 | 전량 inventory 검증 후 StrategySpec 데이터로 이식 |
| `trade/strategy/engines/*` | 탐지와 좌표/정책 혼재 | pure detector만 이식, 좌표·발주·env branch 제거 |
| `strategy_builder_map.py` | 다중 허용·unknown fail-open | V3 전단사 registry로 교체 |
| `entry_system/*` | 좌표 복사 facade | 04 wiring 후 삭제 |
| `scenario/pipeline.py` | scenario+fire+execute 혼합 | 04 materialize, 05 fire, 07 execute로 분해 후 legacy 삭제 |
| `crypto_entry_plugins.py` | 별도 inclusion env | registry state로 흡수 후 삭제 |
| engine별 enabled env | 다수 존재 | strategy inclusion 또는 숫자 parameter로 정규화; 방식 토글 삭제 |

## 8. 검증 질문

1. 모든 ACTIVE strategy가 정확히 하나의 unique Blueprint를 갖는가?
2. unknown strategy/blueprint가 fail-closed인가?
3. detector package가 risk/execute/manage/broker를 import하지 않는가?
4. 하나의 강한 독립 evidence는 전략 spec에 따라 candidate가 될 수 있고, 상관된 다섯 지표는 다섯 표가 되지 않는가?
5. disabled strategy를 꺼도 pipeline implementation과 다른 전략 결과는 동일한가?
6. 같은 frame/config/registry revision에서 opinion 직렬화가 결정적인가?
7. long/short가 동일 threshold 복사가 아니라 별도 evidence/비용 cell로 귀속되는가?

---

## 엔진 분배 A1 — 57 legacy 엔진 inventory (Stage 0 Wave1, 2026-07-16 · researcher + lead CONFIRMED)

> §S7-0 실측 정정의 근거. lead 실코드 확인: `SignalDetection`(side+evidence_group+strength/reliability, **entry/SL/TP 없음**) · `SymbolSnapshot.fields: Mapping[str,Observed[object]]`(observe-fact SSOT) · inline network fetch 엔진 = grep 2~3개.

**결정적 사실**: 57 엔진 **전부 strategy_detector**(모두 `evaluate()→Optional[TradeSignal]` side 포함), **observe_fact = 0.** "값"은 이미 observe 층 생산, 엔진은 소비자. → 이분 축 "엔진 통째 이전" 오해 금지, 유의미 축 = **내부 raw fetch 여부(split)**.

**분류 (전부 layer_target=strategy_detector):**
- **split 9** (raw fetch 내부 → observe 생산자 이전 후 순수 detector화, `observe_producer_gap` non-empty):
  - 네트워크 inline: GEXReversal(gex), MaxPainPin(max_pain), SpotPerpCVD(spot_perp_taker_div) — 전부 mainnet 공개 GET(누수 아님)
  - 이벤트 스트림+mutable state: Tier1OBIExtreme(obi/tfi), Tier1FundingCliff(funding_to_settle), Tier1LiquidationReentry(liq_notional)
  - 오더북 inline compute: LiquidityGap(orderbook_gap)
  - 특수(raw fact 아님): AlBrooks2ndEntry(execution-feedback state), RangeBundle(detector-of-detectors→confluence)
- **나머지 48** (관측 생산자 이미 존재 → **좌표 entry/SL/TP만 04로 분리**하면 순수 detector = 하베스트 대량 경로):
  - A 차트패턴 13(DUPLICATE geometry), B OHLCV/지표 20, C 파생/포지셔닝 fade 10(snapshot 필드 소비), E REWRITTEN 5 + TrendInitiation(OWNER_REQUIRED).

**manifest 축 설계 (구현=승인 후)**: `layer_target ∈ {observe_fact, strategy_detector}`(전 57=strategy_detector) + `observe_producer_gap: frozenset[str]`(split 9만 non-empty). startup fail-closed: gap non-empty인데 미배선이면 REWRITTEN 승격 금지(S7 item-7 강제).

**안전(candidate, 독립검증 대상)**: mainnet 누수 0(split network=공개 GET/WS). SpotPerpCVD·CrowdFade zscore "record 전 read"(과거만) — observe 이전 시 record/read 순서(lookahead 0) 보존 회귀 필요. Tier1 mutable state 이전 시 재현성 재검.

## 2026-08-18 — N5 매크로/미장 관계축 보강 조사

### 로컬 실사

- `EvidenceGroup.CROSS_ASSET_MACRO`는 타입만 있고 detector/requirement/manifest/test 소비는 inspected
  scope(`00_auto_trade/src/auto_trade`, `tests/auto_trade`)에서 찾지 못했다.
- 수집·PIT store·manage prior는 이미 존재하지만 strategy `DetectionContext`에는 macro fact가 없다.
- `app/bootstrap.py`가 Finnhub/FRED credential 존재 여부로 collector 전체를 묶어 keyless Yahoo
  `^VIX/^TNX`와 Deribit lane까지 함께 비활성화한다. 공급자별 capability 분리가 먼저다.
- `scenario/geometry_primitives/ladder.py`는 모든 group score 평균을 allocation에 사용하므로 macro group을
  단순 추가하면 position allocation이 조용히 변한다. allocation 참여 group의 명시 계약이 선행돼야 한다.

### 외부 1차 출처와 채택 판단

- Liu·Tsyvinski·Wu, *Common Risk Factors in Cryptocurrency*는 crypto market/size/momentum 세 요인이
  횡단 기대수익을 설명한다고 보고한다. 미국 자산 관계는 crypto-native factor를 대체하는 총점이 아니라
  별도 supporting/conditional evidence여야 한다.
  https://www.nber.org/papers/w25882
- BIS IFC의 Bitcoin determinant 연구는 S&P/Nasdaq의 양(+) 영향 결과와 전통 자산과의 무상관 결과가
  문헌에 공존함을 정리한다. 고정 부호 risk-on/risk-off 규칙보다 rolling relation과 typed abstain이 맞다.
  https://www.bis.org/ifc/publ/ifcb61_08.pdf
- 고빈도 lead/lag 연구는 관계가 일중 고정이 아니며 거시 발표·미국장 개장 같은 시점에 바뀐다고 보고한다.
  crypto 전용 결과로 과장하지 않고 session-aware lag 후보를 평가해야 한다는 방법론 근거로만 채택한다.
  https://arxiv.org/abs/1111.7103
- BIS의 달러·자본흐름 연구와 2025 FX 리뷰는 달러/VIX의 위험선호 대리 역할과 상관관계 반전 사례를
  함께 보여준다. UUP/VIXY/TLT/TNX 부호를 영구 상수로 두지 않고 관측된 beta/correlation에 맡긴다.
  https://www.bis.org/publ/qtrpdf/r_qt2409d.htm
  https://www.bis.org/publ/qtrpdf/r_qt2512b.htm

### 채택 계약

`US asset source → versioned CrossAssetFrame → symbol별 rolling correlation/beta/lead-lag/residual
strength(PIT fact) → ContextRequirement → CROSS_ASSET_MACRO detection → StrategyOpinion/Thesis`.
관계 fact는 방향 없는 측정이고 long/short/risk-on/decoupling은 detector 판단이다. 최소 표본·coverage·freshness
미달은 macro 의존 detector만 abstain하며 비매크로 weapon을 막지 않는다. replay에 같은 global frame이 없으면
live fetch나 중립값을 만들지 않는다.

### 2026-08-18 적용 판정

- **Applied now:** 공급자별 credential 결박 해체, raw `MacroAlignmentFact`의 PIT content revision·고정
  universe coverage·field freshness, tick당 1회 Route-A(`DetectionContext`), 선언형 `MacroRequirement`,
  geometry allocation group allowlist.
- **Deferred by prior owner decision:** rolling relation detector와 active weapon 편입. 현재 durable
  `macro_observations`·`observation_snapshots`의 forward census로 예측력을 판정한 뒤 진행한다.
- **Rejected:** 기존 `risk_score`의 고정 부호를 N5 전략 방향으로 재사용하거나, replay에서 global macro
  frame이 없을 때 live fetch/0점 중립을 합성하는 방법.
