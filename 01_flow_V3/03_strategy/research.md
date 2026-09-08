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

---

## 2026-09-08 — S08 사전 지도: 19무기 → 패밀리 재분류 (opus researcher, 읽기 전용 · lead 미대조 항목은 S08 착수 시 실코드 재검)

## Role/goal
S08 read-only inventory: 19 weapons → manifest facts, family assignment, structural duplicates, reusable organs, minimal family-manifest extension, data reality, test contracts. No edits made.

## Scope inspected
`P/weapons/*/{manifest,detectors,blueprint,evaluators}.py` (19 dirs) · `P/strategy/{manifest,spec,registry,migration_manifest,primitives,pattern_primitives}.py` · `P/scenario/geometry_primitives/*` · `P/app/composition.py` · `P/infra/config.py:110-304` · `P/learn/{calibration,exit_review}.py` · `scripts/ops/desk_data.py:4821-5043` · `tests/auto_trade/{strategy,weapons}/*` · `01_flow_V3/DESIGN_V2_REBUILD.md` §1.1/§6/§11/§12-3/§15 · `pipeline/results/session_20260905_2000_live_decision_frame.md` §16/16-b/16-e/16-g. Greps: `family|Family|group|variant`, `geometry_primitives\.`, `declared_trigger_keys`, `cell_strategy_id|strategy_id`, `NUMERIC_TUNING_KEYS`.

## 1. Weapon table (all `P/weapons/<id>/manifest.py`; state = `SPEC.state`)

| id | style | TF (candle_req) | required_evidence | regimes | state | detector thesis (1줄) | blueprint 기하 primitives | trigger / invalidation | dials (n, SPEC.parameters) |
|---|---|---|---|---|---|---|---|---|---|
| A_pullback_swing | swing | M15,H1(+TREND organ H1) | STRUCTURE·TREND_MOMENTUM | TREND | PASSIVE | 추세 눌림 후 구조 품질·추세지속 2 detector (`detectors.py:40,147`) | ladder·opinion_anchor·structural_target | `("touch_anchor","close_reclaims_anchor")`+LADDER / `closed_bar_beyond_boundary` (`blueprint.py:56-59`) | 10 (`minimum_structure_quality` 0.60) |
| A5_htf_day_pullback | day | M15,H1(TREND×2) | STRUCTURE·TREND_MOMENTUM | TREND·TRANSITION | ACTIVE | 15m EMA20 되돌림 후 bar[-2] 극값 종가돌파 + 1h EMA20/50 편향(ATR 정규화) (`detectors.py:78,278`) | ladder·opinion_anchor·structural_target | 단일 `_TRIGGER_KEY`+LADDER / 단일 rule (`blueprint.py:67-68`) | 15 (`a5_htf_min_separation_atr` 1.0) |
| A6_breakdown_short_swing | swing | M15,H1,H4(TREND×3)+field req | STRUCTURE | TREND·TRANSITION | ACTIVE | 1h 추세 + 15m EMA 거부(부호대칭 커널) + 종가 이탈 (`detectors.py:105,665,673`) | ladder·opinion_anchor·structural_target | SHORT/LONG 2키+LADDER / 2 rule (`blueprint.py:91-96`) | 17 |
| B_breakout_day | day | M15 | STRUCTURE·VOLUME_FLOW | TREND·TRANSITION | ACTIVE | 돌파 수용(acceptance) + 볼륨 확장 품질 (`detectors.py:238,300`) | single_leg·opinion_anchor·structural_target | retest+acceptance 2키 / `closed_bar_beyond_boundary` (`blueprint.py:104-105`) | 11 (`breakout_volume_ratio` 1.5) |
| BM1_momentum_burst_scalp | scalp | M15,H1(TREND H1) | TREND_MOMENTUM·VOLUME_FLOW | TREND | PASSIVE | 15m 임펄스 돌파 + 봉 형상 밴드 + 흐름 (`detectors.py:397,519`) | **opinion_anchor only** | `bm1_shallow_impulse_retrace` / `..breaks_impulse_origin..` (`blueprint.py:17-27`) | 31 (`bm1_min_body_ratio` 0.60 · `bm1_max_trigger_range_atr` 3.5) |
| BM2_vol_contraction_scalp | scalp | M15,H1(TREND H1) | STRUCTURE·VOLUME_FLOW | RANGE·TRANSITION·TREND | ACTIVE | 볼린저 스퀴즈 + 종가 밴드돌파 + 1h EMA 정렬 + 볼륨 ≥1.5× (`detectors.py:329,498`) | opinion_anchor·structural_target | 단일 키 / 단일 rule (`blueprint.py:60-61`) | 21 |
| BM3_day5m_transition_day | day | M5,H1(TREND H1) | STRUCTURE·VOLUME_FLOW | TREND·TRANSITION | PASSIVE | Supertrend flip + 1h EMA 정렬 + 볼륨 ≥1.2× (`detectors.py:292,411`) | opinion_anchor·structural_target | 단일 키 / 단일 rule (`blueprint.py:61-62`) | 16 |
| C1_topping_reversal_swing | swing | M15 | STRUCTURE | TREND·TRANSITION | PASSIVE | 6 패턴(DT/H&S/RisingWedge + 가격축 미러 3) (`detectors.py:432,532,663,791,897,1030`) | ladder·**pattern_retest**·structural_target | 넥라인 리테스트 2키+LADDER / 2 rule | 23 |
| C2_bear_continuation_swing | swing | M15 | STRUCTURE | TREND | PASSIVE | 4 지속패턴(BearFlag/DescTri + 미러 BullFlag/AscTri) (`detectors.py:457,583,729,854`) | ladder·**pattern_retest**·structural_target | 지속 리테스트 2키+LADDER / 2 rule | 23 (`c2_flag_pole_min_atr` 2.5) |
| L1_fvg_reclaim_day | day | M15 | STRUCTURE | TREND·TRANSITION | ACTIVE | 미소진 FVG 터치 후 종가 되찾기 (`detectors.py:41,60,101`) | ladder·opinion_anchor·structural_target | `fvg_reclaim_entry_window`+LADDER / `closed_bar_beyond_fvg_far_edge` | 9 (임계 가드 0 — census 확인) |
| L2_naked_poc_magnet_scalp | scalp | H1,M15 | STRUCTURE | RANGE·TRANSITION | PASSIVE | 미방문 UTC-세션 POC 향 종가 반전봉 (`detectors.py:71`) | **opinion_anchor only** | `npoc_reversal_entry_window` / `closed_break_or_poc_pretouch` | 12 |
| L3_trendline_bounce_day | day | M15 | STRUCTURE | TREND·TRANSITION | PASSIVE | 투영 추세선 밴드 거부 + 볼륨 (`detectors.py:38,179`) | ladder·opinion_anchor·structural_target | `trendline_retest_hold`+LADDER / 1 rule | 21 (`trendline_volume_ratio` 1.2) |
| L4_scalp3m_mr_scalp | scalp | M3 | STRUCTURE | RANGE | PASSIVE | 3m 자체 볼린저 밴드 종가-거부 평균회귀 (`detectors.py:45,93`) | **opinion_anchor only** | MARK_WINDOW + outer-band 2키 / 1 rule | 17 |
| RF1_band_fade_scalp | scalp | M15(TREND M15) | STRUCTURE | RANGE | PASSIVE | Keltner/RSI 재진입 + VWAP ±2σ 소진 2 detector (`detectors.py:192,362`) | opinion_anchor·structural_target | 단일 키 / 단일 rule | 24 (`rf1_vwap_adx_max` 20) |
| RF3_crowd_fade_scalp | scalp | M15(BAR_FLOW M15)+field req | POSITIONING_SENTIMENT | RANGE·TRANSITION | ACTIVE | 군중↔스마트머니 robust-z 극단 + 테이커 flip 페이드 (`detectors.py:183`) | opinion_anchor·structural_target | 단일 키 / 단일 rule | 11 (`rf3_z_threshold` 2.0) |
| RF4_funding_fade_scalp | scalp | M15,H1(TREND H1)+field req | POSITIONING_SENTIMENT | RANGE·TRANSITION | PASSIVE | 펀딩 극단 + 약한 1h 추세 → 과밀측 페이드 (`detectors.py:134`) | opinion_anchor·structural_target | 단일 키 / 단일 rule | 18 (`rf4_funding_overheated` 0.0005) |
| RF6_lsr_flat_funding_scalp | scalp | M15,H1+field req | POSITIONING_SENTIMENT | RANGE·TRANSITION | PASSIVE | LSR 극단 + 펀딩 평탄 → 군중 페이드 (`detectors.py:117`) | opinion_anchor·structural_target | 단일 키 / 단일 rule (`blueprint.py:51-52`) | 17 (`rf6_lsr_long_extreme` 2.5/`_short_extreme` 0.4) |
| R_gex_reversal_scalp | **day**(id는 scalp) | M15+field req | POSITIONING_SENTIMENT | RANGE·TRANSITION | PASSIVE | 만기 근처 변위·전환·비패닉 15m 봉이 max-pain으로 회귀 (`detectors.py:202`) | opinion_anchor·structural_target | `r_gex_pin_fade_limit` / `r_gex_closed_bar_runs_past_swing_from_pin` (`blueprint.py:76-86`) | 15 (`gex_min_displacement_frac` 0.005) |
| S_sweep_reversal_swing | swing | M15 | STRUCTURE·EXECUTION_LIQUIDITY | RANGE·TRANSITION | ACTIVE | 레인지 엣지 스윕 + 리클레임 품질 (`detectors.py:97,136`) | single_leg·opinion_anchor·structural_target | `liquidity_sweep_reclaim` / `closed_bar_beyond_boundary` | 15 (`minimum_reclaim_quality` 0.65) |

**Dial 등록 사실:** 326개 weapon-local dial은 전부 `SPEC.parameters`(manifest)에 선언되며 **`NUMERIC_TUNING_KEYS`(`P/infra/config.py:110-303`)에는 무기/전략 스코프 키가 0개**다 — 즉 `config/runtime_tuning.json`으로 무기 다이얼을 못 돌린다. 유일한 오버라이드 경로 = 리플레이 번들 `_apply_parameter_overrides`(`P/app/composition.py:262-351`) + `construction_bound_parameters`/`blueprint_factory`(`P/strategy/manifest.py:44-78`).

## 2. 패밀리 배정 + 구조 중복 (detector 코드 근거)

| 무기 | 제안 패밀리 | 메커니즘 근거(1줄) |
|---|---|---|
| B·A5·A6·A·L3 | ① 지속·확장 | 상위TF 방향 조건 + 되돌림/리테스트 후 **같은 방향** 재개(`A5 detectors.py:78`, `A6 :105`, `A :40`, `L3 :179`, `B :238`) |
| BM1·BM2·BM3 | ① (변동성 확장 변주) | 압축/전환 봉 + **prior-window 볼륨 확장** 확인 후 방향 진입(`BM2 :498`, `BM3 :411`, `BM1 :519`) |
| C2 | ① (패턴 표현) | 이탈 후 재테스트 지속 = ① 메커니즘의 패턴 어휘(`detectors.py:457,583`) |
| L1·S | ② 구조 회복·실패 돌파 회귀 | 이탈→회복(FVG reclaim `:101` / sweep reclaim `:136`) |
| L2·L4·RF1 | ② (평균회귀 변주) | 기준가(POC/밴드/VWAPσ)에서 이탈 후 종가 거부·회귀(`L2 :71`, `L4 :93`, `RF1 :192,362`) — 셋 다 `thesis_kind=MEAN_REVERSION` |
| C1 | ② (패턴 표현) | 추세 실패 반전 넥라인 회귀(`detectors.py:432`) |
| RF3·RF4·RF6·R | ④ 포지셔닝·펀딩 불균형 | 포지셔닝 관측값(z/funding/LSR/maxpain) 극단 → 과밀측 페이드(`RF3 :183`, `RF4 :186`, `RF6 :174`, `R :202`) |
| — | ③ 상대 움직임 | **현 19무기 중 0개.** RS/BTC 선행은 `P/observe/market_view.py`(기회 배분)에만 있고 weapon detector 없음 |
| — | execution-research(F5 OBI) | weapon 0개. 현 `EXECUTION_LIQUIDITY` 소비는 S 1건뿐 |

**DESIGN §6 불일치 1건:** 문서가 A6를 ①과 ④에 동시 배치. detector 코드(`A6 detectors.py:105` = EMA 거부 커널, 포지셔닝 필드 미소비)로는 **① 단독**이 맞다. RF4의 `blueprint.py:56-57` DERIVATIVE_DISLOCATION 오버레이 opt-in이 ④ 소속의 코드 증거.

**구조적 중복(같은 로직·다른 다이얼 → 파라미터 1개짜리 변주로 병합 후보)**
| 쌍 | 근거 |
|---|---|
| **BM2 `VolatilityContractionFlowDetector`(`detectors.py:498-563`) ≡ BM3 `SupertrendFlipVolumeDetector`(`detectors.py:411-474`)** | 본문이 줄 단위 동일(`_config`→`usable`→overlay→`_setup`→`prior_window_mean_volume`→`vol_mult` 비교→`abstain("volume_expansion_below_min", margin=…)`→`clamp01(base+span·min((rvol−mult)/mult,1))`). 차이 = 다이얼 접두(`bm2_`/`bm3_`)·`vol_mult` 1.5/1.2·facts 문자열. B의 `BreakoutFlowQualityDetector`(`:300`, `breakout_volume_ratio` 1.5)도 같은 계열 |
| **RF4 `FundingContrarianFadeDetector`(`:142-260`) ≈ RF6 `LsrFlatFundingFadeDetector`(`:125-240`)** | 동일 골격: overlay→`integer_parameter` 창/지표→`candles(M15,H1)`→포지셔닝 필드 게이트→`h1_adx_above_max`(RF4 25.0/RF6 28.0, margin 식 동일)→`warmed_wilder_atr`/`warmed_wilder_rsi`→`rsi_too_extended`→side→`_stop_band(close, atr·mult, side)`. `_stop_band` 헬퍼가 **두 파일에 복제**(RF4 `:110-130`, RF6 `:94-113`). 차이 = 극단 판정 필드(funding vs LSR)와 1h 추세 조건(EMA쌍 vs 없음) |
| C1 미러 3 detector(`DoubleBottom :791`, `InverseH&S :897`, `FallingWedge :1030`) / C2 미러 2(`BullFlag :729`, `AscTri :854`) | docstring이 "Price-axis mirror of …" — 부호 반전 파라미터화 대상. 게다가 `migration_manifest.py:213`은 이 legacy 엔진명(`BullFlag`·`AscendingTriangle`·`DoubleBottom`·`FallingWedge`·`InverseHeadAndShoulders`)을 **B_breakout_day 소유**로 기록하고 `_DUPLICATE`(`:298-307`)로 분류 — 계보상 이미 중복 표시됨 |
| **진짜 구별됨**: RF3(BAR_FLOW organ robust-z + taker flip), R(옵션 max-pain, 외부 venue), L1(FVG), S(sweep), L3(추세선 fit), A6(부호대칭 EMA 커널), BM1(임펄스 형상 밴드), L4(전용 볼린저 — `detectors.py:45` "공유 organ과 엣지 계약이 다르다") | |

**병합 선례(재발명 금지):** RF1은 이미 legacy 2엔진(`KeltnerRSI`+`VWAPBandReversion`, `migration_manifest.py:254`)을 detector 2개짜리 1무기로 합친 형태 — "패밀리 변주 = 무기 1개 + detector N" 패턴이 이미 존재.

## 3. 재사용해야 할 기존 장기 (신설 금지)

| 장기 | 위치 | S08 재사용 지점 |
|---|---|---|
| `WeaponManifest` + 8 boot invariant | `P/strategy/manifest.py:27-78,119-367,378-431` | 필드 추가는 여기 1곳. invariant 7은 R1b로 명시 유예(`:1-5`) |
| **`StrategySpec.family` — 이미 존재** | `P/strategy/spec.py:267,289` | 19무기 전부 값 보유(breakout/momentum/momentum_burst/trend_pullback/trend_breakdown/chart_pattern/level/positioning_fade/options_positioning/liquidity_reversal 10종). **새 `family` 필드 신설은 이원화** — 값 재분류가 맞다 |
| 로스터 조립 | `P/app/composition.py:87-161`(디렉터리 discovery, `strategy_id != package_name` → violation `:125`), `:374-431`(`runs_detectors` 필터), `:262-351`(파라미터 오버라이드), `:211-258`(`force_state`) | 로스터는 **폴더명 = strategy_id** 계약 |
| `StrategyRegistry` 3-집합 | `P/strategy/registry.py:52-83` (`active_specs`/`entering_specs`/`passive_specs`) | 패밀리 필터는 이 위에 property로 |
| 기하 primitives | `P/scenario/geometry_primitives/{structural_target,ladder,pattern_retest,single_leg,opinion_anchor}.py` (사용 16/7/2/2/17) | 패밀리별 기하 정책의 실제 SSOT |
| 파생 organ 계약 | `P/strategy/spec.py:55-200` `DerivedOrgan{TREND,BAR_FLOW,RANGE_VOL}` + `OrganRequirement`; 소비 `P/strategy/primitives.py`·`requirements.py`·`app/scan.py` | `observe/*_facts` 라는 별도 모듈은 **없다**(inspected scope) — 파생 사실은 organ 계약으로 흐른다 |
| 공용 detector 유틸 | `P/strategy/primitives.py`(`parameter`/`integer_parameter`/`usable`/`abstain(margin=)`/`detection`), `pattern_primitives.py`(볼린저·피벗 등) | near-miss margin census가 여기 붙어 있음 |
| levels | `P/levels/{profile,book,query,swing}.py` — `_LEVEL_SOURCED_ANCHOR_KINDS`(`manifest.py:22-24`)가 invariant 6에서 앵커 공급 | |
| **기존 family-level 추상화** | `StrategySpec.family` 문자열 + Desk `_FAMILY_KR`(`scripts/ops/desk_data.py:4842-4846`, 소비 `:5032`). 그 외 `family`/`variant`/`group` 클래스·라우팅은 **inspected scope에서 미발견** | |

## 4. 최소 "family variant manifest"

`StrategySpec`에 4필드 추가(기본값 있는 keyword 필드로 **`macro_requirements` 뒤에** — `spec.py:283-286`가 위치 민감성 주석을 이미 남김):
`family`(기존, 값만 ①~④로 재분류) · `variant: str` · `mechanism: str` · `evidence_status: Enum{동작검증, 연구채택, 성과승격}`. 검증은 `__post_init__`의 `_required` 루프(`spec.py:289`)에 이름만 추가.

**불변식 영향(전수 확인):** 8 invariant는 전부 `strategy_id`/`blueprint_id`/`detector_id`/anchor/trigger/invalidation만 본다(`manifest.py:119-367`) → 신규 필드는 **무영향**. `StrategyRegistry.__post_init__`(`registry.py:24-44`)도 3 id만 본다. `discover_weapon_manifests`(`composition.py:125`)는 **폴더명 = strategy_id**를 강제하므로 `strategy_id`만 안 바꾸면 부팅 안전.

**따라서 재라벨링 = `family`/`variant`/`mechanism`/`evidence_status`만 바꾸고 `strategy_id`·`blueprint_id`·`detector_id`·폴더명·`style`은 동결.** `strategy_id`(및 파생)를 durable key로 쓰는 소비자 전수:

| 소비자 | 위치 |
|---|---|
| exit_reviews `cell_strategy_id`(payload 키·컬럼) | `P/learn/exit_review.py:383,746,1321,1750` + 백필 `scripts/analysis/backfill_exit_review_cell_key.py` |
| calibration 셀 키 = **(strategy_id, regime, side, style)** | `P/learn/calibration.py:320-323,344-346,2169-2173` → **`style` 변경도 계보를 끊는다**(R_gex의 id=scalp/style=day 불일치가 `manifest.py:72-79`에 이미 문서화) |
| scan_dispositions 셀 + near_miss/near_miss_margin | `P/learn/scan_disposition.py`(28회), 소비 `scripts/analysis/daily_self_review.py`(23회) |
| watch_disposition·excursion_stats·risk_decisions·graduation_proposals·events | `P/learn/{watch_disposition,excursion_stats,risk_decisions,graduation_proposals,events}.py` |
| 실행/저장 | `P/infra/effect_store.py`(29) · `scenario_store.py`(16) · `notify.py`(4) · `decision_journal.py` |
| 리플레이 번들·배치 이력 | `P/replay/{bundle,batch,driver,report}.py`(6/22/6/7) · `scripts/replay/{run_one,kaggle/*}.py` · 번들 JSON `{"strategy_id": "..."}`(세션 §16-e:547-549) |
| Desk 라벨 | `scripts/ops/desk_data.py:4821-4841 _WEAPON_KR`(19키 하드코딩) + `_FAMILY_KR:4842` + `crypto_desk.py`(11) · `daily_rollup.py`(11) |
| 레거시 계보 | `P/strategy/migration_manifest.py:207-275`(strategy_id ↔ legacy engine 소유 + `assert_cutover_ready`) — 이름 변경 시 여기가 먼저 깨진다 |
| 테스트 하드코딩 19 id | `tests/auto_trade/strategy/test_passive_observe_roster.py:43-66` |

## 5. 데이터 실재 (§1.1 exit_reviews 38건 + §16 census)

| 무기 | n / ΣR (§1.1) | 임계 병목(census, §16:466-482) | 판정 |
|---|---|---|---|
| L1 5/+0.37 · B 5/+0.37 | 유일한 양수 2 | B `volume_ratio_below_min` 44% · `acceptance_quality_below_min` 21% | n≤5 → **INCONCLUSIVE**(문서 명시 "n≤6이라 무기 판정 근거 부족") |
| C1 1/−0.34 · L2 3/−0.42 · A6 2/−0.59 · R 4/−1.36 · RF6 1/−1.49 · RF3 4/−2.64 · A5 2/−2.78 · A 5/−3.38 · BM3 6/−3.81 | 체결 有, 전부 소표본 | RF3 100% · RF6 100% · A5 33% · A 33% · R 29% | **INCONCLUSIVE** |
| **S · BM1 · BM2 · L3 · L4 · RF1 · RF4 · C2 (8)** | **체결 0** | BM1 92% · RF4 100% · RF1 94% · L3 62% · C2 52% · S 21% · BM2 `no_squeeze` 92%(전제 부재) · L4 100%(전제 부재) | **INCONCLUSIVE — 삭제 사유 아님**(§12-3) |
| 완화 실증 결과 | — | RF3 z 2.0→1.6 리플레이 후보 +0 → **기각**; BM1 형상 20% 완화 후보 +0 → **기각**(§16-e:536,560) | 다이얼 완화가 공급 병목의 답이 아님이 2건 실증 |

## 6. 패밀리 층 도입 시 재표현 대상 테스트

| 테스트 | 잠그는 계약 | 필요 조치 |
|---|---|---|
| `tests/auto_trade/strategy/test_passive_observe_roster.py:43-66,79,93,106,123` | ACTIVE 7 / PASSIVE 12 **id 리터럴** + 폴더 전수 일치 | 상태 변경 시 갱신. family 추가만이면 무영향. `test_roster_split_is_exact_and_covers_every_weapon_folder`가 폴더 rename의 안전망 |
| `tests/auto_trade/strategy/test_weapon_manifest.py:182-583` | 8 invariant + `test_discovered_arsenal_validates_every_observed_weapon_and_reports_exact_disabled_set:583` | 신규 필드 검증 케이스 추가(패밀리 값 도메인 enum화 시 필수) |
| `tests/auto_trade/strategy/test_promoted_parameters.py:125,179,210,336,348` | AST 인구조사 — 무기 접근자 default ↔ manifest 선언 드리프트, 생성자-바인딩 다이얼 전수 | **BM2/BM3 flow detector 병합 시 여기가 먼저 깨진다**(다이얼 접두 변경) |
| `tests/auto_trade/strategy/test_registry.py` · `test_architecture.py:16,31,63` | 레지스트리 bijection · strategy/weapons의 실행·리스크·transport import 금지 | family 라우팅을 `strategy/`에 두면 §import 격리 유지해야 |
| `tests/auto_trade/weapons/{test_tp_anchor_kind_contract,test_tp_anchor_timeframe_contract,test_stage2_slice9_contracts}.py` | TP 앵커 종류/TF · TTL·창 계약 | 기하 primitives를 패밀리 정책으로 옮기면 재표현 |
| 무기별 단위 15종(`test_rf3_crowd_fade.py`, `test_bm2_vol_contraction.py`, …) + `test_near_miss_trace.py` | 가드 코드명·margin 손계산 정확값(RF3 1.6/2.0 · RF4 0.0004/0.0005 · B 1.0/1.5 등, §16-c:500) | 중복 병합 시 가드 코드명이 바뀌면 census 계보도 끊김 — 코드명 동결 권장 |

## Uncertain / 미확인
- BM1·L2·L4가 `structural_target`을 안 쓰는 이유(설계 선택 vs 누락)는 blueprint 본문 미독 → `미확인`. 셋 다 `opinion_anchor` 단독이라 TP 좌표 산출 경로가 다르다(S03 경제기하와 충돌 여부 = 조사 대상).
- `family` 문자열 10종의 소비자는 Desk 표시 1곳뿐으로 보이나, 전수 grep은 `.py` 대상만 수행 — HTML/JS 소비는 미조사.
- 8 boot invariant에 `family`/`style` 검증이 없다는 것은 `manifest.py:119-367` 정독으로 확인했으나, `style` 문자열의 런타임 소비자(`risk/sizing`의 `style_base_r_<style>`, materializer exit style)는 `R_gex manifest.py:74-76` 주석 인용으로만 확인 — 실코드 대조 미수행.
- §1.1 원장 수치는 문서 인용이며 본인이 sqlite로 재확인하지 않았다(도구 없음).

---

## 2026-09-08 — S08 확정 (구현 슬라이스 산출 · 실코드 대조 완료)

사전 지도(위 절)의 제안을 실코드로 검증해 확정한 결과다. 상세 증거·pytest 요약 =
[pipeline/results/session_20260908_s08_weapon_families.md](../../pipeline/results/session_20260908_s08_weapon_families.md).

### 1. 사전 지도 `Uncertain / 미확인` 4건 판정

| # | 사전 지도의 미확인 | 판정 | 실코드 근거 |
|---|---|---|---|
| 1 | BM1·L2·L4 가 `structural_target` 을 안 쓰는 이유(설계 vs 누락) | **설계 선택 — 누락 아님** | 셋 다 TP 좌표를 **detector 가 만든 micro anchor** 에서 뽑는다: BM1 `MEASURED_MOVE`(`blueprint.py:57,67,75`), L2 `NAKED_POC`(`:42`), L4 `BOLLINGER_ENVELOPE` 중심(`:55,65`). 레벨북 `structural_target` 을 겹쳐 놓으면 TP 소스가 둘이 되어 이원화된다 |
| 2 | `family` 문자열 10종의 소비자 — HTML/JS 미조사 | **소비자는 총 2곳, JS 는 서버가 이미 한글로 바꾼 값만 그린다** | 라이브 트리 전수 grep(`.py`/`.js`/`.html`/`.json`): ①`app/scan.py:1301` `situation_hint=spec.family` ②`scripts/ops/desk_data.py:5032` `_FAMILY_KR.get(...)`. JS 는 `desk/learning.js:95`·`desk/research.js:130` 에서 `x.family`/`s.family` 를 그대로 출력만 한다(맵핑·분기 0). 재배선 후 구 10종 문자열 잔존 참조 **0** |
| 3 | 8 boot invariant 에 `family`/`style` 검증 없음 + `style` 런타임 소비자 | **둘 다 확인** | 구 invariant 1~8 은 id·앵커·트리거·무효화만 본다(`manifest.py:130-376` 정독) → S08 이 **invariant 9** 로 family 를 처음 잠갔다. `style` 실소비자 = `risk/edge_policy.py:51` `limits.style_base_r[edge.style]` · `risk/engine.py:135,214` · `risk/management.py:231` · `risk/models.py:372-387`(`tier_mult` 키 일치 강제) · calibration 셀 키 `CellKey(strategy_id, regime, side, style)`(`learn/calibration.py:346`). **`style` 동결이 계보 보존의 필요조건**임이 실코드로 확인됨 |
| 4 | §1.1 원장 수치(exit_reviews 38건)를 sqlite 로 재확인 안 함 | **여전히 미확인 — 본 슬라이스 경계 밖** | `data/auto_trade_runtime/**` 는 S08 지시의 금지 경로다. 따라서 19무기 전부 `evidence_status=OPERATIONAL` 로 두고 상향은 근거 파일이 붙을 때로 미룬다(invariant 9 가 근거 없는 상향을 부팅에서 막는다) |

### 2. 확정된 계약

- **값 도메인** = `strategy/spec.py::StrategyFamily` 5값. 구 문자열 10종 폐기.
- **선언 필드 4개** = `variant`(패밀리 안 유일)·`mechanism`(1문장)·`evidence_status`·`evidence_ref`.
  `variant`/`mechanism` 은 `StrategySpec.__post_init__` 의 `_required` 루프가 빈 문자열을 거부한다.
- **boot invariant 9** = 도메인 밖 family(무기 단위) · 근거 없는 `RESEARCH_ADOPTED` 이상(무기 단위) ·
  같은 패밀리 안 중복 variant(무기고 단위).
- **조회** = `StrategyRegistry.specs_in_family()` 1개(새 클래스 없음, 상태 미필터, 도메인 밖은 `KeyError`).
- **동결 유지 확인** = `strategy_id`·`blueprint_id`·`detector_id`·폴더명·`style`·다이얼 키·abstain 코드명·
  `migration_manifest.py` 매핑 전부 무변경. `family` 는 `_opinion_id` 페이로드에도 없다
  (`confluence.py:79-82` — strategy_id·blueprint_id·frame_id·side·disposition·evidence·exclusions·organ만).

### 3. 구조 중복 병합 2건 (동작 불변)

| 병합 | 결과 |
|---|---|
| RF4/RF6 `_stop_band` 복제 2벌 → `primitives.close_referenced_stop_band` | 본문이 주석 참조(legacy 파일명)만 다른 완전 동일본이었다. RF1/RF3 의 `_stop_band` 는 밴드 엣지·윅을 함께 보는 **다른 위험거리**라 병합 대상이 아니다(무접촉) |
| BM2 `VolatilityContractionFlowDetector` ≡ BM3 `SupertrendFlipVolumeDetector` → `primitives.volume_expansion_flow` | 다이얼 접두(`bm2_`/`bm3_`)·`vol_mult`(1.5/1.2)·facts `event`·`reason`·`invalidation_hint`·`detector_id` 는 **호출부가 인자로 넘겨 동결**. 다이얼 **읽기**(`parameter(context, "bm2_flow_strength_base", 0.55, ...)`)도 무기 파일에 남겼다 — `test_promoted_parameters.py` 의 AST 인구조사가 무기 파일만 스캔하므로 primitives 로 옮기면 테스트는 초록인 채 **커버리지가 조용히 줄기** 때문이다(거짓 안심 방지) |

`B_breakout_day::BreakoutFlowQualityDetector` 는 같은 볼륨확장 계열이나 이번엔 무접촉(후보로만 기록).
C1/C2 의 가격축 미러 detector(C1 `DoubleBottom`·`InverseH&S`·`FallingWedge`, C2 `BullFlag`·`AscendingTriangle`)
병합은 **S09 소유**로 이번 슬라이스 제외.

---

## 2026-09-08 — S09 사전 지도: 패밀리 ①② 구현·검증 (opus researcher, 읽기 전용 · HEAD `8a510ab6`)

# S09 사전 지도 — 패밀리 ①② 구현·검증 (read-only researcher, 편집 0)

**조사 범위**: `P/weapons/{15}/*.py` · `P/strategy/{spec,manifest,registry,primitives}.py` · `P/app/composition.py` · `P/replay/{driver,report,experiment,batch,bundle}.py` · `P/execution_costs.py` · `P/app/fees.py` · `P/infra/config.py` · `P/observe/{us_session,macro_calendar}.py` · `P/manage/adds.py` · `P/app/manage_execution.py` · `data/replay/datasets/*/manifest.json` · `T/auto_trade/{strategy,weapons}/*` · DESIGN §6/§11 S09/§12-3/§15 · research.md S08 두 절 · S05·S08 세션결과.
**미확인(도구 부재)**: `data/auto_trade_runtime/learning.sqlite3` 실조회 불가(Bash 없음) → §1.1 원장 수치는 **문서 인용**이며 내가 재확인하지 않았다 · git 실상태(HEAD `8a510ab6`·S07 미커밋 편집) 미검증, 부모 진술 인용 · 데스크 HTML/JS 소비자 미조사.

---

## 1. 패밀리 ①(9) · ②(6) — 메커니즘 / 기하 / 트리거 / census 병목

census 출처 = `pipeline/results/session_20260905_2000_live_decision_frame.md:466-482`(**6차 재기동 후 50분 = 115 run 예비 판독**, 정식 일일 리포트 아님 — 점유율을 확정 수치로 쓰지 말 것). 마진 채널 = `af8a4b0d`(§16-c:490-508).

### ① `TREND_CONTINUATION_EXPANSION`

| 무기 | detector 커널 (file:line) | blueprint 기하 | trigger / invalidation | census 임계 병목 | n(§1.1) |
|---|---|---|---|---|---|
| B_breakout_day | `BreakoutAcceptanceDetector` `detectors.py:238` + `BreakoutFlowQualityDetector` `:300`(median 20봉 baseline, 분자=돌파봉) | single_leg·opinion_anchor·structural_target (`blueprint.py:53-58`) | retest+acceptance 2키 / `closed_bar_beyond_boundary` | `volume_ratio_below_min` **44%**(`detectors.py:330`, 다이얼 `breakout_volume_ratio` 1.5 `:323`) · `acceptance_quality_below_min` 21% | 5 / +0.37 |
| A5_htf_day_pullback | `detectors.py:78,278` 15m EMA20 되돌림 + 1h EMA20/50 ATR정규화 편향 | ladder·opinion_anchor·structural_target (`blueprint.py:27-37`) | 단일 `_TRIGGER_KEY`+LADDER | `htf_separation_below_min` 33%(`a5_htf_min_separation_atr` 1.0) | 2 / −2.78 |
| A6_breakdown_short_swing | `detectors.py:105,228-240` 부호대칭 EMA 거부 커널; funding=기록전용 `:200-227` | ladder·opinion_anchor·structural_target | SHORT/LONG 2키+LADDER / 2 rule | 전제 부재 지배(`h1_trend_against`·`ema_touch_beyond_tolerance` — AND 분리 `f8f52c42`) | 2 / −0.59 |
| A_pullback_swing | `detectors.py:40,147` | ladder·opinion_anchor·structural_target (`blueprint.py:11-21`) | `("touch_anchor","close_reclaims_anchor")`+LADDER (`evaluators.py:9-10`) | `structure_quality_below_min` 33%(`minimum_structure_quality` 0.60) | 5 / −3.38 |
| L3_trendline_bounce_day | `detectors.py:38,179` 투영 추세선 fit + 밴드 거부 | ladder·opinion_anchor·structural_target | `trendline_retest_hold`+LADDER (`evaluators.py:12-14`) | `volume_ratio_below_min` **62%**(`trendline_volume_ratio` 1.2) — **가드 순서가 추세선 판정 앞**이라 추세선 유무를 가림(:473) | **0** |
| BM1_momentum_burst_scalp | `detectors.py:397,519` 임펄스 + 형상 밴드 | **opinion_anchor 단독**(`blueprint.py:10`; TP=`MEASURED_MOVE` micro anchor `:57,67,75` — 설계 선택) | `bm1_shallow_impulse_retrace` / `..breaks_impulse_origin..` | 형상 **92%** → 현재 3코드 분리 완료: `impulse_body_below_min`(`:265`)·`impulse_range_below_min`(`:267`)·`impulse_range_above_max`(`:269`), 복합 `impulse_shape_out_of_band`는 폴백만(`:271`). 30일 리플레이 20% 완화 = 후보 **+0**(§16-f:558-560) | **0** |
| BM2_vol_contraction_scalp | 스퀴즈+밴드돌파 + 공용 `primitives.volume_expansion_flow`(`detectors.py:536`) | opinion_anchor·structural_target (`blueprint.py:26-30`) | 단일 키 / 단일 rule | **전제 부재** `no_squeeze` 92%(임계 수술 무의미) | **0** |
| BM3_day5m_transition_day | Supertrend flip + 공용 `volume_expansion_flow`(`detectors.py:449`) | opinion_anchor·structural_target (`blueprint.py:28-32`) | 단일 키 / 단일 rule | **전제 부재** `no_supertrend_flip` 100% | 6 / −3.81 |
| C2_bear_continuation_swing | 4 detector: `BearFlag :457`·`DescTri :583`·**미러** `BullFlag :729`·`AscTri :854` | ladder·pattern_retest·structural_target | 지속 리테스트 2키+LADDER / 2 rule | `pole_below_min` **52%**(`c2_flag_pole_min_atr` 2.5) | **0** |

### ② `STRUCTURE_RECLAIM_FAILED_BREAK`

| 무기 | detector 커널 | blueprint 기하 | trigger / invalidation | census 병목 | n |
|---|---|---|---|---|---|
| L1_fvg_reclaim_day | `detectors.py:41,60,101` 미소진 FVG 터치→종가 되찾기 | ladder·opinion_anchor·structural_target | `fvg_reclaim_entry_window`+LADDER (`evaluators.py:9-11`) | **임계 가드 0**(§16-c:500 "L1·L2 는 임계 가드 없음" — 측정된 부재). 전제 `gap_not_touched` 100% | 5 / +0.37 |
| S_sweep_reversal_swing | `detectors.py:97,136` 엣지 스윕 + 리클레임 품질 | single_leg·opinion_anchor·structural_target (`blueprint.py:8-13`) | `liquidity_sweep_reclaim` / `closed_bar_beyond_boundary` | `reclaim_quality_below_min` **21%**(`minimum_reclaim_quality` 0.65) · `sweep_volume_below_min` 마진 착륙 | **0** |
| L2_naked_poc_magnet_scalp | `detectors.py:71` 미방문 세션 POC 향 반전봉 | **opinion_anchor 단독**(TP=`NAKED_POC` `blueprint.py:42,100`) | `npoc_reversal_entry_window` | **전제 부재** 100%, 임계 가드 0 | 3 / −0.42 |
| L4_scalp3m_mr_scalp | `detectors.py:45,93` 전용 3m 볼린저 종가거부 | **opinion_anchor 단독**(TP=`BOLLINGER_ENVELOPE` 중심 `blueprint.py:55,65,160`) | MARK_WINDOW+outer-band 2키 | **전제 부재** 100%(M3 공급) | **0** |
| RF1_band_fade_scalp | `detectors.py:192`(Keltner/RSI 재진입) + `:362`(VWAP ±2σ) — legacy 2엔진 병합 선례 | opinion_anchor·structural_target (`blueprint.py:16-19`) | 단일 키 / 단일 rule | `adx_above_max` **94%**(`rf1_vwap_adx_max` 20) — 레인지 게이트가 거의 상시 차단 | **0** |
| C1_topping_reversal_swing | 6 detector: `DoubleTop :432`·`H&S :532`·`RisingWedge :663` + **미러** `DoubleBottom :791`·`InvH&S :897`·`FallingWedge :1030` | ladder·pattern_retest·structural_target | 넥라인 리테스트 2키+LADDER | 전제 부재(`no_prior_*trend`·`head_not_above_shoulders`) | 1 / −0.34 |

**체결 0 = 8무기**(research.md:719): `S·BM1·BM2·L3·L4·RF1·RF4·C2` — 그중 **7개가 S09 범위**(①: BM1·BM2·L3·C2, ②: S·L4·RF1). census 판독으로는 **두 계열**이다 — ⓐ 임계 병목형(L3 62%·C2 52%·RF1 94%·S 21%·BM1 92%) ⓑ 전제 부재형(BM2 `no_squeeze` 92%·L4 100%). ⓑ에 다이얼 수술은 무의미(:482).
**이미 데이터로 기각된 완화 2건**(재발명 금지): RF3 z 2.0→1.6 → 후보 +0(§16-e:533-536) · BM1 형상 20% 완화 → 후보 +0(§16-f:558-560). **마진 빈이 완화 결과를 정확히 예측했다** — 즉 `relax_admits`가 S09 다이얼 판정의 1차 필터다.

---

## 2. S08 → S09 인계 5건 (현재 코드 + 최소 변경)

| # | 항목 | 현재 코드 (file:line) | 최소 변경 |
|---|---|---|---|
| 1 | **C1/C2 미러 detector 5** | C1 `DoubleBottomStructureDetector` `detectors.py:791`(docstring `:792` "Price-axis mirror of DoubleTopStructureDetector") · `InverseHeadShouldersStructureDetector:897` · `FallingWedgeStructureDetector:1030`(`:1077` "mirror of the rising wedge") / C2 `BullFlagStructureDetector:729` · `AscendingTriangleStructureDetector:854`. 계보상 이미 `migration_manifest.py:213`이 이 5 legacy 엔진명을 **B_breakout_day 소유**로 기록하고 `:298-307` `_DUPLICATE` 분류 | S08 선례(`primitives.volume_expansion_flow`)와 동형: 부호·비교연산자를 인자로 받는 공용 헬퍼를 `strategy/pattern_primitives.py`에 두고 **detector_id·가드 코드명·다이얼 읽기는 무기 파일에 남긴다**(AST 인구조사 가시성 유지, S08 §⑤(b) 이유 그대로). 다이얼 **읽기 순서를 가드 뒤로** 유지 — 앞으로 옮기면 Codex S08 S2와 동일 회귀(abstain+margin → `DetectorConfigurationError`) |
| 2 | **B 볼륨확장 중복** | `BreakoutFlowQualityDetector` `B/detectors.py:300-356` — **BM2/BM3와 동일본이 아니다**: baseline=`median_volume(series[break_index-21:break_index-1])`(`:315-318`) vs 공용은 `prior_window_mean_volume`(`primitives.py:251`); 기준봉=**돌파봉**(`:321`) vs 트리거봉; 가드 코드 `volume_baseline_window_short`/`volume_baseline_zero`/`volume_ratio_below_min`(`:317,320,330`) vs `volume_baseline_unavailable`/`volume_expansion_below_min` | **병합 비권장.** 병합하면 median→mean 산식 변경 + 가드 코드명 변경 = census 계보 절단(44% 병목 지표가 무의미해짐). "같은 계열이나 다른 산식"으로 문서 고정이 최소 변경 |
| 3 | **조립 다이얼 범위 미검증** | `_apply_parameter_overrides` `composition.py:296-336` — 선언 키 존재(`:297-308`)·유한 수치(`:309-324`)·spec `__post_init__` 재검증(`:325-336`)만. detector 내부 `parameter(context, key, default, lower=, upper=)` 의 **bound는 조립이 보지 않는다**(런타임 `DetectorConfigurationError`로만 터짐, driver `:288` 주석이 이 사실을 명시) | manifest에 키별 `(lower, upper)`를 선언하는 대신, **detector AST의 `parameter(...) lower/upper`를 조립 시 대조**(이미 `T/strategy/test_promoted_parameters.py:134-176`가 같은 AST 추출을 함 → 그 추출기를 `strategy/`로 옮겨 SSOT 1개). 효과: 번들 오버라이드가 **런 몇 시간 뒤**가 아니라 조립에서 거절됨 |
| 4 | **invariant 9 범위** | `validate_arsenal(active)` — `composition.py:407-416`이 `manifest.spec.state.runs_detectors` 무기만 넘김. `DISABLED_MAINTENANCE` spec은 검증 없이 `StrategyRegistry`에 진입(`:420-425`). 현재 disabled 0이라 무해 | `_collect_weapon_violations` 호출을 discovery 전수(`copied`)로 넓히고, 무기고 단위 중복 검사(`:468-477`)만 `active` 유지 — 또는 `validate_arsenal(copied, entering=active)` 2인자화. **invariant 1~8도 같은 범위 확장**이 필요(§3-K: 예시 하나만 고치지 않는다) |
| 5 | **`family`/`variant` 타입** | `StrategySpec.family: str`(`spec.py:312`)·`variant: str`(`:334`) — 도메인 강제는 **부팅 invariant 9뿐**(`manifest.py:378-386`). `registry.specs_in_family`는 `str` 비교(`registry.py:99-102`) | `family: StrategyFamily`로 타입 승격 + 19 SPEC 일괄. 소비자 2곳(`app/scan.py:1301` `situation_hint=spec.family`, `desk_data.py:5032` `_FAMILY_KR.get`)은 `str,Enum` 상속이라 **값 비교·직렬화 무변경**. `variant`는 무기별 고유값이라 Enum 부적합 → `str` 유지 + `NewType`/검증 강화만 |

부수(S08 §⑧5 기록, 미병합 잔존): `_gated_field_value`·`_body_band` 복제(RF3/RF4/RF6/A6) — S09 범위 밖 후보.

---

## 3. PM-A 후보 F3(세션/이벤트 돌파)·F6(HTF 추세+피라미딩) 재료 실사

| 구성요소 | 상태 | 근거 |
|---|---|---|
| **F6** HTF 추세 organ | **DONE** | `DerivedOrgan.TREND` + `OrganRequirement`(`spec.py:55-245`; 허용 멤버 `slope_atr_per_bar`·`ema:N` `:209-231`, `resolved_members` `:238-245`). ①의 A5·A6·BM1·BM2·BM3가 이미 H1 TREND organ 소비 |
| **F6** 피라미딩(ADD 레인) | **DONE(배선) / PARTIAL(가동)** | `manage/adds.py`: `PYRAMID_PROOF_READY`(`:7`)·`PLANNED_LADDER_READY`(`:5`)·SECONDARY. 다이얼 `manage.pyramid_proof_r`(`:118`)·`pyramid_max_adds`(`:119`, Turtle 4유닛)·`pyramid_retrace_min/max_r`(`:120-121`)·`add_confirm_window_bars`(`:124`). 소비 = `app/manage_execution._planned_add_leg`, durable `EffectStore.filled_add_rung_ids`(`adds.py:151-152,168-169`). **PARTIAL 근거**: `adds.py:69` "no producer currently emits a `LegRole.ADD` ENTRY intent (the 05 LEG2 path is unwired)" + `:194-195` 실측 "4,352 secondary 신호 → 12 intent → **1 체결**" |
| **F6** PYRAMID 적격 판정 | **DONE** | `manage_execution.py:4288,4303` — `thesis_kind` MOMENTUM/CONTINUATION만 받고 `MEAN_REVERSION`·정책부재는 제외. ①=대부분 CONTINUATION, ②=MEAN_REVERSION → **패밀리별 관리 정책의 코드 착지점이 이미 존재**(S13과 경계 협의 필요) |
| **F3** 세션 경계(ET, DST) | **DONE(계산) / MISSING(전략 소비)** | `observe/us_session.py` 전문: `session_state()` `:325`, `regular_session_window()` `:310`, NYSE 휴일 규칙 `:267`, 조기폐장 `:286`, `to_new_york` `:163`, `kst_calendar_day/kst_day_bounds` `:178,185`. **소비자 전수 grep**: `macro_collector.py:283,303`·`macro_alignment.py:118,190,241`·`market_context.py:85`·`gamma_pin.py:47`·`infra/macro_observations.py:61`·`telegram_desk.py:687` — **`P/strategy/**`·`P/weapons/**` 소비 0건** |
| **F3** 이벤트 달력(발표 서프라이즈) | **PARTIAL** | `observe/macro_calendar.py`: `EventKind:239`·`EventWindow:245`·`resolve_event_context:478`. **한계 = 하드코딩 일정**(`_FOMC_DATES:147`·`_CPI_DATES:167`·`_NFP_DATES:193`, "2025-2026 dates copied VERBATIM from V2" `:10`)이고 **2026-12에 소진**(`:78-81`, `_EXHAUSTION_THRESHOLD_DAYS=60` `:228`). 공식 fetch 배선 = S02 소관(DESIGN §5). **서프라이즈(실제치−컨센서스) 필드는 inspected scope에서 미발견** |
| **F3** DetectionContext 진입 | **MISSING** | `strategy/detector.py:110,114`가 노출하는 것은 `macro_alignment: MacroAlignmentFact`·`macro_relation: MacroRelationFact` 둘뿐. **`session_state`·`EventContext`는 DetectionContext에 없다** → F3 무기는 컨텍스트 필드 추가가 선행. 선례 = `MacroRequirement`(`requirements.py:238`) + `macro_relation_detector.py`(등록 안 된 재사용 detector) |
| **F3/F6** 리플레이 재현성 | **MISSING(F3)** | 데이터셋에 매크로/세션 평면이 없다(§5 표) → 아카이브 리플레이에서 F3 이벤트 창은 재구성 불가. research.md:603 계약 그대로: "replay에 같은 global frame이 없으면 live fetch나 중립값을 만들지 않는다" → **F3은 세션 경계(순수 시계 계산, 재현 가능) 축만 리플레이 검증 가능, 발표 서프라이즈 축은 불가** |

**판정**: F6이 "우선 후보"인 것은 코드가 뒷받침한다(organ·ADD·적격판정 3개 DONE, 진입 LEG2만 미배선). F3은 **세션 확장**(재현 가능)과 **발표 서프라이즈**(재현 불가·달력 소진 임박) 두 가설을 반드시 분리해야 하고 후자는 S02 의존이다.

---

## 4. 검증 경로 — "장세·기간·비용별"을 S05 하니스로

| 축 | 있는 것 (file:line) | 없는 것 / 막힌 것 |
|---|---|---|
| **장세(regime)** | `QuantReport.by_regime`(`report.py:1627`, 집계 `:1822-1826`, 키 = 진입 체결 fact regime `:2217-2229`, 출처 라벨 `regime_source_counts:1852`) | `regime_coverage`는 **미생산 확정**(`report.py:1451`, S05 §6) — 선언된 레짐 모집단 분모가 없다. `by_regime` 셀당 `small_sample_minimum` 미만이면 소표본 표시만 |
| **기간(period)** | `by_year`(`report.py:1629`, 청산 UTC 연도 `:1833-1837`) · `HoldoutSplit`(`:1626`, IS/OOS 선언 분할) · `daily_equity` W_d KST 달력일(`:1638`) | **월·분기·창 슬라이싱 없음**. `by_year`는 5년 아카이브용이며 30일 창에서는 셀 1개. 다른 기간 = **다른 런**(각각 trial 1행) |
| **비용(cost)** | 다이얼은 존재: `execution.taker_fee_rate`/`maker_fee_rate`(`infra/config.py:53-54`) → `app/fees.py:68,73` → `effect_store(shadow_fee_rate=)`·`EntryExecutionPipeline`(`fees.py:146-154`). 산식 = `P/execution_costs.py:53 RoundTripCostRates`·`round_trip_cost_quote:152`·`min_cost_recovery_reward_fraction:191` | **비용 축 A/B가 러너에서 차단됨**: `config.digest`가 `numeric_tuning`을 먹고(`config.py:574-583`), `run_experiment`가 두 팔의 `config_digest` 동일을 **강제 거절**(`experiment.py:534-545`). 리포트에도 `by_cost` 분해 없고 `base_cost_passed`/`stressed_cost_passed`는 미생산(S05 §6) |
| **A/B 짝지음** | `paired_block_bootstrap`(`learn/paired_block.py`) — 파산 3분기·부호검정 하한 `ceil(log2(1/α))`=7일·단측 선언·`PASS/REJECT/PASS_BY_SURVIVAL/INCONCLUSIVE` | — |
| **계보** | `run_replay(trial_ledger=, campaign_id=, final_holdout=)`(`driver.py:606-609`), 게이트는 **로드 전**(`:694-703`), 봉인 키 = 데이터 **내용** 정체. `batch.run_batch`는 원장 필수(`batch.py:311-338`) | — |

### S09가 넘어야 할 하니스 구조 갭 (실코드 확인)

1. **팔이 번들을 못 받는다.** `_arm_script`(`experiment.py:177-201`)가 `run_replay(datasets, runs_root, step_interval, warmup_ticks, max_ticks)`만 호출한다 — `bundle`·`config`·`parameter_overrides`·`force_state` 인자 **없음**. 즉 현 러너는 **전 19무기 기본 다이얼 트리 vs 트리** 비교 전용이다.
2. **같은 트리 두 팔 거절.** `experiment.py:467-472`(사전) + `:522-527`(사후) — 동일 소스 바이트면 refuse. → 다이얼만 바꾼 A/B(번들 2개)는 **현재 불가**.
3. **결론**: S09의 detector 코드 변경(C1/C2 미러 병합 등)은 트리 A/B로 **바로 가능**하고, **다이얼 완화 A/B는 `_arm_script`에 번들/오버라이드 축을 얹거나 `run_one.py --bundle` 2런 + `paired_block_bootstrap` 직접 호출**이 필요하다. 후자는 창·좌표 동일성 검사(`:549-559`)를 잃으므로 전자 권장.
4. **비용 축**은 `config_digest` 동일 강제 때문에 러너 밖이다 — S09에서 손대면 S05 계약(정책 스냅샷 고정) 개정이라 **PM 판정 사안**으로 올려야 한다.
5. **런 비용 실측**(§16-e:529, §16-f): 5m 스텝 틱당 ~0.07s → 30일 1무기 ≈ 511~767s. H1 organ 무기는 **창 ≥ 워밍업+2주**(7일 창은 68%가 `required_candles_insufficient:1h` defer — §16-f:552).

---

## 5. 데이터 실재

| 항목 | 실측 |
|---|---|
| 5년 아카이브 4심볼 | `data/replay/datasets/`: `BTCUSDT_2021-08-01_2026-07-30_c2eb4576c7f9` · `ETHUSDT_2021-12-01_2026-07-30_a3919cf14b5f` · `SOLUSDT_2021-12-01_..._4626c952059b` · `XRPUSDT_2021-12-01_..._d6b3a1829404` |
| 인터벌 | `1m,3m,5m,15m,1h,4h`(BTC manifest `:214081-214088`) — L4의 M3·BM3의 M5 모두 커버 |
| 시리즈 | klines + markPriceKlines + `metrics` **1825 일 파티션** + `fundingRate` **60 월 파티션**(2021-08~2026-07). `excluded_series: ["bookTicker"]`(`:11-13`) → 체결 = 모델북 `MODELED` |
| 무결성 | `status:"missing"` = 5년 4심볼 **0건**(전 데이터셋 grep에서 유일한 1건은 `ETHUSDT_2026-08-29_2026-09-04_93067e8d4da8`) · `source_base_url: data.binance.vision`(`:214090`) |
| 단기 창 3종 | `ETHUSDT_2026-08-02_2026-08-31_02afe139a22d`(30일, §16-f 파일럿) · `..._2026-08-25_2026-08-31_da791360344c`(7일) · `..._2026-08-29_2026-09-04`(missing 1) |
| exit_reviews 원장 | 종결 38건 · ΣR −16.08 · 무기별 n≤6 · 체결 0 = 8무기(DESIGN §1.1:39-52). **문서 인용, 내가 sqlite로 재확인하지 않았다**(S08도 동일 상태로 남김 — 세션결과 §⑧1). 성과 계산·해석은 이 지도의 범위 밖 |

---

## 6. 현행 거동을 잠그는 테스트

| 테스트 | 잠그는 것 | S09 영향 |
|---|---|---|
| `T/strategy/test_weapon_manifest.py:556 WEAPON_FAMILY_ASSIGNMENT` + `:615` | 19무기 (family, variant) 스냅샷 + 유일성 + ③·연구가설 0개 | family 값·variant 변경 시 **여기 먼저 갱신** |
| 같은 파일 `:467,482,506` invariant 9 3케이스 · `:634` 근거 상향 0 잠금 | 도메인 밖 family·근거 없는 상향·중복 variant | invariant 범위 확장(인계#4) 시 케이스 추가 |
| `T/strategy/test_promoted_parameters.py:120-131` | 승격 다이얼 legacy 값 리터럴(RF6·S 등 `:100-110`) | **다이얼 값 변경 = 이 목록 갱신 필수** |
| 같은 파일 `:134-176 _accessor_defaults` + `:179 drift` | **무기 파일 3종(`detectors/blueprint/evaluators.py`)만** AST 스캔 → manifest 선언과 대조. 모듈 상수 default까지 import 해석(`:165-172`) | **미러 detector를 primitives로 옮기면 커버리지가 조용히 줄어든다** — S08의 처방(다이얼 읽기는 무기 파일 유지)을 그대로 따를 것 |
| 같은 파일 `:194-207 _NAME_DEFAULT_ACCESSORS` + `:210` | 상수 default 12개가 드리프트 검사에 실제로 잡히는지(검사의 검사) | 상수 이동 시 갱신 |
| `T/strategy/test_near_miss_trace.py:73,90,119,172,250` | 첫 사유만 마진 · 비유한 raise · margin이 opinion identity에 안 들어감 · `volume_ratio_below_min`/`adx_above_max` 코드명 | **가드 코드명 변경 = census 계보 절단** — 코드명 동결 |
| `T/strategy/test_passive_observe_roster.py:43-66` | ACTIVE 7 / PASSIVE 12 id 리터럴 + 폴더 전수 일치 | 로스터 상태 전환 시 갱신(위임표 §15.5로 전환 자유) |
| 무기별 단위: `test_c1_topping_reversal.py`·`test_c2_bear_continuation.py`·`test_momentum_burst_scalp.py`·`test_trendline_bounce.py`·`test_rf1_band_fade.py`·`test_scalp3m_mean_reversion.py`·`test_naked_poc.py`·`test_fvg_reclaim.py`·`test_a5_htf_day_pullback.py`·`test_a6_breakdown_short.py`·`test_bm2_vol_contraction.py`·`test_bm3_day5m_transition.py`·`test_revived_swing_weapons.py`·`test_pilot_detectors.py` | 손계산 정확값 + 가드 코드 | 미러 병합의 등가 증명은 **S08 방식(그리드 전수 대조 probe)** 재사용 |
| `T/weapons/{test_tp_anchor_kind_contract, test_tp_anchor_timeframe_contract, test_stage2_slice9_contracts}.py` · `test_b_breakout_acceptance.py` · `test_b_breakout_retest_window.py` · `test_l1_fvg_evaluators.py` · `test_l2_naked_poc_evaluators.py` | TP 앵커 종류/TF · TTL·창 계약 | 기하 정책을 패밀리 단위로 옮기면 재표현 |
| `T/strategy/test_architecture.py:16,31,63` | `strategy/`·`weapons/`의 실행·리스크·transport import 금지 | 패밀리 라우팅을 `strategy/`에 둘 때 유지 |

---

## 7. S09 권고 쓰기 집합 · 경계 · A+ 기준

### 쓰기 집합 (S07 in-flux 8파일과 **비중첩** 확인)

| 허용 | 사유 |
|---|---|
| `P/weapons/C1_topping_reversal_swing/detectors.py` · `P/weapons/C2_bear_continuation_swing/detectors.py` | 미러 병합(인계#1) |
| `P/strategy/pattern_primitives.py`(+`primitives.py`) | 공용 미러 헬퍼 착지 |
| `P/strategy/spec.py` · `P/strategy/manifest.py` · `P/strategy/registry.py` | family Enum 타이핑(#5) · invariant 범위(#4) |
| `P/app/composition.py` | 다이얼 bound 조립 검증(#3) |
| `P/replay/experiment.py` · `P/replay/bundle.py` · `P/replay/batch.py` | 팔에 번들/force_state 축 추가(§4 갭1·2) |
| `P/weapons/<①②>/manifest.py` | 다이얼 값 개정 시(**census 마진 근거 첨부 시에만**) |
| `T/auto_trade/{strategy,weapons,replay}/**` | 위 전부의 회귀 |

**금지(S07 소유)**: `P/observe/market_view.py` · `P/app/opportunity_gate.py` · `P/scenario/arbiter.py` · `P/app/bootstrap.py` · `P/replay/driver.py` · `P/replay/report.py` · `P/risk/joint_allocation.py` · `scripts/ops/desk_data.py` · `scripts/analysis/daily_self_review.py`.
→ **결과**: §4의 리포트 축 갭(`by_cost` 신설·기간 슬라이싱)은 `report.py`가 잠겨 있어 **S09에서 구현 불가**. 필요하면 S07 착륙 후 별도 슬라이스로 올리거나 PM 판정을 받는다. `driver.py` 잠금 때문에 `run_replay` 시그니처도 못 바꾼다 → 팔 축 추가는 `experiment.py`의 `_arm_script` 문자열 안에서 **기존 `run_replay` 인자만으로** 해결해야 한다(`bundle`·`config`는 이미 있는 인자 `driver.py:595-596` → 자식 스크립트가 구성하면 driver 무수정 가능).

**기타 경계**: 실거래·서명·계정 코드 0(§15.2 유일 불변식) · 운영 데이터 `data/auto_trade_runtime/**`·`config/`·봇 재기동 무접촉 · 리플레이 출력은 `%TEMP%` 격리 · `strategy_id`·`blueprint_id`·`detector_id`·폴더명·`style`·**abstain 가드 코드명** 동결(S08 §2 확정) · 다이얼 값 변경 시 `test_promoted_parameters` 목록 동시 갱신.

### A+ 기준 (완료 게이트에서 항목별 자기채점)

1. **승격 금지 준수** — 15무기 중 `evidence_status`가 `OPERATIONAL`을 넘는 것은 **S05 하니스 산출물(`experiment.json` 또는 `trial` 원장 행)이 `evidence_ref`로 붙은 무기뿐**이고, 그 산출물의 `verdict`가 `INCONCLUSIVE`가 아니다. boot invariant 9가 근거 없는 상향을 실제로 거절하는 것을 뮤테이션으로 증명한다. §1.1의 B/L1 +0.37R은 승자 근거로 인용하지 않는다(§12-3).
2. **완화는 census 마진에서만** — 변경한 다이얼마다 (ⓐ 그 가드의 마진 빈 분포 ⓑ `relax_admits` 하한 ⓒ 그 완화가 실제로 통과를 만든 리플레이 런 id)를 인용한다. RF3·BM1의 기각 2건과 같은 절차·같은 증거 형식. 직관·"조금 낮춰보자" 0건.
3. **식별자·계보 동결 증명** — `git diff HEAD -- P/weapons P/strategy` 에서 `strategy_id|blueprint_id|detector_id|style=|abstain(` 변경 라인이 **의도된 이동뿐**임을 인용하고, `test_passive_observe_roster.py`·`test_promoted_parameters.py`가 **무수정 green**(다이얼 값을 바꿨다면 그 목록 갱신 diff만).
4. **미러 병합 등가 증명** — 병합 대상 5 detector 각각에 대해 병합 전/후 출력이 그리드 전수(측·경계·overlay 포함)에서 일치함을 실행 출력으로 인용(S08의 176/176·140/140 형식). 다이얼 읽기 순서가 가드 뒤임을 고정하는 반례 테스트 1개/무기.
5. **비교는 러너를 통과** — 최소 1개의 A/B가 `run_experiment`(또는 그 계약을 그대로 지키는 경로)로 돌아 `window/planned_total/scan_errors/config_digest` 4개 거절 검사를 실제로 통과하고, 두 팔 모두 trial 원장에 기록됐다. 표본 부족이면 `INCONCLUSIVE`를 그대로 낸다(성과 주장 0).
6. **범위 갭 정직 보고** — 비용 축(§4 갭4)과 기간 슬라이싱이 S07 파일 잠금·`config_digest` 계약 때문에 이 슬라이스에서 **미해결**임을 숨기지 않고, 해결 경로(누가·어느 파일·어느 판정)를 1줄씩 적는다.

END_OF_S09_PREMAP

---

## 2026-09-09 — S11 사전 지도: 패밀리 ④ 펀딩·포지셔닝·청산 (opus researcher, 읽기 전용 · HEAD `6990bde8`)

# S11 사전 지도 — 패밀리 ④ 펀딩·포지셔닝·청산 (read-only researcher, 편집 0)

**조사 범위**: `P/weapons/{RF3,RF4,RF6,R}_*/{detectors,manifest,blueprint}.py` · `P/observe/{source_fields,capture,cascade,gamma_fact}.py` · `P/observe/sources/{binance_rest,binance_ws}.py` · `P/infra/market_data.py` · `P/replay/{dataset,loader,transport,driver,universe}.py` · `P/learn/{events,counterfactual,exit_review,excursion_stats}.py` · `P/app/{bootstrap,flow_reader}.py` · `P/manage/flow_facts.py` · `P/scenario/models.py` · `T/auto_trade/{strategy,observe}/*` · `scripts/ops/desk_data.py` · DESIGN §5/§6/§11 · research.md S08·S09 절 · S02 세션결과.
**미확인(도구 부재)**: sqlite 원장(`learning.sqlite3`) 실조회 불가 → §1의 n·ΣR 은 **DESIGN §1.1:39-52 인용**이고 내가 재확인하지 않았다 · git 실상태(HEAD `6990bde8`·동시 작업자 편집) 미검증, 부모 진술 인용 · 아카이브 외부 listing(`indexPriceKlines` 존재 여부) 미조회.

---

## 1. 패밀리 ④ 4무기 — 커널 / 소비 필드 / 가드 / 기하 / 체결

| 무기 | 상태·style | detector 커널(file:line) | 소비 포지셔닝 값 | census 병목(점유·다이얼) | 기하(SL/TP) | n / ΣR |
|---|---|---|---|---|---|---|
| **RF3_crowd_fade_scalp** | ACTIVE(`manifest.py:90`) scalp | `CrowdTopDivergenceFadeDetector` `detectors.py:183` — ln(crowd/top) robust-z 극단 `:222` → div·z 동부호로 side `:234-239` → BAR_FLOW `delta_z` 부호 flip `:256-267` → 방향성 반전봉 `:271` | `crowd_top_divergence`·`_z`(요구 `manifest.py:94-97`, 신선도 660/180 `:69-73`) · BAR_FLOW organ M15 `detectors.py:214` · `taker_buy_sell_ratio` = **기록 전용**(`:123-139,219,342`) | `crowd_z_below_threshold` **100%**(전일 1,116/1,116) · `rf3_z_threshold` 2.0 (`:221`) — 세션 §16-b:468 | opinion_anchor + structural_target; SL = ATR×1.30 `:279` **또는** 트리거 윅±0.10ATR 중 먼 쪽 `_stop_band :162-179` | 4 / −2.64 |
| **RF4_funding_fade_scalp** | PASSIVE_OBSERVE(`manifest.py:62`, 강등 사유 `:60-61`) scalp | `FundingContrarianFadeDetector` `detectors.py:123` — funding 극단 `:175` ∧ 1h ADX<25 `:182-193` ∧ 1h EMA20/50 정렬 `:215/:224` ∧ RSI 과열 제외 `:217,226` | `funding_rate` **단 1개**(요구 `manifest.py:66-71`, 180/180) | `funding_below_threshold` **100%** · `rf4_funding_overheated` 0.0005 (`:174`) | opinion_anchor + `nearest_target_clearing_cost` 최근접 레벨 TP1 100% 청산(`blueprint.py:113-118,183-184`); SL = close±1.2ATR(`detectors.py:248-249`) | **0** |
| **RF6_lsr_flat_funding_scalp** | PASSIVE_OBSERVE(`manifest.py:55`, 사유 `:53-54` "자인된 채굴 부분집합") scalp | `LsrFlatFundingFadeDetector` `detectors.py:106` — funding **평탄**(±5e-5) `:153-161` ∧ LSR 극단 `:163-171` ∧ 1h ADX<28 `:173-186` ∧ RSI `:198-220` | `long_short_ratio`(`manifest.py:60-71`, 660/180) + `funding_rate`(`:72-76`, 180/180) | `lsr_not_extreme` **100%** · `rf6_lsr_long_extreme` 2.5 / `_short_extreme` 0.4 (`:132-133`) | RF4와 동형(`blueprint.py:104-109,174-175`); SL = close±1.0ATR(`detectors.py:222-223`) | 1 / −1.49 |
| **R_gex_reversal_scalp** | PASSIVE_OBSERVE, **style=day**(id는 scalp) | `GexExpiryPinFadeDetector` `detectors.py:202` — 만기 max-pain 대비 변위 `:321-324` ∧ 반전봉 ∧ 비패닉(2.0×ATR) ∧ 만기창 `:240-261` | `context.gamma_pin`(Deribit `GammaPinFact` — **외부 venue**, 부호 없는 max_pain/wall) `:219-238` + wall notional 스크린 `:263-284`; **바이낸스 포지셔닝 필드 소비 0** | `displacement_below_min` 29%(`gex_min_displacement_frac` 0.005 `:294-296`) · **50% = `gamma_pin_fact_missing`**(옵션체인 없는 심볼) | TP = **핀 밴드 자체**(`AnchorKind.GEX`, `blueprint.py:9-19`) — "다음 구조로 밀기" 구제책 없음, 비용 하한 직접 검사 | 4 / −1.36 |

**정정**: DESIGN §6:145 는 A6 를 ④에 넣었으나 실코드로 **① 단독**(S08 확정, `research.md:148`). ④ = RF3·RF4·RF6·R 4종이고 `StrategyFamily.POSITIONING_FUNDING_IMBALANCE` 가 이를 잠근다(`manifest.py` 4곳: RF3:80·RF4:50·RF6:43 + R). **3/4 가 PASSIVE_OBSERVE** — 강제-ACTIVE 채점(`force_state`)이 없으면 리플레이에서 체결 0.

---

## 2. 포지셔닝 소스별 데이터 실재 — 생산자 → 스냅샷 필드 → 유효성 → 리플레이 재현

| 소스 | 라이브 생산자(file:line) | 스냅샷 필드 / 정책 | 리플레이 재현 | 판정 |
|---|---|---|---|---|
| **funding rate** | `premium_index_fields` → `capture.py:273-274`; endpoint `/fapi/v1/premiumIndex`(`infra/market_data.py:23`) | `funding_rate`, 180/180 (`source_fields.py:232`) | **가능** — `transport.py:660-694` 가 markPriceKlines 종가 + 직전 fundingRate 를 와이어 premiumIndex 로 조립. 아카이브 `fundingRate` 월 파티션 60/60 complete(S02:64) | **DONE** |
| **predicted funding / premium index** | 없음 — `lastFundingRate`(직전 정산)만 읽는다(`transport.py:666`) | — | 해당 없음 | **MISSING**(예측 펀딩·프리미엄 인덱스 축 부재) |
| **index price / basis** | `index_price` 필드 상수 존재(`source_fields.py:99-101`), 정책 180/180(`:233`) | additive, CORE 밖 | **불가** — `transport.py:670-671` 이 `indexPrice`/`estimatedSettlePrice`/`interestRate` 를 "역사 소스 없음 → 지어내지 않고 생략". 아카이브 시리즈 5종에 index 계열 없음(`dataset.py:154-169`) | 라이브 **PARTIAL** / 리플레이 **MISSING** ← 리플레이 로그의 `index_price` missing_key 경고 원인 |
| **OI (스냅샷)** | `open_interest_field` `capture.py:275`; `/fapi/v1/openInterest`(`market_data.py:26`) | `open_interest`, 180/180 (`source_fields.py:234`) | **가능** — metrics `sum_open_interest` → `/fapi/v1/openInterest`(`transport.py:53,899-912`, 라이브 완전일치 실측) | **DONE** |
| **OI Δ (자체 축적)** | `app/flow_reader.py:418 oi_delta_z`(6h 창 롤링 robust-z `:69,226-229`) → 소비 `manage/flow_facts.py:354,417,512` | 08 관리 fact | 5분 격자 metrics 로 재구성 가능(창 워밍업 필요) | **DONE(배선)** |
| **OI 히스토리(직접)** | Desk 만 `/futures/data/openInterestHist` 직접 호출(`scripts/ops/desk_data.py:5339`, 13×5m) ⚠️ DESIGN §5:133 의 `:4734` 는 **행번호 드리프트** | 봇 소비 0 | **거부** — `transport.py:73-74` 가 `HistoricalDatasetGap` 로 크게 거절(200 빈응답 위장 금지) | 봇 경로엔 **불필요**(metrics 로 커버) |
| **LSR global (account)** | `positioning_fields` `binance_rest.py:933-997`(1 GET, D-2 중복 제거 `:938-947`) | `long_short_ratio` 660/180 (`source_fields.py:237`) | **가능** — `count_long_short_ratio`(`transport.py:54`) | **DONE** |
| **LSR top (position)** | 같은 메서드 2번째 leg `:983-996` → 파생쌍 `_divergence_pair :999`(정렬 `:1029`, robust-z `:1043`, baseline=`rows[:-1]` 룩어헤드 규율 `binance_rest.py:894-904`) | `top_long_short_ratio`·`crowd_top_divergence(_z)` 660/180 (`:238-254`) | **가능** — `sum_toptrader_long_short_ratio`(`transport.py:55`) | **DONE** |
| **LSR top (account) = 단위정합 쌍** | 상수만 존재(`source_fields.py:97-98`), `_divergence_pair` 가 인자로 받을 준비는 됨(`binance_rest.py:1006-1015`) — **호출자 0**. S02 가 라이브 요청 계획을 2-leg 로 **고정**(`binance_rest.py:938-939`) | `crowd_top_account_divergence(_z)` — **`_FIELD_POLICIES`(`source_fields.py:222-258`)에 미등록** | 아카이브 열 `count_toptrader_long_short_ratio` 존재하나 **라이브 미대조**(`transport.py:57-64`), S02 coverage 표는 complete(S02:63) | **PARTIAL — 생산자 준비·소비자 0.** S11 이 "단위 혼합 z"(account÷position)를 반증하려면 여기가 유일한 대조군 |
| **taker buy/sell** | `taker_buy_sell_ratio_field` `capture.py:276` | 960/180 (`source_fields.py:255-257`) — 5m 버킷이 ~896s 까지 노화 | **가능** — `sum_taker_long_short_vol_ratio` @T(`transport.py:56`) | **DONE**(단 RF3 는 이미 기록 전용으로 강등) |
| **liquidations (forceOrder)** | WS `!forceOrder@arr` → `ForceOrderCollector`(`binance_ws.py:209 start`, `:335-368 read`; 스로틀 = **검열된 하한** `:311-317`) → 분류기 `observe/cascade.py:1-70`(5M USDT ∧ 1m range ≥2×ATR15 ∧ 반전 마감) → 오버레이 `LIQUIDATION_CASCADE` | 오버레이(필드 아님). 4무기 전부 이 오버레이를 **차단 목록**에 둔다(RF3 `detectors.py:95`, RF6 `:69` 등) | **불가** — 아카이브 시리즈 5종에 없음(`dataset.py:163-169`) + 리플레이는 worker_group 을 돌리지 않아(`driver.py:143,983`) collector 미기동 → `read` 가 `DISCONNECTED`(`binance_ws.py:359-360`) → cascade `usable=False`(blind ≠ measured-quiet, `cascade.py:19-21`) | 라이브 **PARTIAL**(호스트 실측: 사건 없으면 무전송, DESIGN §1:33) / 리플레이 **MISSING** |
| **Coinalyze 청산·LSR 이력** | 코드 전무(전 트리 grep `coinalyze` 0건) | — | — | **MISSING — 미도입**(DESIGN §5:133 "무료 키, 현행 미재확인") |
| **options max-pain (R)** | 느린 macro worker → `gex_observations.sqlite3` → 스캔 레인 읽기(`app/bootstrap.py:1255-1262,1289`), 부호 없는 `GammaPinFact`(`gamma_fact.py:16,28,93-115`) | `context.gamma_pin` | **구조적 불가** — 리플레이 `base_path = runs_root/run_id`(`driver.py:784,817-819`) = 매 런 새 디렉터리 → 저널 0행 → 매 프레임 `gamma_pin_fact_missing`(`R/detectors.py:223-227`) | **라이브 전용.** R 은 아카이브로 검증 **불가** |

**S11 이 금지선으로 삼을 것(§11 S11 행)**: ① `index_price`·cascade·gamma_pin 부재를 0/중립으로 채우지 않는다 — 각 소스는 이미 `usable=False + reason` 계약을 갖고 있다(`cascade.py:56-59`, `gamma_fact.py:28`) ② forceOrder 는 **검열된 하한**이므로 "청산 전수 관측"으로 가정 금지(`binance_ws.py:314-317`) ③ 소스 coverage 는 S02 의 필드별 manifest coverage(S02:57-100)를 인용하고 재발명하지 않는다.

---

## 3. 이벤트 단위 반증 인프라 — 무엇이 있고 무엇이 없나

| 이벤트 축 | 현존 | file:line | S11 갭 |
|---|---|---|---|
| **펀딩 정산** | **있음** — `EventAxis.funding` 이 데이터셋이 실제 기록한 `fundingTime` 에서 좌표를 만들고(8h 상수 격자 아님) 드라이버가 봉 사이 틱으로 얹는다. 좌표 규약 = `T-1` → 실제 틱은 정확히 T(정산 노출 후, 룩어헤드 아님) | `P/replay/universe.py:129-139,263-283,285` | 라벨은 있으나 **"정산 전/후 N분 경로"를 재는 소비자가 없다** |
| **KST 자정** | 있음(`EventAxis.midnight`) | `universe.py:135,282` | — |
| **청산 캐스케이드** | 판정 fact 는 있으나(`LiquidationCascadeFact`) **이벤트 원장·좌표 없음**; 리플레이 재현 불가(§2) | `observe/cascade.py:52-70` | **F1 은 오프라인 반증 불가** — 라이브 수집 선행 |
| **LSR/펀딩 극단 판독** | 이벤트 아님 — 프레임별 abstain 코드 + **마진 빈**으로만 존재(`near_miss_margin_json` 5빈, `relax_admits`) | 세션 §16-c:490-508 | 극단 판독을 사건으로 라벨링하는 층 부재 |
| **사후 경로 측정** | ① 보유 중 MFE/`peak_favorable_r`·give-back·time-to-peak = `PositionExcursion`(`learn/excursion_stats.py:161,177,244`) ② 청산 **이후** markout peak/trough/offset/span(`learn/exit_review.py:331-349,888-900`) — 둘 다 **포지션 키**이지 이벤트 키가 아님 | | 이벤트 키 경로 측정 = **신설 필요** |
| **반사실(counterfactual)** | 있음 — `root_kind`/`root_id` 가 **일반 키**이고 고정 지평·`UNEVALUABLE`(0 채움 금지)을 이미 계약한다 | `learn/counterfactual.py:1-6,36-38,87-115` | **여기가 S11 의 착지점**: `root_kind="funding_settlement"`/`"lsr_extreme"` 를 추가하면 새 평면 신설 없이 사건별 반사실이 된다 |
| **PASSIVE 강제 채점** | 있음 — 번들 `force_state` 가 조립에서만 걸린다(리플레이 전용 분기 0) | `replay/driver.py:830-833` | RF4·RF6·R 을 "돈을 걸었다면"으로 채점하는 유일 경로 |

**F1("청산은 추세 가속도도 만든다") 판정**: 오프라인 반증 **불가**(청산 테이프 없음). 유일한 정직한 경로 = ⓐ 라이브 forceOrder 버킷을 사건 원장으로 내구화 → ⓑ 사건별 t+1/5/15/60m 경로를 `counterfactual` 평면에 `UNEVALUABLE` 허용으로 적재 → ⓒ "반전 vs 가속" 2분류를 사건 수로 보고. **표본 축적 전 F1 무기화 금지**.

---

## 4. F2(펀딩·베이시스 회귀) 5년 아카이브 타당성

| 구성요소 | 오프라인 가능? | 근거 |
|---|---|---|
| funding 시계열(8h 정산, 5년) | **예** | `dataset.py:161` 월 파티션; BTC 60/60·ETH/SOL/XRP 56/56 complete(S02:64,70,94,100) |
| mark 가격(6TF) | **예** | `dataset.py:155`, 1m seed 1파티션만 partial(S02:60,134) |
| **index/spot 가격 → basis(mark−index)** | **아니오** | 아카이브 시리즈 = klines·markPriceKlines·bookTicker·metrics·fundingRate **5종뿐**(`dataset.py:163-169`); 리플레이 premiumIndex 는 `indexPrice` 생략(`transport.py:670-671`) |
| 포지셔닝 공변량(OI·LSR·taker) 5분 | **예** | metrics 1825/1825 complete 전 심볼(S02:63,69,93,99) |
| 정산 시점 정렬 | **예** | `EventAxis.funding`(`universe.py:263-283`) |
| 호가·체결 현실성 | 모델북 `MODELED` | bookTicker excluded(S02:62,134), `transport.py:85-98` |

**결론**: F2 는 **"펀딩 축은 지금 오프라인 검증 가능, 베이시스 축은 불가"**로 쪼개야 한다(S09 의 F3 세션/서프라이즈 분리와 동형). 베이시스를 오프라인화하려면 아카이브에 `indexPriceKlines`(또는 `premiumIndexKlines`) 시리즈 존재 여부를 **먼저 실측 probe**해야 한다 — `dataset.py:17` 의 URL 규약 + 기존 404 실측 방식 그대로. 존재 여부는 현재 `미확인`(공식 리포 문서로 확인 실패). 없으면 F2-basis 는 **라이브 수집 선행**.

---

## 5. S08/S09 중복 인계 — 최소·식별자 보존 병합안

| # | 잔존 중복 | 실측 위치 | 처분 |
|---|---|---|---|
| 1 | `_gated_field_value` **4벌** | RF3 `detectors.py:112` · RF4 `:103` · RF6 `:86` · **A6 `:94`**(패밀리 ①) | `strategy/primitives.py` 로 승격(S08 의 `close_referenced_stop_band` 선례 그대로). docstring 이 4벌 모두 동일 계약(게이트 통과 전제·무침묵폴백). **A6 는 ① 소유라 S09 와 경계 협의** |
| 2 | `_body_band` **5벌** | RF3 `:154` · RF4 `:114` · RF6 `:97` · R `:159` · **RF1 `:81`**(패밀리 ②) | 동일 승격. RF1 포함 시 S09 범위 침범 → **④ 4벌만** 병합하고 RF1 은 후속으로 명시 기록 |
| 3 | `_stop_band` | RF3 `:162`(ATR ∨ 윅 floor) · RF1 `:85`(밴드 엣지·윅) — **다른 위험거리** | S08 판정 유지 = **병합 대상 아님**(`research.md:771`). RF4/RF6 는 이미 `close_referenced_stop_band` 로 병합 완료 |
| 4 | RF4 ≈ RF6 골격 | 극단 판정 필드(funding vs LSR) + 1h 조건(EMA쌍 vs 없음)만 다르고 나머지 동일 | **"무기 1개 + detector N" 변주로의 통합은 비권장**: `variant` 유일성 invariant 9 와 `cell_strategy_id` 계보(`learn/calibration.py:346`)가 끊긴다. 공유 골격은 primitives 헬퍼로만 |

**동결 유지(S08 §2 확정)**: `strategy_id`·`blueprint_id`·`detector_id`·폴더명·`style`·**abstain 가드 코드명**(census 계보) · 다이얼 키.

---

## 6. 현행 ④ 거동을 잠그는 테스트

| 테스트 | 잠그는 계약 |
|---|---|
| `T/strategy/test_rf3_crowd_fade.py`(**25 test**) | 필드 요구 전수 기권 `:233` · taker 버킷 **비게이트** `:243,503` · organ 부재 `:264` · 품질/신선도 `:287,301` · z 포함성 정확히 2σ `:363` · div·z 동부호 4케이스 `:381,397` · 흐름 flip 4방향 `:491` · 윅 floor 양측 `:594` · **마진 문장** `:701` |
| `T/strategy/test_rf4_funding_fade.py`(**26**) / `test_rf6_lsr_flat_funding.py`(**22**) | 손계산 정확값 마진(RF4 0.0004/0.0005 · RF6 2.0/2.5·0.4/0.5, 세션 §16-c:500) + RF6 `lsr` 분모 가드(`detectors.py:170`) |
| `T/strategy/test_r_gex_reversal.py`(**40**) | 통화 prefix 결속 · wall-only = `max_pain_unavailable` · 만기 하한/상한 · 비패닉 |
| `T/observe/test_lsr_requirement_contract.py:107-169` | **5개 LSR 계열 필드 이름 전수** · 요구 등록이 워터마크를 끌고 캔들을 자른다 · optional stale = PARTIAL(불가 아님) |
| `T/strategy/test_near_miss_trace.py:73,90,119,172,250` | 첫 사유만 마진 · 비유한 raise · 마진이 opinion 정체성에 미유입 · 가드 코드명 |
| `T/strategy/test_weapon_manifest.py:556 WEAPON_FAMILY_ASSIGNMENT`, `:467,482,506,615,634` | (family, variant) 스냅샷·invariant 9·근거 상향 0 |
| `T/strategy/test_promoted_parameters.py:120-131,134-176` | 승격 다이얼 리터럴 + **무기 파일 3종만** AST 스캔 → primitives 이동 시 커버리지 조용히 감소 |
| `T/replay/test_transport.py` · `T/replay/test_dataset.py` | metrics 열↔경로 대응·필수 시리즈 거절 |
| `T/observe/test_capture.py` · `T/app/test_flow_reader.py` | 포지셔닝 필드 조립·OI Δ 창 |

---

## 7. 권고 쓰기 집합 · 경계 · A+ 기준

### 쓰기 집합 (S12·S06 in-flux 와 비중첩)

| 허용 | 사유 |
|---|---|
| `P/weapons/{RF3,RF4,RF6,R}_*/detectors.py` · `.../manifest.py` | 커널·요구·다이얼 |
| `P/strategy/primitives.py` | `_gated_field_value`/`_body_band` 승격 착지 |
| `P/observe/source_fields.py` · `P/observe/sources/binance_rest.py` | 단위정합 쌍 배선 시 정책 등록 + 3rd leg (⚠️ S02 가 2-leg 로 고정 `:938-939` → **PM 판정 사안**) |
| `P/learn/counterfactual.py` | `root_kind` 에 사건 축 추가 |
| `T/auto_trade/{strategy,observe,learn}/**` | 위 전부의 회귀 |

**🔴 직렬화 필수**: `P/weapons/{RF3,RF4,RF6,R}_*/blueprint.py` — S12 가 여기에 `execution_preference`(현 기본 `AGGRESSIVE_REQUIRED`, `P/scenario/models.py:100-113`)를 선언한다. **S11 은 S12 착륙 후에만** 이 4파일을 만지고, 그 전에는 `detectors.py`/`manifest.py` 만 만진다.
**금지**: `P/replay/**`(S06) · `P/levels/**`(S06) · `P/observe/builder.py`(S06) · `P/entry/**`·`P/execution_costs.py`·`P/app/{fees,entry_execution,bootstrap}.py`·`P/risk/models.py`(S12) · `P/weapons/{A6,RF1}_*/detectors.py`(①②·S09) · 운영 데이터 `data/auto_trade_runtime/**`·`config/**`·`.env`·봇 재기동 · 실거래·서명·계정 코드 0.
**파생 결과**: 리플레이 이벤트 축(청산 좌표) 신설은 `P/replay/universe.py` 잠금 때문에 **S11 에서 구현 불가** → 사건 축은 `learn/` 쪽에 두거나 S06 착륙 후 별도 슬라이스.

### A+ 기준 (완료 게이트에서 항목별 자기채점)

1. **가설별 소스 coverage % 명시** — F1·F2 와 4무기 각각에 대해 (소스 · 심볼 · 기간 · 필드) coverage 를 S02 표(S02:57-100) 형식으로 인용하고, 100% 아닌 축은 그 %를 그대로 쓴다. "대체로 있다" 0건.
2. **관측 불능 = INCONCLUSIVE, 0 아님** — `index_price`·cascade·gamma_pin 부재 경로마다 산출이 `UNEVALUABLE`/`usable=False+reason` 으로 나오는 것을 **뮤테이션 테스트 1개씩**으로 증명(0/중립 채움이 들어가면 실패하는 테스트).
3. **사건별 반사실 표** — 펀딩 정산(오프라인 가능)에 대해 사건 수 · 지평별 경로 · 부호 분해(반전/가속/무효)를 표로 낸다. 청산 사건은 표본 0 임을 **숨기지 않고** 0 으로 적고 "라이브 수집 선행"을 1줄로 명시(§3-O⑤ 숨김 금지).
4. **census 마진 없는 다이얼 변경 0** — 바꾼 다이얼마다 (ⓐ 마진 빈 분포 ⓑ `relax_admits` 하한 ⓒ 통과를 실제로 만든 런 id)를 인용. RF3 z 2.0→1.6 기각(후보 +0, `research.md:819`) 과 동일 절차. 근거 없으면 **현행값 유지**.
5. **A/B 는 S05 러너 통과 · INCONCLUSIVE 정상** — 최소 1개 비교가 `run_experiment` 의 4개 거절 검사를 통과하고 두 팔 모두 trial 원장에 기록된다. PASSIVE 3무기는 `force_state`(`driver.py:830-833`)로만 채점하고, 표본 부족이면 `INCONCLUSIVE` 를 그대로 낸다(성과 주장 0). **다이얼-only A/B 는 현 `_arm_script` 가 번들 축을 안 받아 막혀 있다**(S09 §4 갭1·2) — 그 갭이 여전하면 `run_one.py --bundle` 2런 + `paired_block_bootstrap` 경로와 그 한계를 명시.
6. **식별자·계보 동결 증명** — `strategy_id|blueprint_id|detector_id|style=|abstain(` 변경 라인이 의도된 이동뿐임을 diff 로 인용, `test_promoted_parameters.py`·`test_near_miss_trace.py` 무수정 green.

END_OF_S11_PREMAP
