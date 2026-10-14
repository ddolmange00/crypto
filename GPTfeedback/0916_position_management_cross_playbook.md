# 0916 포지션 관리 아이디어 — Hierarchical Scenario × Cross-Playbook Campaign

> 목적: 2026-09-16 대화에서 나온 포지션 관리/불타기/익절/재진입 아이디어를 Claude가 STRATEGY.md·PLAN.md와 코드 구현 계획으로 통합할 수 있도록 보존한다.
> 상태: **설계 제안 / 연구 가설. 아직 정본 계약·운영 정책 아님.** 기존 PB01~05 및 현행 champion을 즉시 변경하지 않는다.

## 0. 한 문장

시장은 결정론적 데이터 엔진이 `1D 구조 → 4H 시나리오 → 1H 기회 지도 → 15m 셋업 → 5m 트리거`로 계속 지도화하고, 이미 열린 캠페인은 **자기 출생 전략뿐 아니라 다른 플레이북의 발화·성공·실패를 새 시장 사건으로 소비**하여 HOLD / ADD / PYRAMID / REDUCE / EXIT / TARGET_EXTEND / REENTRY를 선택한다.

LLM/GPT는 이 실시간 가격·구조·포지션 파이프라인의 필수 부품이 아니다. OHLCV·체결·호가·VPVR·구조·ATR·거래량·OI·펀딩 등 계산 가능한 것은 코드로 계산하고 replay 가능해야 한다. LLM은 뉴스/공시/성명문 같은 의미 해석과 사후 연구·회고에 제한한다.

## 1. 왜 필요한가

현재의 단순 `entry → fixed TP/SL` 사고는 세 가지 알파를 버린다. (1) 좋은 위치에서 확증을 기다리는 동안 가격을 놓치는 문제, (2) 목표 저항에 도달했지만 추세가 살아 있을 때 추가 상승을 놓치는 문제, (3) 기존 포지션 반대 전략이 실제로 발화했다가 실패한 정보를 기존 캠페인이 활용하지 못하는 문제다.

반대로 무조건 오래 보유하거나 저항마다 역방향 신호를 무시하면 giveback이 커진다. 따라서 목표는 “고점을 맞히기”가 아니라 **경쟁 가설의 실제 성공/실패와 새 구조를 이용해 자본을 단계적으로 넣고 빼는 것**이다.

## 2. 런타임 철학

```text
Market Data
  → Feature Engine
  → Multi-TF Structural Map
  → Distance-Aware Opportunity Map (LONG + SHORT 동시)
  → Playbook Events PB01~PB05
  → Campaign Interpreter + Current Inventory
  → ENTER / HOLD / BUILD / PYRAMID / REDUCE / EXIT
     / TARGET_EXTEND / ADJUST_PROTECTION / REENTRY_ARM
  → Risk → Execution → Ledger → Attribution
```

## 3. Multi-TF 구조: 상위 시나리오와 실제 거래 자리를 분리

1D는 며칠~수주의 strategic structure와 major S/R을 만든다. 4H는 현재 살아 있는 conditional path A/B/C를 만든다. 1H는 **오늘 실제 도달 가능한 long/short opportunity**를 만든다. 15m는 해당 opportunity에서 setup을 활성화하고, 5m/tick은 이미 활성화된 후보의 trigger/execution만 담당한다.

일봉 주요 지지가 현재가 -20%라고 해서 그 가격까지 매매를 멈추면 안 된다. 모든 level에 `distance_pct`, `distance_ATR_1h`, `distance_ATR_4h`, `reachability_class`, `source_tf`, `structural_quality`를 붙여 strategic level과 executable level을 분리한다.

예시:

```text
현재가 100
LONG L1  99.1  -0.9%  intraday-near
LONG L2  97.8  -2.2%  intraday
LONG L3  94.0  -6.0%  tactical-deep
LONG L4  80.0 -20.0%  strategic-extreme
SHORT S1 101.8 +1.8%  intraday-near
SHORT S2 104.2 +4.2%  tactical
```

중요 원칙은 **거래를 강제로 만들지 않되, 가까운 합법적 거래 후보를 항상 탐색하는 것**이다. “안전한 완벽한 자리 하나만 기다리기”도, “아무 데서나 공격 진입”도 피한다.

## 4. 진입은 Binary Gate가 아니라 레이어

연구 후보 상태는 `LOCATION → PROBE → CONFIRM → BUILD → RESUME → PYRAMID`다. 좋은 구조 위치에서는 confirmation 이전의 제한된 PROBE를 challenger로 연구할 수 있다. 이후 reclaim/hold/structure break가 확인되면 정상 구축하고, advance→pullback→resume 뒤에만 pyramid를 검토한다.

이는 현 PB01의 “확인 전 자동 진입 금지”를 즉시 폐기한다는 뜻이 아니다. **confirmed-only champion vs probe+confirmed challenger**로 비교한다. 좋은 가격 확보와 false-entry 증가 사이의 비용 후 frontier를 측정한다.

## 5. 핵심 신규 개념: Cross-Playbook Campaign Management

캠페인은 출생 전략을 영구 보존한다. 예를 들어 바닥 sweep/reclaim으로 PB03 LONG이 태어났다면 `birth_playbook=PB03`은 바뀌지 않는다. 이후 PB01 continuation, PB04 short rejection, PB02 breakout 같은 사건은 **supporting/opposing evidence**로 같은 캠페인에 추가한다.

```text
CAMPAIGN #281
birth = PB03 LONG
  → PB01 continuation event
  → PB04 SHORT opportunity fires
  → PB04 SHORT invalidates
  → PB02 bullish breakout accepts
  → PB01 pullback-resume
```

PB 이름을 계속 바꿔 과거 논지를 세탁하면 안 된다. 대신 `campaign_id / birth_thesis / event_id / source_playbook / event_direction / relation_to_inventory / outcome / invalidation_ref / consumed_at` 계보를 append-only로 저장한다.

같은 사건은 현재 재고에 따라 의미가 다르다. 예를 들어 `BULLISH_BREAKOUT_ACCEPTED`는 FLAT이면 LONG ENTER, LONG이면 HOLD/PYRAMID/TARGET_EXTEND 후보, SHORT이면 REDUCE/EXIT 후보가 된다. `BEARISH_REJECTION_CONFIRMED`는 반대로 해석된다. **signal→order 직결은 금지하고 event→inventory context→allowed actions로 변환한다.**

## 6. Opposing Playbook Event / Opposing Thesis Failure

롱 캠페인이 저항에 접근하면 SHORT opportunity가 생기는 것은 정상이다. 숏 후보 발생 자체는 기존 롱의 invalidation이 아니다. 다음 두 사건을 분리한다.

`OPPOSING_PLAYBOOK_EVENT`: 현재 inventory와 반대 방향 플레이북이 자기 계약대로 발화.

`OPPOSING_THESIS_FAILED`: 그 반대 플레이북이 자기 자신의 명시적 invalidation을 맞음. 예: resistance rejection으로 SHORT가 활성화됐지만 곧 resistance reclaim + acceptance가 발생.

연구할 핵심 sequence:

```text
resistance touch
→ bearish setup / rejection
→ bearish thesis invalidated
→ resistance reclaim
→ acceptance above
→ pullback
→ former resistance holds
→ resume
→ LONG PYRAMID candidate
```

## 7. Failed Opposition Alpha — 반드시 별도 검증

직관적으로는 “실제 매도 시도가 실패했다”가 단순한 저항 돌파보다 강한 continuation evidence일 수 있다. 그러나 이것을 사실로 전제하지 않는다. `Failed Opposition Alpha`라는 연구 가설로 등록한다.

LONG 캠페인을 최소 세 cohort로 나눈다: A=저항에서 short setup 없음, B=short setup 발생 후 성공, C=short setup 발생 후 invalidation+reclaim. 각 cohort 이후 동일 horizon의 forward return, MFE/MAE, breakout continuation, giveback, volume/flow, pyramid incremental PnL, 비용 후 campaign growth를 비교한다.

중요: PB01+PB02+PB04를 “3표 중 2표”처럼 합산하지 않는다. 같은 원자료 중복도 독립 증거로 세지 않는다. **사건 순서 자체** `rejection→failure→reclaim→accept→retest_hold`를 causal pattern으로 평가한다.

## 8. 저항 도달 후 포지션 관리

`TARGET_REACHED`는 자동 전량 익절이 아니라 재평가 사건이다. 후보는 `EXIT / PARTIAL / HOLD / TRAIL / TARGET_EXTEND`다. 판단은 기존 진입가에 대한 애착이 아니라 현재부터의 incremental payoff로 한다.

구조적으로는 `thesis invalidation`, `continuation weakening`, `exhaustion`을 분리한다. RSI 과매수나 거래량 감소 하나로 thesis invalidation을 만들지 않는다. 논지 무효화는 원 구조/acceptance/reclaim 실패 같은 플레이북 계약으로, weakening/exhaustion은 ADD 중단·부분회수·보호 강화 후보로 쓴다.

목표 위에서 continuation이 살아 있으면 다음 실제 저항까지 `TARGET_EXTEND`를 검토한다. 단, “추세가 좋아 보인다”가 아니라 structure advance, acceptance, volume/flow persistence, next resistance distance, execution cost, incremental payoff를 같은 시점 데이터로 계산한다.

## 9. Structural Profit Floor

`BE`보다 일반적인 개념으로 `STRUCTURAL_PROFIT_FLOOR`를 둔다. 예: 100 LONG → 108 최초 목표 → 106.5 pullback low 확정 → 108 reclaim/109 acceptance라면 새 보호 후보는 `106.5 - noise_buffer`다. 이후 새 HL이 확인될 때만 no-retreat 규칙으로 floor를 전진시킨다.

목표 상향과 보호 강화는 독립 효과다. target을 늘렸다는 이유로 stop을 임의로 넓히지 않는다. 새 보호가 비용 후 진짜 본전 이상인지, 단순 가격상 entry 이상인지도 구분한다. 추가 체결 후 평균단가가 바뀌므로 캠페인 전체 현재 반납 위험을 다시 계산한다.

## 10. Tactical Exit와 Thesis Termination을 분리

저항 108에서 이익을 실현했다고 bullish scenario까지 죽이면 안 된다. `POSITION_FLAT`과 `THESIS_DEAD`는 다른 상태다. 전량/부분 익절 뒤에도 상위 bullish scenario가 살아 있으면 `WATCH_CONTINUATION`을 유지할 수 있다.

예: 100→108에서 tactical exit 후 107.2 pullback→108.4 reclaim→109 acceptance가 나오면 새 `REENTRY` 후보를 만든다. 과거 100에 샀다는 사실은 109의 신규 기대값 판단에 사용하지 않는다. 단순 가격 추격은 금지하고 새 acceptance/retest/failed-opposition 같은 새 event_id가 필요하다.

이 설계는 “일찍 익절하면 이후 큰 추세를 영원히 놓침”과 “혹시 더 갈까 봐 모든 포지션을 끝까지 보유” 사이의 괴리를 줄인다.

## 11. Capital Velocity

목표는 한 거래의 사후 MFE를 최대화하는 것이 아니라 계좌 성장이다. 현재 포지션을 더 보유할 incremental value와 자본을 회수해 다른 opportunity에 배치할 value를 비교해야 한다.

따라서 attribution에 `capital_time`, `incremental_hold_return`, `realized_then_reentry_return`, `opportunity_cost_proxy`, `giveback`, `turnover_cost`를 추가 연구한다. 이것이 충분히 측정되기 전에는 “항상 러너 유지”나 “항상 빠른 익절” 어느 쪽도 주력 규칙으로 확정하지 않는다.

## 12. 뉴스/LLM은 보조 센서

가격 impulse·volume expansion·volatility jump 등 `UNEXPLAINED_IMPULSE_EVENT`가 발생하면 뉴스 collector가 최근 관련 원문을 수집하고 dedup/entity/topic match 후 LLM classifier를 호출할 수 있다. LLM은 materiality, affected asset, positive/negative/mixed, novelty, persistence 후보를 구조화한다.

LLM이 “호재”라고 했다는 이유만으로 target을 늘리지 않는다. `semantic event + actual price acceptance + structure persistence`가 승인된 EventPolicy 조건을 만족할 때만 management candidate에 영향을 준다. 호재인데 가격이 못 오르는 경우는 오히려 weakening/rejection evidence일 수 있다.

뉴스 없음/LLM timeout/schema failure이면 deterministic management가 그대로 계속되어야 한다. 실시간 매매 생존성이 LLM에 의존하면 실패다.

## 13. Claude 구현 계획 작성 시 권장 객체

이 이름을 그대로 강제하지는 않지만 의미는 보존한다.

```text
StructuralMapRevision       # TF별 구조/level snapshot
OpportunityCandidate       # LONG/SHORT 자리와 reachability
MarketEvent                # playbook이 해석한 사건
CampaignEvidenceEvent      # 열린 캠페인과 사건 관계
OpposingPlaybookEvent
OpposingThesisFailure
CampaignDecisionBundle     # 한 틱의 상충 없는 행동 묶음
StructuralProfitFloor
TacticalExitState
ReentryArm
```

`CampaignEvidenceEvent` 최소 필드 제안: `event_id, available_at, symbol, source_playbook_id/version, source_scenario_revision, direction, event_type, anchor_refs, evidence_refs, relation_to_inventory{supporting,opposing,neutral}, invalidation_ref, consumed_by_campaign_ids, data_quality`.

`CampaignDecisionBundle`은 `campaign_id, inventory_revision, scenario_revision, evidence_event_ids, allowed_actions, selected_action, rejected_actions_with_reason, risk_reapproval_required, protection_effect, exposure_effect, expiry`를 가진다.

중요한 불변식: birth thesis 불변, 과거 event 수정 금지, 같은 event 중복 소비 금지, opposing signal≠current thesis invalidation, tactical exit≠thesis death, target extension≠stop retreat, add 후 전체 위험 재승인, LLM output 단독 경제 효과 0.

## 14. 구현 시 기존 코드와 연결할 후보

현재 계획의 I03/I04/I05가 핵심 선행이다. I03은 실제 구조 anchor와 scenario revision, I04는 causal trigger/event state machine, I05는 PB01 구조 보호/management vertical path다. 이 문서의 기능을 별도 거대 subsystem으로 먼저 만들지 말고 이 세 작업의 계약을 확장하는 방식이 유력하다.

현 `position`의 HOLD/ADD/REDUCE/EXIT 계열과 `MarketEventStream/CampaignInterpreter` 개념을 연결하되, 기존 priority/no-retreat/effect exactly-once/risk approval을 우회하지 않는다. 신규 risk-increasing PYRAMID/REENTRY는 반드시 기존 risk 승인 경로를 통과한다.

PB02~05는 신규 주문 producer뿐 아니라 **open campaign evidence producer**로도 동작하도록 인터페이스를 일반화하는 방안을 검토한다. 단, detector 결과를 바로 position action으로 바꾸지 않고 MarketEvent를 사이에 둔다.

## 15. 필수 counterfactual 실험

- confirmed-only vs probe+confirmed: 좋은 가격 확보 이익이 false-entry/비용 증가를 넘는가.
- fixed TP vs TARGET_REACHED candidate comparison vs target-extension: 순수익뿐 아니라 giveback/capital-time/reentry까지 비교.
- fixed-R BE vs structural profit floor.
- no pyramid vs PB01 pullback-resume pyramid vs `failed opposition→breakout→retest` pyramid.
- resistance에서 immediate exit vs partial+watch vs tactical exit+reentry.
- opposing setup 없음 / opposing setup 성공 / opposing setup 실패 cohort.
- birth-playbook-only management vs cross-playbook evidence management.
- 동일 entry를 고정한 management-only 비교와 전체 portfolio policy 비교를 둘 다 수행.

모든 비교는 수수료·spread/slippage·funding·partial fill·잔여 재고·공유 자본을 포함하고 PIT replay로 실행한다. 결과를 본 구간은 새 holdout이 아니다.

## 16. 반드시 넣을 반례

1. 저항에서 숏이 실패했지만 바로 위 더 큰 저항에서 롱도 실패한다 — failed opposition을 무조건 pyramid로 해석하면 안 됨.
2. 숏 invalidation과 롱 breakout이 같은 OHLCV 봉 안에 있어 순서 불명 — `ORDER_AMBIGUOUS`.
3. 롱 tactical exit 직후 가격 급등 — 새 trigger 없이 FOMO reentry 금지.
4. target extension 직후 gap down — trailing trigger 가격=실제 체결가로 가정 금지.
5. long/short PB가 같은 원자료를 다른 이름으로 중복 해석 — 독립 evidence 수로 세지 않음.
6. 기존 롱이 수익 중이라도 pyramid 추가량이 커 새 평균가/현재 반납 위험이 악화 — 합산 risk deny 가능.
7. opposing short가 성공했지만 상위 1D bullish thesis는 생존 — local exit와 strategic thesis death 분리.
8. 뉴스는 강한 호재인데 가격이 저항을 못 넘음 — LLM positive가 price action을 덮지 못함.
9. 뉴스 API/LLM 완전 장애 — 기존 포지션 보호/exit 정상 동작.
10. tactical exit 후 reentry가 반복되어 turnover가 알파를 소모 — campaign lineage와 cost attribution으로 탐지.

## 17. Claude에게 요청할 통합 순서

먼저 이 문서를 `STRATEGY.md`의 STATE/PB-CORE/MGMT/RISK/EVID/OPS와 충돌 검사한다. 그 다음 기존 I03/I04/I05/I08/I09/I11/I14와 중복되는 부분은 새 ID를 만들지 말고 acceptance criteria를 확장한다. 정말 새로운 범위만 PLAN ID로 만든다.

그 뒤 코드 지도에서 실제 producer/consumer를 찾아 **최소 변경 vertical slice 하나**를 설계한다: PB03 또는 PB01 LONG birth → 저항 SHORT event → opposing failure → breakout/retest → pyramid candidate → risk reapproval → partial fill → structural profit floor → target extension/exit → attribution. 이 한 경로가 replay에서 끝까지 재현되기 전 PB 전체로 확장하지 않는다.

마지막으로 champion을 보존한 shadow challenger로 구현한다. 기존 paper-shadow 행동을 조용히 바꾸지 말고 policy version을 분리하고 동일 opportunity에 counterfactual decision을 기록한다.

## 18. 구현 완료의 의미

이 아이디어의 완료는 “반대 신호 실패 시 불타기” if문 하나가 아니다. 다음 질문에 모두 replay 가능한 답이 있어야 한다.

- 이 포지션은 어떤 birth thesis와 opportunity에서 태어났는가?
- 지금 상위/하위 구조와 LONG/SHORT opportunity는 무엇인가?
- 어떤 반대 플레이북이 언제 어떤 근거로 발화했는가?
- 그 반대 논지는 자기 계약상 왜 실패했는가?
- 그 실패가 기존 캠페인의 어떤 행동 후보를 추가했는가?
- 왜 HOLD가 아니라 PYRAMID/REDUCE/EXIT/TARGET_EXTEND가 선택됐는가?
- 새 행동 후 평균가·보호·현재 반납 위험·비용·마진은 얼마인가?
- 실제 부분체결/보호 재무장 뒤 상태는 무엇인가?
- counterfactual champion보다 이 관리가 실제 비용 후 무엇을 개선했는가?

이 답이 모두 immutable refs로 이어지면, 이 시스템은 단순 전략 봇이 아니라 **시장 구조와 서로 경쟁하는 전략들의 성공/실패를 실시간으로 해석하는 결정론적 campaign engine**이 된다.

---

### 대화에서 보존해야 할 핵심 문장

> 반대 전략이 발화했다는 것은 기존 포지션이 틀렸다는 뜻이 아니다. 반대 전략이 자기 논리대로 실제 성공하는지 실패하는지를 관측한다.

> 반대 전략의 실패는 기존 방향의 추가 증거가 될 수 있지만, 즉시 추가 주문이 아니라 reclaim/acceptance/retest/resume과 합산 위험 재승인을 거치는 연구 가능한 사건이다.

> 포지션을 익절해서 닫는 것과 시장 논지가 죽는 것은 다르다. 논지가 살아 있으면 새 사건에서 다시 탈 수 있다.

> 전략은 신규 진입기만이 아니다. 이미 열린 캠페인에 supporting/opposing evidence를 공급하는 센서이기도 하다.
