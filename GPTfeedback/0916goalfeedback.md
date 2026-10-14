# 2026-09-16 CRYPTO_PROJECT 최종목표·실행계획 GPT 설계 검수

> 대상: `docs/cryptoplan*.html`, `STRATEGY.md`, `PLAN.md` 및 2026-09-16 확인 코드 경로
> 성격: **목표/계획 보강 제안서**. 현행 정본을 자동 변경하거나 런타임 파라미터를 승인하는 문서가 아니다.
> 목적: 지금의 “잘 설계된 자동매매 코드베이스”를 **새 알파가 발견되면 안전하게 플러그인되어 동일한 검증·리스크·집행·학습 파이프라인을 거쳐 shadow에서 경쟁할 수 있는 Alpha Operating System**으로 완성한다.

---

## 0. 결론부터

현재 목표는 상당히 높은 수준이다. 특히 PIT(point-in-time), 사건 계보, 캠페인 장부, 부분체결, 보호 정합, 공동 배분, holdout 계보를 목표의 일부로 넣은 점은 좋다. 그러나 `cryptoplan`의 최종상은 아직 **“PB01~PB05를 제대로 구현한 완성된 봇”**에 가깝고, 대표님이 실제로 원하는 더 높은 최종상인 **“앞으로 발견되는 어떤 알파도 공통 규격으로 흡수→검증→shadow 경쟁→승격/기각→회고되는 연구·매매 운영체제”**까지는 명시가 부족하다.

따라서 G1~G8 뒤에 사실상 새로운 최종 목표를 하나 추가하는 것이 좋다.

**G9 Alpha Factory / Strategy Plug-in OS**: 전략 아이디어가 사람·GPT·논문·시장 관찰 어디에서 왔든 `Hypothesis → Feature Contract → Playbook/Policy Candidate → Experiment → Shadow → Promotion`의 동일한 계약으로 들어가며, 기존 코드의 복사·분기 없이 전략이 런타임에 녹아든다.

그리고 G7 “무인 운영·LLM 근거·복구”도 더 구체화해야 한다. GPT는 단순 뉴스 요약기가 아니라 **읽기 전용 연구원 + 일일 포지션 감사자 + 이벤트 연구원 + 실험 제안자**가 될 수 있다. 단, GPT의 자연어 출력이 바로 주문/사이즈를 바꾸는 구조가 아니라 **버전된 파일 계약을 통해 연구/정책 후보를 제출하고 deterministic validator가 소비**하는 구조가 핵심이다.

이 문서의 가장 큰 제안은 세 가지다.

1. 현재 5개 플레이북을 “완성 전략 목록”이 아니라 **최초의 전략 플러그인 세트**로 재정의한다.
2. `research/learn`을 단순 사후평가가 아니라 **알파 발견→실험→승격을 관리하는 Alpha Factory**로 확장한다.
3. GPT를 runtime brain으로 넣기보다 **비동기 연구·감사 plane**으로 넣고, 모든 결과를 기계 검증 가능한 파일/스키마로 전달한다.

---

## 1. 현재 최종목표에서 가장 아쉬운 부분

### 1.1 “완성”이 너무 정적이다

현재 G1~G8은 계약 동결→저장소 대조→M0→PB01→PB02~05→증거→무인운영→연구로 잘 배열돼 있다. 문제는 이 구조가 완료된 뒤 **다음 알파를 어떻게 추가할 것인가**가 최종목표의 1급 계약이 아니라는 점이다. 지금대로라면 2027년에 새로운 liquidation/OI lead-lag 전략을 발견했을 때 다시 detector, blueprint, manifest, 관리, 실험 코드를 수작업으로 엮을 가능성이 높다.

최종목표는 “PB01~05 완성”이 아니라 다음이어야 한다.

> **전략 수가 늘어나도 공통 엔진의 복잡도는 거의 증가하지 않고, 새 전략은 선언된 계약과 소수의 전략 고유 함수만으로 들어오며, 자동으로 계약시험·replay·shadow·attribution·promotion 대상이 된다.**

이를 위해 `StrategyPluginV1` 같은 상위 계약이 필요하다. 최소 필드는 `strategy_id/version`, `hypothesis_id`, `playbook_family`, `supported_market_state`, `required_features`, `setup_detector`, `scenario_builder`, `trigger_policy`, `management_policy`, `cost_model`, `capacity_model`, `experiment_manifest`, `fallback_behavior`다.

### 1.2 전략 구현과 알파 연구의 경계가 아직 약하다

현재는 전략마다 detector/blueprint가 있고 research/learn이 뒤에서 평가한다. 앞으로는 반대로 **알파 후보가 먼저 연구 객체로 존재하고, 승격된 후보만 전략 plugin으로 materialize**되는 경로가 있어야 한다.

권장 상태기계:

`IDEA → SPECIFIED → DATA_READY → REPLAYED → ROBUSTNESS_CHECKED → SHADOW → PAPER_CANDIDATE → ACCEPTED / REJECTED / DORMANT`

각 전이는 사람이 “좋아 보인다”고 누르는 것이 아니라 필요한 artifact가 존재해야 한다. 예를 들어 `REPLAYED→ROBUSTNESS_CHECKED`에는 비용 스트레스, 기간 분할, 파라미터 민감도, 반대시장 상태, 실행가능성 결과가 필요하다.

### 1.3 수익 목표는 강하지만 “어디서 수익이 생겼는가”의 분해 목표가 약하다

M1~M4는 계좌 성장 결과를 본다. 여기에 **Return Decomposition**을 최종 목표로 넣어야 한다.

계좌 수익을 적어도 `entry_selection_alpha + timing_alpha + sizing_alpha + management_alpha + execution_alpha + funding/carry + beta/regime exposure + interaction - costs`로 귀속시키는 연구 표면이 필요하다. 완벽한 인과분해를 주장하는 것이 아니라, 같은 기준선과 counterfactual replay를 통해 “무엇을 바꿨을 때 얼마나 달라졌는가”를 추적하는 것이다.

이게 없으면 높은 수익이 나와도 PB01 진입이 좋은 건지, 운 좋게 BTC beta를 크게 먹은 건지, 불타기가 기여했는지 판단하기 어렵다.

---

## 2. 단계별 목표 보강안 — G1~G9

### G1 목표·계약 동결 — “문서 충돌 0”보다 한 단계 더

현재 목표에 **Machine-checkable Constitution**을 추가한다. 중요한 계약을 Markdown 문장으로만 두지 말고 일부를 `contracts/*.json` 또는 typed dataclass로 투영한다. 예: `no_lookahead`, `no_stop_retreat`, `risk_increase_requires_approval`, `unknown_is_not_neutral`, `consumed_event_not_reusable`, `policy_version_pinned_per_campaign`.

완료 조건도 “문서 충돌 0” 외에 **정본→기계 계약→테스트의 traceability 100%**를 추가한다. 모든 절을 코드화할 필요는 없지만 경제적 효과를 바꾸는 불변식은 반드시 추적 가능해야 한다.

### G2 저장소 대조 — 파일 매핑이 아니라 행동 그래프 대조

현재 28반례와 코드 매핑은 좋다. 여기에 `Behavior Coverage Matrix`를 추가한다. 축은 `market_state × playbook × campaign_state × inventory_state × data_health × event_state`다. 전체 조합을 모두 테스트할 필요는 없지만, **지원/비지원/미측정 영역을 명시**해야 한다.

특히 detector 본문·blueprint materialize 본문이 미확인으로 남은 상태는 D07 완료와 별개로 전략 경제성 검수에서는 큰 빈칸이다. 전략별로 `what creates opportunity / what creates price / what kills thesis / what changes size` 네 질문에 실제 코드 위치가 연결되어야 한다.

### G3 M0 기반 정합 — “같은 revision”에 decision snapshot을 추가

각 경제적 결정마다 `DecisionSnapshotV1`을 만들어 그 순간의 `market_frame_digest, level_book_revision, scenario_revision, portfolio_revision, policy_bundle, feature_vector_digest, event_context_digest, executable_quote_digest`를 묶어야 한다.

이 snapshot 하나로 live/paper/replay/GPT 회고가 같은 사실을 가리키게 만든다. 향후 새 전략을 끼울 때도 이 객체를 입력으로 사용하면 연구와 runtime의 semantic drift가 크게 줄어든다.

### G4 PB01 수직 경로 — 기능 완결보다 counterfactual 완결

PB01이 한 번 끝까지 돈다고 완료하지 말고, 동일한 기회에 대해 최소 `no_trade / single-entry / current baseline / structure-build / resume-pyramid / structure-protection / fixed-R baseline`을 재생할 수 있어야 한다.

즉 한 캠페인마다 “실제로 한 행동” 외에 **허용됐던 대안 정책의 결과**를 사후 동일 경로에서 비교할 수 있어야 한다. 그래야 관리 알파를 측정할 수 있다.

### G5 PB02~05 — 전략 수가 아니라 orthogonal mechanism을 채운다

PB01~05는 좋은 시작이지만 최종 알파 우주 전체는 아니다. 아래 §4의 신규 연구 패밀리를 별도 plugin 후보로 추가한다. 핵심은 전략 이름을 늘리는 것이 아니라 **경제적 메커니즘이 겹치지 않는 연구 축**을 확보하는 것이다.

### G6 증거·승격 — 단일 승격이 아니라 Champion/Challenger

ACCEPTED 전략도 영구 승자가 아니다. `champion_policy`와 `challenger_policy[]`를 두고 동일한 shadow opportunity stream에서 계속 비교한다. challenger는 실제 주문 권한 없이 counterfactual/shadow execution만 한다.

승격 시 전체 전략을 갈아끼우는 것보다 **component-level promotion**도 지원한다. 예: 진입은 그대로 두고 management v3만 challenger, 또는 execution policy만 challenger. 그래야 어떤 부품이 개선했는지 식별 가능하다.

### G7 무인 운영 — GPT Research Plane을 명시적 목표로 승격

현재 LLM 목표는 텍스트 사건 분류 중심이다. 여기에 별도 `GPT Research Plane`을 추가한다. 권한은 read-only/advisory이고 다음 4종 job을 가진다.

- `DAILY_REVIEW`: 전날 캠페인·실행·데이터 품질·관리 반납 분석
- `EVENT_BRIEF`: 예정 이벤트 전 시나리오와 필요한 확인 데이터 정리
- `POST_EVENT_REVIEW`: actual/consensus/revision/시장반응의 사후 귀속
- `RESEARCH_PROPOSAL`: 반복된 실패/near-miss/새 논문에서 실험 후보 생성

GPT가 내는 것은 설정값이 아니라 `proposal artifact`다. deterministic validator와 experiment registry를 통과하기 전 runtime에는 영향 0이다.

### G8 연구 — “주력과 분리”에 research budget allocator 추가

R01~R04를 연구 목록으로 두는 것에서 더 나아가 **연구 자원 배분**을 기록한다. 데이터가 없는 가설, 이미 여러 번 실패한 가설, 기존 전략과 상관이 높은 가설에 연구 예산을 계속 쓰지 않도록 `novelty / expected information gain / data readiness / implementation cost / overlap`을 기록한다.

이 점수는 매매 점수가 아니라 **무엇을 먼저 연구할지 정하는 큐**다. GPT가 특히 잘 도울 수 있는 영역이다.

### G9 신규 — Alpha Factory / Plug-in OS

완료 기준은 다음과 같이 잡는다.

1. 새 전략 후보를 추가할 때 공통 risk/execution/storage 코드를 수정하지 않는다.
2. 전략 고유 코드는 detector/scenario/management 선언과 필요한 feature adapter에 제한된다.
3. plugin 등록 즉시 계약 테스트 skeleton, replay manifest, shadow manifest, attribution key가 생성된다.
4. plugin은 기본 `runtime_allowed=false`; 증거 artifact 없이는 paper candidate로 올라가지 않는다.
5. 동일 feature/anchor/event를 사용하는 전략 간 중복 노출을 lineage로 탐지한다.
6. 폐기된 전략도 실패 근거와 함께 registry에 남아 GPT/사람이 같은 아이디어를 이름만 바꿔 재실험하지 못한다.
7. plugin 제거가 과거 replay와 거래 계보를 깨지 않는다.

---

## 3. 구현할 때 특히 놓치면 안 되는 디테일

### 3.1 구조 기반 추가진입은 가격 보간과 완전히 분리

현재 계획이 이미 T08을 MISSING으로 잡은 것은 정확하다. 최종 구현에서는 `B/C structure zone`이 실제 `level_id/revision`을 가져야 하고, “A와 invalidation 사이 50%” 같은 계산값은 주력 구조 레이어가 될 수 없게 타입 수준에서 막는 것이 좋다.

권장: `StructuralEntryZone`과 `SyntheticResearchZone` 타입을 분리한다. 전자는 runtime candidate 가능, 후자는 실험에서만 사용한다. 비용 때문에 구조 좌표를 이동시키지 말고, 구조는 고정하고 **size/path/no-trade**가 경제성을 해결한다.

### 3.2 불타기에는 “새로운 정보”가 반드시 있어야 한다

`price moved +0.5R`은 새로운 정보가 아니다. 불타기는 `new structure + pullback + resume event + revised executable economics`가 있어야 한다. 각 ADD는 `marginal_expected_value`와 `marginal_loss_from_now`를 별도 기록해야 한다.

추가가 전체 캠페인 PnL을 높였더라도 ADD 자체가 음의 한계가치였다면 성공으로 세지 않는다. 반대로 ADD 레이어가 손실이어도 기존 레이어의 exit policy 개선을 통해 전체 가치가 좋아졌다면 그 상호작용을 별도로 기록한다.

### 3.3 보호선은 “가격” 하나가 아니라 실행 분포

stop price만 저장하지 말고 `trigger_price, working_type, expected_fill_distribution, stressed_fill, protection_quantity, protection_revision`을 관리한다. 급변 시 mark-trigger와 실제 fill 사이의 관통이 핵심이므로, 구조적으로 좋은 stop도 실행 모델이 나쁘면 risk가 다르다.

### 3.4 TARGET_REACHED는 단일 TP 이벤트보다 opportunity-cost 이벤트

목표 도달 시 `hold / partial / trail / exit` 비교에 **대체 기회**와 **자본시간**을 실제 입력으로 넣는다. 좋은 러너를 오래 들고 가는 것과 새 고품질 기회를 놓치는 것은 같은 문제가 아니다. `capital_time_cost`를 연구 지표로 두는 것이 좋다.

### 3.5 정책 변경은 신규 캠페인과 기존 캠페인을 분리

새 management v4가 승격되어도 이미 열린 캠페인을 자동 migration하지 않는다. `birth_policy_bundle`을 계속 사용하고, migration 실험은 명시적으로 별도 승인한다. 이 원칙은 GPT 제안에도 동일하게 적용한다.

### 3.6 실행 성과와 전략 성과를 분리

매매가 틀린 것과 체결이 나쁜 것을 구분해야 한다. 모든 캠페인에 `decision_mid → arrival_mid → executable_quote → fill → post-fill markout` 체인을 보존하고, alpha loss를 `signal decay / waiting / spread / impact / slippage / missed fill`로 나눈다.

단기 가격 충격에서 order-flow imbalance와 depth의 관계는 미시구조 연구에서 반복적으로 다뤄진다. 다만 기존 근거는 주식시장 연구이므로 crypto에서 계수는 반드시 자체 추정한다.

---

## 4. 현재 PB01~05 외에 연구 가치가 큰 알파 패밀리

아래는 **즉시 채택 전략이 아니라 Alpha Factory에 넣어 검증할 연구 후보**다. 높은 수익을 약속하는 것이 아니라, 현재 플레이북과 경제적 메커니즘이 다른 축을 넓히는 목적이다.

### AF01 Time-series Momentum / Trend Persistence

PB01과 비슷해 보이지만 구조 눌림이 아니라 **자산 자체의 다중 지평 수익 지속성**을 독립 알파로 연구한다. 최근 연구에서도 현실적 청산·비용을 넣으면 crypto momentum의 결과가 크게 달라지고, cross-sectional보다 time-series momentum의 근거가 상대적으로 강하다는 결과가 있다. 따라서 “RS 상위 코인 매수”보다 `own-return trend + volatility normalization + structure execution` 조합을 먼저 연구할 가치가 있다.

실험: PB01 진입을 고정하고 TSMOM score가 entry timing/size에 추가 가치가 있는지, 또는 TSMOM 단독 셋업을 구조 실행으로 감쌌을 때 비용 후 가치가 있는지 분리한다.

### AF02 Carry/Crowding Crash-Risk Regime

BIS의 crypto carry 연구는 높은 futures basis/carry가 boom·leverage와 연결되고 미래 crash risk와 관련될 수 있음을 보고한다. 따라서 funding 하나를 contrarian signal로 쓰기보다 `basis + funding + OI growth + leverage proxy + liquidation pressure`를 **방향 신호가 아니라 crash-risk/crowding regime**으로 연구하는 것이 더 타당하다.

활용 후보: 롱 추세 전략의 신규 불타기 억제, runner 회수 정책, PB03 cascade-recovery 조건, short setup의 contextual prior. 같은 위험을 funding/OI/basis 세 번 중복 감산하지 않도록 lineage group을 둔다.

### AF03 Liquidation Cascade → Exhaustion / Recovery

현재 청산 데이터와 추정 분포 기반이 이미 있으므로 큰 잠재력이 있다. `aggressive flow burst + depth collapse + OI contraction + liquidation prints + reclaim`을 하나의 사건 체인으로 만들어 **cascade continuation**과 **post-cascade recovery**를 서로 다른 가설로 테스트한다.

중요: 청산 절대 달러 임계값은 시장 규모와 원천 커버리지에 따라 변한다. rolling percentile/z-score, OI 대비 비율, depth 대비 강제 flow를 사용하고 raw source coverage를 함께 저장한다.

### AF04 Microstructure Execution Alpha

전략 방향이 맞아도 실행 때문에 알파가 사라질 수 있다. 반대로 entry signal은 동일한데 `OFI/depth/spread/queue state`로 aggressive/passive 경로를 고르면 순수익이 개선될 수 있다. 이것은 새 방향 전략이 아니라 **execution alpha plugin**이다.

평가 단위는 방향 적중률이 아니라 동일 intent에서 `implementation shortfall`, fill probability, adverse selection, missed opportunity의 분포 차이다.

### AF05 Event Post-Release Drift / Reversal Matrix

PB06은 이미 골격이 있다. 이를 지표별로 `surprise z × regime × first reaction × liquidity × horizon` matrix로 확장한다. CPI/FOMC/NFP를 하나의 “매크로 이벤트”로 뭉개지 말고 서로 다른 반응함수를 학습한다.

발표 전 방향 베팅과 발표 후 확인 매매는 완전히 다른 전략 ID/실험으로 분리한다. GPT는 성명문 tone·서술 변화 분류를 담당할 수 있지만 actual/consensus 계산과 가격반응 측정은 deterministic code가 한다.

### AF06 Cross-sectional Characteristics — CORE 밖 연구 universe

최근 연구에는 price, past alpha, illiquidity, momentum 같은 특성으로 crypto cross-section을 예측하고, 일부 결과가 소형·비유동·고변동 코인에서 나온다는 보고도 있다. 그러나 이는 바로 CORE 5종에 적용되는 증거가 아니다. 오히려 **별도 research universe**에서 liquidity/capacity/상장폐지 편향까지 포함해 검증할 주제다.

현재 CORE 중심 구조와 섞지 말고 `universe_policy` 자체를 실험 객체로 만든다. survivorship bias를 막기 위해 당시 거래 가능 universe와 delisted assets를 포함해야 한다.

### AF07 Relative-value / Basis / Funding Spread

방향성 전략과 상관이 낮을 가능성이 있는 축이다. spot-perp, venue-perp, term basis의 상대가치 기회를 연구한다. 단 “저위험 차익”으로 취급하지 않는다. cross-venue hedge mismatch, funding compression, margin fragmentation, transfer/settlement risk를 모두 넣는다.

이 패밀리는 기존 directional PB와 별도 portfolio sleeve로 평가하면 계좌 수준 diversification의 실제 가치를 볼 수 있다.

### AF08 Volatility Expansion/Compression as Position Policy

변동성은 방향 신호가 아니라 **어떤 전략을 얼마 동안 어떤 실행 방식으로 돌릴지**에 큰 영향을 준다. realized vol, range compression, implied vol(가능 시), spread/depth를 사용해 `entry style / stop noise model / execution path / holding horizon`을 바꾸는 policy challenger를 연구한다.

### AF09 Cross-asset Shock Transmission

BTC가 위험자산과 강하게 동조하는 시기와 독립적인 시기가 다르다. DXY, rates, broad equity shock를 방향 신호 하나로 합치지 말고 `shock propagation state`로 사용한다. 예: 미국 지수 급락과 동시에 BTC depth가 붕괴하면 신규 위험의 실행비용 분포가 평시와 달라지는지 연구한다.

### AF10 Meta-policy: 어떤 플레이북을 지금 신뢰할 것인가

가장 중요한 장기 후보 중 하나다. 시장을 맞히는 단일 전략 대신 **각 플레이북의 최근 조건부 calibration과 현재 state가 일치하는지**를 평가해 전략별 shadow allocation prior를 만든다.

단, 최근 손실 전략의 크기를 기계적으로 줄이는 performance chasing은 금지한다. 입력은 전략 PnL 자체보다 `feature distribution shift, calibration error, execution degradation, state coverage`여야 한다. 이 meta-policy도 하나의 실험 대상이며 기본값은 영향 0이다.

---

## 5. “고수익 파이프라인”은 전략 하나보다 탐색 속도×검증 품질에서 나온다

최종 시스템의 핵심 경쟁력은 어떤 비밀 지표 하나가 아니라 다음 loop의 속도와 무결성이다.

`Observe → Detect anomaly → Explain mechanism → Specify falsifiable hypothesis → Acquire PIT data → Generate candidate → Replay → Stress → Shadow → Attribute → Promote/Reject → Monitor decay → Feed new evidence back`

고수익을 노릴수록 **아이디어 생성 속도는 공격적으로**, 승격 기준은 **엄격하고 재현 가능하게** 가져가는 구조가 맞다. 연구 후보 100개를 빠르게 버리고 실제로 살아남은 2~3개를 큰 자본 후보로 만드는 시스템이, 처음부터 2개 전략만 정교하게 고정하는 시스템보다 장기적으로 더 확장 가능하다.

## 6. Alpha Factory의 구체적 파일 규격

권장 루트:

```text
alpha_factory/
  registry/
    hypotheses.jsonl
    strategies.jsonl
    experiments.jsonl
  proposals/YYYY-MM-DD/
  experiments/<experiment_id>/
  shadow/<candidate_id>/
  promotions/
  rejected/
```

### `HypothesisSpecV1`

```json
{
  "schema": "alpha.hypothesis.v1",
  "hypothesis_id": "H_...",
  "created_at": "...",
  "author_type": "HUMAN|GPT|RESEARCH_IMPORT",
  "economic_mechanism": "...",
  "falsifiable_claim": "...",
  "required_data": [],
  "affected_playbooks": [],
  "expected_horizon": "...",
  "known_countercases": [],
  "source_refs": [],
  "status": "IDEA"
}
```

### `StrategyCandidateV1`

반드시 `hypothesis_id`, `plugin_version`, `feature_contracts`, `setup_contract`, `trigger_contract`, `management_contract`, `risk_requirements`, `execution_requirements`, `baseline_policy`, `runtime_allowed:false`를 가진다. 자연어 설명만 있는 전략은 runtime registry에 들어갈 수 없다.

### `ExperimentSpecV1`

현재 EVID-03을 그대로 기계화한다. 추가로 `candidate_id`, `component_under_test`, `opportunity_population`, `counterfactuals`, `multiple_testing_family`, `stop_rule`, `promotion_rule`, `rejection_rule`을 필수화한다.

### `PromotionReceiptV1`

승격은 파일 하나로 증명한다. `candidate_hash`, `experiment_ids`, `holdout_ids`, `evidence_digest`, `approved_policy_version`, `effective_from`, `existing_campaign_behavior`, `rollback_ref`, `approved_by`를 저장한다.

이렇게 하면 GPT가 아무리 많은 전략을 제안해도 **proposal은 proposal**, runtime policy는 promotion receipt가 있는 것만이라는 경계가 깨지지 않는다.

---

## 7. GPT를 넣기 위한 파일 계약 — 가장 중요

GPT에게 SQLite 여러 개를 직접 뒤지게 하는 것보다 **결정론적 코드가 만든 bounded evidence packet**을 주는 게 낫다. GPT는 계산기가 아니라 패턴·설명·가설 생성에 강점을 쓰게 한다.

### 7.1 `DailyReviewInputV1`

필수 상위 필드:

`schema, report_day_kst, cutoff_utc, generated_at, policy_bundle, source_health, account_reconciliation, daily_outcomes, open_campaigns, closed_campaigns, decision_funnel, execution_quality, management_quality, event_contexts, data_gaps, comparison_baselines, evidence_refs, input_digest`.

`closed_campaigns`는 전체 원시 tick을 넣지 말고 각 캠페인의 compact timeline을 넣는다: `setup→trigger→approval→fills→adds→protection_changes→reductions→exit→counterfactual summary`.

### 7.2 `GPTDailyReviewV1`

GPT 출력은 다음을 권장한다.

```json
{
  "schema": "gpt.daily_review.v1",
  "input_digest": "...",
  "summary": "...",
  "findings": [],
  "failure_patterns": [],
  "positive_patterns": [],
  "hypotheses": [],
  "experiments_proposed": [],
  "data_requests": [],
  "do_not_change": [],
  "confidence_notes": [],
  "evidence_refs": [],
  "model": "...",
  "prompt_version": "...",
  "generated_at": "..."
}
```

`hypotheses`와 `experiments_proposed`는 자동 적용되지 않는다. 별도 importer가 `HypothesisSpecV1` 초안을 만들고 사람이/정책 검증기가 승인해야 한다.

### 7.3 대시보드 표시 계약

대시보드는 `latest successful review`와 `current day raw metrics`를 분리한다. GPT 실패 시 이전 리뷰를 오늘 리뷰처럼 보이지 않는다. 반드시 `review_for_day`, `generated_at`, `input_cutoff`, `stale`, `generation_status`를 표시한다.

### 7.4 파일 쓰기 원자성

`*.tmp → schema validate → digest validate → atomic rename` 순서로 발행한다. `latest.json`은 실제 report 파일을 가리키는 manifest일 뿐 내용을 복사하지 않는다. 생성 중 파일을 대시보드가 읽는 일이 없어야 한다.

### 7.5 GPT 입력 크기 관리

현재 Desk 해석기는 큰 입력을 축약할 수 있으므로 일일 회고에는 raw 배열을 무작정 넣지 않는다. deterministic aggregator가 전체 분포·상위 이상치·대표 사례·누락률을 만들고, GPT는 필요한 `evidence_ref`를 따라 제한된 상세를 읽는 2단 구조가 좋다.

---

## 8. 권장 자동화 시간표(KST)와 역할

현재 `daily_self_review.py`와 00:05 KST 발신기가 이미 있으므로 재사용한다. 단 현재 `--serve`와 `--json` 동시 사용 제약 때문에 날짜별 GPT 입력 파일 발행은 별도 producer/외부 scheduler가 필요하다.

| 시각 | deterministic code | GPT | 결과 |
|---|---|---|---|
| 00:05 | 전날 장부 seal·일일 집계 | 없음 | `DailyReviewInputV1` |
| 00:15 | schema/digest/data-health 검사 | 전날 회고 | `GPTDailyReviewV1` |
| 07:30 | overnight 상태 snapshot | 회고 압축 + 오늘 확인사항 | dashboard morning brief |
| 19:30 | 당일 예정 macro/event packet | 조건부 이벤트 브리핑 | `EventBriefV1` |
| 이벤트 -60m/-15m | 일정·consensus freshness 검사 | 필요 시 텍스트 문맥만 | 승인된 event policy 입력 |
| 이벤트 +5m/+30m | actual/revision/reaction 계산 | 성명문/뉴스 해석 | `PostEventReviewV1` |
| 일 18:00 | 주간 aggregate | 연구 backlog·반복 실패 분석 | 최대 3개 실험 후보 |

GPT 작업이 실패해도 trading runtime은 계속 deterministic policy로 동작한다. GPT가 없어서 stop, protection, reconciliation이 지연되는 의존성은 금지한다.

---

## 9. 이벤트 파이프라인 보강

현재 §18의 방향은 좋다. 추가로 **Pre-event Forecast Object**와 **Post-event Reaction Object**를 분리한다.

`PreEventStateV1`: event_id, scheduled_at, prior, consensus, consensus_captured_at, model_nowcast?, forecast_distribution?, market_implied?, current_positions_exposure, liquidity_state, policy_version.

`PostEventStateV1`: actual_initial, previous_revised, surprise_raw, surprise_z, received_at, first_1m/5m/15m reaction, spread/depth shock, BTC/ETH/broad-risk reaction, classification refs.

중요한 것은 GPT가 `actual-consensus`를 계산하거나 임의 risk multiplier를 쓰지 않는 것이다. deterministic event engine이 수치 상태를 만들고 GPT는 텍스트·상충요소·연구 가설을 해석한다.

이벤트 위험조정은 `EventPolicyCandidateV1`로 버전한다. 필드에는 `event_kind, state_cell, action_scope, multiplier_or_rule, effective_window, evidence_status, experiment_id, runtime_allowed`가 있어야 한다. 같은 사건을 event window·news severity·VIX가 중복 축소하는지 `risk_lineage`로 감사한다.

---

## 10. 데이터 수집 목표 보강

### 반드시 장기 보존할 것

- closed OHLCV와 수정/갭 계보
- executable bid/ask, depth summary, trades/aggTrades
- mark/index/contract metadata revision
- OI/funding/basis와 실제 funding settlement
- liquidation prints + source coverage
- strategy decision 당시 feature vector/digest
- 경제지표 schedule, pre-release consensus snapshot, initial actual, revisions
- 뉴스/공지 원문 hash와 received/available time
- 실행 시 decision mid/quote/fill/protection lifecycle

특히 거래소 API가 장기 history를 제한하는 자료는 **지금 수집하지 않으면 미래 연구에서 복원할 수 없다**. OI/funding/depth 계열은 research retention 정책을 별도로 둔다.

### 데이터 품질을 feature와 동급으로 취급

각 feature는 값뿐 아니라 `age, coverage, source_count, revision, uncertainty, missing_reason`을 가져야 한다. 모델/전략이 값 0과 missing을 구별하는 현재 원칙을 유지한다.

추가로 `DataCapabilityRegistry`를 두어 “이 가설을 검증하려면 어떤 자료가 필요한데 지금 몇 년/몇 심볼/어느 해상도로 있는가”를 기계적으로 답하게 한다. Alpha Factory가 DATA_READY로 넘어갈 때 이 registry를 검사한다.

---

## 11. 검증 체계에 더 넣어야 할 것

### 11.1 Strategy Discovery와 Strategy Evaluation 데이터 분리

GPT/사람이 2021~2026 데이터를 보고 아이디어를 만들었다면 그 구간은 순수 holdout이 아니다. `idea_exposure_log`를 남겨 **사람/LLM이 본 데이터도 사용된 데이터**로 취급하는 것이 이상적이다.

### 11.2 Parameter Surface를 본다

최고점 하나가 아니라 주변 파라미터에서 성과가 유지되는지 본다. 작은 threshold 변화로 수익이 붕괴하면 승격 점수를 낮춘다. 전략별 `stability map`을 artifact로 저장한다.

### 11.3 Cost Frontier

수수료/슬리피지/impact/funding을 한 값으로만 테스트하지 말고 비용 배수에 따른 기대값 곡선을 만든다. `break-even cost`가 실제 비용에 너무 가까운 전략은 높은 raw return이어도 취약하다.

### 11.4 Capacity Frontier

크기를 키울 때 participation/impact/margin 때문에 기대 로그성장이 어디서 꺾이는지 본다. 고수익 전략의 핵심은 작은 size의 %수익이 아니라 **얼마까지 자본을 실을 수 있는가**다.

### 11.5 Regime Contribution

전체 성과 외에 trend/range/shock/event/weekend/liquidity state별 기여를 본다. 한 국면에서 번 돈을 다른 국면에서 모두 반납하는 전략은 meta-policy 후보가 된다.

### 11.6 Failure-first Evaluation

승격 보고서 첫 장에 좋은 결과보다 `worst episodes, liquidation proximity, largest implementation shortfall, largest giveback, data gaps, policy conflicts`를 먼저 둔다. 공격적 수익 목표일수록 실패 경로를 먼저 보는 편이 오히려 더 큰 size를 정교하게 실을 수 있게 한다.

---

## 12. 현재 PLAN에 추가하면 좋은 신규 작업 ID 제안

기존 I01~I17을 깨지 말고 뒤에 신규 묶음으로 추가하는 편이 좋다.

| ID 제안 | 작업 | 선행 | 완료 기준 |
|---|---|---|---|
| I18 | DecisionSnapshotV1 + evidence packet | I02/I11 | live/replay/review 동일 digest |
| I19 | StrategyPluginV1 registry | I03/I05 | 샘플 plugin 1개가 공통 엔진 수정 없이 등록 |
| I20 | Alpha Factory registry/experiment artifacts | I12~I14 | idea→rejected/shadow 전이 재현 |
| I21 | Champion/Challenger shadow router | I14 | 동일 opportunity에 component challenger 비교 |
| I22 | GPT Daily Review producer/consumer | I15 | 날짜별 input→review→dashboard, 실패 fallback |
| I23 | GPT Research Proposal importer | I20/I22 | GPT 후보가 runtime 영향 0인 hypothesis draft로만 들어옴 |
| I24 | Event pre/post packet + policy lineage | I02/I13 | consensus PIT·reaction·중복 risk 조정 감사 |
| I25 | DataCapabilityRegistry/retention audit | I01 | 가설별 DATA_READY 기계 판정 |
| I26 | Alpha decomposition/counterfactual attribution | I11/I12 | entry/manage/execution 기여 비교 artifact |
| I27 | Capacity/Cost/Parameter stability frontier | I13/I14 | 승격마다 3개 frontier 필수 |

---

## 13. 우선순위 재배치 제안

현재 계획은 PB01 수직 경로까지 가는 순서가 대체로 맞다. 다만 장기 최종상을 위해 **I18 DecisionSnapshot과 I25 DataCapabilityRegistry는 너무 늦게 만들지 않는 편이 좋다.** 둘은 이후 모든 연구의 기반이기 때문이다.

추천 실행 순서:

`D01~D07 확정 → I01/I02/I11 → I18 → I03/I04/I08/I09 → I05(PB01) → I12/I13 → I19/I20 → I14 → I06/I07 → I21/I26/I27 → I22/I23/I24 → I15/I16/I17`

이 순서의 의도는 “전략을 많이 구현하고 나중에 연구 플랫폼을 만든다”가 아니라, **PB01 하나를 완성하는 과정에서 미래 모든 전략이 쓸 plugin/experiment/evidence 규격을 같이 검증**하는 것이다.

---

## 14. 하지 말아야 할 것

- GPT가 매일 손익을 보고 임계값을 자동 변경하게 만들기.
- 전략마다 risk/execution 코드를 복사하기.
- 새로운 feature가 생길 때마다 점수에 +1씩 더하기.
- funding/OI/liquidation/LSR을 서로 독립 증거라고 가정하기.
- backtest 최고 성적 전략만 남기고 실패 후보를 삭제하기.
- small-cap 연구 성과를 CORE 5종에 그대로 이식하기.
- 구조가 없는데 비용/RR을 맞추기 위해 진입·ADD 가격을 이동시키기.
- 높은 승률을 위해 partial close를 거래 여러 건으로 세기.
- GPT 자연어 confidence를 확률 또는 size multiplier로 사용하기.
- “AI가 해석했으니”라는 이유로 deterministic fallback을 우회하기.
- paper fill을 실제 queue/fill 품질 증거로 승격하기.
- 일 +10% 목표를 맞추기 위해 필요한 leverage를 역산해서 risk input으로 쓰기.

---

## 15. 최종적으로 목표 문구 자체를 이렇게 높이는 것을 권장

현재의 완성 목표:

> paper-shadow 런타임이 같은 관측·같은 정책에서 같은 결정을 내리고 진입·추가·보유·축소·청산을 한 캠페인으로 관리하면서 M0→M3를 통과.

여기에 다음 문장을 붙이는 것이 좋다.

> **그리고 전략·관리·집행 알파는 플러그인 가능한 버전 계약으로 존재한다. 새로운 가설은 출처가 사람·GPT·논문·시장 관찰 중 무엇이든 동일한 Alpha Factory에서 데이터 적격성, PIT 재생, 비용·용량·안정성, counterfactual, shadow 경쟁을 거쳐서만 승격된다. 승격된 정책은 기존 캠페인의 과거를 바꾸지 않으며, 실패·기각·미측정 결과도 영구 계보로 남는다. GPT와 기타 비결정적 모델은 연구·분류·회고 plane에서 증거가 묶인 제안을 생산할 수 있으나 경제 효과 권한은 갖지 않는다. 시스템의 최종 경쟁력은 고정된 전략 목록이 아니라 새로운 알파를 빠르게 발견하고, 틀린 알파를 빠르게 버리고, 살아남은 알파를 동일한 실행·리스크·회계 엔진에 안전하게 투입하는 능력이다.**

이 문장이 들어가면 이 프로젝트의 목표가 “자동매매 프로그램 완성”에서 **지속적으로 진화하는 systematic trading research & execution platform**으로 한 단계 올라간다.

---

## 16. 외부 연구로부터 이번 피드백에 추가한 근거

### R-A. Crypto Carry — Schmeling, Schrimpf, Todorov

BIS Working Paper 1087(2023), 이후 Management Science 게재. crypto futures carry가 매우 크게 변동하고, trend-chasing/attention 및 arbitrage capital 제약과 연결되며 높은 carry가 미래 crash risk와 관련된다는 결과를 보고한다. 본 문서에서는 이를 “funding이 높으면 숏” 같은 단순 신호의 근거로 쓰지 않고 **carry/crowding crash-risk regime 연구 후보(AF02)**의 근거로만 사용한다.

- BIS: https://www.bis.org/publications/working-paper-1087-crypto-carry
- Management Science DOI: https://doi.org/10.1287/mnsc.2024.05069

### R-B. Momentum in the Cryptocurrency Market — Han, Kang, Ryu

현실적 제약과 heavy-tail/liquidation 문제를 포함하면 단순 평균수익만으로 momentum 수익성을 판단하기 어렵고, 논문은 time-series momentum의 근거가 cross-sectional momentum보다 강하다고 보고한다. 본 문서에서는 **AF01의 독립 연구 필요성**과 momentum 성과 평가에서 liquidation/cost/path를 포함해야 한다는 근거로 사용한다.

- SSRN: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4675565

### R-C. The Price Impact of Order Book Events — Cont, Kukanov, Stoikov

단기 가격 변화와 order-flow imbalance 사이의 관계, 그리고 그 기울기가 market depth에 반비례한다는 결과를 보고한다. 대상은 NYSE 주식이므로 crypto 계수로 직접 이식하지 않는다. **AF04 microstructure execution alpha의 연구 방향**과 자체 crypto 추정 필요성의 근거다.

- arXiv: https://arxiv.org/abs/1011.6402

### R-D. Machine Learning and the Cross-section of Cryptocurrency Returns — Cakici et al.

가격·past alpha·illiquidity·momentum 등이 cross-sectional crypto return prediction에서 중요한 변수로 보고되며, 연구 결과의 상당 부분이 소형·비유동·고변동 자산과 관련된다고 보고한다. 따라서 CORE 5종으로 일반화하지 않고 **AF06 별도 research universe**의 후보 근거로만 사용한다.

- DOI: https://doi.org/10.1016/j.irfa.2024.103244

### 근거 사용 원칙

위 논문들은 이 프로젝트의 실제 수익성을 증명하지 않는다. 논문 결과는 시장·기간·데이터·비용·실행 가정이 다르므로 **아이디어 생성과 실험 설계의 prior**로만 사용한다. 운영 승격은 프로젝트 자체 PIT 데이터와 비용·용량·shadow evidence가 결정한다.

---

## 17. 한 줄 총평

`cryptoplan`은 이미 “허술한 봇 계획” 단계는 지났다. 다음 도약은 전략을 더 몇 개 붙이는 것이 아니라 **PB01 하나를 기준으로 전략 플러그인 규격, DecisionSnapshot, counterfactual attribution, Alpha Factory, GPT Research Plane까지 같이 세워서 이후의 모든 새로운 알파가 같은 공장으로 들어오게 만드는 것**이다. 그렇게 만들어야 앞으로 좋은 전략을 발견할 때마다 대공사를 하지 않고, 몇 개의 버전된 파일과 전략 고유 코드만으로 shadow에서 즉시 경쟁시키고 살아남은 것만 런타임에 녹일 수 있다.

---

## 18. 23:37 KST 재검증 메모 — 실제 `docs/cryptoplan*.html` 대조

이번 연속 검수에서 실제 생성물 `docs/cryptoplan.html`과 `docs/cryptoplan-plan.html`을 다시 직접 대조했다. 표지의 현재 수치는 **PLAN §1 기준 57%(7개 슬라이스 중 완료 4)**이고, 목표는 G1~G8, 계획은 W1 D01~D07 + W2 I01~I17 + 연구 R01~R04로 표현되어 있다. 따라서 이 문서 앞부분의 G9/I18~I27 제안은 현 계획에 이미 존재한다고 읽으면 안 되며, **현 28개 ID 이후 최종상을 보강하기 위한 신규 제안**이다.

특히 실제 계획 화면도 `I03`의 수용시험에서 T08을 **MISSING: rung 산술 보간**, `I05`에서 T12를 **MISSING: 1R 자동 BE**로 명시한다. 즉 앞서 지적한 구조 기반 ADD와 구조 보호선 전환은 추측이 아니라 현 계획 자체가 인정한 핵심 미완료다. 이 두 건은 Alpha Factory보다 먼저 닫혀야 하는 주력 행동 의미론의 결함이다.

또한 `cryptoplan.html`의 완성 정의는 “paper-shadow가 같은 관측·같은 정책에서 같은 결정을 내리고 한 캠페인으로 관리하면서 M0→M3를 통과”하는 것이다. 이 정의는 **현재 시스템 한 세대의 완성 조건으로는 적절하지만, 미래 알파를 반복적으로 흡수하는 능력을 완료 조건으로 요구하지 않는다.** 그래서 본 문서가 제안하는 G9의 핵심 완료 조건을 다음처럼 더 엄격히 권장한다.

`새 hypothesis 등록 → required data capability 판정 → PIT dataset freeze → plugin contract validation → standalone replay → CORE interaction replay → regime/cost/capacity/parameter stress → untouched validation → shadow challenger → attribution → promote/reject/dormant → immutable lineage`가 사람의 임시 접착 코드 없이 하나의 공장으로 완주되어야 한다.

이때 현재 동결된/검증 중인 주력 정책을 새 연구가 몰래 바꾸면 안 된다. 새 알파는 **독립 후보로 시작하고**, standalone → CORE → regime → cost stress → ablation → untouched validation 순서를 거쳐야 하며 실패 결과도 남긴다. 이는 “새로운 전략을 쉽게 꽂는다”를 “아무 전략이나 쉽게 운영에 넣는다”로 오해하지 않게 하는 핵심 경계다.

마지막으로 HTML은 `STRATEGY.md`, `PLAN.md`, `STATUS.md`, `CHANGELOG.md`, 연구 근거에서 `scripts/viz/build_cryptoplan.py`로 생성되는 **파생 화면**이다. 따라서 이 피드백을 채택할 때 `docs/cryptoplan*.html`을 직접 수정하지 말고, 먼저 정본 `STRATEGY.md`/`PLAN.md`에 승인된 G9·I18~I27 계약을 반영한 뒤 생성 스크립트로 5장을 재생성하는 것이 맞다.

---

## 19. 2차 심층검수 — Big Picture × Strategy × Plan 교차검증

이번 절은 `cryptoplan-bigpicture.html`과 `cryptoplan-strategy.html` 본문을 실제로 끝까지 대조한 뒤 추가한다. 1차 문서의 방향은 유지하지만, 이제 우선순위와 누락을 파이프라인/플레이북 단위로 더 구체화한다.

### 19.1 Big Picture에서 드러난 구조적 빈칸

현재 10단은 `market_data → structure → strategies → setup → entry → risk → execution → position → research/learn → research/replay`이고 storage/app이 횡단한다. 실행 파이프라인으로는 좋지만 **Alpha Factory 관점에서는 `feature contract / hypothesis registry / experiment orchestration / promotion registry`가 1급 단계로 보이지 않는다.** 지금 research는 사후평가에 가깝다. 미래 알파 OS에서는 research가 전략 뒤가 아니라 전략의 탄생 전부터 시작해야 한다.

또 Big Picture 자체가 `app`의 입력·출력을 “파싱 실패/미매핑”으로 표시한다. 단순 화면 버그로 넘기지 말고 composition root의 계약을 `RuntimeBundle/DecisionClock/PolicyBundle`처럼 명시해 **어떤 lane이 어떤 revision snapshot을 소비하는지** 기계적으로 표현하는 편이 좋다. 이것이 DecisionSnapshot 제안의 직접 근거다.

`research/replay`에는 대표 계약 객체가 `—`로 표시된다. 새 전략을 꽂는 최종상에서는 이것이 큰 빈칸이다. `ExperimentManifestV1`, `ReplayDatasetManifestV1`, `CounterfactualRunV1`, `PromotionEvidenceV1` 같은 명시 객체가 필요하다. 그래야 replay가 스크립트 모음이 아니라 공장 단계가 된다.

### 19.2 Strategy 전체에서 가장 중요한 경제적 충돌

PB01은 목표가 매우 좋지만 현행은 rung=진입↔무효화 갭 50% 산술 지점, ADD는 R 도달+리트레이스, BE는 1.0R이다. 즉 **현재 가장 중요한 구현 과제는 새 전략 추가가 아니라 PB01의 목표 의미론을 실제 코드로 옮기는 것**이다. I03/I04/I05를 하나의 vertical acceptance suite로 묶어야 한다.

PB02는 `BREAK→ACCEPT→RETEST_HOLD`와 `BREAK→지속 ACCEPT` 두 경로가 이미 존재한다. 여기서 추가할 연구는 “더 많은 확인이 좋은가”가 아니라 **confirmation latency frontier**다. 확인을 한 단계 늘릴 때 false breakout 감소량과 entry deterioration/missed expansion 증가량을 동시에 측정한다. 전략 최적화의 목적은 확인 개수 최대화가 아니라 비용 후 기대값 최대화다.

PB03에서 L1은 failed-auction 계열에 배치되지만 도면 thesis가 CONTINUATION이다. 이건 이름 문제가 아니라 attribution 오염 가능성이다. **가설 family와 management semantics가 불일치하면 같은 성과가 continuation과 reversal 양쪽 학습에 섞인다.** I06에서 thesis 재선언뿐 아니라 과거 표본 cohort migration 정책까지 필요하다.

PB04는 현재 RANGE에서 ADD=0인 보수적 코드와 “유한 추가 연구” 목표가 공존한다. 이것은 오히려 좋은 champion/challenger 지점이다. 현행 no-add를 champion으로 고정하고, 구조 재확인 add를 challenger로 shadow 비교하면 된다. 절대 기존 no-add를 바로 교체하지 않는다.

PB05도 C1의 도면이 CONTINUATION으로 선언되어 있다. PB03/L1과 같은 문제다. **전략 family taxonomy는 UI 분류가 아니라 학습·귀인·관리 정책을 결정하는 경제적 타입**이어야 한다. 따라서 `thesis_kind` migration은 전략 ID 변경/새 버전과 함께 처리하고 과거 캠페인은 birth version에 고정한다.

### 19.3 지금 목표에 빠진 ‘알파 슬롯’ — 전략을 추가하라는 뜻이 아니라 연구 포트폴리오

현재 PB01~05는 가격 구조 중심의 훌륭한 core다. 하지만 고수익 알파 탐색 플랫폼이라면 가격 구조와 상관이 덜한 후보군도 **research-only slot**으로 가져야 한다. 각 후보는 데이터가 없거나 독립 가치가 없으면 DORMANT/REJECTED로 끝나야 한다.

- **Carry/Crowding regime**: funding 한 점이 아니라 perp-future basis, funding persistence, OI 변화, 가격 추세, liquidation stress를 하나의 crowding state로 연구. 핵심 질문은 방향 예측보다 “어떤 상태에서 trend-following의 crash tail이 커지는가”다.
- **Cross-sectional relative strength**: CORE 5종과 별도로 유동성 적격 universe에서 rank persistence/rotation을 연구. BTC beta를 제거한 residual/relative return과 turnover cost를 같이 본다.
- **Lead-lag / market propagation**: BTC→ETH→고베타 코인 또는 spot↔perp의 짧은 전파를 연구하되 timestamp precision과 venue latency가 부족하면 DATA_UNAVAILABLE로 종료한다.
- **Microstructure execution alpha**: OFI, spread/depth imbalance, queue depletion을 방향 전략과 분리해 “같은 진입 의도를 더 싸게 실행할 수 있는가”로 평가한다. execution alpha가 entry alpha처럼 위장되지 않게 한다.
- **Volatility/event state**: CPI/FOMC 같은 이름 자체보다 pre-event compression, surprise, first reaction, reversal/continuation의 조건부 분포를 연구한다. 사건명별 작은 표본에 과적합하지 않도록 event family hierarchy를 둔다.
- **Options/term-structure context**: 실제 PIT 옵션 데이터와 계약 정의가 확보될 때만 skew/term structure/GEX류를 연구. 현재 R_gex 계열처럼 데이터 근거가 약하면 운영 신호로 승격하지 않는다.

이 후보들의 목적은 전략 개수를 늘리는 것이 아니다. **기존 PB가 언제 강하고 언제 약한지를 설명하거나, 독립적인 신규 opportunity를 만들거나, execution/capacity를 개선하는지** 세 역할 중 하나를 증명해야 한다. 어느 것도 못하면 제거한다.

### 19.4 전략마다 추가해야 할 ‘알파 기여 계약’

각 StrategyPlugin/Playbook에는 기존 PB-CORE 외에 다음 필드를 추가하는 것을 권장한다: `alpha_role ∈ {selection,timing,management,execution,carry,allocation}`, `expected_horizon`, `capacity_driver`, `primary_cost_driver`, `shared_evidence_groups`, `known_failure_regimes`, `counterfactual_baselines`, `required_attribution_outputs`.

이 계약이 있으면 “전략이 돈 벌었다” 대신 **어느 component가 얼마를 만들었는지** 비교할 수 있다. 예를 들어 PB01 challenger가 수익을 늘렸어도 entry는 동일하고 management만 달랐다면 management alpha로 귀속한다. 반대로 execution 개선으로 8bp를 절약했으면 전략 승률 개선으로 기록하지 않는다.

### 19.5 데이터 파이프라인을 hypothesis-driven으로 바꿀 것

새 데이터를 무작정 수집하지 말고 `Hypothesis → RequiredDataCapability → SourceContract → RetentionClass → FeatureContract` 순서로 등록한다. `DataCapabilityRegistry`는 최소 `capability_id, source, market, instruments, fields, units, event/publish/received/available clocks, historical_depth, live_latency, revision_policy, coverage, retention, license/access, quality_state`를 가진다.

특히 funding/OI/positioning/news/macro는 **현재값이 있다는 것과 PIT 연구가 가능하다는 것이 다르다.** 역사 보존 깊이가 짧은 원천은 지금부터 append-only archive를 만들지 않으면 몇 달 뒤 전략 연구를 재현할 수 없다. 데이터 수집 완료 조건에 `replayable_as_known_then=true/false`를 넣는 것을 권장한다.

모든 feature는 `feature_id/version, inputs, transform, lookback, warmup, availability_rule, missing_behavior, unit, output_domain, evidence_group, code_hash`를 가진다. 그래야 GPT가 새 feature 아이디어를 내도 기존 코드 아무 곳에 계산식을 박지 않고 Feature Factory로 들어간다.

### 19.6 GPT가 실제로 들어갈 파일 규격 — 자연어 파일이 아니라 research bus

GPT 통합의 핵심은 “GPT가 코드를 읽는다”가 아니라 **결정적 producer가 GPT용 snapshot을 발행하고 GPT가 검증 가능한 proposal을 돌려주는 것**이다. 권장 디렉터리는 다음과 같다.

```text
data/gpt_bus/
  daily/YYYY-MM-DD/input.v1.json
  daily/YYYY-MM-DD/review.v1.json
  events/<event_id>/pre.v1.json
  events/<event_id>/post.v1.json
  research/<proposal_id>/proposal.v1.json
  research/<proposal_id>/validation.v1.json
```

`DailyReviewInputV1`은 `as_of, kst_day, policy_bundle, data_health, account_reconciliation, campaign_summaries, opportunity_funnel, outcomes, execution_quality, management_attribution, event_context, evidence_refs`를 갖는다. 원장 전체를 던지지 않고 **전체 census + 이상치 + immutable refs**를 준다.

`GPTResearchProposalV1`은 `proposal_id, created_at, model, prompt_version, hypothesis, mechanism, alpha_role, target_market_state, required_data_capabilities, proposed_features, baseline, changed_components, expected_failure_modes, proposed_experiments, evidence_refs, uncertainty, prohibited_runtime_effect=true`를 요구한다. 자유문장은 설명 필드일 뿐 경제 효과 권한이 아니다.

GPT 결과 consumer는 JSON schema만 확인해서 끝내면 안 된다. `known IDs only`, `refs resolvable`, `no future clock`, `no unsupported numeric threshold`, `no runtime config mutation`, `experiment budget bounded`, `data capability exists`를 deterministic validator로 검사한다. 통과해도 상태는 `IDEA/SPECIFIED`일 뿐 ACCEPTED가 아니다.

### 19.7 일일 GPT 회고를 ‘자가튜닝’이 아니라 ‘가설 생성기’로

00:05 KST 기존 `daily_self_review`를 source census로 유지하고, 그 뒤 GPT는 `what happened / why candidate / evidence / countercase / experiment proposal`을 만든다. 중요한 변화는 **개선방향을 바로 파라미터로 쓰지 않는 것**이다.

예: “최근 BE 종료 뒤 재상승이 많다”는 관찰이 나오면 `BE 늦추기`를 바로 적용하지 않고 `structure-protection champion vs fixed-R-BE baseline` 실험 proposal을 만든다. 다음날 성적이 나빴다고 다시 되돌리는 식의 adaptive overfit을 차단한다.

주간 GPT는 daily review 여러 개를 합쳐 `repeated_failure_pattern`, `candidate_alpha`, `data_gap`, `execution_drag`, `management_regret`, `regime_specificity`를 집계한다. 같은 원인을 7개의 새 전략으로 복제하지 않고 기존 hypothesis와 deduplicate한다.

### 19.8 이벤트 GPT의 가장 좋은 위치

이벤트 전 GPT는 방향 예언기가 아니라 **scenario compiler**가 적합하다. 발표 전 저장된 consensus/nowcast/previous와 현재 market state를 읽고 `hot / inline / cool / internally_mixed` 같은 사건 결과 조합과 확인해야 할 후속 시장 반응을 만든다.

발표 후에는 deterministic code가 `actual-survey`, revision, timestamp를 계산하고 GPT는 문장·구성요소의 상충을 분류한다. 최종 위험 효과는 `EventClassification → versioned EventPolicy` 매핑이 담당한다. GPT가 `risk_multiplier=0.37` 같은 숫자를 즉석 생성하는 경로는 만들지 않는다.

기존 event/news/VIX/range-vol hazard multiplier와 새 EventPolicy가 같은 원인을 중복 감산하지 않도록 `risk_cause_id / parent_event_id / contribution_group`을 둔다. 이것이 없으면 GPT를 붙인 뒤 오히려 좋은 거래를 과도하게 줄일 수 있다.

### 19.9 구현 우선순위 — 2차 검수 후 수정

1. **I03/I04/I05 PB01 semantic closure**: 산술 rung 제거/비교군 분리, causal PULLBACK_RESUME, 구조 보호 우선, fixed-R BE baseline 분리.
2. **I11 + DecisionSnapshot**: 회계와 결정 당시 사실을 하나의 replayable root로 묶는다.
3. **I08/I09**: 공동 배분과 partial/late fill/protection debt를 PB01 전체 캠페인으로 검증한다.
4. **Experiment contracts를 I12보다 먼저**: replay를 돌리기 전에 ExperimentManifest/DataCapability/FeatureContract 규격을 세운다.
5. **PB01 champion/challenger**: entry 고정 management 비교 + 전체 정책 비교 두 종류를 모두 돌린다.
6. **PB02~05 migration**: L1/C1 thesis mismatch, PB02 alternate entry dedup, PB04 no-add champion을 명시한다.
7. **Alpha Factory**: hypothesis registry, plugin registry, promotion evidence, failure archive를 연결한다.
8. **GPT research bus**: daily/event/research producer→validator→dashboard를 연결한다. runtime mutation은 끝까지 0.
9. **신규 alpha slots**: carry/crowding, cross-sectional, propagation, microstructure, event/volatility는 DATA_READY인 것만 challenger 생성.
10. **장기 shadow tournament**: strategy뿐 아니라 management/execution/allocation component challenger도 동일 opportunity에서 경쟁시킨다.

### 19.10 완성 목표를 더 강하게 정의하면

최종 완료는 “PB01~05가 돌아간다”도, “GPT가 붙었다”도 아니다. 다음 네 문장이 동시에 참이어야 한다.

**A. Runtime correctness:** 동일한 PIT 사실·정책·재고에서 동일한 경제 행동이 재현되고, 부분체결/복구/보호/회계가 닫힌다.

**B. Alpha evidence:** 어떤 수익 개선도 selection/timing/management/execution/carry/allocation 중 어디에서 왔는지 counterfactual evidence가 있으며, 비용·용량·parameter neighborhood·regime/holdout에서 살아남는다.

**C. Evolution:** 새로운 아이디어가 기존 runtime을 뜯지 않고 표준 hypothesis/data/feature/plugin/experiment 계약으로 shadow challenger까지 갈 수 있고, 실패하면 흔적을 남긴 채 폐기된다.

**D. Human/GPT research loop:** GPT는 매일·매주·이벤트별로 근거가 묶인 회고와 가설을 만들 수 있지만 직접 경제 효과를 만들지 않는다. 사람과 GPT가 낸 아이디어는 같은 검증 공장을 통과한다.

이 네 가지가 되면 이 프로젝트의 진짜 자산은 특정 전략 하나가 아니라 **알파 발견 속도 × 거짓 알파 제거 속도 × 실행 품질 × 자본 배분 품질**이 된다. 고수익 목표에 가장 가까운 구조는 “한 번 완벽한 전략을 찾는 시스템”보다 **계속 후보를 만들고, 냉정하게 죽이고, 살아남은 component만 조합하는 시스템**이다.
