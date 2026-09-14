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
> 구현 위치: `00_auto_trade/src/auto_trade/strategies/`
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
00_auto_trade/src/auto_trade/strategies/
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

Blueprint의 구현은 `auto_trade.setup.blueprints`가 소유한다. 03에는 ID와 입력 hint만 둔다.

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
9. [x] strategy별 detector+Blueprint+replay fixture가 준비된 원자 단위로만 ACTIVE registry에 추가한다.
   ✅실물감사 2026-08-01: boot 불변식 8종이 기계강제(`strategy/manifest.py:199-317`·`app/composition.py:171`), 19/19 ACTIVE 전부 4부품+테스트 보유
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
    **→ ✅ 2026-07-18 ACTIVE 승격 완료(슬라이스 25)**: evaluator 2종 배선(trigger=mark_inside_band 재사용·invalidation=`closed_break_or_poc_pretouch`) + 선터치 3구간 분담 불변식(fact≤untouched_through·detector (untouched_through,탐지]·evaluator >created_at — 2렌즈 수렴 S1 봉합). 로스터 17 ACTIVE·DISABLED 0. 결과=`session_20260718_stage2_slice25_l2_activate.md`.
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
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/strategies
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/market_data tests/auto_trade/structure tests/auto_trade/strategies
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "broker|executor|submit|stop_loss|take_profit|entry_price|os.getenv" 00_auto_trade/src/auto_trade/strategies
```

## 7. 진행 체크리스트

- [x] Goal/레거시/소비부 감사
- [x] hard K-of-N 및 grade-size 모순 수정
- [x] external research와 채택/기각 분리
- [x] 기존 파일 처분표
- [x] S1 모델 RED/GREEN
- [x] S2 registry/bijection
- [x] S3 inclusion config — ✅실물감사 2026-08-01: typed 주입 `infra/config.py:398 strategy_ids`+검증, 미발견 id boot 실패(`app/boot.py:182-189`), detector env 금지 arch test
- [x] S4 detector protocol
- [x] S5 confluence/abstention
- [x] S6 파일럿 3개 (6개 실제 closed-bar detector, long/short mirror, stale/regime/health fail-close,
  wrong-level/chase/volume/reclaim/parameter 반례 fixture와 exact detector registry 구현)
- [~] S7 33개 roster 하베스트 — **2026-08-01 실물감사 정정: 현재 19 ACTIVE**(A/B/S·L1~L4·BM1~BM3·C1·C2·RF1/3/4/6·A5·A6·R_gex),
  "remaining 25"는 stale → 실제 미착지 14(H4 7종 + 특수 4종 + BM7 보류 + R_research 처분 + TrendInitiation).
  ✅manifest 실물 동기화 완료(2026-08-01): 착지 10전략 MIGRATED + 14엔진 REWRITTEN(파일럿 3종·GEXReversal은 문서화된 사유로 유지)
- [x] S8 04 exact handoff — 잔여로 적힌 production scan composition 실배선 완료
  (`app/scan.py:482` evaluator→`:829` materialize, per-weapon 격리 `:801` + `test_scan.py`, 실물감사 2026-08-01)
- [x] legacy 참조 0 및 삭제 — ✅실물감사 2026-08-01: `grep 'from trade\.|bot_app'` src 0건(V2 purge `5dbc104`)

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소**(소비자 게이트는 정교하나 생산자·계약 강제가 빠진 공통 패턴).

- [x] **S2 confluence 독립성 결함 + 소비자 부재** — ✅해소(via-negativa 삭제, S9-7): noisy-OR/breadth/grade 전량 삭제(`confluence.py:24-29`=그룹내 max만), group_scores 소비자 실재(`ladder.py:186-193`·`scan_disposition.py:358`·`scan.py:1116`). 실물감사 2026-08-01 확인 (quant S2-8)
- [x] **S2 EMA warm-up 0 → 재현성 결함** — ✅봉합(2026-08-01, 클래스 전수): organ `primitives.ema()` = **3×period 고정창 절단**(공급량 무관 결정론 + 미달 raise, `ema_lookback()` 헬퍼) + 소비 7무기 전수 이관(A_pullback·A5·A6·BM2·BM3·RF1·RF4 — detectors 창 확장+manifest CandleRequirement 상향+fixture, coder 4팀 병렬·assert 약화 0) + 결정론 회귀 테스트(`test_indicators.py::test_strategy_primitives_ema_is_window_depth_independent`). fetch limit 변화 = H4 55→155뿐(H1은 O5 하한 264에 흡수). (quant S2-7)
- [x] **S2 재귀지표 warm-up 클래스 전수 봉합(2026-08-09)** — `wilder_atr` 한두 호출만이 아니라 RSI·ATR·ADX·Supertrend 전 무기를 전수했다. 패턴 geometry suffix는 유지하고 recursive organ만 **10×period 고정 warm-up suffix**를 소비한다. 기본 period14는 140 closed bars, trigger-excluded는 141; Supertrend10은 100이다. BM3 detector 자체는101이면 되지만 scenario birth ATR14 때문에 M5=140을 선언한다. raw map=`1m 8 / 3m 146 / 5m 145 / 15m 146 / 1h 269 / 4h 155`(+5는 forming/watermark 여유). mutable period 29개는 TF requirement에 명시되고 fetch와 execution gate가 같은 `effective_candle_bars()`를 사용한다. manage M3 floor/suffix는 weapon roster 밖으로 분리하고 140봉 미만 응답은 fail-closed하며, LevelBook은 별도 구조 suffix를 고정해 indicator 이력이 VPVR·swing·round geometry를 바꾸지 않는다. cascade·scenario·entry ATR과 replay run identity도 같은 계약에 묶었다. 10×는 출력오차 보장이 아닌 보수적 수렴·재현성 정책이다. [검증 증거](../../pipeline/results/session_20260809_recursive_indicator_warmup.md)
- [ ] **S3 magic constants 근거 없음** — **잔존 확인(2026-08-01 실물감사, 경로 이동)**: `weapons/A_pullback_swing/detectors.py:74,88`(0.55/0.45)·`:150`·`:157`(reliability=0.78) 리터럴 그대로. grade cutoffs는 필드 삭제로 소멸. (quant S3-2)

## 3-part 설계 반영 (2026-07-17 — weapons 재배치+로스터 하베스트, lead 실코드 재검증)

> 핵심 판정: organ(models·detector·spec클래스·registry·evaluator·requirements·primitives)=유지, **전략 4부품(spec/detector/blueprint/trigger-evaluator)이 4개 디렉터리에 스미어링** — 죽은 blueprint 5/8 표(lead 초기 검증과 완전 일치)로 재실증. **★lead 채택 3건:** ①`declared_trigger_keys` 정적 선언(콜로케이션만으론 R1이 런타임 KeyError로 남음 — 정적 선언+boot 검사로 **boot error 승격**) ②confluence dead 필드 **삭제**(via-negativa — confluence_score/grade/breadth 소비자 현재 0 + 미래 0(06=calibration_band·09=numeric prior 확정) 실증. group_scores·disposition은 유지) ③latent S2 2건 분리(AnchorKind 닫힌 enum → 열린 kind+소유검증 / TrendlineGeometry(L3 전용)가 organ 상주 → weapon 이동).

### S9. weapons/ 콜로케이션 재배치 (R1 원천 봉쇄 — 구조확정 1)
1. [x] (07-17 R1b-1) organ 확정 + `families/common.py`→`strategy/primitives.py` 개명. `_single_leg`/`_opinion_anchor`→`scenario/geometry_primitives/`(organ).
2. [x] (07-17 R1a d863b17) `WeaponManifest`(spec+detectors+blueprint+trigger_evaluators+**invalidation_evaluators**) + **boot 불변식 8**: ①spec.strategy_id=blueprint.owner ②spec.blueprint_id 전단사 ③detector 전단사 ④sides 포함 ⑤**declared_trigger_keys ⊆ evaluators.keys()** ⑥anchor 생산가능 ⑦weapon↔weapon import 금지(lint) **⑧declared_invalidation_rules ⊆ invalidation_registry**(05 3-part 발견 — watcher._INVALIDATION_EVALUATORS가 trigger와 대칭인 2번째 하드코딩 레지스트리, 이것 없으면 R1 절반 봉합).
3. [x] (07-17 R1a) `ScenarioBlueprint.declared_trigger_keys` 정적 선언 + materialize에서 emit⊆declared assert.
4. [x] (07-17 R1b-1 d4dcf9b — 이관 무손실 8/8 삼중확정) 8 활성 전략 4부품 → `weapons/<id>/{manifest,detectors,blueprint,evaluators}.py` 이동(families 8·blueprints 8·trigger+invalidation evaluator — 불변식 ⑧ 발견으로 trigger.py→evaluators.py 개칭, 2026-07-17 R1b-1 판정).
5. [x] (07-17 R1b-1 — 부분누락 fail-closed 보완 포함) app discovery: `weapons/*/manifest.py`의 `WEAPON` 심볼 스캔→조립→완전성 boot fail-closed. defaults 3종(strategy/scenario/trigger) 해체.
6. [x] (07-18 슬라이스16 5292cc9 — PatternGeometry opaque payload) latent 분리: AnchorKind 개방화(S2-a — weapon 추가가 organ 수정 강제하는 구조 해소) · TrendlineGeometry→weapons/L3(S2-b, organ MicroAnchor는 불투명 geometry_payload).
7. [x] (07-17 R1b-1) confluence dead 삭제: confluence_score·evidence_breadth_eff·grade·OpinionGrade + _confluence/_grade/_breadth. group_scores(09 attribution 재료 후보)·disposition 유지. 재도입 조건 = 09가 그룹 증거 소비 확정 시 **09 소유 ρ̂-shrinkage로**.
8. [x] (07-17~18 — validate_arsenal 9 ACTIVE·import-lint 0·pytest 685) 검증: 죽은 blueprint 0 회귀(boot가 5/8 死 재현 차단) · pytest strategy+scenario+entry · import-lint 0.

### S10. 로스터 24 하베스트 웨이브 (원자 단위 — detector+blueprint+trigger+replay fixture 완비 전 ACTIVE 금지)
1. [ ] manifest 축: `layer_target`+`observe_producer_gap` + `assert_cutover_ready(available_observe_fields)` — gap 미해소 REWRITTEN 승격 금지(S7 item-7 machine-check).
2. [x] **H1 차트기하**(C1_topping·C2_bear_cont): pattern primitive(pivot·neckline·apex) organ 추출 — 13 차트패턴 공유. gap ∅.
   ✅실물감사 2026-08-01: 두 무기 ACTIVE + `strategy/pattern_primitives.py` organ + 각 테스트 (PLAN.md 슬라이스16 `5292cc9`와 일치 — 본 문서만 미갱신이었음)
3. [x] **H2 필드 fade**(RF1·RF3·RF4·RF6): z-score/band-reversion primitive. ✅실물감사 2026-08-01: 4종 전부 ACTIVE + 각 테스트(H2a RF1 포함 — 하위 체크박스 없던 H2a도 착지 완료). **⚠️정정 2026-07-18(researcher 실측): "gap ∅"는 split-9 O7 의미에서만 참 — 운영 의미(필드가 V3에 실제 생산됨)로는 거짓.** V3 observe에 funding/LSR/taker의 **코어필드 생산자(O2 REST→Observed 필드) 미구축**(`01_observe/plan.md` O2=[~]) + `StrategyFieldRequirement` 소비 경로 무선례(전 무기 field_requirements=()). → **H2 분할**:
   - **H2a = RF1**(KeltnerRSI+VWAPBandReversion): **순수 캔들 = gap ∅ TRUE**. 지금 구현 가능. 공유 band/RSI/VWAP-σ organ primitive 추출(L4 로컬 중복 흡수). BOTH sides.
   - [x] **H2b = RF4·RF6**: ✅ 2026-07-18 구현 완료(슬라이스 20 — O2 완료로 언블록). 첫 `StrategyFieldRequirement` 소비 + requirements 게이트 경로 첫 실검증(probe로 detector 미실행 증명). 로스터 12 ACTIVE. 2렌즈(grok+quant) S0=0·S1=0. 이관=LSR 600s×watermark(Stage 3)·RF4 동적 funding 임계(캘리브레이션). 결과=`session_20260718_stage2_slice20_h2b_rf4_rf6.md`.
   - [x] **H2c = RF3**: ✅ 2026-07-18 완주(판정=슬라이스 27·구현=슬라이스 28 — 로스터 18 ACTIVE·**H2 전체 완주**). 판정 ✅ = **READY** — ①allowlist=path 1개 ②rolling-z=**bounded-window 재유도**(store 없음 — 매 프레임 히스토리 2콜→순수 재계산, naked_poc 패턴 동형)·소유 층=observe 파생 스칼라 2필드(div·z) ③crowd/taker=O2 기해소. 구현=슬라이스 28 진행 중. 판정 SSOT=`session_20260718_stage2_slice27_h2c_rf3_verdict.md`.
4. [~] **H3 MTF 모멘텀**(A5·A6·BM3·BM7·BM2): **⚠정정 2026-07-18(researcher 실측): "gap ∅" 거짓 — A5만 깨끗.** → **H3 분할 + BM7 보류**(세션결과 `session_20260718_stage2_slice21_h3_research` 참조·lead 판정):
   - [x] **H3a = A5 + BM2**: ✅ 2026-07-18 완료(슬라이스 21). organ 2종 가산(bollinger·prior_window_mean_volume — 138+/삭제0). 2렌즈 S0=0·S1=0, 보완=BM2 regime 3중 소스 {R,T,TREND} 확장·docstring parity 정정. 로스터 14 ACTIVE. 페이퍼 관찰 이관=retest fill rate·vol baseline 완화. 결과=`session_20260718_stage2_slice21_h3a_a5_bm2.md`.
   - [x] **H3b = BM3**: ✅ 2026-07-18 완료(슬라이스 22). SuperTrend organ(byte-parity 검증)·M5 최초 선언(fail-closed)·chop=상시 다이얼(regime 매핑 회피). 2렌즈 S0=0·S1=0, 보완=H1 절단 버그(chop 약화)·IMPULSE_LEG 계약 주석. 로스터 15 ACTIVE. 이관=M5 producer(Stage 3). 결과=`session_20260718_stage2_slice22_h3b_bm3.md`.
   - [x] **H3c = A6**: ✅ 2026-07-18 완주(설계=슬라이스 23 e523f00·구현=슬라이스 24 — 판정 10건 준수, SL 1.50 정정·SL 앵커=깨진 레벨 번역, H4 최초 선언(공급 전 dormant), 로스터 16 ACTIVE, 2렌즈 S0=0). **H3 전체 완주**(H3a/b/c — BM7만 보류). 결과=`session_20260718_stage2_slice24_h3c_a6_impl.md`.
   - **BM7 = 이식 보류**: 구성 엔진 2종(Scalp1m·Scalp1mAlma) 모두 V2 **라이브 페이퍼 실측** −EV(−2.19R/−1.12R)·"수리불가" 판정·default OFF 폐기(2026-07-13 cull). 실측 기반 kill이므로 "오프라인으로 죽이지마" 도리의 예외 — 알고리즘 보완 근거 확보 전 이식 금지. 로스터 목록에 든 근거 재확인 필요(대표님 판단 사안으로 보고).
5. [~] **H4 split-gated**(RF2·RF5·BM4·BM5·BM6·R_gex·Z_counter·S_sweep_scalp): **01 O7 생산자 배선 확인 후에만 착수**.
   2026-08-01 실물감사: **R_gex 착지 완료**(`weapons/R_gex_reversal_scalp/` ACTIVE + `observe/gamma_fact.py` 배선 + 테스트) — 잔여 7종.
6. [ ] 특수(A2 CVD div·A3 elliott WAVE anchor·A4/R_range 합성 detector 계약·SW1 execution-state).
7. [ ] R_research catchall 삭제 + TrendInitiation owner 승격/기각.

### 미확인
weapons/ 물리 경로 = 00_app 조립 규약과 교차확정(Wave 4). 다분기 blueprint의 declared set 확장 규약 = 24 하베스트 중 출현 시 재검. 09 group_scores 소비 여부 = 09 attribution 설계 확정 시 재판정.

### S10-H1 설계 (C1_topping·C2_bear_cont)

> **상태 = DESIGN-ONLY / 구현 STOP 유지.** Stage-0 disposition이 보존하도록 허용한 것은 legacy subclass의
> closed-bar topology·neckline·confirm identity뿐이다. `PatternResult`의 entry/SL/TP와 공통 `TradeSignal` 조립,
> mutable cooldown은 이식하지 않는다
> (`pipeline/results/session_20260716_flow_v3_s7_adversarial_architecture_audit.md:48-49`;
> `trade/strategy/engines/chart_patterns/base.py:33-45,59-60,117-137`). 본 절의 모든 수치는 **초기 설계
> 다이얼**이며 수익성 상수가 아니다. 구현 완료 단위는 아래 detector+typed anchor+exact Blueprint+declared
> trigger/invalidation+replay RED 전체이고, 그 전에는 두 strategy/legacy disposition을 `MIGRATED/REWRITTEN` 또는
> `ACTIVE`로 승격하지 않는다.

#### 1. 원자 단위·방향·권위

| 전략 | legacy owner | exact Blueprint | style / side | 의미 계약 |
|---|---|---|---|---|
| `C1_topping_reversal_swing` | `DoubleTop`, `HeadAndShoulders`, `RisingWedge` (`trade/strategy/families/C_chart/roster.py:18-24`) | `C1_TOPPING_REVERSAL_SWING_V1` | `swing` / **SHORT-only** | 선행 상승 뒤 천장 topology가 완성되고 폐쇄 M15가 neckline/support 아래에서 확정될 때만 bearish reversal 의견. inverse pattern을 섞어 인공 long mirror를 만들지 않는다. |
| `C2_bear_continuation_swing` | `BearFlag`, `DescendingTriangle` + trend-phase alignment (`trade/strategy/families/C_chart/roster.py:25-30`) | `C2_BEAR_CONTINUATION_SWING_V1` | `swing` / **SHORT-only** | 선행 하락 뒤 pause/contraction이 완성되고 폐쇄 M15가 flag/triangle support 아래에서 확정될 때만 bearish continuation 의견. reversal descending-triangle 변형은 이 전략에 넣지 않는다. |

- 두 전략 모두 `required_evidence={STRUCTURE}`, `supported_sides={SHORT}`이고 exact 1:1 Blueprint 외 fallback/MR
  builder를 거부한다. 04의 전단사·side별 명시·unknown/fallback reject 계약은
  `01_flow_V3/04_scenario/research.md:79-98`, S5 pattern-complete의 1차/2차/무효 의미는
  `01_flow_V3/04_scenario/Goal.md:237-245`가 권위다.
- 교과서적 보강 근거는 StockCharts ChartSchool의
  [Double Top](https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-patterns/double-top-reversal),
  [Head and Shoulders Top](https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-patterns/head-and-shoulders-top),
  [Rising Wedge](https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-patterns/rising-wedge),
  [Flag/Pennant](https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-patterns/flag-pennant),
  [Descending Triangle](https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-patterns/descending-triangle)이다.
  공통 결론은 `prior trend → 완성된 topology → close-confirmed support break`이며, wick 관통만으로는 완성이
  아니다. measured move는 거친 reference일 뿐 final TP가 아니고, Rising Wedge에는 표준 measured target이 없다.

#### 2. 공통 typed 입력·폐쇄봉·causal geometry 계약

1. **필드 요구:** detector의 `field_requirements=()`이다. `mark`, broker, orderbook, global env, legacy
   `analyze_snapshot()`을 detector가 읽지 않는다. ATR/ADX/volume/slope는 정규화된 M15 `CandleBar`에서만
   순수 계산한다. `CandleBar`는 timezone-aware time, finite positive OHLC, valid high/low, non-negative volume을
   강제한다 (`00_auto_trade/src/auto_trade/market_data/models.py:90-112`).
2. **캔들 요구:** `CandleRequirement(timeframe=M15, gap_policy=REJECT,
   max_close_age_seconds=pattern_max_close_age_seconds[다이얼])`. `minimum_bars`는 리터럴 하나가 아니라
   `max(legacy_min_bars, formation_lookback + trigger_offset, ATR_window + warmup,
   ADX_window + warmup[C2], pivot_left + pivot_right + required_pivots)`로 parameter-bound 계산한다. legacy 공통
   floor는 M15 40봉과 Wilder ATR(14)>0이다 (`trade/strategy/engines/chart_patterns/base.py:54-57,67-73`).
3. **폐쇄봉:** 모든 bar는 `close_time <= coherent_watermark`, strict time order, 정확한 900초 duration/alignment,
   무갭이어야 한다 (`00_auto_trade/src/auto_trade/market_data/models.py:115-146`). legacy upstream forming-drop은 env로
   해제 가능했으므로 (`trade/observe/scanner/market_data.py:237-248,253-254`) V3 detector가 upstream 관례를
   신뢰하지 않고 requirement에서 fail-closed한다.
4. **trigger-excluded:** formation/ATR/ADX/volume baseline/line fit은 `bars[:-1]`, 마지막 폐쇄봉 하나만 break
   trigger로 쓴다. right-confirmed pivot은 좌우 `pivot_width[다이얼]`가 모두 닫힌 뒤 `confirmed_at`을 가지며,
   trigger/future 봉 mutation이 이미 확정된 topology·anchor ID를 바꾸면 실패다. legacy pivot seed는 좌우 3봉
   strict extrema다 (`trade/strategy/engines/chart_patterns/base.py:29-30`;
   `trade/observe/analysis/indicators.py:418-434`).
5. **공유 organ type:** S10 item 2의 pivot·neckline·apex를 아래 불변 payload로 한 번만 구현하고 C1/C2
   subtype detector가 소비한다. 모든 가격·시각·index·config는 anchor fingerprint에 포함한다.

```text
PatternPivot(kind=HIGH|LOW, price, bar_close_time, confirmed_at, source_index)
PatternLine(role=NECKLINE|SUPPORT|RESISTANCE, slope_per_bar, intercept, fit_start, fit_end,
            tolerance_price, value_at_confirmation)
PatternGeometry(pattern_type, timeframe=M15, pivots, neckline, upper_line?, lower_line?,
                apex_index?, formation_start, formation_end, break_bar_close_time,
                atr_at_confirmation, config_fingerprint)
```

6. **strategy-owned micro anchors:** 모든 anchor는 owner strategy/frame/source/observed/confirmed/expires와 full
   geometry fingerprint를 가진다. `confirmed_at=break_bar.close_time`, `expires_at`은
   `pattern_anchor_ttl_seconds[다이얼]`; detection/setup TTL과 구조 anchor TTL은 분리한다.
   - 공통 필수: `PATTERN_NECKLINE`(support/neckline band), `PATTERN_INVALIDITY`(논지가 죽는 pattern extreme/line).
   - wedge/triangle 필수 payload: causal `PATTERN_APEX`와 두 fitted boundary.
   - `DoubleTop|HeadAndShoulders|BearFlag|DescendingTriangle`: `MEASURED_MOVE`는 **참고 micro anchor**만 생산하고
     04가 구조 target과 겹침/RR을 검사해 채택 여부를 결정한다.
   - `RisingWedge`: measured-move anchor를 생산하지 않는다. downside target은 02 LevelBook support/HVN/POC에서만
     가져온다. healthy/fresh LevelBook에 non-overlap downside target이 없으면 `REJECT(pattern_target_missing)`,
     LevelBook이 stale/degraded라 target 존재를 판정할 수 없을 때만 `DEFER(level_book_unavailable)`다.
   - 02 level-sourced anchor는 target과, pattern payload가 명시적으로 Level ID를 참조한 경우에만 사용한다.
     detector가 “가까운 가격”으로 임의 결합하지 않는다.

#### 3. `C1_topping_reversal_swing` detector predicates

공통 선행조건은 M15 pre-formation window의 상승 구조(`prior_uptrend_lookback`, higher-high/low 또는
동등한 typed trend predicate 모두 **다이얼**)와 healthy data다. 이는 reversal에는 선행 상승이 필요하다는
교과서 정의를 명시화한 것이며, primary regime은 `TREND|TRANSITION`만 허용한다. subtype별 detector를 같은
`STRUCTURE` group으로 묶어 한 formation이 세 표를 중복 충족해도 breadth를 늘리지 않는다.

| subtype detector | fire predicates — **모든 숫자는 다이얼** | 산출 micro anchors / causal identity |
|---|---|---|
| `c1_double_top_structure` | 최근 right-confirmed swing high 2개; 간격 `>=5`; 두 번째 peak age `<=40`; peak 차이 `<=max(1.0×ATR, 1.5%×high2)`; inter-peak low의 neckline; trigger close `< neckline`; height `>0` (`trade/strategy/engines/chart_patterns/double_pattern.py:17-20,76-95`). Equality는 코드의 `>`/`>=` 그대로 허용하고 neckline 접촉은 no-fire다. | 두 peak pivot, inter-peak neckline band, `PATTERN_INVALIDITY=max(peaks)`, break bar, neckline-to-high `MEASURED_MOVE`. identity는 legacy `DT|second_peak_time|neckline`보다 강하게 전체 pivot/time/config를 bind한다 (`double_pattern.py:97-105`). |
| `c1_head_shoulders_structure` | right-confirmed swing high 3개; LS→head와 head→RS 간격 각각 `>=4`; RS age `<=45`; head가 양 shoulder보다 각각 `>0.5×ATR`; shoulder 차이 `<=max(1.2×ATR, 2%×head)`; 두 reaction low로 neckline; trigger close `< neckline`; head-neckline height `>0` (`trade/strategy/engines/chart_patterns/head_shoulders.py:17-21,32-58`). legacy scalar neckline은 두 trough 평균(`:51-53`)이다. | LS/head/RS와 두 trough pivots, neckline, `PATTERN_INVALIDITY`, break bar, head-to-neckline `MEASURED_MOVE`; identity는 legacy `HNS|RS_time|neckline`에 누락된 전 pivot/config를 추가한다 (`head_shoulders.py:59-67`). |
| `c1_rising_wedge_structure` | formation lookback `45`; right-confirmed swing high/low 각각 `>=3`; OLS resistance/support slope 존재; `threshold=0.03×ATR`; 두 slope 모두 threshold 초과 양수이고 support slope `>` resistance slope; trigger close가 support 아래; positive height (`trade/strategy/engines/chart_patterns/wedge_cup.py:16-18,28-49`; OLS는 `trade/strategy/engines/chart_patterns/triangle.py:24-36`). textbook 보강으로 두 상승선은 수렴하고 causal apex가 future 무한대/formation 뒤 허용 horizon 밖이면 no-fire다. | high/low pivots, fitted upper/lower lines, apex, confirmation-time support neckline, upper-line/recent-reaction-high invalidity, break bar. legacy identity `RWEDGE|support`의 timestamp/config 누락을 제거한다 (`wedge_cup.py:50-57`). **measured move 없음.** |

- legacy 공통 confluence call의 exception/both-side/directional block (`chart_patterns/base.py:75-82,99-103`)은 untyped
  network/global 결합으로 이식하지 않는다. 동일 의도는 typed data health, allowed regime/overlay, 03 conflict
  abstention으로만 표현하며 결측을 통과시키지 않는다.
- legacy `abs(entry-neckline) <= 0.5×ATR` anti-chase (`chart_patterns/base.py:105-107`)는 detector 가격 좌표가
  아니라 04 leg1 entry-window/feasibility의 `break_overshoot_atr[다이얼]`로 이동한다.

#### 4. `C2_bear_continuation_swing` detector predicates

공통 선행조건은 **typed prior downtrend**와 continuation strength다. legacy는 두 엔진에만 ADX(14)
`>=20`을 요구했고 산출 실패도 no-fire였다 (`trade/strategy/engines/chart_patterns/base.py:53,56,84-93`);
V3는 이를 `adx_period`, `adx_min` 다이얼로 보존하되 pre-trigger M15만 계산한다. legacy roster의
`trend_phase_alignment=True` (`trade/strategy/families/C_chart/roster.py:25-30`)를 fail-open으로 두지 않고,
prior-trend window 결측/stale이면 typed ABSTAIN한다. primary regime은 `TREND`만 허용한다.

| subtype detector | fire predicates — **모든 숫자는 다이얼** | 산출 micro anchors / causal identity |
|---|---|---|
| `c2_bear_flag_structure` | 공통 실제 floor 40봉; local shape는 pole 8 + flag 6 + trigger 1봉 (`trade/strategy/engines/chart_patterns/base.py:54,67-70`; `trade/strategy/engines/chart_patterns/breakout_patterns.py:67-73,115-118`). 하락 pole=`close[pole_start]-close[flag_start-1] >= 2.5×ATR`; trigger 제외 flag high-low `<=1.5×ATR`; trigger close `< flag_low` (`breakout_patterns.py:122-133`). textbook 보강으로 flag는 선행 하락에 반하는 **상향 또는 거의 수평의 평행 channel**이어야 하며, 추가 하락/무반등 박스는 no-fire다. | pole origin/end, flag upper/lower lines, `PATTERN_NECKLINE=flag support`, `PATTERN_INVALIDITY=flag upper line/high`, break bar, pole-length `MEASURED_MOVE`. legacy `BRFLAG|flag_low`에 pole/flag times/config를 bind한다 (`breakout_patterns.py:134-141`). |
| `c2_descending_triangle_structure` | formation lookback `45`; right-confirmed swing high/low 각각 `>=3`; OLS slope 존재; support slope `abs(slope) < 0.05×ATR`, resistance slope `<=-0.05×ATR`; trigger close `< support`; positive height (`trade/strategy/engines/chart_patterns/triangle.py:17-20,47-61,100-114`). textbook 보강으로 lows는 tolerance 안의 comparable support이고 reaction highs는 순차 lower-high여야 하며, 뒤 high가 직전 high와 같거나 높으면 no-fire; 두 선의 causal apex가 허용 horizon 안이어야 한다. | high/low pivots, horizontal support neckline, descending resistance, apex, `PATTERN_INVALIDITY=latest lower-high/upper line`, break bar, widest-height `MEASURED_MOVE`. legacy `DESCT|support`에 pivot/time/config를 bind한다 (`triangle.py:115-123`). |

- volume은 OHLCV에 존재하지만 V2 fire predicate는 사용하지 않았다. 교과서의 pole/break expansion 및 formation
  contraction은 `pattern_volume_*[다이얼]` evidence로 기록할 수 있으나, lead 판정 전 required gate로 승격하지
  않는다.
- legacy `BearFlag`/`RisingWedge`는 `C_folklore`로 분류됐다
  (`tests/test_pattern_reliability.py:20-35`). 이 평가는 detector topology를 삭제하는 근거는 아니지만, 별도
  evidence group/가짜 breadth/성능 보장 근거로도 쓰지 않는다.

#### 5. exact Blueprint geometry·SL/TP 소유

두 Blueprint의 `AnchorContract` 기본은 `all_of={PATTERN_NECKLINE, PATTERN_INVALIDITY}`다. subtype payload가
wedge/triangle이면 apex+두 boundary가 없을 때 materialize를 거부한다. anchor ID/owner/role/frame/config가
불일치하거나 stale/conflicting이면 generic geometry로 폴백하지 않는다.

| 항목 | `C1_TOPPING_REVERSAL_SWING_V1` | `C2_BEAR_CONTINUATION_SWING_V1` |
|---|---|---|
| entry band | broken neckline/support의 exact micro-anchor band. short side에서 band 아래의 confirmation close만 허용하고 `break_overshoot_atr[다이얼]` 초과 chase는 reject. | broken flag/triangle support의 exact micro-anchor band. 동일 anti-chase·non-overlap 규칙. |
| leg1 | 폐쇄 breakdown 직후 mark가 broken band의 short-side entry window에 남아 있을 때만 immediate-after-close 후보. `leg1_fraction[다이얼]`. | 동일하되 prior-downtrend/ADX가 materialize 시점에도 valid해야 함. |
| leg2 | source break 뒤 새 폐쇄 M15가 neckline band를 아래에서 retest하고 다시 band.low 아래 종가 reject. 자동 물타기 아님; setup validity 실패 시 cancel. `leg2_fraction[다이얼]`. | source break 뒤 새 폐쇄 M15가 broken flag/triangle support를 resistance로 retest/reject. |
| 무효 의미(03) | DoubleTop=두 peak 최고점 회복, H&S=선택된 head/RS invalidity 회복, RisingWedge=상단선/최근 reaction high 회복이면 topping thesis 사망. | BearFlag=flag upper boundary 회복, DescTriangle=최근 lower-high/descending upper line 회복이면 continuation thesis 사망. |
| hard boundary(04) | exact `PATTERN_INVALIDITY` coordinate **위**에 04 공용 noise buffer를 조립하고 폐쇄 M15 종가 초과로 무효. | 동일. ATR/%로 invalidity coordinate 자체를 발명하지 않는다. |
| targets(04) | T1=entry 아래 최근 02 support/HVN/POC; T2=non-overlap measured-move reference(DoubleTop/H&S만); RisingWedge는 healthy LevelBook에 target 없음=`REJECT(pattern_target_missing)`, stale/degraded LevelBook=`DEFER(level_book_unavailable)`. | T1=entry 아래 최근 02 support/HVN/POC; T2=non-overlap pole/triangle measured-move reference. |
| geometry reject | short ordering `target.high < entry.low <= entry.high < invalidation.boundary`, target-band overlap, stale target, shared 04 gross-RR floor 미달, cost-edge 불가를 각각 typed reject/defer. | 동일. |

03은 “어떤 구조가 깨지면 논지가 죽는가”와 anchor provenance만 선언하고, 02는 LevelBook coordinate, 04는
buffer·entry/target 조립과 payoff를 소유한다 (`01_flow_V3/04_scenario/research.md:290-308`;
`01_flow_V3/04_scenario/Goal.md:324-367`). 따라서 legacy의 subtype별 SL/TP 수식은 재사용하지 않는다:
DoubleTop `double_pattern.py:96-103`, H&S `head_shoulders.py:59-65`, RisingWedge `wedge_cup.py:50-54`,
BearFlag `breakout_patterns.py:134-139`, DescendingTriangle `triangle.py:115-120`.

#### 6. declared trigger/invalidation·timeframe·patience (E-TC)

weapon manifest는 아래 key를 정적으로 선언하고 동일 weapon evaluator map이 전부 제공해야 한다. emitted key
subset 및 boot fail-closed는 `00_auto_trade/src/auto_trade/setup/blueprint.py:51-116`,
`00_auto_trade/src/auto_trade/strategies/manifest.py:199-233,250-305` 계약을 따른다.

| strategy | declared trigger key | evaluator semantics | TriggerSpec |
|---|---|---|---|
| C1 | `("c1_topping_break_window", "mark_remains_below_broken_neckline_band")` | source 폐쇄 breakdown은 detector가 이미 확정. 현재 valid mark가 anti-chase entry window 안일 때만 leg1; 새 candle을 가장하지 않는다. | `timeframe="15m"`, `not_before=break_bar.close_time`, `max_wait_seconds=break_window_seconds[초기 900, 다이얼]` |
| C1 | `("c1_topping_neckline_retest", "new_closed_15m_rejects_neckline_after_break")` | `close_time > not_before`인 새 M15가 band touch 후 `close < band.low`; source bar self-arm 금지. | `timeframe="15m"`, `not_before=break_bar.close_time`, `max_wait_seconds=retest_patience_seconds[초기 4500, 다이얼]` |
| C2 | `("c2_bear_cont_break_window", "mark_remains_below_broken_support_band")` | C2 prior-downtrend/ADX와 anti-chase를 재검하고 immediate leg1. | `15m`, source boundary, `break_window_seconds[초기 900, 다이얼]` |
| C2 | `("c2_bear_cont_retest", "new_closed_15m_rejects_broken_support_after_break")` | 새 M15가 flag/triangle support를 아래에서 retest/reject; same-source-bar 제외. | `15m`, source boundary, `retest_patience_seconds[초기 4500, 다이얼]` |

- C1 invalidation key = `closed_15m_above_topping_pattern_boundary`; C2 invalidation key =
  `closed_15m_above_bear_continuation_boundary`. 둘 다 `PATTERN_INVALIDITY + 04 noise_buffer` 위의 **폐쇄 M15
  close**만 true이고 wick-only는 false다.
- E-TC상 timing은 weapon 소유이며 공용 builder의 `1h/900s` default를 쓰지 않는다
  (`01_flow_V3/05_entry/plan.md:203-211`). 초기 `4500s`는 inclusive expiry에서 source 뒤 M15 종가 4개를
  보장하기 위한 기존 산술 prior이고 여전히 다이얼이다 (`01_flow_V3/05_entry/plan.md:213-218`). detection TTL은
  `>= retest_patience_seconds`, scenario/anchor expiry는 그보다 짧아지지 않아야 하며 watcher의 실제 deadline
  `min(scenario expiry, not_before + max_wait)`와 `captured_at >= deadline` expiry를 경계 테스트한다
  (`00_auto_trade/src/auto_trade/entry/watcher.py:105-115`).

#### 7. RED-test matrix (구현 착수 시 먼저 고정)

| 축 | 반드시 RED→GREEN으로 고정할 경계·반례 |
|---|---|
| typed/candle | missing/insufficient M15; close age 직전/직후; gapped/wrong-duration/misaligned/duplicate/unordered; forming/future bar; NaN/inf/zero-invalid OHLC·negative volume; ATR<=0; C2 ADX `19.999 / 20.0[다이얼]`; trend-phase missing/stale는 ABSTAIN. |
| causal/identity | trigger OHLCV mutation이 formation line/pivots를 바꾸지 않음; pivot가 right-unconfirmed edge에 들어가지 않음; future bars 추가가 과거 detection bytes를 바꾸지 않음; same geometry의 pivot/config/source frame 하나를 바꾸면 anchor/opinion ID가 바뀜; 같은 break frame 재평가는 byte-identical하고 mutable cooldown 없음. |
| DoubleTop | peaks 1/2; separation `4/5`; second-peak age `40/41`; peak tolerance equality/직상; close `==neckline`/직하; no prior uptrend; flat/no-swing; neckline wick 관통 후 close 복귀는 no-fire. legacy 양성 fixture 근거는 `tests/test_chart_pattern_double.py:30-40,77-82`. |
| H&S | pivots 2/3; 각 간격 `3/4`; RS age `45/46`; head margin equality/직상; shoulder tolerance equality/직상; shoulders asymmetric but within dial은 fire; no prior uptrend, head가 최고 아님, neckline touch-only는 no-fire. |
| RisingWedge | high/low pivots `2/3`; slope threshold equality/직상; 둘 다 상승하지만 parallel/diverging; support slope<=resistance slope; apex behind formation/too far; support wick-only break; **legacy min swing-low는 안 깨지만 fitted current support를 깬 counterexample**을 판정 fixture로 보존. |
| BearFlag | pole `2.5×ATR` 직하/동일; flag range `1.5×ATR` 동일/초과; close `==flag_low`/직하; no prior decline; sharp decline 없는 rectangle; down-sloping consolidation/추가하락을 flag로 오인; non-parallel channel; volume 조건은 required 판정 전 output을 바꾸지 않음. |
| DescTriangle | pivots `2/3`; support slope `0.05×ATR` equality/직하; resistance slope threshold 직전/동일; close `==support`/직하; comparable-low tolerance 경계; recent high가 previous high와 같거나 높음; flat/ascending highs; no prior downtrend; support wick 아래·close 위는 no-fire. |
| side/conflict | 두 StrategySpec/Blueprint 모두 LONG reject; 같은 frame에 subtype 2개가 같은 formation을 잡아도 STRUCTURE breadth 1; 서로 다른 geometry/anchor conflict면 CANDIDATE 선택이 아니라 ABSTAIN. |
| anchor/freshness | missing/wrong kind/wrong owner/wrong role/wrong frame/stale/future-confirmed/conflicting anchor 각각 typed reject; wedge/triangle apex·line payload 결측 reject; measured move가 entry와 겹치거나 wrong side면 target 후보에서 제외. |
| blueprint geometry | 각 subtype 양성 materialization; `target.high == entry.low` 경계 포함 overlap reject; invalidation `<=entry.high` reject; RisingWedge는 healthy LevelBook target 없음=REJECT / stale·degraded=DEFER; nearest level과 measured move 우선순위 고정; detector output에 `entry_price|stop_loss|take_profit|qty|leverage|order_type` 없음. |
| E-TC | leg1 mark-window inside/outside/overshoot; leg2 source close와 같은 bar no-fire, 첫 `close_time > not_before` retest fire; wick touch+close above band no-fire; exact fourth subsequent M15 close 허용; exact `captured_at == deadline` expiry; undeclared/missing trigger 또는 invalidation evaluator는 boot error; invalidation wick-only false/closed boundary break true. |

#### 8. 판정 필요 (lead adjudication 전 구현 금지 항목)

- **판정 필요:** detector가 지금 설계처럼 **closed breakdown까지 확정**한 뒤 04가 immediate window+retest를
  소유할지, detector는 pre-break pattern만 만들고 05가 최초 break까지 소유할지. 후자를 택하면 anchor
  `confirmed_at`, trigger key, source-bar 경계를 전부 다시 정의해야 한다.
- **판정 필요:** RisingWedge neckline을 legacy `min(recent swing lows)`
  (`trade/strategy/engines/chart_patterns/wedge_cup.py:43-46`)로 유지할지, 교과서 의미와 apex를 보존하는
  confirmation-time fitted rising-support로 교정할지. 본 설계 기본안은 **fitted support**, legacy scalar는
  필수 counterexample fixture다.
- **판정 필요:** H&S hard invalidity를 head high로 둘지 right-shoulder high로 둘지. 03은 의미 하나를 고르고,
  04가 그 exact micro-anchor 밖에 buffer를 조립해야 한다.
- **판정 필요:** `BearFlag`의 upward/parallel channel을 필수 topology로 승격할지와 volume contraction/break
  expansion을 required gate 또는 advisory fact 중 어디에 둘지. 본 설계는 channel=필수, volume=advisory다.
- **판정 필요:** legacy `C_folklore`인 `BearFlag`/`RisingWedge`를 독립 candidate detector로 둘지, 동일 전략의
  보조 STRUCTURE evidence로만 둘지. 어느 쪽이든 별도 evidence group으로 breadth를 부풀리지 않는다.
- **판정 필요:** C2 prior-downtrend를 본 설계의 M15 pre-pattern causal window로 확정할지, 01이 별도 typed
  trend-phase fact를 생산할지. legacy의 phase-missing fail-open은 허용하지 않는다.
- **판정 필요:** leg1 immediate mark-window를 유지할지 leg2 retest-only로 단순화할지, 그리고 M15
  `900s/4500s`, strict `close_time > not_before`, detection/anchor TTL 초기 다이얼을 채택할지.
- **판정 필요:** target 우선순위를 `LevelBook T1 → measured-move T2`로 확정할지, measured move와 구조 level의
  교집합만 허용할지. RisingWedge에는 measured fallback이 없다는 점은 고정이다.
- **판정 필요:** 공통 `PatternGeometry`를 current closed `AnchorKind`/`MicroAnchor.trendline_geometry` 특례에
  억지로 넣지 않고, S9 계획의 open kind+opaque typed geometry payload
  (`01_flow_V3/03_strategy/plan.md:247-258`)로 먼저 확장할지. 본 설계는 이 선행을 요구한다.
- **판정 필요:** manifest detector granularity를 본 설계처럼 subtype별 3개/2개로 확정할지, strategy당
  polymorphic detector 하나로 합칠지. 어느 선택도 subtype ID·facts·anchor provenance·RED fixture를 지우면 안 된다.

### S10-H1 판정 10건 (2026-07-18 lead — 이 계약으로 구현)
1. detector = 패턴 구조 확정까지, breakdown(neckline break) = blueprint trigger/evaluator 소유(B/S·E-TC 대칭 — 최초 break는 05가 봄).
2. RisingWedge 무효화 = **fitted support**(L3 constrained-fit primitive 재사용 — organ 재사용). fit 불가 시 fail-closed(min-low 폴백 금지 — 이원화).
3. H&S 무효화 = **right shoulder 고점 상회**(더 이른 구조 부정 = 타이트 무효화 — SL 규율·진입 선별 도리).
4. BearFlag: channel = 필수(탐지 정체성 — 구조확정 5 허용 축), volume = 보조 evidence(차단 금지 — 점수/귀속 축).
5·10. **subtype별 독립 detector**(C1=3, C2=2 — 시그널 다양성 도리, polymorphic 통합 금지). 전략 단위는 C1/C2 두 무기.
6. C2 prior-downtrend = **detector 내 M15 폐쇄봉 계산**(gap ∅ 유지). 01 typed fact 승격 = O7 배선 후 리팩터 노트.
7. retest-only + **B/S 타이밍 계승**(M15·patience 4500s=후속 4봉·TTL 4500s·not_before 사건경계). immediate leg1 채택 안 함(anti-idea 무조건 추격).
8. target = **LevelBook 구조 우선, measured-move = 캡**(S/R 주도 도리 — BM1 measured-move 캡 패턴 계승).
9. **S9-6 선행 승인**: AnchorKind 개방화 + typed PatternGeometry payload(불투명 geometry_payload)를 이 구현 슬라이스에 포함(R1b-2 잔여 착지).

### S10-H1 판정 정정 2건 (2026-07-18 lead — codex 2차 STOP 해소)
- **판정 1 정정**: "최초 break는 05가 본다" 철회 → **breakdown 재검증 = blueprint 소유**(B/S 검증 패턴 — materialize 시점에 breakdown 봉 확정 재검증, 미돌파=typed reject)·**05는 retest trigger만**(not_before=breakdown close, B/S 타이밍 계승). 2단계 E-TC 상태 확장 기각(검증된 계약 재사용 우선 — via-negativa).
- **판정 8 의미 확정**: target = entry 아래(SHORT 기준 유리 방향) 가장 가까운 LevelBook 구조, **measured-move보다 먼 구조는 제외**, 적합 구조 없으면 typed reject. measured 좌표로 LevelBook 좌표 임의 clamp 금지.

## 4. Codex ground-up 설계 큐 (2026-07-30)

### D03-01 정의·현행 자산·권한 경계 [PROPOSED]

- 상세 제안: [`CODEX_DESIGN.md` §D03-01](CODEX_DESIGN.md#d03-01--정의현행-자산권한-경계).
- current production census는 19 ACTIVE strategy/30 detector/19 blueprint다. current 19는 historical 33의 strict subset이며,
  미착지 14는 ACTIVE rewrite-required 12, rejected catchall 1, disabled-maintenance rewrite-required 1이다. 33/57을 runtime roster
  숫자로 쓰지는 않되 각 legacy item의 runtime 또는 terminal migration disposition을 별도 closure로 증명한다.
- 03을 pinned D01/D02 facts의 **Strategy Evidence Interpretation Authority**로 정의한다.
- total result는 `StrategyAssessmentPublication`이 소유하고 eligible cell은 CANDIDATE|ABSTAIN|FAILED exact-one,
  unsupported side는 NOT_APPLICABLE로 opportunity denominator에서 제외한다.
- physical weapon colocation은 유지할 수 있지만 03 StrategyManifest가 04 blueprint object와 05 trigger/invalidation callable을
  소유·운반하지 못하도록 layer semantic manifest를 분리한다.
- evaluator가 emitted detector identity/group과 모든 fact/detection/anchor clock을 declaration/cutoff와 중앙 대조한다.
- raw LevelBook/latest handoff를 D01/D02 committed refs+bounded evidence view로 교체하고 full assessment를 durable하게 보존한다.
  D04는 materialization 전에 선언·pin한 D04-owned approved D01/D02 query를 추가할 수 있고 actual-used union closure를 남긴다.
- `grade|confluence_score|capital_prior_hints`는 target authority에서 제외한다. current `group_scores`가 D04 ladder LEG1/ADD allocation을
  바꾸는 실제 edge는 D04/D06 owner fold로 제거한 뒤 설명/09 attribution 전용으로 축소한다.
- semantic assessment content/ID, evaluation attempt, committed publication receipt를 분리하고 store/publish failure를 durable FAILED로
  가장하지 않는다.
- 상태: D03-01 A1~A36 `PROPOSED`; executable acceptance 1~30, 대표님 승인·구현·store·cutover·proof 모두 미완.

### Codex ground-up checklist

- [ ] D03-01 정의·권한 — A1~A36 대표님 승인 대기
- [ ] D03-02 pinned 입력·시간·PIT·provenance
- [ ] D03-03 detector contract·causal semantics
- [ ] D03-04 roster·inclusion·version identity
- [ ] D03-05 assessment/opinion·abstain/failure·invalidation
- [ ] D03-06 layer manifest·03→04/05 handoff
- [ ] D03-07 evidence combination·multi-strategy boundary
- [ ] D03-08 code/store/cutover·E2E
- [ ] D03-09 acceptance proof·fault injection

## F축 — N5/N4/N6 (2026-08-18)

- [x] **N5 매크로/미장 공통 증거축:** 공급자별 capability를 분리해 keyless Yahoo/Deribit을 항상
  조립하고, `MarketContext → MacroAlignmentFact(PIT content revision/coverage/freshness) →
  MacroRequirement → DetectionContext` Route-A와 persisted macro/crypto census의 symbol별 rolling
  correlation/beta/lead-lag/residual strength fact → passive CROSS_ASSET_MACRO detector를 배선했다.
  fact에는 고정 side/risk score를 넣지 않으며, 미선언 기존 무기는 검사 0이다.
- [x] **allocation seam 선행 봉합:** geometry allocation 참여 group allowlist를 명시해 검증 전
  `CROSS_ASSET_MACRO` score가 추가돼도 기존 LEG1/ADD confidence를 바꾸지 못하게 잠갔다.
- [ ] **N5 무기 편입 게이트:** forward census의 예측력 판정 전 active weapon/방향 의견은 신설하지 않는다.
- [x] **N4 파생 3블록 수렴:** typed organ requirement/demand/cutoff/formula identity를 만들고 기존 weapon의
  동의어 EMA 계산을 trend organ으로 전수 수렴했다. bar-flow/range-vol fact도 같은 계약으로 도달 가능하다.
  CVD/GK 신규 hard gate는 기존 의미의 수렴이 아니므로 별도 검증 전 active 판단에 넣지 않는다.
- [x] **N6 LONG 대칭:** C1/C2/A6의 구조 클래스를 같은 manifest ID 아래 공통 side-parametric
  blueprint/geometry 계약으로 대칭화했다. A6 funding은 SHORT legacy gate/LONG advisory-only로 보존한다.

## 무기별 트리거 술어 전수 (2026-09-04 — 리테스트 이중요구 클래스 판정)

19 무기 중 evaluators 를 선언한 19개 전수. 분류 축 = **밴드가 무엇인가**(방금 닫힌 봉인가,
멀리 있는 구조 레벨인가) × **되돌림을 기다리는 것이 논지인가**. 되돌파 술어
(`new_closed_reclaim_evaluator`, `entry/trigger.py:123-191`)는 LONG 확정에
`candle.low <= band.high` 를 요구하므로 **가격이 이미 떠난 밴드**에 걸리면 굶는다.

| 무기 | 트리거 술어 | 밴드 = | 논지 | 판정 |
|---|---|---|---|---|
| A_pullback_swing | closed reclaim | 되돌림 지지 레벨 | pullback | 정상 — 되돌림이 곧 논지 |
| A5_htf_day_pullback | closed reclaim | 직전 돌파 **봉** | pullback continuation | 정상 — 봉 밴드는 후속 봉과 겹친다 |
| A6_breakdown_short_swing | closed reclaim | 임펄스 **봉**(EMA20 이탈) | breakdown/breakout | 정상 — 봉 밴드. 라이브 진입 16건 실적(blueprint.py:178-184 기록) |
| BM1_momentum_burst_scalp | closed reclaim | 얕은 되돌림 존 | momentum retrace | 정상 — 되돌림이 곧 논지 |
| BM2_vol_contraction_scalp | mark inside band | squeeze 돌파 레그 | breakout | 정상 — 되돌파 요구 없음 |
| BM3_day5m_transition_day | mark inside band | supertrend flip 레그 | continuation | 정상 |
| **B_breakout_day** | closed reclaim | **돌파된 구조 레벨** | **breakout** | **결함 — 리테스트 이중요구. 2026-09-03 램프 5건 발화 0. 봉합 = 05_entry/plan.md §E-ACC** |
| C1_topping_reversal_swing | closed reclaim | neckline 레벨 | neckline **retest** 반전 | 정상 — 리테스트가 곧 논지(트리거명이 그렇게 선언) |
| C2_bear_continuation_swing | closed reclaim | neckline 레벨 | neckline **retest** 지속 | 정상 — 위와 동일 |
| L1_fvg_reclaim_day | mark inside band | FVG 밴드 | imbalance reclaim | 정상 |
| L2_naked_poc_magnet_scalp | mark inside band | 반전 body | mean reversion | 정상 |
| L3_trendline_bounce_day | closed reclaim(경계 포함) | 투영 추세선 밴드 | trendline **retest** | 정상 — 리테스트가 곧 논지 |
| L4_scalp3m_mr_scalp | mark inside + closed reclaim(leg2) | 반전 body / 외곽 포켓 | mean reversion | 정상 |
| RF1/RF3/RF4/RF6 | mark inside band | 밴드 fade 존 | mean reversion | 정상 |
| R_gex_reversal_scalp | closed reclaim | 반전 **봉** body | pin fade | 정상 — 봉 밴드 |
| S_sweep_reversal_swing | closed reclaim | 스윕된 range edge **레벨** | sweep reclaim | **관찰(S2)** — detector 가 이미 `reclaim.close > level.hi` 를 요구하므로 B 와 같은 이중요구 형상이다. 다만 스윕 직후 가격이 레벨 바로 위라 후속 봉이 밴드를 다시 물 확률이 높고, 논지(에지 반전)상 되돌림 대기가 모순이 아니다. 실측 발화 표본 확보 후 재판정. |

- **클래스 정의(§3-K):** "돌파/이탈/모멘텀 논지인데, detector 가 이미 확정봉 리테스트를
  관측했음에도 05 가 **같은 리테스트를 다시** 요구하는 무기." 전 인스턴스 = `B_breakout_day`
  1건(확정), `S_sweep_reversal_swing` 1건(관찰 — 논지상 정합이라 이번 슬라이스 제외).
- **A6 가설 정정(§3-N):** 착수 시 A6 를 같은 클래스로 의심했으나 실코드 대조 결과 A6 의 진입
  밴드는 **직전 임펄스 봉의 레인지**(blueprint.py:126 `PriceBand(leg.band.low, ...)`)이지 멀리
  있는 구조 레벨이 아니다. 후속 봉은 직전 봉 레인지와 통상 겹치므로 술어가 굶지 않고, 실제로
  라이브 진입 실적이 있다. **A6 는 이 클래스가 아니다.**

## 스캔 기권 계측 정직화 (2026-09-04 — I-1/I-2/I-3)

24h 실측(`data/auto_trade_runtime/scan_dispositions.sqlite3`, 11,877행 / 349,638 cell-observation)
위에서 판정한 3건. **분모 자체는 옳았고, 분모를 읽는 라벨이 거짓이었다.**

- [x] **I-1① 기권 사유의 particulars 기록.** 3대 사유(`missing_required_evidence` /
  `no_usable_detection` / `regime_not_allowed`) 행의 `first_detail_json` 이 100% NULL —
  "무기고가 섰다"만 남고 "무엇을 기다렸나"가 없어 지나간 프레임 없이는 튜닝 불가였다.
  `app/scan.py::_abstention_detail` 이 **이미 판정된 값만 재기록**한다: 관측 regime + 허용
  regime 집합(= `strategy/requirements.py` 가 한 그 비교), 부족한 evidence group 집합(=
  `strategy/confluence.py` 가 계산한 `spec.required_evidence - group_scores`). 자기 사유가
  발화한 셀에만 해당 키가 실린다.
- [x] **I-1② 대표 사유 = 알파벳이 아니라 인과.** `learn/scan_disposition.py::classify_reasons`
  의 tiebreak 이 사전순이라 `missing_required_evidence`("m") 가 `regime_not_allowed`("r") 를
  이겼다 — **91,574 / 349,638 (26%)** 의 regime 차단 셀이 "근거 없음"으로 오라벨됐고,
  `regime_not_allowed` 는 11,877행 중 대표 사유로 **단 한 번도** 나타나지 않았다.
  `_CONSEQUENCE_REASONS`(두 evidence 코드 = 결과이지 원인 아님)를 뒤로 보내는 인과 랭크로 교체.
  **5-way disposition 축은 불변**(랭크는 승리한 class **안에서만** 동작). 저장 의미가 바뀌므로
  `CLASSIFIER_CODE_DIGEST` = `scan-disposition-v2`(구 v1 run 은 연장되지 않고 닫힌다).
- [x] **I-1③ 시간대 분석.** dedup 행 구조·저장 비용은 그대로 두고
  `SqliteScanDispositionStore.reason_hours()` 를 **읽기 전용**으로 추가했다(신규 테이블·writer
  0). run 연장이 `max_observation_gap_seconds` 로 묶여 있어 run 내부 관측은 capture 축에서
  1틱 오차 내 균일하므로, `baseline_arrival_rate` 가 이미 쓰는 window-intersection 가중을 버킷
  경계에서 한 번 더 자르면 정확하다. `bucket_origin` + `bucket_seconds` 로 KST 시(時) 격자를
  호출자가 지정한다(모듈이 timezone 을 추측하지 않는다).
- [x] **I-2(부분) 관측 안 한 것을 관측했다고 말하지 않는다.** 요구조건 실패 시 evaluator 는
  탐지기 로스터 전체를 건너뛰는데, `confluence` 는 그럼에도 `missing_required_evidence` +
  `no_usable_detection` 을 붙여 **하지 않은 측정을 진술**했다(I-1② 오라벨의 원료). 이제
  `combine_detections(evidence_gathered=False)` 로 그 두 코드를 붙이지 않는다 — 요구조건 코드가
  전체 사유 집합이 되고 대표 사유가 진짜 원인이 된다. 판정(ABSTAIN)은 불변.
- [ ] **I-2(본체) 요구조건 실패의 탐지기 단위 국소화 — 미착수(선언 부재로 차단).** 실패한
  요구조건이 **어느 탐지기의 입력**인지는 코드 어디에도 선언돼 있지 않다: `Detector` 프로토콜은
  `detector_id / strategy_id / evidence_group / produced_anchor_kinds` 만 요구하고
  (`strategy/detector.py:68-75`), `WeaponManifest` 도 detector↔requirement 축을 들지 않는다
  (`strategy/manifest.py:28-47`). 따라서 "15m 요구조건 실패 시 15m 을 안 읽는 탐지기는 계속
  실행" 은 **추정 없이는 불가**이며 현행 전체 skip 이 fail-closed 로 유지된다. 착수 조건 =
  `StrategySpec`/`WeaponManifest` 에 detector 입력 의존 선언을 additive 로 도입하고 19개
  `weapons/*/manifest.py` 가 각자 선언(SSOT = 무기 자신; evaluator 에 중앙 매핑표를 두면
  §7-8③ 이원화). 미선언 탐지기는 종전 전체 skip 유지.
- [x] **I-3 시계 스큐로 만들어진 가짜 결함.** `required_field_receive_time_invalid` 24셀은
  전부 **한 순간**(2026-09-02T21:58:29Z, seq 5317-5332, 두 심볼 연속 = 한 스캔 틱)에서 나왔다.
  원인 = 수신 age 의 양끝이 서로 다른 `ExchangeClock` 오프셋으로 찍힌 벽시계 순간이다:
  transport 는 GET 반환 시점 오프셋으로 `received_time` 을, `observe/capture.py` 는 모든 fetch
  **뒤에** capture 시계를 찍는데, 그 사이 `app/ticks.py::clock_tick` 이 오프셋을 **낮추면**
  capture 순간이 이미 찍힌 수신 순간보다 뒤로 밀린다 → 음수 age. 봉합 =
  `strategy/requirements.frame_receive_reference` — 수신 age 를 **프레임 자신의 최신 수신 순간**
  기준으로 재는다(정상 프레임은 byte-identical, 스큐 시 기준이 앞으로 이동 = 보수적 방향).
  근본 치료는 monotonic duration(`FieldMeta.received_monotonic` 은 이미 있고
  `observe/quality.py` 가 cache_age 를 그렇게 잰다)이지만 `SymbolSnapshot` 이 프레임의
  `monotonic_now` 를 들고 있지 않아 `observe/models.py` 필드 추가가 선행돼야 한다 — **이월**.


## V2 rebuild S10 인수 (2026-09-09)

- [x] RS/lead-lag 연구 경로의 실제 시간축·양측 오류예산·소표본·coverage·실험 계보 교정. 표적 97 passed, S06·S12 통합 전체 7194 passed/1 skipped. 기존 역사 S10-H1 로스터 작업과 다른 재구축 슬라이스다.
- [ ] 교정된 증거 재측정·R 단위 계수 변환. `conditional_tilt_r=0.0`, INCONCLUSIVE를 유지한다.
- 근거: [S10 세션](../../pipeline/results/session_20260909_s10_rs_vs_leadlag.md).
