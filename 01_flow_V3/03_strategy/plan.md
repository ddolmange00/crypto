---
type: implementation_plan
status: active
updated: 2026-07-16
component: 03_strategy
tags: [crypto, flow_v3, strategy, detector, confluence]
authority: detailed implementation plan
---

# 03_strategy 세부 구현계획

> Goal: `Goal.md`
> Research: `research.md`
> 구현 위치: `00_auto_trade/src/auto_trade/strategy/`
> 입력: `SymbolSnapshot + LevelBook`
> 출력: `StrategyOpinion[]` (`CANDIDATE|ABSTAIN`)

## 1. 완료 정의

- 33개 전략 inventory가 실제 roster와 일치하고 각 전략에 고유 Blueprint ID가 있다.
- strategy↔blueprint 전단사 검사가 startup에서 실행되며 unknown은 fail-closed다.
- detector는 `SignalDetection`만 만들고 주문·수량·최종 entry/SL/TP를 만들지 않는다.
- confluence는 6개 직교 group별 연속 상한과 상관 감쇠를 사용하며 보편 hard K-of-N이 없다.
- 필수 evidence 결측·상충·stale이면 명시적 `ABSTAIN`이다.
- strategy state가 유일한 inclusion ON/OFF 권위다.
- 숫자 parameter는 시작 시 typed config로 주입되고 detector 내부에서 env를 읽지 않는다.
- 파일럿 전략 3개가 서로 다른 Blueprint에 연결되어 replay 테스트를 통과한다.
- 04가 opinion의 Blueprint ID를 사용하고 다른 builder로 우회하지 않는다.

## 2. 생산 파일

```text
00_auto_trade/src/auto_trade/strategy/
  __init__.py
  models.py              # Side, EvidenceGroup, Detection, Opinion
  spec.py                # StrategySpec, parameter schema
  registry.py            # inclusion SSOT, blueprint bijection audit
  detector.py            # Protocol, context, result validation
  confluence.py          # group cap, effective breadth, grade summary
  evaluator.py           # all active strategies -> opinions
  families/
    trend_pullback.py
    breakout_retest.py
    sweep_reversal.py
    ...                  # 순차 하베스트
```

Blueprint의 구현은 `auto_trade.scenario.blueprints`가 소유한다. 03에는 ID와 입력 hint만 둔다.

## 3. 구현 슬라이스

### S1. 모델과 금지 필드

1. RED: NaN strength/reliability, 잘못된 시간, 빈 ID, 만료<관측, detection strategy 불일치 거부.
2. RED: `entry_price`, `stop_loss`, `take_profit`, `qty`, `leverage`, `order_type`를 Opinion schema가 허용하지 않음을 확인.
3. GREEN: frozen dataclass/enum과 immutable tuple/mapping.
4. `ABSTAIN`은 disqualifier 또는 명시 reason을 반드시 가진다.
5. `CANDIDATE`는 blueprint ID, side, 최소 한 detection을 반드시 가진다.

### S2. StrategySpec과 registry

1. `StrategySpec(strategy_id, detector_ids, blueprint_id, required_evidence, state, params)`.
2. strategy ID, detector ID, blueprint ID uniqueness.
3. ACTIVE strategy 전부에 Blueprint가 있고 Blueprint도 정확히 한 owner를 갖는 전단사.
4. unknown lookup, 빈 detector set, 미등록 detector, 중복 Blueprint는 startup error.
5. registry snapshot에 revision/config fingerprint를 둔다.

### S3. inclusion/env 정리

1. env 허용: strategy state를 표현하는 단일 roster 입력 방식.
2. env 허용: detector 숫자 threshold/window/tolerance.
3. env 금지: pipeline mode, old/new builder, bypass, fallback, direct order, alternate scenario.
4. env 파싱은 00 startup에서 한 번만 수행하고 typed config를 주입한다.
5. invalid value는 조용한 default가 아니라 startup validation error.

### S4. detector protocol

```python
class Detector(Protocol):
    detector_id: str
    strategy_id: str
    evidence_group: EvidenceGroup
    def evaluate(self, context: DetectionContext) -> SignalDetection | None: ...
```

- context는 snapshot, level book, strategy config, evaluation time만 가진다.
- network, global env, broker, risk, execution, manager 접근 금지.
- 반환 None은 정상 무발화, 예외는 detector failure로 별도 기록한다.
- broad exception을 evaluator에서 삼키지 않고 strategy abstain + telemetry로 변환한다.

### S5. confluence와 abstention

1. detection을 evidence group별로 나눈다.
2. 동일 group은 reliability-adjusted max와 disagreement penalty로 하나의 score를 만든다.
3. effective breadth는 nonzero group 수와 group correlation prior로 연속 계산한다.
4. 전략별 required evidence를 만족하지 않으면 `ABSTAIN`.
5. long/short 동시 강발화, stale frame, incompatible regime/overlay도 `ABSTAIN`.
6. 단일 detection이라는 이유만으로 거부하지 않는다.
7. grade bucket은 configurable display boundary이며 size 권한이 없다. **차단 권한도 없다(구조확정 5)** — ABSTAIN의 정당 사유 = 구조적 결격(required evidence 부재/상충·stale·양방향 강발화)뿐, strength/confluence 점수-임계로 CANDIDATE를 죽이는 후단 필터 금지(탐지기의 정의적 발화 조건은 허용).

### S6. 파일럿 전략 3개

1. `A_pullback_swing`: trend structure + pullback acceptance, Blueprint `A_PULLBACK_SWING_V1`.
2. `B_breakout_day`: level pressure + expansion/retest evidence, Blueprint `B_BREAKOUT_DAY_V1`.
3. `S_sweep_reversal_swing`: sweep + reclaim/invalidation evidence, Blueprint `S_SWEEP_REVERSAL_SWING_V1`.

각 파일럿은 기존 engine 전체를 그대로 복사하지 않고, 01/02 typed facts만 소비하는 순수 detector로 쪼갠다. 최종 가격은 04가 만든다.

### S7-0. 엔진 분배 규칙 (observe / strategy — 대표님 2026-07-16 "전략이 곧 무기")

> **★ A1 실측 정정 (2026-07-16, researcher + lead 실코드 CONFIRMED):** 57 legacy 엔진 **전부가 strategy_detector**(모두 `evaluate()→Optional[TradeSignal]`에 side 포함), **순수 observe_fact 엔진 = 0.** 이유 = "값"(funding·OI·LSR·CVD 등)은 이미 **observe 층이 생산**(`observe/models.py:184 SymbolSnapshot.fields`)하고, 엔진은 그 값을 읽어 방향을 판정하는 **소비자**. 판정 계약도 존재(`strategy/models.py SignalDetection` = side+evidence_group+strength/reliability, **entry/SL/TP 없음**). → **이분 축을 "엔진 통째 이전"으로 오해 금지.** 유의미 축 = 엔진이 **내부에서 raw fact를 fetch/compute하는가**(→ observe로 상대 이전 필요 = **split**). 상세 인벤토리 = `03_strategy/research.md §엔진 분배 A1`.
> **분배 실제 형태**: ①**split 9엔진**(GEXReversal·MaxPainPin·SpotPerpCVD·Tier1{OBI,Funding,Liq}·LiquidityGap + AlBrooks2ndEntry/RangeBundle 별도) = raw fetch를 observe 생산자로 이전 후 순수 detector화. ②**나머지 48엔진** = 관측 생산자 이미 존재 → **좌표(entry/SL/TP)만 04로 분리**하면 순수 detector(=하베스트 대량 경로). ③manifest 축 = `layer_target`(전부 STRATEGY_DETECTOR) + `observe_producer_gap`(split만 non-empty), startup fail-closed.


> **SSOT.** 57 엔진을 각자 발주하게 두지 않고 **부품으로 해체해 두 층에 분배**해 깔끔히 정리한다. 무기의 단위는 엔진이 아니라 **전략**(탐지기 조합 번들). (01_observe/plan §1.1이 이 절을 참조.)

**분류 축 (기존 pure/coordinate/execution/data-missing/duplicate 위에 얹는 축):**
- **observe-fact → `01_observe`**: 방향 주장이 **없는** 순수 관측/파생 사실. funding·OI·LSR·CVD 값·RSI·ATR·VWAP·거래량·max-pain·지수 상관 등. 시점·출처·품질만 있고 "롱/숏" 판정 없음.
- **strategy-detector → `03_strategy`**: observe-fact를 조합해 **방향 + 등급**을 내는 탐지기. bull flag·wyckoff spring·FVG reclaim·CVD **다이버전스**·breakout retest 등.
- **★경계선 규칙 (급소)**: 같은 소스라도 **"값" = observe / "판정" = strategy**. 예) CVD 시계열 값 = observe-fact, "CVD bearish divergence" 판정 = strategy-detector · RSI 값 = observe, "RSI 과매도 반전" = detector. **방향 주장이 붙는 순간 strategy다.** → detector는 observe-fact를 **입력으로 읽을 뿐** 자기 안에서 raw fetch/재계산하지 않는다(아래 item 7과 정합).

**전략 = 무기 (플러그인 단위):**
- 무기 1개 = detector 조합 번들 + regime 조건 + 정책. registry 폴더에 넣으면 자연 발화, `state=ACTIVE/DISABLED`로 on/off (env = 전략층만).
- 개별 detector·엔진은 무기가 아니다 — 발주권 없음, 여러 전략이 공유하는 부품.

**착지 (구현 = 대표님 승인 후):**
- [ ] `migration_manifest.py`에 `layer_target ∈ {observe_fact, strategy_detector}` 축 추가 — 57 엔진 각각 판정, startup fail-closed.
- [ ] observe-fact 판정 엔진 = `01_observe` producer로 이관(값만, 방향 판정 제거).
- [ ] strategy-detector = `03_strategy` detector로, 판정 로직만 남기고 raw fetch는 observe 입력으로 대체.
- [ ] 분배 후 detector 내부 network/fetch/mutable singleton 부재 검증(아래 item 7 완결).

### S7. 전체 roster 하베스트

1. [x] 기존 33 StrategySpec과 implemented/live engine class 57개를 자동 inventory한다.
2. [x] 각 engine을 `pure`, `coordinate-coupled`, `execution-coupled`, `data-missing`, `duplicate`로 분류한다.
   전수 판정상 as-is pure는 0개이며 모두 semantic rewrite 대상이다.
3. [x] 33 strategy/57 engine explicit disposition manifest를 코드로 만들고 신규·누락·중복·다중 owner를
   startup/test에서 fail-closed한다. `R_research` catchall은 parity로 인정하지 않는다.
4. [x] detector별 required field/type/source/max-age/gap policy와 supported side를 typed contract로 확장한다.
5. [x] strategy-owned micro-anchor의 ID/kind/band/provenance/as-of/frame/owner 계약과 `one_of` alternative /
   `all_of` mandatory anchor 계약을 04와 공동 구현한다.
6. [ ] coordinate-coupled engine은 predicate/evidence만 재작성하고 모든 entry/SL/TP/own-level을 04로 분리한다.
7. [ ] state/event/network 결합은 01의 immutable causal fact로 옮기고 detector 내부 fetch/mutable singleton을
   제거한다.
8. [ ] duplicate detector는 공통 primitive로 합치되 strategy-owned detector ID와 correlation group을 유지한다.
9. [ ] strategy별 detector+Blueprint+replay fixture가 준비된 원자 단위로만 ACTIVE registry에 추가한다.
10. [ ] catchall `R_research`는 삭제하고 남는 research engine은 명시 owner 전략으로 승격하거나 기각한다.
11. [x] 첫 원자 이관 `L1_fvg_reclaim_day`: causal closed-bar FVG detector, typed micro-anchor, exact
    `L1_FVG_RECLAIM_DAY_V1`, long/short geometry 및 replay 반례를 구현하고 `FVGSignal=REWRITTEN`으로 기록한다.
12. [x] `L3_trendline_bounce_day`: trigger-excluded constrained log fit, right-confirmed pivots, dynamic
    `TrendlineGeometry`, bounded touch/deep-penetration reject, long/short bounce evidence와 exact
    projected-retest Blueprint, full-config anchor fingerprint, fit-horizon/bounce timestamp provenance와
    envelope/pivot golden-vector tests를 구현하고
    `TrendlineBounce=REWRITTEN`으로 기록한다.
13. [x] `L2_naked_poc_magnet_scalp`: 02 UTC-daily `NakedPocFact`가 완성된 뒤 nearest eligible untouched
    POC + M15 closed reversal만 pure evidence로 산출한다. exact POC band/profile identity, reversal body,
    reversal extreme을 typed micro-anchor로 전달하고
    rolling 36/12 surrogate, env toggle, detector SL/TP를 금지한다. NPOC fact의 다일 수명과 M15 setup의
    15분 TTL을 분리하며, 만료 setup 재사용 없이 새 폐쇄 반전봉에서만 재탐지한다.
14. [x] `L4_scalp3m_mr_scalp`: 15m fallback과 detector-owned ATR/RR 좌표를 폐기하고 native closed M3만
    요구한다. trigger-excluded BB envelope, RSI extreme, bounded rejection wick, prior ATR shock cap을 pure
    evidence로 만들고 `BOLLINGER_ENVELOPE/REJECTION_BODY/PRIOR_STOP` anchor를 exact S7 Blueprint에 넘긴다.
    RANGE + no-risk-overlay, 6분 TTL, long/short mirror, trigger-envelope 독립, directional band-walk veto,
    full-config identity, exact 05 watcher registry와 source 이후 leg2 reclaim, cost-edge pending을 테스트한다.
15. [x] `BM1_momentum_burst_scalp`: legacy forming-bar/env resolver/confluence/ATR-RR 좌표를 폐기한다.
    closed H1 trend + closed M15 strict momentum을 `TREND_MOMENTUM`, trigger-excluded median RVOL `[2,5]`를
    `VOLUME_FLOW`로 분리하고, controlled expansion shape와 네 causal anchor를 exact S6 Blueprint에 넘긴다.
    모든 overlay abstain, 30분 non-sliding TTL, long/short mirror, config/price identity, climax/counter-wick/
    low-flow 반례, exact 05 new-bar reclaim을 구현했으며 독립 검수와 보완 후 완료한다.

### S8. 04 handoff

1. opinion의 `blueprint_id`를 04 registry에서 exact lookup한다.
2. 다른 allowed builder fallback은 없다.
3. 04가 geometry를 못 만들면 `ScenarioRejection`, 다른 시나리오로 우회하지 않는다.
4. 완성 Scenario 뒤 EdgeEstimate/Arbiter가 실행되며 03 grade는 size 입력으로 직접 사용하지 않는다.

## 4. 기존 파일별 수정·삭제 계획

| 기존 파일 | 조치 | 선행 조건 |
|---|---|---|
| `trade/strategy/strategies.py` | roster inventory 추출 후 V3 registry로 교체 | S2/S7 parity |
| `trade/strategy/families/*/roster.py` | StrategySpec 데이터로 흡수, 중복 SSOT 삭제 | 33개 parity test |
| `trade/strategy/engines/base.py` | V3 Detector Protocol로 대체 | S4 |
| `trade/strategy/engines/*` | 파일별 분류 후 pure logic 이식, 좌표·env·order 제거 | S6/S7 replay |
| `trade/strategy/scenario/strategy_builder_map.py` | 삭제하고 blueprint 전단사 registry로 교체 | 04 blueprint 구현 |
| `trade/strategy/entry_system/scenario_generator.py` | 삭제. 좌표 복사 금지 | 04 geometry wiring |
| `trade/strategy/entry_system/*` | 소비부 0 확인 후 삭제 | `bot_app/scan_helpers.py` 전환 |
| `trade/strategy/scenario/pipeline.py` | materialize/fire/execute 분해 후 삭제 | 04/05/07 완료 |
| `trade/infra/ops/crypto_entry_plugins.py` | inclusion 권한 제거 후 삭제 | S3 registry wiring |
| `bot_app/scan.py`, `scan_helpers.py` | V3 evaluator 호출로 치환 | 00 assembly |
| engine별 `*_ENABLED` | strategy state 또는 숫자 config로 정규화 | env inventory test |

기존 파일은 V3 소비가 실제로 연결되고 legacy 참조가 0이 된 뒤 삭제한다. env OFF로 구 시스템으로 돌아가는 dual path는 만들지 않는다.

## 5. 테스트 매트릭스

- strategy↔blueprint bijection property와 unknown hard failure.
- Opinion/Detection finite/time/identity invariants와 forbidden execution fields.
- 동일 group 5개 탐지가 5배 점수가 되지 않고, 서로 다른 group은 breadth를 늘림.
- 하나의 검증된 핵심 detector가 spec을 만족하면 candidate 가능.
- 필수 group 결측, long/short conflict, stale detection은 abstain.
- detector 순서를 섞어도 opinion 동일.
- disabled strategy output 없음, 다른 strategy output byte-identical.
- detector가 `trade/execute`, broker, risk, manage를 import하지 않음.
- 04 exact Blueprint lookup만 허용.

## 6. 검증 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/strategy
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/observe tests/auto_trade/levels tests/auto_trade/strategy
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "broker|executor|submit|stop_loss|take_profit|entry_price|os.getenv" 00_auto_trade/src/auto_trade/strategy
```

## 7. 진행 체크리스트

- [x] Goal/레거시/소비부 감사
- [x] hard K-of-N 및 grade-size 모순 수정
- [x] external research와 채택/기각 분리
- [x] 기존 파일 처분표
- [x] S1 모델 RED/GREEN
- [x] S2 registry/bijection
- [ ] S3 inclusion config
- [x] S4 detector protocol
- [x] S5 confluence/abstention
- [x] S6 파일럿 3개 (6개 실제 closed-bar detector, long/short mirror, stale/regime/health fail-close,
  wrong-level/chase/volume/reclaim/parameter 반례 fixture와 exact detector registry 구현)
- [~] S7 33개 roster 하베스트 (33 strategy/57 engine 전수 inventory·분류, explicit disposition manifest,
  typed field/candle requirement, parameter-bound lookback, causal micro-anchor와 alternative anchor 기반 계약,
  L1 FVG, L3 trendline, L2 naked POC, L4 native 3m MR, BM1 controlled momentum impulse 완료;
  remaining 25 strategy disposition과 detector/Blueprint rewrite 미완료)
- [~] S8 04 exact handoff (StrategyEvaluator→typed StrategyOpinion, 3개 blueprint registry,
  세 Blueprint의 exact opinion `Level.id` 소비, unknown/ambiguous fail-close, breakout 방향별 실제 돌파
  검증과 미돌파 long/short typed reject 구현; production scan composition 잔여)
- [ ] legacy 참조 0 및 삭제

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소**(소비자 게이트는 정교하나 생산자·계약 강제가 빠진 공통 패턴).

- [ ] **S2 confluence 독립성 결함 + 소비자 부재** (`strategy/confluence.py:37,42-54,223-225`) — noisy-OR가 그룹 완전독립 가정(4그룹 0.5→grade S), `_breadth`(effective-N)를 계산만 하고 할인 미적용. confluence_score/grade를 **어떤 소비자도 안 읽음**(dead layer). → ρ̂-shrinkage 할인 적용(`project_engine_corr_map_b6` 자산 재사용) or 소비자 없으면 삭제(via-negativa). (quant S2-8)
- [ ] **S2 EMA warm-up 0 → 재현성 결함** (`strategy/families/common.py:83-90`, `trend_pullback.py:121`) — 50봉=EMA50이 SMA50, 200봉=수렴 → 동일 시장 strength 0.872 vs 0.779, side flip 가능. 백테↔라이브 skew. → 고정 lookback 절단 + minimum≈3~5×period. (quant S2-7)
- [ ] **S3 magic constants 근거 없음** (`trend_pullback.py:62,74,133,140`, `confluence.py:24-31` grade cutoffs) — 0.55/0.45/0.78/등급컷 리터럴, 0-A 위반. → 값 임의생성 금지, 조사+shrinkage로 확정. (quant S3-2)

## 3-part 설계 반영 (2026-07-17 — weapons 재배치+로스터 하베스트, lead 실코드 재검증)

> 핵심 판정: organ(models·detector·spec클래스·registry·evaluator·requirements·primitives)=유지, **전략 4부품(spec/detector/blueprint/trigger-evaluator)이 4개 디렉터리에 스미어링** — 죽은 blueprint 5/8 표(lead 초기 검증과 완전 일치)로 재실증. **★lead 채택 3건:** ①`declared_trigger_keys` 정적 선언(콜로케이션만으론 R1이 런타임 KeyError로 남음 — 정적 선언+boot 검사로 **boot error 승격**) ②confluence dead 필드 **삭제**(via-negativa — confluence_score/grade/breadth 소비자 현재 0 + 미래 0(06=calibration_band·09=numeric prior 확정) 실증. group_scores·disposition은 유지) ③latent S2 2건 분리(AnchorKind 닫힌 enum → 열린 kind+소유검증 / TrendlineGeometry(L3 전용)가 organ 상주 → weapon 이동).

### S9. weapons/ 콜로케이션 재배치 (R1 원천 봉쇄 — 구조확정 1)
1. [ ] organ 확정 + `families/common.py`→`strategy/primitives.py` 개명. `_single_leg`/`_opinion_anchor`→`scenario/geometry_primitives/`(organ).
2. [ ] `WeaponManifest`(spec+detectors+blueprint+trigger_evaluators+**invalidation_evaluators**) + **boot 불변식 8**: ①spec.strategy_id=blueprint.owner ②spec.blueprint_id 전단사 ③detector 전단사 ④sides 포함 ⑤**declared_trigger_keys ⊆ evaluators.keys()** ⑥anchor 생산가능 ⑦weapon↔weapon import 금지(lint) **⑧declared_invalidation_rules ⊆ invalidation_registry**(05 3-part 발견 — watcher._INVALIDATION_EVALUATORS가 trigger와 대칭인 2번째 하드코딩 레지스트리, 이것 없으면 R1 절반 봉합).
3. [ ] `ScenarioBlueprint.declared_trigger_keys` 정적 선언 + materialize에서 emit⊆declared assert.
4. [ ] 8 활성 전략 4부품 → `weapons/<id>/{manifest,detectors,blueprint,evaluators}.py` 이동(families 8·blueprints 8·trigger+invalidation evaluator — 불변식 ⑧ 발견으로 trigger.py→evaluators.py 개칭, 2026-07-17 R1b-1 판정).
5. [ ] app discovery: `weapons/*/manifest.py`의 `WEAPON` 심볼 스캔→조립→완전성 boot fail-closed. defaults 3종(strategy/scenario/trigger) 해체.
6. [ ] latent 분리: AnchorKind 개방화(S2-a — weapon 추가가 organ 수정 강제하는 구조 해소) · TrendlineGeometry→weapons/L3(S2-b, organ MicroAnchor는 불투명 geometry_payload).
7. [ ] confluence dead 삭제: confluence_score·evidence_breadth_eff·grade·OpinionGrade + _confluence/_grade/_breadth. group_scores(09 attribution 재료 후보)·disposition 유지. 재도입 조건 = 09가 그룹 증거 소비 확정 시 **09 소유 ρ̂-shrinkage로**.
8. [ ] 검증: 죽은 blueprint 0 회귀(boot가 5/8 死 재현 차단) · pytest strategy+scenario+entry · import-lint 0.

### S10. 로스터 24 하베스트 웨이브 (원자 단위 — detector+blueprint+trigger+replay fixture 완비 전 ACTIVE 금지)
1. [ ] manifest 축: `layer_target`+`observe_producer_gap` + `assert_cutover_ready(available_observe_fields)` — gap 미해소 REWRITTEN 승격 금지(S7 item-7 machine-check).
2. [ ] **H1 차트기하**(C1_topping·C2_bear_cont): pattern primitive(pivot·neckline·apex) organ 추출 — 13 차트패턴 공유. gap ∅.
3. [ ] **H2 필드 fade**(RF1·RF3·RF4·RF6): z-score/band-reversion primitive. snapshot 필드만 = 빠른 대량. gap ∅.
4. [ ] **H3 MTF 모멘텀**(A5·A6·BM3·BM7·BM2): 기존 primitive 재사용, 좌표만 04 분리. gap ∅.
5. [ ] **H4 split-gated**(RF2·RF5·BM4·BM5·BM6·R_gex·Z_counter·S_sweep_scalp): **01 O7 생산자 배선 확인 후에만 착수**.
6. [ ] 특수(A2 CVD div·A3 elliott WAVE anchor·A4/R_range 합성 detector 계약·SW1 execution-state).
7. [ ] R_research catchall 삭제 + TrendInitiation owner 승격/기각.

### 미확인
weapons/ 물리 경로 = 00_app 조립 규약과 교차확정(Wave 4). 다분기 blueprint의 declared set 확장 규약 = 24 하베스트 중 출현 시 재검. 09 group_scores 소비 여부 = 09 attribution 설계 확정 시 재판정.
