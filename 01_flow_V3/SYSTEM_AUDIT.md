# V3 자동매매 시스템 전면 감사

> 2026-07-29 착수. 대표님 지시: *"아예 그냥 처음부터 끝까지 뜯어보면서 완벽 그림을 그리고 가자. 이미 구현된 건 구현되었다 정리해놓으면서 빼먹는 거 없이 촘촘하고 꼼꼼하게, 진짜 부족한 부분·보완할 부분 다 뜯어보자."*
>
> **감사 규율:** 기억·추정 금지. 모든 항목은 실코드 grep / 실DB 행수 / 실행 결과로만 기재한다.
> 이 규율은 착수 당일 Claude가 추정으로 **5회 오판**(레벨 영속화·기각 로그·수급 시계열·무기 캔들의존·flow 디텍터 dormant)한 뒤 도입됐다.
> 토론 원본·설계 논의 = [DESIGN_GROUND_UP.md](DESIGN_GROUND_UP.md).

## 감사 양식

| 칸 | 뜻 |
|---|---|
| **① 소유 계약** | 이 계층이 답해야 하는 질문 (다른 계층이 답하면 이원화) |
| **② 구현·배선됨** | 존재하고 **소비자가 있는** 것 |
| **③ 정의만 됨** | 존재하는데 프로덕션 소비 0 — **이 프로젝트의 고질** |
| **④ 없음** | 계약상 필요한데 부재 |
| **⑤ 틀림** | 있는데 잘못 작동 |

**감사 깊이 표기:** 🔬=실코드 정독 · 🔎=구조 스캔+DB실측 · 📋=인벤토리만

---

## 0. 지형

```
계층        파일   줄수        계층        파일   줄수
manage       28  15,702       scenario     16   3,022
infra        23  15,433       strategy     12   2,864
app          24  14,999       execute       7   2,666
weapons      96  12,656       levels        8   1,828
observe      32  10,261       entry         7   1,204
learn        13   6,458       ───────────────────────
risk         11   3,557       라이브 278파일 90,657줄
                              테스트 248파일 92,162줄
```

### 횡단 발견 1 — 노력 분포가 레버와 반대다

```
manage 15,702줄   ←  1년 백테스트: 관리 복잡성은 예외 없이 손해 (조기청산 −40.6%, 전부결합 −66.8%)
entry   1,204줄   ←  같은 백테스트: 유일하게 남은 레버가 진입 품질
```
**13배 차이. 가장 두꺼운 계층이 가장 가치가 미검증이고, 유일한 레버가 가장 얇다.**

### 횡단 발견 2 — "정의만 하고 배선 안 함"이 시스템적 패턴이다

Enum 멤버 **251개 중 70개(28%)** 가 `Enum.MEMBER` 형태 사용 0건.
2차 검증(src+tests+문자열)으로 확정된 완전 미사용 예:

| 항목 | src | tests | 판정 |
|---|---|---|---|
| `AnchorKind.BOOK_GAP` | 0 | 0 | **완전 미사용** |
| `AnchorKind.SESSION_RANGE` | 0 | 0 | **완전 미사용** |
| `EvidenceGroup.CROSS_ASSET_MACRO` | 0 | 0 | **완전 미사용** ← §횡단3 |
| `LevelKind.AVWAP` | 0 | 2 | 프로덕션 생산 0 |
| `LevelKind.SESSION/ROUND/PROJECTED_LIQUIDATION` | 0 | — | 프로덕션 생산 0 |
| `Timeframe.D1/W1/MO1/M30` | 0 | — | 프로덕션 사용 0 |

DB 측 동일 패턴 — 스키마만 있고 **0행**:

```
runtime.intents                      0     ← 진입 의도 원장이 비어 있음
runtime.reverse_proposals            0     ← 방향 전환 기구
runtime.reverse_proposal_transitions 0
learning.graduation_proposals        0     ← 학습이 결론을 못 냄
calibration.calibration_transitions  0
calibration.calibration_monotonicity 0
```

### 횡단 발견 3 — 프로젝트의 선언된 목적이 미배선이다

CLAUDE.md §1:
> 목적: 코인선물 자동매매 봇 — **미국 지수 관계성** + 이벤트 기반 롱·숏 방향성 매매

실측:
```
macro_observations 38,903행 수집 중
무기 96파일 소비 : macro 0 · us_index 0 · cross_asset 0 · spx 0 · nasdaq 0 · vix 0 · dxy 0
EvidenceGroup.CROSS_ASSET_MACRO : src 0 · tests 0
```
**관측층은 미국지수·매크로를 모으고, 무기 계층은 단 한 줄도 읽지 않는다.**
(정확히: 관측/레짐 계층에는 `us_session.py`·`macro_collector.py`가 있다. 끊긴 곳은 **판단층**이다.)

---

## 00 수익 주장 🔬

### ① 소유 계약
이 시스템은 **왜** 돈을 버는가 — 한 문장.

### ② 구현·배선됨
없음. 이 칸이 코드에도 문서에도 비어 있었다.

### ⑤ 틀림 — 실측 성적

| 지표 | 값 | 출처 |
|---|---|---|
| 기대값 | **−0.122R** | 포획률 캠페인 07-26 |
| gross vs 수수료 | $3.63 vs **$5.15** | 동상 |
| 수수료 / 총손실 | **71%** ($581.71 / 350체결 전량 taker) | `infra/kill.py:358-363` 주석 실측 |
| 자본 회전 | **155배** | 동상 |
| 포획률 | **39%** (MFE 1.097R → 실현 0.428R) | 동상 |
| 왕복 수수료 | **0.10R** (명목가 0.05%/편도) | 오늘 진입 5건 실측 |

```
기대값(net) −0.122R  −  cost 0.10R  →  gross ≈ −0.022R
```
**수수료를 전액 면제받아도 본전 근처다. 수수료는 증폭기이지 원인이 아니다.**

### [확정] 수익 주장 (대표님 07-29)
> **"진입 하나가 왕복 수수료(0.10R)를 넘는 순이익을 남긴다."**

달성 축 2개: **(a) 진입 품질**(02·03 소유) · **(b) 포획률**(08 소유).
**빈도 상한은 두지 않는다** — 품질 게이트가 통과시킨 만큼이 그날의 빈도.
따라오는 제약: 상한이 없으면 **품질 게이트가 유일한 방어선**이므로, 게이트 임계를 추측으로 정하면 안 된다(리플레이 선행).

---

## 01 관측 🔎

### ① 소유 계약
지금 시장이 **어떤 상태인가**. (해석·판정은 소유하지 않음 — §⑤ 참조)

### ② 구현·배선됨

| | 실측 |
|---|---|
| 공개 REST 엔드포인트 | **9종** allowlist: klines·depth·premiumIndex·openInterest·bookTicker·exchangeInfo·globalLSR·topLSR·takerRatio |
| 수급 시계열 | `observations.sqlite3` **113,685행** · 6심볼 · 9일 (OI 결측 0.01%, taker 0%, funding 2%) |
| 파생값 | `oi_delta_z` · `taker_ratio_z` · `taker_ratio_run_signed` · `price_change_frac` (`manage/flow_facts.py` **WIRED AND LIVE**) |
| 관측 스냅샷 | `observation_snapshots.sqlite3` **28,277행** (regime·overlays·levels_json·bar_flow_json) |
| 매크로 | `macro_observations.sqlite3` **38,903행** · `us_session.py`(미국 증시 세션) · `macro_calendar.py`(FOMC/CPI/NFP) |
| 뉴스·소셜·GEX | news 281 · social 11 · gex 780행 |
| 시계 | `ExchangeClock` — `/fapi/v1/time` 로 로컬 시계 보정 (2026-07-20 시계오차 사고 대응) |
| 품질 | `FreshnessPolicy`(transport/cache age) · `DataHealth`(healthy/partial/unusable) · `describe_field_fault` |

### ③ 정의만 됨
`Timeframe.M30 / D1 / W1 / MO1` — **일봉·주봉·월봉이 존재하지 않는다.**

### ④ 없음

| | |
|---|---|
| **일·주·월 지평** | 최장 관측 = H1 264봉 **11일**. 그마저 무기 요구가 아니라 VOL_SHOCK 스칼라 1개 복원용 (`observe/capture.py:79,88`). 판단에 실제 쓰이는 최장 = `A_pullback_swing` H1 50봉 = **2일** |
| **크립토 세션** | `us_session.py`는 미국 증시용. 아시아/런던/뉴욕 세션 개념 없음 |
| **심볼 간 관계** | BTC 주도·상대강도·동조이탈 없음 (엔진 상관맵은 사이징용, 시장구조용 아님) |
| **리플레이용 시각 주입** | (하니스 착수로 확인) transport 주입 이음새는 있음 — `build_runtime(transport=...)` |

### ⑤ 틀림

- **매 tick 전 구조 재계산** (`app/scan.py:785`) → 창을 넓히면 비용이 선형 증가 → 그래서 창이 11일로 좁게 유지됨. **긴 TF를 못 본 게 아니라 매번 다시 보느라 못 본 것.**
- **관측이 해석까지 소유** — `MarketRegime`(TREND/RANGE/TRANSITION)을 관측층이 생산. ADX(강도)+Hurst(지속성) 두 축이라 **방향이 없다.** 그래서 상승 추세에서 "추세 지속" 숏 무기가 통과한다(07-28 BNB 사고의 한 축).

### [확정] 처방 — 갱신 주기를 TF에 묶는다
```
W1 1~2년/주1회 · D1 1년/일1회 · H4 3~6개월/4시간 · H1 1~2개월/1시간 · M15 1~3일/매tick
```
규칙 = **갱신 주기는 그 TF의 봉 마감 주기.** 긴 TF는 사실상 공짜가 된다.

### 01 미결 논제 (8건 중 미해결)
2 수급을 진입에 쓸 것인가(**보류** — 6~12개월 표본 필요, §부록A) · 3 진입=확정봉/탈출=실시간 비대칭 · 4 심볼 간 관계 · 5 세션 · 6 해석 경계 · 7 리플레이 · 8 값 타당성 검사

---

## 02 지도(levels) 🔬

### ① 소유 계약
어디가 중요한 자리인가 + **그 자리의 전적**

### ② 구현·배선됨

| | 실측 |
|---|---|
| 생성 | `build_level_book(snapshot, config)` — 매 tick (`app/scan.py:785`) |
| 생산 레벨 | **4종**: SWING · VPVR_HVN · VPVR_POC · VPVR_LVN |
| 스윙 증거 | `SwingLevelFacts`: `touch_count` · `age_bars` · `prominence_atr` · `base_strength` |
| lookahead 규율 | `SwingTouch`가 `touched_at`(닿은 시각) / `confirmed_at`(알 수 있게 된 시각) **분리** — 설계 품질 우수 |
| naked POC | `NakedPocState` · `PocBand` · `NakedPocFact` |
| 질의 | `nearest_support` · `nearest_resistance` · `levels_between` · `invalidation_candidates` |
| **영속화** | `observation_snapshots.levels_json` **28,277행 · 채움률 100%** |
| 소비자 | `app/scan.py` · `app/manage_execution.py` |

> **정정:** 착수 초기 Claude는 "레벨 영속화 0건"이라 보고했다. `levels/` 폴더만 grep했고 `infra/observation_snapshots.py`를 누락했다. **한 각도 0건을 부재로 단정한 오류**(§3-E 위반).

### ③ 정의만 됨
`LevelKind.SESSION` · `ROUND` · `AVWAP` · `PROJECTED_LIQUIDATION` — **enum에 자리는 있고 생산 0건.**

### ④ 없음

| | |
|---|---|
| **상태** | `Level`에 active/broken/invalidated 없음. 관통돼도 다음 tick에 그냥 사라짐 |
| **결과 이력** | `touch_count`는 *선을 만든 피벗 수*. **형성 후 도달했을 때 어떻게 됐나(반응/관통/R)가 없다** |
| **구간 병합** | 겹치는 레벨 병합 로직 없음 (대표님 07-29 확정: **느슨 병합 = 겹치면 동일**) |
| **TF별 갱신 주기** | 매 tick 전량 재계산 |
| **D1/W1 레벨** | 관측 지평 11일 상한 때문에 구조적으로 불가 |

### ⑤ 틀림
`_level_id(symbol, timeframe, kind, price)` — **id에 가격이 포함.** 가격이 미세하게 달라지면 다른 레벨이 되어, **전적을 붙일 대상이 매 tick 바뀐다.** 시나리오 122건 중복과 동일 뿌리.

### 처방
1. id에서 가격 제거 → **겹침 기준 병합**으로 동일성 판정 (대표님 확정)
2. `state` + `tests[]`(도달 시각·접근 방향·반응 크기·관통 여부) 추가
3. 미배선 4종 생산
4. **2번은 지금 채점 가능** — 스냅샷 28,277행 + 1분봉 5년치로 kind별 적중률 산출

---

## 03 전략(무기) 🔬

### ① 소유 계약
이 자리·이 상황에서 **들어갈 만한가** — 점수 + 근거

### ② 구현·배선됨
- 무기 **19개** (96파일 12,656줄), 폴더당 `manifest / detectors / evaluators / blueprint`
- `registry.py` fail-closed · `spec.py` 전략↔blueprint bijection · `requirements.py`
- **`StrategyEvaluator.evaluate()` 흐름 (evaluator.py 정독):** `state != ACTIVE` → 즉시 빈 튜플 / `requirement_disqualifiers` 있으면 **detector를 아예 실행하지 않음**(조기 탈출) / LONG·SHORT **양쪽 opinion을 항상 생성**하고 미지원 side는 `unsupported_side` 실격으로 기록
- **점수 체계가 실재한다**: `score = detection.strength × detection.reliability`, 그룹별 `max` (`confluence.py:24`)
- 무기들이 점수를 **실제로 변주**한다 — `strength=clamp(...)` 9건 · `strength=quality` 5건 · `reliability=parameter` 10건 등 (상수 하드코딩은 소수)
- `MicroAnchor`: anchor_id·kind·role·band·owner_strategy_id·frame_id·observed_at·confirmed_at·expires_at
- 무기 캔들 요구 실측 최대: H1 264 / H4 50 / M15 100 / M5 40 / M3 26 (**D1·W1 0**)
- 펀딩 무기 2종: `RF4_funding_fade_scalp` · `RF6_lsr_flat_funding_scalp`

> **정정:** 착수 초기 "무기는 boolean 탐지기이고 점수가 없다"고 보고했다. **틀렸다** — 점수는 계산되고 기록된다. 문제는 §④.

### ③ 정의만 됨
- `AnchorKind.BOOK_GAP` · `WAVE` · `SESSION_RANGE` · `CHANNEL` · `EVENT_REFERENCE` — **5종 미사용**(src·tests 0)
- `EvidenceGroup.CROSS_ASSET_MACRO` — src·tests 0 + **실데이터 0건** + **요구 무기 0개**

### ④ 없음 — **가장 중요한 갭**

**점수 임계 판정이 없다. 계산해서 기록만 하고 버린다.**
```python
# confluence.py — combine_detections
scores  = _group_scores(usable)                    # 연속값 계산
missing = spec.required_evidence - frozenset(scores)   # 그룹 "존재 여부"만 확인
...
disposition = ABSTAIN if disqualifiers else CANDIDATE  # ← 점수값은 어떤 임계와도 비교되지 않음
```
점수 0.45든 0.95든 결과가 같다. 대표님 STOCKBOT SMC Scalper의 `Score L 47 / S 0 / **req 76**` — 그 `req`가 없다.

그 외: 소진(exhaustion) 판정 0건(manage 287 / strategy 0 / entry 0 / risk 0) · 상위 TF 정렬 게이트 0건 · 무기 2개(`C1_topping_reversal_swing`·`C2_bear_continuation_swing`)는 캔들 요구 선언 자체 없음

### ⑤ 틀림

**(a) 증거 그룹 6종 중 실질 가동 2~3종** — `scan_dispositions` 12,297건 실측:
```
structure              9,864 (80%)      volume_flow            553 (4.5%)
trend_momentum         6,398 (52%)      execution_liquidity     56 (0.5%)
positioning_sentiment  1,779 (14%)      cross_asset_macro        0 (0%)
합류 깊이: 1그룹 5,944건 · 2그룹 6,353건 · 3그룹 이상 0건
```
`required_evidence` 선언도 STRUCTURE 8무기 / POSITIONING_SENTIMENT 4무기뿐. **다중 증거 합류 구조를 만들어놓고 재료가 2~3종이라 합류가 얕다.**

**(b) 방향 없는 레짐 + 양방향 + HTF 정렬 없음** — `L1_fvg_reclaim_day/manifest.py`: `allowed_regimes={TREND, TRANSITION}` + `supported_sides={LONG, SHORT}` + ema/htf/align/trend_facts/direction 검색 **0건** → **상승 추세에서 "추세 지속" 숏이 무저항 발화**(07-28 BNB 사고).

---

## 04 시나리오 🔬

### ① 소유 계약
들어간다면 **어떤 도면**인가 (진입·무효화·목표)

### ② 구현·배선됨
- `materializer.py`(429줄, fail-closed) · `models.py`(495) · `feasibility_builder.py`(207) · `arbiter.py`(200) · `edge.py`(173) · `blueprint.py`(146) · `feasibility.py`(104) · `geometry.py`(91) · `registry.py`(46)
- `materialize_scenario` 자체 기각 코드 **9종**: REJECT(`symbol_mismatch`·`strategy_blueprint_mismatch`·`side_unsupported`·`opinion_abstained`·`frame_mismatch`) / DEFER(`required_anchor_missing`·`market_state_unsupported`·`level_book_degraded`·`data_unusable`)
- `_build_exit_policy` → `thesis_kind`·`runner_fraction` 검증, `_build_management_charter` → ATR·regime 확인(RANGE 분기 존재)
- 도면 실물(07-28 BNB): `blueprint_id`·`charter_spec`(thesis_kind·exit_style·max_holding·add_units·kind_giveback_mult)·`invalidation`(anchor_id·boundary·noise_buffer·observation_rule)·`legs[].band/trigger`·`payoff.targets`(VPVR HVN 앵커)·`allocation`
- `scenarios` 793행 · `scenario_legs` 904행 영속
- **`fvg_anchor_width_below_noise` 게이트가 실재하고 작동한다 — 1,923건 기각.** 노이즈 대비 폭 검사가 이미 있다.

### ③ 정의만 됨
- **`EdgeEstimate`(edge.py 173줄)** — 비용차감 기대값·`net_r_lcb`·`n_eff`·졸업·캘리브레이션 등급 A/B/C. **진입 경로 소비 0건.** (`manage_execution._scenario_target_near_edge`는 *기하학적* edge로 동명이의)
- `ArbitrationAction.SELECT_ONE/SELECT_SET`(src 1=정의 자리) · `FeasibilityQuality.DEGRADED/UNUSABLE`

### ④ 없음
- **구간에서 파생되는 분기 표현 불가.** 무기 1개 = 시나리오 1개(bijection)라 "거부/돌파+유지/돌파 후 리테스트/가짜돌파 후 반전"을 담을 수 없다. 07-28 BNB: 569 구간에 숏 시나리오 74건, **돌파 시나리오 0건.**
- **진입가~무효화선 거리 하한 없음.** `fvg_anchor_width_below_noise`는 *앵커 폭*을 검사하지 *진입가와 무효화선의 거리*를 검사하지 않는다 — 07-28 건은 밴드가 0.89로 충분히 두꺼웠고(통과) 진입이 밴드 밖(568.9431 > 상단 568.78)에서 나면서 무효화선까지 0.0594만 남았다. **게이트는 있는데 검사 대상이 다르다.**

### ⑤ 틀림
- **동일 셋업이 매 tick 새 시나리오로 생성** → active 최대 **122건**(BNBUSDT long A_pullback_swing). `app/types.py:181` 자백: *"scenario_id embeds frame_id … frame-independent setup dedup is an I-3c decision"*
- 도면이 자기 노이즈 완충(0.2225)의 **1/4 지점**(0.0594)에 진입을 그렸다 — 정의상 노이즈에 죽는 자리
- **최대 기각 사유가 자기 데이터 요구다**: `required_field_event_stale:taker_buy_sell_ratio` **4,166건**. `RF3_crowd_fade_scalp` 한 무기가 자기 평가의 **49.3%(4,166/8,454)를 데이터 신선도로 자폭.** 요구 `max_event_age_seconds=600` vs 실제 taker 갱신 주기 **295.7초**(5분 버킷) → 여유 305초뿐이라 API 반영 지연에 상시 걸린다. **요구 신선도가 데이터 특성에 맞춰지지 않았다.**

기타 실측 기각 상위: `fvg_anchor_width_below_noise` 1,923 · `unsupported_side` 1,591 · `required_candles_stale:15m` 1,189 · `pullback_geometry_incomplete` 484 · `opinion_anchor_not_broken` 193 · `a5_no_valid_target` 177 · `rf6_short_stop_invalid` 138 · `pattern_target_missing` 123

---

## 05 진입 🔬

### ① 소유 계약
도면 조건이 **지금 충족됐나**

### ② 구현·배선됨
- `trigger.py`(238) · `invalidation.py`(190) · `watcher.py` · `models.py`(quantity-free EntryIntent) · `idempotency.py` · `lifecycle.py`
- 트리거 평가기 5종: `touch_reclaim` · `mark_inside_band` · `new_closed_reclaim` · `closed_reclaim_at_or_after_not_before` · `ladder_add_never_arms`
- **무효화 계층이 제대로 있다**: `InvalidationEvaluatorRegistry` · `closed_boundary_invalidation_evaluator`(확정봉 종가 기준) · **`closed_boundary_invalidation_decisive`(돌파 크기로 결정성 판정)** — 07-24 청산 과민 캠페인 S1의 산출물
- `LegState` **15종** + 전이표 **19개** 정의 (WAITING→APPROACHING→ARMED→INTENT_EMITTED→RISK_DENIED/APPROVED→SUBMISSION_PENDING→WORKING→PARTIALLY_FILLED→FILLED, 그리고 CANCEL_PENDING/CANCELLED/REJECTED/INVALIDATED/EXPIRED)

### ③ 정의만 됨 — **상태기계가 절반에서 멈춘다**

`scenario_legs` 953건 실측 상태 분포:
```
intent_emitted  410 (43%)      ← 여기서 멈춤
expired         355 (37%)
waiting         111
approaching      60
invalidated      16
armed             1            ← 무장 상태를 거의 안 거침
```
**`approved`·`submission_pending`·`working`·`partially_filled`·`filled`·`risk_denied`·`cancel_pending`·`cancelled`·`rejected` 전부 0건.**
전이표 19개 중 절반 이상이 한 번도 발생하지 않는다. **체결은 실제로 나는데(`shadow_account_fills` 421행) leg 상태는 전진하지 않는다.**
동일 뿌리: `runtime.intents` **0행** — 진입 의도가 한 줄도 기록되지 않는다(복기의 1차 재료 부재).

`EntryEventType` 7종(`RISK_DENIED`·`RISK_APPROVED`·`SUBMISSION_PENDING`·`ORDER_WORKING`·`CANCELLED`·`REJECTED`·`LATE_FILL`) 및 `LegState.PROTECTIVE_RECONCILE_REQUIRED` 미사용.

### ④ 없음
- 무장(arm) ~ 체결 사이 **재확인 없음**
- **재진입 쿨다운** — `infra/kill.py:358-363`이 자백: *"per-symbol RE-ENTRY COOLDOWN … belongs to the MK-1 fee-surgery slice, not to this threshold"* = 미구현임을 코드가 명시

### ⑤ 틀림
```python
# entry/trigger.py:126
def mark_inside_band_evaluator(leg, side, snapshot):
    del side                                        # ← 방향조차 안 봄
    inside = leg.band.low <= mark <= leg.band.high   # ← 판단의 전부
    return TriggerAssessment(inside, inside, refs, {"mark": mark})
```
**진입 전 판단 = 부등식 1줄.** 07-28 실체결 568.9431은 자기 밴드 상단(568.78)마저 초과했고 아무도 재확인하지 않았다.

**`expired` 37%** — 무장 후 `max_wait_seconds=900`(15분) 만료가 두 번째로 큰 종착지. 미리 배치해두고 기다리는 구조가 아니라 15분 안에 들어가거나 버리는 구조.

---

## 06 리스크 🔬

### ① 소유 계약
이 주문이 **안전 한도** 안인가 · 크기는 얼마인가

> **정정(중대):** 착수 초기 "거부 사유 전수 = kill_entries·heat_unknown·risk_capacity_exhausted 3개뿐, 자리 품질 판정 0개"라고 보고했다. **틀렸다.** `edge_value|compute_edge|edge\(` 로 grep해 `edge.graduated` 같은 **속성 접근을 전부 놓쳤다.** 실제 관문은 훨씬 정교하다.

### ② 구현·배선됨

`models.py`(744) · `portfolio_reducer.py`(705) · `management.py`(560) · `sizing.py`(450) · `engine.py`(357) · `hazard_sizing_policy.py`(278) · `units.py`(119) · `heat.py`(118) · `liquidation.py`(107) · `edge_policy.py`(89)

**`evaluate_entry_intent` 실제 검사 (15+):**
```
intent_payload_digest_mismatch · intent_stale
edge_not_selectable · edge_style_mismatch · edge_cell_key_mismatch · edge.fresh_and_matched
risk_style_unconfigured · execution_not_feasible
if edge.graduated:  edge_not_selectable_after_current_cost   ← 비용차감 후 net_r_lcb ≤ 0 이면 거부
                    edge_capacity_unavailable
portfolio_snapshot_from_future · portfolio_snapshot_stale · protection_debt
intent_already_reserved
셋업 중복 방지(V2 duplicate_position_guard 이식) — 동일 심볼 기존 포지션/외부 시나리오 예약 시 거부,
  same-group leg2/ADD 는 carve-out
```

**→ 대표님 수익 주장("진입 하나가 수수료를 넘는 순이익")이 이미 코드에 있다.** `EdgeEstimate`는 미배선이 아니라 **06에서 소비된다.**

`isolated_stop_leverage_cap` — 레버리지를 ceiling부터 1까지 내리며 `equity_at_stop ≥ maintenance_margin + required_buffer` 를 만족하는 최대값 탐색. 청산버퍼 기본 `liquidation_buffer_fraction=0.01`.
`risk_decisions.sqlite3` **9,413행** 영속 (verdict·reasons_json·sizing_outcome·sizing_candidates_json·quantity·notional·leverage·initial_margin·row_digest)

### ③ 정의만 됨 / 잠들어 있음

**기대값 게이트가 `edge.graduated` 조건부라 발동하지 않는다.**
```
risk_decisions 9,413건 중 edge_not_selectable* 계열 = 0건
learning.graduation_proposals = 0행
calibration_observations = 176행 (셀로 나누면 졸업 임계 미달 추정)
```
**"미배선"이 아니라 "배선됐는데 표본 부족으로 잠들어 있다."** 처방이 완전히 다르다 — 배선이 아니라 **표본 축적**이 필요하다.

### ④ 없음
- 자리 품질(구조·소진·접근 성격)을 묻는 항목은 여전히 없다. 06이 소유할 계약은 아니지만, 03이 점수 임계를 안 두므로 **시스템 전체에 품질 게이트가 없다**는 결과는 같다.

### ⑤ 틀림

**(a) 승인율 1.8% — 그리고 거부의 87%가 자리 품질이 아니라 용량 포화**
```
verdict:  deny 9,282  /  allowed 170

symbol_position_exists         3,524 (38%)
liquidation_buffer_unavailable 2,428 (26%)
no_addable_quantity            2,148 (23%)   ─┐ 합계 8,100 = 87%
kill_entries                     702 (7.6%)   │  전부 "이미 차 있다"
target_reward_under_fee_floor    150 (1.6%)  ─┘
add_below_min_unit                26 · protection_debt 조합 48 · below_venue_minimum 13
```

**(b) `liquidation_buffer_unavailable` 은 이름이 원인을 오도한다 — 실제는 증거금 소진**

거부건 `sizing_candidates_json` 실측: `cluster_heat`·`execution_capacity`·`group_budget`·`portfolio_heat`·`symbol_notional`·`trade_risk`·`venue_bracket` 이 **전부 양수**(trade_risk 4,078~9,179). 승인건은 여기에 **`margin_capacity`(134~3,120)** 가 추가된다 — 이 키는 `safe_leverage` 계산 **후에** 붙으므로 거부건엔 없다.

`isolated_stop_leverage_cap`은 `available_margin_cash <= 0` 이면 즉시 0을 반환하고, 레버리지 1배 부등식(`1 − stop_fraction ≥ mmr + 0.01`)은 stop_fraction≈0.01·mmr≈0.004~0.01 에서 거의 항상 성립한다.
→ **`safe_leverage < 1`의 실제 원인은 잔여 증거금 0.** 청산 버퍼 문제가 아니다.

운영자·개발자가 로그를 보면 "청산 버퍼 계산 실패"로 읽지만 실제는 "자본 포화"다. **거부 사유 명명이 진단을 오도한다.**

**(c) 함의 — 사이즈 확대 계획과 직결**
승인율 1.8%의 정체가 "좋은 자리가 없어서"가 아니라 **"이미 꽉 차서"**다. `target_notional_fraction=1.0`·`max_total_margin_fraction=0.50`·심볼당 1포지션 제한 아래에서 6종목이면 금방 포화한다.
→ 사이즈를 키우면 포화가 더 빨라진다. **"적게·크게" 로 갈지 "많이·작게" 로 갈지가 06의 정책 결정이며 아직 명시적으로 정해진 바 없다.**

**(d) `target_reward_under_fee_floor` 150건 — 수수료 바닥 게이트는 이미 있다**
착수 초기 "수수료 바닥 검사가 없으니 신설하자"고 제안했으나 **이미 존재하고 작동 중**(9번째 정정). 다만 검사 대상은 *목표 보상*이지 *진입가~무효화선 거리*가 아니다(§04④와 동일 구조의 갭).

---

## 07 실행 🔬

### ① 소유 계약
체결 · 보호주문 배치 (판단 일체 미소유)

### ② 구현·배선됨

`models.py`(959) · `shadow.py`(587) · `lifecycle.py`(423) · `queue_model.py`(399) · `protection.py`(208) · `approval.py`(31)

- `simulate_aggressive_fill`(shadow.py:180) — 공개 호가 기반 **결정론적 taker 체결**. 호출: `app/entry_execution.py:795` · `app/manage_execution.py:4132`
- `simulate_protective_triggers`(shadow.py:372) · `_trigger_fill_price`
- **`ShadowBook`에 coherent watermark** — 미래 유동성으로 과거 결정을 채우는 lookahead를 구조적으로 차단
- 체결 비용 부호 규약 통일: `positive = adverse to us` (maker/taker 단일 부호)
- `app/fees.py` — 수수료 회계 SSOT
- 실측: `execution_events` 6,489 · `execution_projections`/`execution_order_facts`/`effect_outbox`/`effect_approvals` 각 2,006 · `shadow_account_fills` 421행

**정책1(실거래 절대 차단) 방어 — 실측 확인, 4겹 defence-in-depth** (`observe/sources/urllib_transport.py:170~190`)
```
1. request.method != "GET"                → 거부 (공개 REST는 GET only)
2. scheme / netloc 화이트리스트 검증
3. 경로 화이트리스트 재검증 (빌더가 이미 했어도 다시)
     주석: "A hand-built PublicRestRequest (bypassing the builder) that points at
            /fapi/v1/order or /account on the *same* host must never reach the wire."
4. credential-like 헤더 거부 (api-key / bearer / cookie 가 실리면 인증돼버리므로)
```
`signature`·`api_key` 출현 전수 확인 → **전부 금지 목록·마스킹 대상**(`infra/market_data.py:38,40` 금지 헤더 / `learn/events.py:14,18` 로그 마스킹 / `manage_execution.py`는 "port signature" 동음이의).
**HMAC 0건 · listenKey 0건 · X-MBX-APIKEY 0건 · /fapi/v2/account 0건. 누수 없음.**

### ③ 정의만 됨 — **수수료 문제의 해법이 배선만 안 된 채 완성돼 있다**

**`simulate_passive_fill`(queue_model.py:282, 파일 399줄) — 호출부 0건.**
`src` 4건은 전부 `execute/__init__.py` export(2) + 자기 docstring 참조(2), `tests` 2건.

머리말이 완성도를 말한다:
> *"Deterministic public-data passive (maker) queue fill simulator. X7 mirrors the X6 aggressive shadow — `ShadowBook` supplies acceptance-time depth, `PublicTrade` supplies trade-through prints. No new event types (no dualization). Back-of-queue: at acceptance we sit behind the entire visible resting depth. Conservative direction is single — every ambiguity resolves against us."*

큐 위치·trade-through·보수적 타이 해소까지 구현돼 있다. **X6(taker)와 X7(maker)이 쌍으로 설계됐는데 X7만 배선되지 않았다.**

그 외: `ProtectionEventKind._TERMINAL`

### ⑤ 틀림

**(a) 전량 taker — 그리고 해법이 이미 있다**
```
실측 liquidity_role
  taker  reduce 149 · entry 136 · add 62 · protect 4      = 351건
  maker  0건
  (빈값) protect 70                                        ← 보호주문 체결은 role 미기록
```
수수료가 총손실의 **71%**($581.71/350체결)인데, maker 경로를 배선하면:
```
taker 0.05% → maker 0.02%   왕복 cost_r 0.10R → 0.04R
기대값 −0.122R → −0.062R    (다른 변화 없이 산술만으로 절반 개선)
```
※ 단 maker는 미체결 위험이 있어 **체결률 저하가 실현 기회를 깎는 반대 효과**를 함께 재야 한다. `simulate_passive_fill`이 back-of-queue 보수 가정이므로 그 측정이 가능하다.

**(b) `protect` 70건의 `liquidity_role` 미기록** — 보호주문 체결이 maker인지 taker인지 원장에 남지 않아 수수료 귀속이 불완전하다.

**(c) 밴드 밖 체결을 막는 재확인 없음** (§05⑤와 동일 뿌리)

---

## 08 관리 🔬 — 최대 계층, **상당 부분이 미발화**

### 규모 대비 산출
```
15,702줄 · 28파일  →  상황 15종 분류  →  액션 5종  →  그중 72%가 hold
service.py 2,377 · reverse.py 1,174 · adds.py 1,102 · journal.py 1,078 · payoff.py 1,001
intent.py 983 · charter.py 932 · priority.py 607 · evidence.py 589 · barrier_facts.py 578
secondary.py 569 · signal_exit.py 504 · flow_facts.py 484 · disqualifiers.py 419 · soft_facts.py 402
```

### 실측 — 정의 vs 발화 (`manage_decisions` 26,977행)
```
Situation    27종 정의  →  15종 발화  ·  12종 한 번도 발화 안 함
ManageAction  9종 정의  →   5종 발화  ·   4종 미발화(exit_only·protect_or_exit·rearm_protection·cancel_resting)
_POLICY 격자 26항목 (P0:3 P1:3 P2:4 P3:7 P4:7 P5:3)

situation 분포                      action 분포
no_material_change       16,824      hold          19,337 (72%)
secondary_signal_supports 3,444      add_partial    2,703
regime_transition         2,194      tighten_stop   2,690
trend_alive               1,490      partial_exit   2,314
macro_favorable_hold      1,047      full_exit         65
healthy_pullback            808
invalidation_zone_approached 633 · scenario_expired 171 · time_budget_exhausted 104
adverse_liquidity_shift 102 · planned_ladder_ready 92 · exhaustion_giveback 67
signal_decay 57 · structural_invalidation 45 · profit_barrier_rejection 14
```

### ③ 정의만 됨 — **미발화 12종**

| 안전 계열(안 나는 게 정상) | 문제 계열 |
|---|---|
| `liquidation_imminent` · `exchange_degraded_with_position` · `protection_debt` · `kill_exit_required` | **`tp1_reached` 0건** · **`breakeven_earned` 0건** · **`target_zone_reached` 0건** · **`pyramid_proof_ready` 0건** · **`reversal_evidence` 0건** · `thesis_disqualifier_fired` · `event_window_approaching` · `scale_in_invalidated` |

**26,977개 결정 동안 포지션이 TP·본절·목표존에 도달한 적이 단 한 번도 없다.**
→ 포획률 39%의 실체: 목표를 못 잡는 게 아니라 **애초에 목표까지 못 간다.**

**방향 전환 기구 전체가 죽어 있다 (3중 정합):** `reverse.py` **1,174줄** · `reverse_proposals` **0행** · `reversal_evidence` **0건**.

`manage/llm.py` — `clamp_management_proposal()`만 존재, **제안 생산자 없음**(런타임 미배선, 봇 관리 판정은 100% 결정론적). `ProposalSource.LLM_CLAMPED`·`DETERMINISTIC_HARD`·`LifecycleState.TREND_ALIVE`·`EXIT_PENDING` 미사용.

### ② 구현·배선됨 (실제로 도는 것)
- `service.py` 1-tick 오케스트레이션(`ManageFrame`→`ManageTickPlan`) · `priority.py` 위험감소 우선순위 격자(P0~P5, `is_exit_substitute_tighten`·conviction alternate 포함)
- `classifier.py`(상황 분류) · `conviction.py` · `outlook.py` · `signal_health.py` · `payoff.py`(winner 크게) · `stops.py`(no-retreat) · `adds.py` · `soft_facts.py` · `disqualifiers.py` · `barrier_facts.py` · `secondary.py` · `charter.py` · `kill_counterfactual.py`
- **`flow_facts.py` WIRED AND LIVE** — `oi_delta_z`·`taker_ratio_z`·`taker_ratio_run_signed`·`price_change_frac` 를 `bootstrap.py:602` 주입으로 매 프레임 소비
- **매크로가 여기서는 쓰인다** — `macro_favorable_hold` **1,047건**. (§횡단3의 "macro 소비 0"은 **무기 한정**이며 관리층은 소비한다 — 정확히 하면 *진입 판단에 없고 관리 판단에 있다*.)
- `manage_decisions` 26,977 · `evidence_events` 34,318행 영속

### ④ 없음
**스타일 승격(단타→스윙) 기구 없음.** `scenario/materializer.py:184` `determine_exit_style(...)`이 **진입 전** 스타일·`max_holding_seconds`를 확정하고 이후 불변.
→ *"단타로 들어갔는데 잘 떨어지면 계속 홀딩"* 이 구조적으로 불가능.

### ⑤ 틀림 — 1년 백테스트가 말하는 것 (§부록B)
고정 SL −1R + 고정 TP 2R 뼈대에 **무엇을 더해도 나빠졌다**:
```
기준(단순)                0.641R  승률 60.8%
+구조 무효화 조기청산       0.637R  승률 79.8%   −0.6%
+taker 무효화 조기청산      0.381R  승률 87.9%  −40.6%   ← 승률 함정
+taker 우호시 홀딩          0.563R              −12.2%
+전부 결합                 0.213R  승률 88.6%  −66.8%
```
**조기청산 계열은 승률만 올리고 돈을 깎는다.** 실측 포획률 39%는 되돌림 허용 0.7~1.0R 구간에 해당(= 관리가 약 0.8R에서 손을 놓는다).
※ 이 결론은 **피벗 진입(완벽 타이밍) 가정** 위에 있으며 모델-독립 검증 진행 중.

**해석:** "15,702줄이 가치 미검증"이 아니라 **"상당 부분이 미발화이고, 발화하는 부분은 백테스트에서 순손해"** 가 정확한 진단이다. 다만 미발화 안전 계열(kill·protection_debt·liquidation)은 **안 나는 것이 정상**이며 제거 대상이 아니다.

---

## 09 학습 🔬

### ① 소유 계약
우리가 **틀린 지점**은 어디였나 → 상위 계층으로 환류

### ② 구현·배선됨
```
calibration.py 1,505 · scan_disposition.py 1,285 · exit_review.py 1,007 · attribution.py 701
risk_decisions.py 587 · ledger.py 331 · graduation_proposals.py 305 · acceptance.py 207
events.py 200 · trials.py 118 · effective_n.py 107 · point_in_time.py 46
```

**`point_in_time.py`(46줄) — lookahead 방지의 교과서적 구현**
```python
observed_at   # 언제 일어났나
available_at  # 언제 우리가 알 수 있었나        ← 분리가 핵심
if available_at < observed_at: raise           # 미래 가용 금지
latest_available(...): available_at <= decision_at 인 것만 후보
```
이 규율이 원장까지 배선돼 있다 — `scan_dispositions`에 `first_available_at`·`last_available_at` 컬럼 존재.
02의 `SwingTouch.touched_at/confirmed_at` 분리와 같은 계열의 설계 품질.

**`scan_dispositions` 38,481행 — 기각 원장이 이미 완비**
컬럼: symbol·strategy_id·side·style·regime·disposition·reason·reasons_json·opinion_fired·observation_count·config_digest·code_digest·arsenal_digest·first_opinion_id·first_scenario_id·first_detection_count·**first_group_scores_json**·first_detail_json
> **정정:** 착수 초기 "기각 로그가 없어 놓친 자리를 못 배운다"고 보고했다. **틀렸다.**

기타: `exit_reviews` 131행(verdict·regret_kind·realized_net_r·markout_final_r·capture_ratio) · `calibration_observations` 176행 · `manage_decisions` 26,977 · `evidence_events` 34,318 · `risk_decisions` 9,413

### ③ 정의만 됨 — **이중 잠금: 학습이 결론을 낼 수 없다**

```
graduation_proposals        0행
calibration_transitions     0행
calibration_monotonicity    0행
AcceptanceDisposition.ACCEPT/REJECT/INCONCLUSIVE   src 1(정의 자리)
GraduationState.BOOTSTRAP
```

**잠금 1 — 설계상 record-only.** `calibration.py:78-79`:
> *"record-only: `evaluate_graduation_candidates` → proposals store, **applying nothing**, so **every cell is ungraduated** and `lookup` returns the bootstrap edge regardless of these numbers."*

`:1105` *"the live `lookup` stays byte-identical (still ungraduated → bootstrap edge)"* · `model_version="bootstrap-ungraduated-v1"`.
**그리고 record-only를 푸는 스위치가 코드에 없다** — `grep record_only|apply_graduat|enable_graduat|graduation_enabled` 결과는 전부 *"record-only lane **cadence**"*(주기 설정)뿐. **코드 변경 없이는 영원히 record-only.**

**잠금 2 — 표본도 부족.** `minimum_cell_n_eff = 100.0` vs 실제 최대 셀 **27건**:
```
A6_breakdown_short_swing / transition / short / swing   27
A5_htf_day_pullback      / transition / long  / day     25
RF6_lsr_flat_funding_scalp/transition / short / scalp   19
L1_fvg_reclaim_day       / transition / long  / day     18
```
셀 차원 = `strategy_id × regime × side × style` → 19무기×3레짐×2사이드×3스타일 = 최대 342셀.
**셀이 잘게 쪼개져 표본이 모이지 않는다.** 가장 활발한 셀도 100 도달까지 최소 1~2개월(유효표본 n_eff는 상관 보정되므로 더 오래).

**연쇄 결과:** `edge.graduated` 영원히 False → **06의 `edge_not_selectable_after_current_cost`(비용 차감 후 기대값 게이트)가 구조적으로 발동 불가.**
> **정정(06):** 앞서 "표본 부족으로 잠들어 있다"고 했으나 정확히는 **"record-only 설계 + 표본 부족"의 이중 잠금**이다. 표본만 쌓여도 안 켜진다.

### ④ 없음
**기준(criterion) 채점 없음.** `exit_review`가 채점하는 것은 *매매 결과*(verdict·regret_kind·capture_ratio·markout)다.
대표님이 요구한 복기는 *"이 기준으로 구간을 그렸는데 틀렸다, 이렇게 보완해야겠다"* — 즉 **그린 기준 자체의 채점**이며 존재하지 않는다.
(재료는 있다: `observation_snapshots.levels_json` 28,277행 + 1분봉 5년치 → kind별 적중률 사후 산출 가능)

---

## 10 인프라 🔬

### ① 소유 계약
영속·안전·설정·복구 — 판단 계층이 딛고 설 지반

### ② 구현·배선됨
```
effect_store.py 5,859 · kill.py 1,567 · scenario_store.py 1,317 · telegram_desk.py 1,286
notify.py 1,263 · reverse_store.py 611 · config.py 480 · decision_journal.py 409
observation_snapshots.py 400 · gex_observations.py 390 · flow_observations.py 330
macro_observations.py 257 · news_observations.py 218 · (+ endpoints·market_data·recovery·
ownership·process_lock·health·deribit_endpoints·macro_endpoints 등)
```

**`kill.py` — 축별 네임스페이스 + 안전 불변식이 정교하다**
```
축: manual: · entry_rate: · add_rate: · reducer: · daily_loss: · drawdown: · recovery: · worker_critical:
FORBIDDEN_EXIT_KILL_PREFIXES   — 이 축들은 절대 포지션을 flatten 하지 못한다
                                 (freq-kill 오발이 포지션을 청산하는 것을 구조적으로 차단)
DEFAULT_EXIT_FLATTEN_PREFIXES  = {manual:, daily_loss:}   — 전량 청산은 이 둘만
clear_if_reason(...)           — 네임스페이스(`prefix:`) 단위 단일 release primitive
```
**코드가 자기 사고 이력을 담고 있다** (`kill.py:58-70`):
> *대표님 2026-07-21 판정("섀도우에서 보수적으로 갈 필요 없다"): 운영 실패로 트립된 킬은 RELEASABLE 해야 한다. 이전에는 reducer 축에 release path가 아예 없어 일시적 실패 하나가 진입을 영구 latch 했다 — **실측 2026-07-20~21: 19시간 latch, 4,534/4,535 판정이 `kill_entries`로 거부.***

금융·레이트 축(`daily_loss:`/`drawdown:`/`entry_rate:`/`add_rate:`)은 **의도적으로** release 대상에서 제외.
현재 상태 실측: `kill_entries=0` · `kill_epoch=160` (정상).

**`config.py` — 조용한 무시가 없다**
`NUMERIC_TUNING_KEYS`(frozenset) + `NUMERIC_TUNING_BOUNDS`(범위) SSOT. 미등록 키·범위 밖 값·중복 심볼·빈 전략 id → **전부 `raise`로 부팅 실패.** 오타가 조용히 기본값으로 흡수되지 않는다.

**`effect_store.py`(5,859줄)** — *"Atomic reservation, approval, and effect-outbox persistence"*. 구조확정 2의 **mutation 단일경로**를 떠받치는 원장(예약→승인→아웃박스). `effect_approvals`/`effect_outbox`/`execution_projections`/`execution_order_facts` 각 2,006행 · `binding_telemetry` 29,284행.

**관측 sink 분리 설계** — `flow_observations.py` 머리말이 이유를 명시: 스캔 레인(~2s/심볼)과 관리 레인의 쓰기 잠금이 서로를 막지 않도록 **전용 sqlite 파일 + WAL + 짧은 connect timeout + op당 새 연결**. 실제로 17개 sqlite 파일로 분리돼 있다.

### ③ 정의만 됨 — **죽은 기구가 배선까지 완료된 채로 있다**

**`reverse_store.py` 611줄** — `bootstrap.py:86`에서 import·조립되고 `entry_execution.py:275`가 참조하는데 **`reverse_proposals` 0행**.
08의 `reverse.py` 1,174줄 + `reversal_evidence` 0건과 합치면:
```
reverse.py 1,174 + reverse_store.py 611 = 1,785줄
배선 완료 · 트리거 0건 · 원장 0행
```
**입구(상황 판정 `reversal_evidence`)가 한 번도 열리지 않아 하류 전체가 죽어 있다.**

그 외 `Enum.MEMBER` 형태 미사용: `RecoveryAction.ALLOW_NEW` · `RecoveryState.BOOTSTRAP/RECOVERING/RECONCILING/PROTECTIVE_ONLY` · `RuntimePhase.STARTING/RECONCILING/STOPPING` · `WorkerState.*` 4종 — **상태기계 멤버가 문자열 경유로 쓰일 수 있어 개별 확인 필요(미확정).**

### ② 특기 — 리플레이 이음새가 이미 있다
```python
def build_runtime(config, *, base_path, transport: Optional[PublicRestTransport] = None, ...)
    """... ``transport`` is injected as a fake under test."""
```
`PublicRestTransport` = `fetch()` **단 하나**. 구현 예시 `tests/auto_trade/scan_fixtures.py:124 FakeScanTransport`.
→ **무기 재구현 없이 실제 코드를 과거 데이터로 돌릴 수 있다** (하니스 착수로 실증: scan tick 구동 확인, ~500ms/tick).

### ⑤ 틀림
- 거부 사유 명명이 원인을 오도하는 사례가 06에 있다(`liquidation_buffer_unavailable` = 실제로는 증거금 소진). 인프라 계층의 명명 규율이 판정 계층까지 일관되지 않는다.

---

## app 조립·오케스트레이션 🔬

계층이 아니라 **조립·실행 레인**. 판단을 소유하지 않는 것이 계약이다.

### ② 구현·배선됨

```
manage_execution.py 5,859 · entry_execution.py 1,371 · scan.py 1,276 · bootstrap.py 1,019
ticks.py 897 · exit_execution.py 730 · venue_bracket.py 416 · worker_group.py 364
flow_reader.py 349 · entry_service.py 339 · boot.py 268 · types.py 256 · gamma_pin.py 237
watch.py 228 · runtime.py 223 · supervisor.py 216 · composition.py 205 · __main__.py 200
fees.py 167 · snapshot_registry.py 116 · loops.py 98 · ports.py 84 · reservation_reader.py 32
```

**레인 11개와 기본 주기 (`worker_group.py._build_loops`)**
```
scan   30s   ← 시나리오 생성 주기 (= 중복 122건이 약 61분치라는 뜻)
watch   5s · entry 5s · exit 5s · manage 5s
kill   10s · clock 60s · macro 120s
calibration 300s · exit_review 300s · graduation_proof 300s
```
전부 `app.*_interval_seconds` 다이얼로 조정 가능(`NUMERIC_TUNING_BOUNDS` 0~3600s). non-critical 레인(clock·calibration)은 실패해도 에스컬레이트하지 않는다 — 주석에 *"a dead clock loop degrades to the old system rather than stopping the new one"*.

**계층 경계를 지킨다** — `manage_execution.py` 머리말이 스스로 선언:
> *"the 08 hard-fact judgment lane wired to concrete ports … **assembly only — this module invents no fill economics of its own**"*
> `read_open_protective_positions(10) → assemble ManageFrame → **run_manage_tick(08 pure: classify→resolve→lifecycle→directive)** → execute the plan`

모듈 상수 실측: manage_execution 13개 · entry_execution 6개 · scan 10개. **정책·임계가 app으로 새지 않았다.**

**안전 불변식이 실행 레인에 박혀 있다**
```
F2 reduce-first — protection is never dropped before its replacement
  FULL_EXIT/EXIT_ONLY  → 시장가 REDUCE 먼저, 그 다음 고아 레그 취소
  PARTIAL_EXIT(TP1)    → 부분 REDUCE 먼저(기존 브래킷이 잔여 보호 유지) → 잔여 STOP 재무장 → 구 레그 취소
  REARM/PROTECT_OR_EXIT→ 목표 위치에 이미 유효 STOP 있으면 no_change (F6 churn 방지)
  No real orders / no signing — 모든 reduce fill 은 결정론적 공개호가 aggressive-fill
```

`bootstrap.py` composition root(주입 지점 `transport=`) · `composition.py` weapon assembly · `supervisor.py` 워커 감독 · `flow_reader.py` 수급 파생 리더 · `fees.py` 수수료 SSOT · `venue_bracket.py` 거래소 수량 필터 · `gamma_pin.py` GEX.

### ⑤ 관찰
- **scan 30s** 가 시나리오 중복 생성 속도를 정한다(§04⑤). 주기를 늘려도 중복은 느려질 뿐 사라지지 않는다 — 원인은 주기가 아니라 `scenario_id`에 `frame_id`가 박힌 것.
- **entry 5s** 가 `kill.py` 의 runaway 산식 근거("6 claims/tick, 12 crossing in 2 ticks ≈ 10s").
- `venue_bracket.py` 는 `exchangeInfo` 실패 시 **보수 폴백**(최소수량 ×2 편향)으로 degrade — 리플레이 하니스에서 이 경로가 실제로 관측됐다.

---

## 감사 총평 (2026-07-29 1차 완료)

### 계층별 깊이
```
🔬 정독 완료 : 00 · 02 · 03 · 04 · 05 · 06 · 07 · 08 · 09 · 10
🔎 구조+실측 : 01 (8논제 중 1건만 확정, 7건 미결)
📋 미착수    : app(24파일 14,999줄) — 계층이 아니라 조립·오케스트레이션이라 별도 취급 필요
```

### 이 시스템의 진짜 상태 — 한 문장
> **재료는 대부분 만들어져 있고, 판정과 배선이 끊겨 있다.**

품질 높은 부품이 많다 — PIT 규율(`available_at`), lookahead 분리(`touched_at`/`confirmed_at`), 킬 축 네임스페이스와 exit-flatten 불변식, 4겹 정책1 방어, 조용한 무시 없는 config, sink 분리 설계, X6/X7 체결 시뮬 쌍, 26항목 액션 격자.
그런데 **연결이 끊긴 지점이 반복해서 같은 패턴**이다.

### 확정된 ③(정의만 됨) 주요 목록
| 계층 | 항목 | 규모 |
|---|---|---|
| 01 | `Timeframe.D1/W1/MO1/M30` | 일·주·월봉 부재 |
| 02 | `LevelKind.SESSION/ROUND/AVWAP/PROJECTED_LIQUIDATION` | 4종 생산 0 |
| 03 | `AnchorKind` 5종 · `EvidenceGroup.CROSS_ASSET_MACRO` | 무기 소비 0 |
| 04 | `EdgeEstimate` (06에서 소비되나 graduated=False로 무력) | 173줄 |
| 05 | `intents` 0행 · `EntryEventType` 7종 · LegState 11종 미도달 | 상태기계 절반 |
| 07 | **`simulate_passive_fill`** | **399줄, 호출 0** |
| 08 | `reverse.py` · `pyramid_proof_ready` · `tp1_reached` · `breakeven_earned` · `target_zone_reached` | 1,174줄 + 5상황 |
| 09 | `graduation_proposals`·`calibration_transitions`·`calibration_monotonicity` | 전부 0행 |
| 10 | `reverse_store.py` | 611줄, 0행 |

### 가장 무거운 사실 3개
1. **26,977개 관리 결정 동안 TP·본절·목표존 도달이 0건.** 포획률 39%는 "목표를 못 잡는" 문제가 아니라 **"목표까지 못 가는"** 문제다.
2. **거부의 87%가 용량 포화**(symbol_position_exists + 증거금 소진 + no_addable_quantity). 승인율 1.8%의 정체가 자리 품질이 아니다.
3. **기대값 게이트가 이중 잠금**(record-only 설계 + 셀 표본 27/100)이라 구조적으로 발동 불가. **푸는 스위치가 코드에 없다.**

### Claude 오판 이력 (감사 규율의 근거)
착수 당일 **9회** 추정 오판 후 실측 전용으로 전환: 레벨 영속화 · 기각 로그 · 수급 시계열 · 무기 캔들의존 · flow 디텍터 dormant · 무기 점수 부재 · 리스크 거부사유 3개 · `EdgeEstimate` 미소비 · 수수료 바닥 게이트 부재.
**전부 "한 각도 grep 0건을 부재로 단정"한 것.** 속성 접근·문자열 경유·타 계층 저장을 놓쳤다.

### ② 구현·배선됨
`config.py`(typed RuntimeConfig·NUMERIC_TUNING_KEYS/BOUNDS·부팅실패 검증) · `kill.py`(KillPolicy·AuthorityVersionStore·manual trip/clear) · `effect_store.py` · `scenario_store.py` · `decision_journal.py` · `market_data.py`+`endpoints.py`(allowlist) · `recovery.py` · `ownership.py`(lease/fencing) · `process_lock.py` · `health.py` · `notify.py`(텔레그램 4종) · `telegram_desk.py` · `flow_observations.py` · `observation_snapshots.py` · `gex_observations.py`
`binding_telemetry` 29,284행 · `effect_outbox` 2,006행

### ③ 정의만 됨
`RecoveryAction.ALLOW_NEW` · `RecoveryState.BOOTSTRAP/RECOVERING/RECONCILING/PROTECTIVE_ONLY` · `RuntimePhase.STARTING/RECONCILING/STOPPING` · `WorkerState.*` 4종 — **상태기계 멤버 다수가 `Enum.MEMBER` 형태로는 미사용**(문자열 경유 가능성 있어 개별 확인 필요)

### ② 특기 — 리플레이 이음새가 이미 있다
```python
def build_runtime(config, *, base_path, transport: Optional[PublicRestTransport] = None, ...)
    """... ``transport`` is injected as a fake under test."""
```
`PublicRestTransport` = `fetch()` 단 하나. `tests/auto_trade/scan_fixtures.py:124 FakeScanTransport`가 구현 예시.
→ **무기 재구현 없이 실제 코드를 과거 데이터로 돌릴 수 있다.**

---

## 부록 A — 수급(OI/taker) 검증 결과: 배선 보류

| 검증 | 결과 |
|---|---|
| 전환점 방향 판별 (1년, 5분봉, 6종목) | taker AUC **0.72~0.86**, 홀드아웃(마지막 90일) 유지, 파라미터 18조합 전부 안정 |
| OI | AUC **0.507** = 무판별 |
| 탐지 지연 | 피벗 확정까지 롱 **86%** · 숏 **99%** 소진 → **확인 후 진입은 수수료도 못 건짐** |
| 사분면(P/OI) 예측력 | 다중검정·겹침·심볼상관 보정 후 **t≈0.7**, 효과크기 0.112% ≈ 왕복 수수료 0.10% |

**결론:** taker는 *탐지기*가 아니라 **방향 판별기**. 구간이 자리를 공급해야 쓸 수 있다.
필요 표본(모델-독립 검수 권고): 6~12개월 다중 레짐 · 독립등가 1,000~3,000 · 사전등록 + 홀드아웃.
**보유 데이터: 1분봉 15,494,400행(2021-08~2026-07) + metrics 2,385,978행 확보 완료.**

## 부록 B — 기회 전수 조사 (1년·6종목)

```
1.5R 이상 기회 10,070건  (상승 5,039 / 하락 5,031 — 거의 완벽한 대칭)
하루 27.6건 · 크기 중앙 2.26R(수수료의 22배) · 지속 중앙 125분
진행 중 최대 되돌림 중앙 0.90R (기회 크기 대비 37%)
트레일 폭별 완주율: 0.5R→6.1% · 1.0R→58.8% · 1.5R→84.7%
크기별 되돌림: 1.5~2R→0.70R … 5R+→1.89R  (큰 기회일수록 절대 되돌림 2.7배)
```
**시장이 주는 물리적 상한 = 하루 27.6건.** 상승/하락 대칭이므로 양방향 설계가 정당하다.

## 부록 C — 미결·진행 중

| | 상태 |
|---|---|
| 리플레이 하니스 (scan 전용) | 구동 확인, `mark` 신선도 게이트 미통과 — 계측 필요 |
| 관리 결론 모델-독립 검증 | Grok 진행 중 (7개 공격축) |
| 03~10 감사 깊이 | 📋 인벤토리 수준 — 계층별 정독 미완 |

---

## 우선순위 — 감사가 말하는 것

1. **③ 클래스 청산이 최대 레버다.** 이미 만든 것을 배선만 해도 되는 항목이 두 자릿수다(`EdgeEstimate`·`intents`·매크로 증거·LevelKind 4종·AnchorKind 5종·스타일 승격·재진입 쿨다운).
2. **투입을 08에서 02·03으로 옮겨야 한다.** 15,702줄이 가치 미검증이고 1,204줄이 유일한 레버다.
3. **선언된 목적(미국지수 관계성)이 미배선이다.** 이건 우선순위 이전에 정체성 문제다.
4. **04의 bijection(무기1=시나리오1)이 구조적 병목이다.** 구간 주체로 뒤집으면 122건 중복·돌파 미표현·재진입이 동시에 풀린다.

---

# 부록 D — 논제별 결정 자료 (2026-07-29 조사)

> ## ⚠️ 부록 D 자료의 오염 경고 (대표님 2026-07-29 지적)
>
> **`calibration_observations` · `exit_reviews` 의 `net_r` 은 전략 성과가 아니라 "진입 + 조기컷"의 합성이다.**
> 기존 포지션관리가 일찍 자르는 경향이 확인된 이상, 아래 자료 중 **실현 손익에 기반한 항목은 전략의 승률·수익·타당성을 말하지 못한다.**
>
> | 항목 | 오염 여부 |
> |---|---|
> | A 스타일별 net_r (day −0.767 / swing −0.134) | **오염** — 스타일이 나쁜 게 아니라 그 스타일에 붙은 관리가 나쁠 수 있다 |
> | C 차원별 판별력 (regime/side/style) | **오염** — 같은 이유 |
> | A 동시 기회 분포 | 무오염 (시장 데이터만) |
> | E·F 레벨 kind 적중률 | 무오염 (레벨 스냅샷 × 가격) |
> | B 표본 도달 시점 | 무오염 (수집 속도만) |
>
> **→ 전략 판정은 리플레이 하니스(L)에서 표준 관리(고정 SL 1R / TP 2R, 조기청산 없음)로 다시 재야 한다.**
> 그래야 진입 품질만 분리되고, 별도로 "실제 관리 vs 표준 관리" 차이가 관리층이 깎는 양이 된다.


> 감사에서 도출된 12개 논제 각각에 대해 **결정에 필요한 실측**을 붙였다.
> 측정 불가한 것은 그 사실을 명시했다 — 근거 없이 결정하면 지금까지의 오판을 반복한다.

## A. 적게·크게 vs 많이·작게 — **자료 확보, 대표님 판정 대기**

**시장이 주는 동시 기회 (1년 · 6종목 · 1.5R 이상 · 30분 격자)**
```
0개 18.6% │ 1개 15.7% │ 2개 13.7% │ 3개 11.1% │ 4개 11.0% │ 5개 11.8% │ 6개 16.0%
7개 이상 2.0%                                              평균 2.92개

동시 열린 '서로 다른 심볼': 6심볼 16.9% · 5심볼 12.2% · 4심볼 11.4% · 3심볼 11.3%
```

**→ 6슬롯(심볼당 1포지션)이면 98%의 시간에 충분하다.** 슬롯을 늘려 얻을 기회는 2%뿐.

**그렇다면 `symbol_position_exists` 3,524건(거부의 38%)은 무엇인가**
기회가 넘쳐서가 아니라 **같은 기회에 여러 무기·여러 시나리오가 동시에 달려들어서**다.
§04⑤ 시나리오 중복 122건과 같은 뿌리이며, **슬롯을 늘려도 해결되지 않는다**(중복이 슬롯을 채울 뿐).

**스타일별 성과·비용 (calibration 176건)**
```
style   n    평균 net_r   cost_r
swing   52   −0.134       0.083
scalp   25   −0.347       0.172
day     99   −0.767       0.491   ← 최악 성과 + 수수료 6배
```
**`day` 스타일이 표본 최다(99건)이면서 성과 최악·비용 최악.** "적게·크게"의 구체적 형태는 *스타일 이동*(day↓ swing↑)일 수 있다.

**미측정:** 슬롯 수 변경 시 실제 기대값 변화(하니스 필요). 위 자료는 "슬롯을 늘릴 이유가 없다"까지만 말한다.

---

## B. record-only를 언제 푸는가 — **자료 확보, 대표님 판정 대기**

**현재 상태**: `calibration.py` 설계상 record-only(*"applying nothing … every cell is ungraduated"*), **푸는 스위치가 코드에 없음.** → 06의 기대값 게이트 영구 잠금.

**표본 도달 시점 (현 수집속도 176건/7.6일 = 23.2건/일, 졸업선 `minimum_cell_n_eff=100`)**
```
셀 차원                     셀 수  최선셀   중앙셀   이미 100↑
4차원(현행)                  21    21일    144일    0개
3차원 무기×사이드×스타일       14    11일    119일    0개
1차원 무기만                  9     7일    101일    0개
```
**어떤 차원으로 줄여도 중앙 셀은 3~5개월.** 최선 셀만 3주 안에 도달.

**판정 선택지**
| | 내용 | 위험 |
|---|---|---|
| B-1 | record-only 유지 | 기대값 게이트가 영원히 안 켜짐 — **06의 핵심 안전장치를 스스로 끈 상태** |
| B-2 | 셀별 졸업 시 자동 적용 | 표본 100은 통계적으로 얇음(그록 권고 1,000~3,000 독립등가). 가짜 엣지가 사이징에 반영될 위험 |
| B-3 | 수동 승인 게이트 | 졸업 후보가 나오면 대표님이 승인. `graduation_proposals` 가 이미 "approval queue의 read source"로 설계돼 있음 |

**Claude 의견: B-3.** 스토어 주석이 이미 승인 큐를 전제하고 있고, B-1은 안전장치를 끈 채 방치, B-2는 얇은 표본을 자동 신뢰. 다만 **승인 UI/CLI가 없으므로 그것부터 필요.**

---

## C. 셀 차원을 줄일 것인가 — **자료 확보**

**차원별 판별력 (어느 축이 실제로 성과를 가르나)**
```
style : swing −0.134 · scalp −0.347 · day −0.767      차이 0.633  ← 가장 크게 가름
side  : short −0.354 · long  −0.716                   차이 0.362
regime: trend −0.415 · transition −0.576              차이 0.161  ← 가장 작음
```
**→ `regime`을 빼는 것이 정보 손실이 가장 적다.** 4차원 → 3차원 시 셀 21→14, 중앙 도달 144→119일.
**유보:** n=52~115, 전부 음수(시스템 전체 적자), 다중비교 미보정. 방향 시사이지 확정 아님.

---

## D. 점수 임계(req) 도입 — **측정 불가, 근거 없음**

`scan_dispositions.first_group_scores_json` ↔ `calibration_observations.net_r` 조인 결과 **연결 15건**.
8,017개 시나리오 중 종료·채점까지 간 것이 176건이고 그중 점수가 기록된 교집합이 15건뿐.

**→ "점수가 성과를 예측하는가"를 지금 데이터로 답할 수 없다. 임계를 정할 근거가 없다.**
**선행 조건: 리플레이 하니스(L).** 하니스가 있으면 과거 전체에서 점수↔성과를 직접 잰다.

---

## E·F. 구간 주체 전환 + 레벨 상태·전적 — **자료 확보, 설계 입력 완성**

**레벨 kind별 실측** (관측 스냅샷 28,019행 × 5분봉 / 근접 0.05% · 반응창 1h · 관통 0.5% 기준)
```
kind          역할          테스트  유지율   평균반응%  중앙반응%
vpvr_hvn      supports      2,077   94.5%    0.310     0.224
vpvr_hvn      resistances   1,877   84.8%    0.226     0.165
swing         supports        110   84.5%    0.487     0.374
swing         resistances      84   64.3%    0.452     0.398
```

**수수료(왕복 0.10%) 차감 간이 기대값** (관통 시 −0.5% 가정)
```
swing     supports    +0.138%   ← 최선
vpvr_hvn  supports    +0.084%
vpvr_hvn  resistances −0.036%   ← 마이너스
swing     resistances −0.023%   ← 마이너스
```

**세 가지 함의**
1. **유지율이 높다 ≠ 좋다.** `vpvr_hvn` 지지는 94.5% 유지하지만 반응 0.224%로 수수료 뺀 순이익이 얇다.
2. **`swing` 이 `vpvr_hvn` 보다 반응이 약 2배.** 지도의 가중치는 유지율이 아니라 **반응 크기 × 유지율**로 매겨야 한다.
3. **저항(숏 자리)이 지지(롱 자리)보다 구조적으로 약하다** — 둘 다 수수료 차감 후 마이너스.
   기회 자체는 롱/숏 대칭(5,039 / 5,031)인데 **우리가 그리는 저항 레벨이 약하다.** 07-28 숏 사고와 정합.

**유보:** 스냅샷 기간 3일(07-26~29)·관통 손실 −0.5% 가정은 임의·swing 표본 110/84로 작음·유지/관통 이분법은 실제 매매와 다름.
**그러나 방향(swing > vpvr_hvn, 지지 > 저항)은 표본 4,148건으로 안정적.**

**미배선 4종(SESSION·ROUND·AVWAP·PROJECTED_LIQUIDATION)은 위 표에 없다** — 생산이 0이라 잴 수조차 없다. 생산부터 켜야 비교 가능.

---

## G. maker 경로 배선 — **부분 자료**

**확정된 것**: `simulate_passive_fill` 399줄 완성·호출 0 · 실측 maker 0건 / taker 351건 · 수수료가 총손실의 71%
**산술**: taker 0.05% → maker 0.02% ⇒ 왕복 cost_r 0.10R → 0.04R ⇒ 기대값 −0.122R → −0.062R
**미측정**: **미체결률.** maker는 체결 안 되면 기회 자체를 잃는다. `simulate_passive_fill` 이 back-of-queue 보수 가정이므로 **하니스에 태우면 잴 수 있다**(선행: L).

---

## H. 죽은 기구 처분 (reverse 1,785줄) — **원인 미확인**

`reverse.py` 1,174 + `reverse_store.py` 611 = **배선 완료·트리거 0·원장 0행**.
입구는 `Situation.reversal_evidence`이며 26,977 결정 중 **0건 발화**.
**필요 조사**: `reversal_evidence` 판정 조건을 읽고 "조건이 너무 빡빡한가 / 입력이 없는가 / 도달 불가인가"를 확정. 살릴지 걷어낼지는 그 다음.
**방치가 최악** — 1,785줄이 읽는 사람에게 "있는 기능"으로 보인다.

---

## I. 일·주·월봉 도입 — **비용 자료 확보**

```
현재 최장 관측 = H1 264봉(11일), 판단에 실제 쓰이는 최장 = 2일
필요 데이터    = 이미 보유 (1분봉 15,494,400행 · 2021-08~2026-07)
비용           = TF별 갱신 주기를 봉 마감에 묶으면 D1 하루 1회 · W1 주 1회 → 사실상 0
```
**선행 제약**: `Timeframe.D1/W1/MO1` 이 프로덕션 사용 0건이므로 **관측층 배선이 먼저**.

---

## J. 미국지수·매크로를 무기에 배선 — **정체성 사안**

```
macro_observations 38,903행 수집 중
무기 96파일 소비 0 · EvidenceGroup.CROSS_ASSET_MACRO src·tests 0 · required_evidence 요구 무기 0
단, 관리층은 소비한다 — macro_favorable_hold 1,047건
```
**미측정**: 매크로가 진입 성과를 예측하는가. `macro_observations` 38,903행이 있으므로 **D와 같은 방식으로 검증 가능하나, D와 동일하게 종료·채점 표본(176건)이 병목.** → 하니스(L) 선행.

---

## K. 상태기계 하류 배선 + `intents` 기록 — **원인 미확인**

전이표 19개 정의, 실제 도달은 `waiting→approaching→armed→intent_emitted` + `invalidated`/`expired` 뿐.
`approved`·`working`·`filled`·`risk_denied` 등 **11종 0건**인데 **체결은 실제로 난다**(`shadow_account_fills` 421행).
**필요 조사**: 체결 경로가 leg lifecycle을 갱신하지 않는 지점 특정. `intents` 0행과 동일 뿌리로 추정하나 미확인.
**영향**: 복기의 1차 재료(왜 들어갔나)가 통째로 없다.

---

## L. 리플레이 하니스 — **블로커 규명 완료, 프로덕션 이음새 1개 필요**

**해결된 것**
- transport 어댑터로 실제 무기 코드 구동 (재구현 0줄) · 5년 데이터 적재 1.4초 · scan tick 정상 · ~500ms/tick
- 통합 버그 5건 수정: `received_time`(실제 now → 시뮬 시각) · `received_monotonic`(가짜값 → 실제 monotonic) · payload 타임스탬프 백데이팅 · 서버시각 tick 내 드리프트 · **clock_tick 선행 호출**
- **`mark` 신선도 통과 — `health: BTCUSDT=healthy` 달성**

**계측으로 밝힌 근본 원인**
```
assess_quality 추적 결과:  stale  src_q=valid  transport_age=2,910,895s(=33.7일)  max_t=90.0
→ now(실제 현재) − event_time(시뮬 시각) = 33.7일. ExchangeClock offset 이 0 이었다.
clock_tick 을 돌리자 시스템이 스스로 거부:
  "exchange clock offset −2,904,342s exceeds the 1.0s safety bound and was REFUSED …
   a deviation this large is a broken host clock, not drift"
```

**구조적 딜레마 (시간축 평행이동으로는 해결 불가)**
| 방식 | 결과 |
|---|---|
| 시계를 과거로 이동 | `ExchangeClock` 1.0s 안전 한계가 REFUSE (07-20 사고 대응, 건드리면 안 됨) |
| 데이터를 현재로 평행이동 | `mark` 통과 ✅ 그러나 klines `open_time` 이 봉 경계를 벗어나 `required_candles_misaligned` |
| shift 를 봉 경계(4h) 배수로 | 정렬 ✅ 그러나 최신 15분봉이 최대 4h 과거 → 다시 stale |

**→ 정렬과 신선도를 동시에 만족하는 평행이동은 존재하지 않는다.**

**필요한 최소 이음새 (승인 대상)**
```python
# 현재
def build_runtime(config, *, base_path, transport=None, notifier=None, macro_collector=None)
# 필요
def build_runtime(config, *, base_path, transport=None, clock=None, notifier=None, macro_collector=None)
```
`transport` 가 이미 *"injected as a fake under test"* 로 주입 가능한 것과 **동일한 근거**다.
기본값을 현행 `ExchangeClock` 으로 두면 **프로덕션 거동 변화 0**이며, 하니스·테스트만 시뮬 시계를 주입한다.
**이 이음새 없이는 어떤 과거 리플레이도 불가능하다** — 그리고 L 없이는 D·G·J·전략 판정이 전부 막힌다.

> 현재 구현 중단 상태이므로 **대표님 승인 후 착수**. 변경 규모: `bootstrap.py` 파라미터 1개 + 주입 배선.

# 논제 우선순위 — 자료가 말하는 것

| 순위 | 논제 | 근거 |
|---|---|---|
| **1** | **L 하니스 완성** | D·G·J가 전부 여기 막혀 있다. 계측 10줄이면 끝날 가능성 |
| **2** | **A·B 대표님 판정** | 아래 모든 설계의 제약을 정한다. 자료는 위에 준비됨 |
| **3** | **F 레벨 가중치 = 반응×유지** | 4,148건 실측 확보. `swing` 우대·저항 약세가 확인됨 |
| **4** | **H·K 원인 규명** | 둘 다 "왜 0건인가"를 아직 모른다. 조사 없이 처분 불가 |
| **5** | **E 구간 주체 전환** | F·A가 정해져야 설계가 확정된다 |
| **6** | **C regime 축 제거** | 판별력 최소 축. 단독 실행 가능하나 효과도 작음(144→119일) |
| **7** | **G maker · I 장기TF · J 매크로** | 전부 L 이후 |
| **미정** | **D 점수 임계** | 근거 자체가 없음. L 이후 재평가 |

---

# 부록 E — 논제 재정리 (2026-07-29, L 완료 반영)

## L 완료 — 블로커 해제

`bootstrap.py` 에 `clock` 주입 이음새 배선(대표님 승인). 기본값 = 현행 `ExchangeClock` 이라 **프로덕션 거동 변화 0**.
검증: `pytest -q tests/auto_trade` **exit 0 · 진행문자 5,168개 전부 `.` (F·E·x 0)**.
24시간 리플레이 실측: 288 tick / 후보 740 / 시나리오화 250 / 저장 250 · `health=healthy`.

**해제된 논제: D(점수↔성과) · G(maker 미체결률) · J(매크로 예측력) · B(셀 채우기) · C(축 판별력 재측정).**
전부 "표본 176건"이 병목이었고, 하니스는 5년 데이터에서 표본을 직접 만든다.

## 표준 관리 재채점 — 첫 실측 (6/1~6/3 · 165건)

관리층을 전부 배제(진입=무기 좌표 관통, SL=무기 무효화선, TP=2R, 조기청산 없음, 비용 0.12%):

```
종료사유      n     비중     평균grossR   평균netR   netR 기여
target       35   21.2%      +2.000     +1.695     +0.360
stop         41   24.8%      −1.000     −1.307     −0.325
time_cap     89   53.9%      +0.558     +0.435     +0.235   ← 미결(시가평가)
─────────────────────────────────────────────────────────────
합계        165  100.0%      +0.477     +0.269     +0.269
```

**타깃 기여(+0.360)와 손절 기여(−0.325)가 거의 상쇄된다. 플러스는 전부 미결의 평가익이다.**

```
미결을 평가익 인정   +0.269R
미결을 0R 로 간주    +0.035R   ← 사실상 0
결판난 76건만        +0.075R   승률 46.1%
```

### 🔴 R폭(진입~손절 거리)별 — 좁으면 순손실

```
R폭 구간      n    평균비용R   평균grossR   평균netR   타깃%   손절%
~0.5%        32     0.539      +0.001     −0.538   31.2   65.6
0.5~0.8%     48     0.191      +0.737     +0.545   25.0   14.6
0.8~1.2%     31     0.120      +0.588     +0.468   29.0   25.8
1.2%~        54     0.076      +0.464     +0.388    7.4    9.3
```

**R폭 0.5% 미만 32건은 gross 가 정확히 0.001R** — 방향성이 없고 수수료만 낸다. 손절률도 65.6%로 튄다(손절선이 노이즈 안에 있다).
이는 07-26 "3m 그리드 0.019% ≪ 수수료바닥 0.242%"와 **같은 병이 진입 좌표 쪽에서 재확인**된 것이며,
**논제 A(적게·크게 vs 많이·작게)에 대한 첫 무오염 증거**다.

> 단서: 6/1~6/3 한 구간(숏 77 / 롱 9). 6월 전체·4~5월 리플레이 진행 중.

## 논제 3분류 — 누가 정하는가

| 그룹 | 논제 | 처리 |
|---|---|---|
| **대표님만 정할 수 있음** | **A** 적게·크게 vs 많이·작게 · **B** record-only 해제 방식 · **J** 매크로 배선(정체성) | 판정 대기 |
| **조사하면 답이 나옴 (Claude 진행)** | **H** reverse 0건 원인 · **K** 상태기계 하류 0건 원인 · **D** 점수↔성과 · **G** maker 미체결률 | 착수 |
| **답이 이미 나옴 (Claude 실행)** | **F** 레벨 가중치=반응×유지 · **I** 일·주·월봉 배선 · **C** regime 축(하니스 재측정 후 자동 판정) | 착수 |
| **선행 대기** | **E** 구간 주체 전환 | A·F 확정 후 |

## 논제 A 확정 — 대표님 설계 (2026-07-29) + 실측 검증

**대표님 발화(그대로):**
> "BTC는 메인으로 유지하고 … 상대강도에 따라서 롱 우세 한종목, 숏 우세 한종목 정하고 시드 분배를 BTC에 50프로 나머지 에 50프로 … 1차진입에서 분배된 시드의 40퍼, 2차진입에서 분배된 시드의 60퍼 … 빈도는 이제 신호 뜨는대로"
>
> "비트코인은 변동성이 적어서 원하는 수익 퍼센트 먹을라면 시드 크게하거나 배율을 크게해야하는데 배율 크게하면 그만큼 수수료가 커져서 문제인거고, 그래서 상대적으로 변동성이 큰 메이저 알트로 하면 배율 크게 안해도 변동이 커서 먹기 좋잖아 … 고를게 없어지면 뭐 그냥 거래량 좋거나 더 확실한놈으로 … 그래야 포지션 6개 열었다가 2차진입할때 증거금 부족해서 못하는 경우가 없어질거같아"

### ① 변동성 조달 — 확인 (4.9년 시간봉)

```
종목        1h ATR%   24h폭%   BTC대비   1h 순변동(ATR−0.12%)  수수료 배수
BTCUSDT      0.596    2.721    1.00x        0.476              3.97x
BNBUSDT      0.691    3.076    1.16x        0.571              4.76x
ETHUSDT      0.806    3.641    1.35x        0.686              5.72x
XRPUSDT      0.900    3.825    1.51x        0.780              6.50x
DOGEUSDT     1.061    4.612    1.78x        0.941              7.84x
SOLUSDT      1.202    5.384    2.02x        1.082              9.02x
```
**같은 명목가에서 SOL 이 BTC 의 2.27배 순변동.** 대표님 주장 확인.

**단 인과는 정정한다**: 배율은 수익과 수수료를 **같은 비율로** 키우므로 수수료/수익 비율을 나쁘게 만들지 않는다(둘 다 명목가 선형). 배율의 진짜 비용은 **청산 거리**다. 그러나 결론은 대표님이 맞다 — **변동%가 수수료에 가까우면 배율로 메울 수 없다**(0.476% × 10배 = 4.76%지만 청산도 10배 가까워진다). 변동성만이 그 *비율* 자체를 바꾼다.

### ② RS 종목선택 — 절반만 근거 있음 (표본 7,008 · 룩백 24h · 보유 24h)

```
RS 랭크(베타조정 잔차)별 forward 초과수익
랭크           초과%     중앙%    승률%      t
1 최약       −0.1951  −0.2296   44.4  −5.52   ← 강함(겹침보정 −2.76)
2            −0.0353  −0.1250   46.2  −1.09
3            +0.0066  −0.1350   45.9  +0.22
4            +0.0082  −0.1420   46.2  +0.26
5 최강       +0.0675  −0.2393   44.7  +1.57   ← 약함(보정 +0.79)
```
단조 증가하나 **비대칭**: 약한 놈이 계속 약한 건 확실(분포 전체가 밀림), 강한 놈이 계속 강한 건 아님(평균 +0.068인데 **중앙값 −0.239**).

**국면 의존** — 롱1+숏1 페어는 BTC 상승 국면에서만:
```
BTC상승  RS페어  평균 +0.2021%  중앙 +0.0377%  승률 51.1%  t=+5.60  순 +0.0821%
BTC하락  RS페어  평균 +0.0540%  중앙 −0.0113%  승률 49.8%  t=+1.48  순 −0.0660%
```
하락 국면엔 알트 상관이 1로 수렴해 고를 게 없어진다 → **대표님 폴백 지시("거래량 좋거나 더 확실한놈")가 필요한 구간이 정확히 여기다.**

**기각된 대안(Claude 가설)**: 고베타 선택. 베타 랭크별 forward 에 단조성 없음(베타1 +0.044 · 베타4 −0.115 · 베타5 +0.017). 베타는 변동 *크기*는 예측해도 *방향*은 예측하지 않는다.

### ③ 🔴 2차 진입 차단 — 원인은 증거금이 아니라 **R 예산 소진** (라이브 9,623건 전수)

```
lane    verdict   n
add     deny    5,040        ← 2차 진입 99.1% 거부
add     allowed    47
entry   deny    4,413
entry   allowed   123

add 거부 사유            entry 거부 사유
 42.6% no_addable_quantity      89.0% symbol_position_exists
 42.2% liquidation_buffer_unavailable
 12.1% kill_entries
```

`no_addable_quantity` 2,148건의 `sizing_candidates_json` 전수:
```
■ 예산이 0 이라 막은 것       ■ binding cap
  100.0%  group_budget         100.0%  group_budget
  100.0%  trade_risk
(증거금 계열은 여유: symbol_notional 10,002 · venue_bracket 991,780)

참고 — entry 승인 123건의 binding cap
  48.0% margin_capacity · 26.0% trade_risk · 26.0% group_budget
```

**정정:** 2차 진입을 막는 것은 **증거금이 아니라 R 예산**이다(`risk/management.py:17-20` — 이미 열린 리스크가 per-trade·group R 예산에서 차감되고, 소진되면 `no_addable_quantity`).
**단 대표님 처방은 정확하다** — 1차가 R 예산을 100% 써버리므로 2차에 남는 게 없다. **1차 40% / 2차 60%가 이 결함을 정면으로 겨냥한다.**

**추가 발견:** 통과한 47건은 트레일/BE 로 열린 리스크가 줄어 예산이 되살아난 경우다(같은 주석). 즉 **현 구조에서 2차 진입은 "1차가 이익으로 가서 스톱이 올라간 뒤"에만 가능하고, 되돌림에서의 2차 진입은 구조적으로 불가능하다.**
증거금은 *진입* 사이즈를 정하고(48%), *2차*를 막지는 않는다.

---

**대표님 판정이 필요한 이유 (내가 못 하는 이유):**
- **A** — 2026-07-29 대표님 확정. 아래 「최종 설계」 참조.
- **B** — 얇은 표본(n=100)을 **실제 사이징에 반영할지**는 위험 감수 결정이다. 하니스로 표본을 5년치로 채우는 새 선택지(B-4)가 생겼다.
- **J** — 프로젝트 선언 목적("미국 지수 관계성")을 무기층에 실제로 넣을지는 **정체성 변경**이다.

---

# 최종 설계 — 대표님 확정 뼈대 (2026-07-29)

> 대표님 검토용. 확정/미결/근거를 분리했다. 근거는 전부 실측이며 출처를 명시했다.
> 미확인은 `미확인`으로 남겼다 — 추정으로 채우지 않았다.

## 0. 한 문장

**BTC 를 메인 축으로 두고, 6종목을 상시 관찰해 상대강도로 롱 후보·숏 후보를 미리 지정한다.
진입은 후보 방향과 일치하는 무기 신호가 왔을 때만 하고, 이후 오는 추가 신호는 새 포지션이 아니라
그 포지션의 홀딩 근거 또는 2차 진입(시드 추가) 근거로 흡수한다.**

## 1. 대표님 발화 (SSOT — 해석과 분리)

> "더 좋은 신호는 아마 뭐 비트코인에서도 오고 그밑에 알트에서도 올텐데 솔직히 그 알트들은 상대강도 좋은거 롱 들어가있으면 **홀딩의 근거**가 되는거고 아니면 그 포지션 **시드 추가 근거**도 되는거지"
>
> "그러니 상대강도로 그 시간대? 그 날? **롱 후보를 잘 정해야해** 그래서 **6종목 관찰 꼼꼼히** 하면서 이친구를 롱 후보로 올려놔야지 이친구를 숏 후보로 올려놔야지 정하고 **숏 후보에서 숏 신호가 나오면 그거로 숏 들어가고** 하는거지"
>
> "**3종목 전부 다 매번 들어가있을 필요는 없고** 메인은 비트코인, 그리고 비트코인과 같은 방향성. 거기 두종목은 메인으로 계속 채워지면 좋고 **반대방향은 필수는 아님. 확실할때 들어가는 느낌?**"
>
> "내 생각에는 이렇게 하고 **시드랑 배율만 적절하게 높게** 해도 수익이 지금의 몇배는 올라갈거같다"

**Claude 해석(분리 표기):** RS 는 *진입 신호가 아니라 후보 지정(watchlist)* 이다. 진입 권한은 무기가 갖고,
RS 는 **어느 종목의 어느 방향에만 그 권한을 허용할지**를 정한다. 이 분리가 설계의 핵심이다.

## 2. 슬롯 구조 (확정)

```
┌─ BTC        50%   메인 · 항상 · 방향은 메인 전략이 결정
├─ 동행 알트   25%   BTC 와 같은 방향 · 기본으로 채움 · RS 최상위(BTC롱) / 최하위(BTC숏)
└─ 역행 알트   25%   반대 방향 · 필수 아님 · "확실할 때만" · 비면 비운다
```

- **3슬롯 전부를 매번 채우지 않는다.** 앞 2개가 기본, 역행은 옵션.
- 슬롯이 비면 그 시드는 **유휴**로 둔다(현행처럼 다른 심볼이 자동으로 차지하지 않는다).
- 심볼당 1포지션 규칙은 유지(현행 `symbol_position_exists`).

## 3. 자본 배분 (확정)

```
슬롯 시드 → 1차 진입 40%  ·  2차 진입 60%
```

**이게 최대 수술 지점이다.** 실측(라이브 9,623건 전수):

```
add lane   deny 5,040 / allowed 47      ← 2차 진입 99.1% 거부
no_addable_quantity 2,148건의 binding cap 전수:
    100.0%  group_budget = 0.0
    100.0%  trade_risk   = 0.0
    (증거금 계열은 여유 — symbol_notional 10,002 · venue_bracket 991,780)
```

원인은 증거금이 아니라 **R 예산 소진**이다(`risk/management.py:17-20` — 열린 리스크가 per-trade·group
R 예산에서 차감되고, 소진되면 `no_addable_quantity`). 1차가 예산을 100% 쓰므로 2차에 남는 게 없다.

통과한 47건은 전부 트레일/BE 로 리스크가 줄어 예산이 되살아난 경우다. 즉
**현 구조에서 2차 진입은 "1차가 이익으로 가서 스톱이 올라간 뒤"에만 가능하고, 되돌림에서의 2차는 구조적으로 불가능하다.**
→ 1차에 **40% 상한**을 걸어야 2차 여력이 생긴다.

## 4. 신호 흡수 규칙 (확정 — 대표님 핵심 발상)

같은 방향의 추가 신호가 왔을 때:

| 상황 | 처리 |
|---|---|
| 해당 슬롯에 포지션 **없음** | 1차 진입 (시드의 40%) |
| 해당 슬롯에 포지션 **있음** + 2차 예산 남음 | **2차 진입** (시드의 60%) |
| 해당 슬롯에 포지션 **있음** + 2차 소진 | **홀딩 근거로만 기록** (청산 억제 입력) |
| 후보 방향과 **다른** 방향 신호 | 진입 불가 (해당 슬롯은 후보 방향만 허용) |

**"신호가 오면 새 포지션"을 버리고 "신호가 오면 기존 포지션 강화"로 바꾸는 것이 이 설계의 요체다.**
포지션 수가 안 늘고 자본이 집중된다.

## 5. 후보 선정 = 상대강도 (설계 확정 · 파라미터 미확정)

### 실측 근거 (4.9년 시간봉 · 표본 7,008 · 룩백 24h · 보유 24h)

```
RS 랭크(베타조정 잔차)별 forward 초과수익
랭크           초과%     중앙%    승률%      t(겹침보정)
1 최약       −0.1951  −0.2296   44.4   −5.52 (−2.76)   ← 숏 후보 근거: 강함
2            −0.0353  −0.1250   46.2   −1.09
3            +0.0066  −0.1350   45.9   +0.22
4            +0.0082  −0.1420   46.2   +0.26
5 최강       +0.0675  −0.2393   44.7   +1.57 (+0.79)   ← 롱 후보 근거: 약함
```

**비대칭이 핵심이다.** 약한 놈이 계속 약한 건 분포 전체가 밀려 확실하고(평균·중앙값 동부호),
강한 놈이 계속 강한 건 아니다(평균 +0.068 · **중앙값 −0.239** — 대부분 지고 가끔 크게).

**국면 의존:**
```
BTC상승  롱1+숏1 페어  평균 +0.2021%  t=+5.60(보정 +2.80)  ← 작동
BTC하락  롱1+숏1 페어  평균 +0.0540%  t=+1.48(보정 +0.74)  ← 무의미
```
하락 국면엔 알트 상관이 1로 수렴해 고를 게 없어진다 → **대표님 폴백 지시가 필요한 구간이 여기다.**

**기각된 대안(Claude 가설):** 고베타 선택. 베타 랭크별 forward 에 단조성 없음
(베타1 +0.044 · 베타4 −0.115 · 베타5 +0.017). 베타는 변동 *크기*는 예측해도 *방향*은 예측하지 않는다.

### 미확정 파라미터 (측정으로 정한다)
| | 후보 | 정하는 법 |
|---|---|---|
| 룩백 | 4h / 12h / **24h** / 72h / 168h | 24h 가 현 실측 최고. 하니스 A/B 로 확정 |
| 갱신 주기 | 매 스캔 / 1h / 4h / 1일 | 대표님 "그 시간대? 그 날?" — **미확정**, 후보 교체 빈도와 수수료의 상충 |
| RS 정의 | raw / spread / **resid** / zscore | resid(베타조정 잔차)가 근소 우위. 차이 미미 |
| 역행 슬롯 개방 조건 | RS 스프레드 임계? 등급? | **미확정** — 대표님 "확실할 때"의 조작적 정의 필요 |
| 폴백 기준 | 거래량 / 스프레드 / 신호 등급 | **미확정** — 대표님 "거래량 좋거나 더 확실한놈" |

## 6. 변동성 조달 근거 (확정)

```
종목        1h ATR%   BTC대비   순변동(ATR−0.12%)   수수료 배수
BTCUSDT      0.596     1.00x        0.476           3.97x
BNBUSDT      0.691     1.16x        0.571           4.76x
ETHUSDT      0.806     1.35x        0.686           5.72x
XRPUSDT      0.900     1.51x        0.780           6.50x
DOGEUSDT     1.061     1.78x        0.941           7.84x
SOLUSDT      1.202     2.02x        1.082           9.02x
```
같은 명목가에서 SOL 이 BTC 의 **2.27배 순변동**. 대표님 주장 확인.

**인과 정정:** 배율은 수익과 수수료를 같은 비율로 키우므로 수수료/수익 *비율*을 나쁘게 만들지 않는다
(둘 다 명목가 선형). 배율의 진짜 비용은 **청산 거리**다. 그러나 결론은 대표님이 맞다 —
변동%가 수수료에 가까우면 배율로 메울 수 없고, 변동성만이 그 비율 자체를 바꾼다.

## 7. 헷지 효과 (확정 — 4.9년 · 표본 7,032)

```
포트폴리오              평균%   표준편차%    샤프    최악5%   승률%   포지션수
A BTC단독             0.0114    2.732   0.004   −5.986   47.4     1
B 균등6종 동일방향     −0.0237    3.396  −0.007   −7.524   47.6     6
C 현행 우연혼재        −0.0073    2.855  −0.003   −6.541   48.8     6
D 대표님안             0.0705    1.785   0.039   −3.811   49.9     3   ← 전 지표 1위
E 대표님안 β중립        0.0538    1.700   0.032   −3.657   49.4     3
```
평균 6.2배 · 변동성 65%로 축소 · 최악5% −5.99→−3.81 · 포지션 3개라 수수료 절반.
**β 완전중립(E)은 오히려 D보다 나쁘다** — 중립화가 알파까지 깎는다. 부분 헷지가 정답.

> **한계 명시:** 방향 판단을 "BTC 24h 추세"로 근사했다. **구조 비교**이지 수익 예측이 아니다.
> 같은 판단 품질에서 대표님 구조가 현행보다 위험 대비 10배 낫다는 것까지만 말한다.

**one-way 제약은 해당 없다.** 코드에 `hedge_mode`/`dual_side` 제약 자체가 없고 막는 것은 심볼당
1포지션뿐이다. 과거 "헷지 보류"(`project_hedge_deferred_oneway_blocker`)는 *같은 심볼* 델타헷지 건이며
**다른 심볼 간 롱/숏 동시 보유는 무제약**이다.

**현행은 헷지가 우연히 일어난다** (라이브 237시점 전수):
```
방향 혼재 192 (81.0%) · BTC롱+알트숏 147 (62.0%) · BTC숏+알트롱 45 (19.0%)
동시 보유 6개 136시점(57.4%)
순 베타 노출: 중앙 −1.88 · 최대 +6.62 · 최소 −6.62 · |노출|≥4.0 이 31.2%
```
각 심볼이 서로를 모른 채 독립 판단하므로 노출이 ±6.62 로 요동친다. 대표님 안은 이를 설계로 고정한다.

## 8. 시드·배율 (대표님 지시 · **선행조건 있음**)

대표님: *"시드랑 배율만 적절하게 높게 해도 수익이 지금의 몇배는 올라갈거같다"*

**구조는 대표님 말씀대로다. 다만 배율은 기대값을 *곱한다* — 기대값이 0이면 결과도 0이다.**
오늘 표준 관리(조기컷 제거)로 재채점한 첫 실측:
```
미결을 평가익 인정   +0.269R
미결을 0R 로 간주    +0.035R    ← 사실상 0
결판난 76건만        +0.075R    승률 46.1%
(타깃 기여 +0.360 과 손절 기여 −0.325 가 거의 상쇄. 플러스는 전부 미결의 평가익)
```
→ **선행조건: 새 구조에서 기대값이 양수임을 하니스로 확인한 뒤 시드·배율을 올린다.**
다이얼 조합은 `project_sizing_scaleup_plan` 에 기록됨(`target_notional` 과 `style_base_r` 을 **동시에**
— 명목가만 올리면 스탑이 1/3 로 좁아져 07-21 참사 재현).

## 9. 현행 대비 변경 요약

| 축 | 현행 | 최종 설계 | 근거 |
|---|---|---|---|
| 종목 선택 | 6심볼 **독립** 스캔, 서로 모름 | RS 후보 지정 → 방향 일치 신호만 | `relative_strength`/`cross_symbol` grep **0건** |
| 슬롯 | 6 (심볼당 1) | 3 (BTC + 동행 + 역행옵션) | 6개 동시 57.4%, 순노출 ±6.62 |
| 배분 | 사후(리스크 min-combine) | **사전** 50/25/25 | 대표님 지시 |
| 1차:2차 | 1차가 R예산 100% | **40:60** | 2차 거부 2,148건 전부 예산 0 |
| 추가 신호 | 새 포지션 | **2차 진입 / 홀딩 근거** | 대표님 지시 |
| 헷지 | 우연 (81% 혼재) | 설계로 고정 | 샤프 0.004→0.039 |

## 10. 구현 순서 (제안)

1. **R 예산 40/60 분할** — 06 `group_budget` 배분. 이게 없으면 나머지가 다 무의미
2. **RS 후보 계층 신설** — 6종목 관찰 → 롱/숏 후보 지정 (01 관측 위, 03 전략 앞)
3. **슬롯 게이트** — 후보 방향과 불일치하는 신호 차단, 슬롯 3개 상한
4. **신호 흡수 규칙** — 추가 신호 → 2차/홀딩 근거 라우팅
5. **하니스 A/B** — 현행 vs 신구조, 표준 관리로 기대값 비교
6. **시드·배율 상향** — 5에서 기대값 양수 확인 후에만

## 11. 미결 → 대표님 확정 (2026-07-29)

| # | 항목 | 확정 |
|---|---|---|
| 1 | RS 후보 갱신 주기 | **4시간 갱신 + 히스테리시스 1칸** (아래 §11-A 실측) |
| 2 | 역행 슬롯 "확실할 때" | **신호 등급·근처 매물대 등 근거가 타당할 때** |
| 3 | 폴백 "확실한 놈" | **신호가 내놓는 근거가 타당할 때** (2와 동일 기준) |
| 4 | 2차 예산 미사용 회수 | **회수하지 않는다. 남겨둔다** — 1차만 이익이면 그것대로 좋고, 2차까지 가서 이익이면 더 좋다 |
| 5 | 2차 체결 후 손절가 | **구조 무효화선 고정** (평단을 따라 옮기지 않는다) |

2·3 이 같은 기준으로 수렴했다 — 별도 수치 임계가 아니라 **신호가 제시하는 근거의 타당성**이다.
시스템에 이미 있는 confluence 등급 · EvidenceGroup · 레벨 근접을 재사용한다(신규 임계 신설 아님).

---

# 12. 2차 진입 재설계 (대표님 2026-07-29 지시)

## 대표님 발화 (SSOT)

> "시나리오가 있을거아니야 **지지 돌파 후1차, 지지선 리테스트할때 2차** 뭐 이런식으로 **시나리오마다 싹 다르게** 해야지"
>
> "하락하다가 지지선 닿는다 그럼 **판단후** 1차매수, **두번째 지지선에서 2차매수** 그럼 그렇게 산출된 평단으로 손절가 새로 산출, **구조 무효화 되면 스위칭하거나 바로 손절**"
>
> "당연히 **2차진입은 불타기도 될수있고 물타기도 될수있는거지** 평단을 낮추는 2차진입 높히는 2차진입"

**Claude 오류 정정:** 물타기/불타기를 이분법으로 갈라 "물타기 성적 나쁨 → 금지"로 좁혔다.
이는 [[feedback_scale_in_conditional_not_martingale]](2026-07-15)에서 이미 질책받은 것과 동일한 실수다.
쟁점은 물타기 여부가 아니라 **2차 좌표가 시나리오별 구조에 근거하고 판단을 거치는가**다.

## 현 시스템 실측 (base_jun 리플레이 · 2-leg 910건 전수)

| 대표님 요구 | 현 시스템 | 판정 |
|---|---|---|
| 시나리오마다 1차·2차가 **다른 구조 지점** | 앵커 **100% 다른 구조점**(1h swing 레벨) | ✅ 있음 |
| **"판단 후"** 2차 진입 | 2차 트리거 **전부 `ladder_add_rung`** 범용 사다리 | ❌ 판단 없음 |
| 평단 기준 손절 재산출 | 평단만 계산(`risk/management.py:425`), 손절선은 구조 고정 | ✅ **현행 유지 확정**(§11-5) |
| 무효화 시 **스위칭** | `reverse.py` 1,174 + `reverse_store.py` 611 = **1,785줄 구현·발화 0건** | ❌ **대표님 기각 → 제거**(§12-A) |

```
트리거 전이 (전수)
  c1_topping_neckline_retest  → ladder_add_rung   507
  a6_breakdown_retest_limit   → ladder_add_rung   221
  a5_pullback_breakout_limit  → ladder_add_rung   101
  touch_anchor                → ladder_add_rung    81
```
**1차는 전략별 고유 트리거인데 2차는 전부 하나의 범용 사다리다.** 앵커는 구조적이지만
"그 구조선이 실제로 지지하는가"를 판단하지 않고 **닿으면 추가**한다.

## 성적 (표준 관리 · 402건 · 게이트 미적용 최악 케이스)

```
             n     평균R      중앙R     승률     합계R
2차까지 감   148   −0.345   −1.053   33.1%   −51.1
1차만       254   +0.299   +0.220   70.5%   +76.0

배분별      1차만100 +0.104R · 68:32 +0.062R · 50:50 +0.032R · 40:60 +0.016R
2차 체결률  36.8% (1차→2차 소요 중앙 22분)
```
**해석:** 이 손실의 원인은 물타기가 아니라 **판단 없는 범용 사다리**다.
현 좌표 그대로 40:60 으로 비중만 옮기면 판단 없는 추가에 자본을 더 실어 손실이 커진다.
→ **순서: ① 2차 판단 신설 → ② 배분 40:60 적용.**

> **측정 한계 명시:** `SCALE_IN_INVALIDATED` 게이트(`manage/service.py:295,1111`, 2026-07-15 배선)를
> 시뮬에 미적용했다. 라이브는 이보다 낫다. 다만 게이트는 나쁜 2차를 *걸러낼* 뿐 *좋게* 만들지는 못한다.

## 설계

```
현재:  1차 [전략별 고유 판단]  →  2차 [ladder_add_rung: 닿으면 추가]
설계:  1차 [전략별 고유 판단]  →  2차 [전략별 고유 판단]
                                       ↓ 구조 무효화
                                 스위칭(reverse) 또는 즉시 손절
```

- 2차를 쓰는 무기 4종(C1·A6·A5·A_pullback)에 **각자의 2차 트리거**를 정의한다
  (예: `c1_topping_neckline_retest` → 2차는 "넥라인 재이탈 확인 후").
- 손절선은 **구조 무효화선 고정**. 평단이 내려가면 손절까지 거리가 짧아져 손실이 자동으로 작아진다.
- 무효화 시 처리 = **스위칭 없음. 실패한 진입으로 종결하고 신호 대기**(§12-A — 대표님 2026-07-29 기각).

## 구현 순서 갱신

1. **2차 판단 신설** (무기 4종 각자의 2차 트리거) ← 40:60 의 선행조건
2. **R 예산 40/60 분할** (06 `group_budget`)
3. **RS 후보 계층 신설** (6종목 관찰 → 롱/숏 후보)
4. **슬롯 게이트** (후보 방향 불일치 차단 · 3슬롯 상한)
5. **신호 흡수 라우팅** (추가 신호 → 2차/홀딩 근거)
6. **reverse 제거** (논제 H 확정 — 1,785줄 + 배선 + 원장 2테이블)
7. **하니스 A/B** → 8. **시드·배율 상향**(기대값 양수 확인 후)

## 11-A. RS 후보 갱신 주기 — 문헌 + 실측 (2026-07-29)

**문헌:** 학술 크로스섹셔널 모멘텀은 일간~월간 리밸런싱·수십~수백 종목 유니버스 기준이라
**6종목·시간봉에 직접 적용 불가**. 건진 원칙은 하나 — *구성(reconstruction)과 유지(maintenance)를
분리하고 턴오버를 억제하라*(Low-Turnover Rebalancing, arXiv 2512.22109). 즉 매번 새로 뽑지 말고
**명확히 밀릴 때만 교체**(히스테리시스). 나머지는 실측으로 정했다.

**실측 (4.9년 시간봉 · 룩백 24h · 베타조정 잔차)**
```
갱신주기  히스테리시스   교체율%   롱후보%   숏후보%   스프레드%     t
  1h      없음        18.5    +0.007   −0.003    0.0046   2.09
  1h      1칸         7.6    +0.008   −0.004    0.0057   2.64
  4h      없음        34.8    +0.031   −0.030    0.0305   3.45
  4h      1칸        20.1    +0.018   −0.034    0.0255   3.01   ← 채택
  4h      2칸        13.0    +0.012   −0.020    0.0162   1.98
 12h      없음        56.7    +0.034   −0.110    0.0718   2.94
 24h      없음        77.8    +0.034   −0.213    0.1234   2.43
(12조합 다중비교 → 정직 임계 |t| ≥ 2.87. 통과 3개: 4h없음 3.45 · 4h1칸 3.01 · 12h없음 2.94)
```

**채택 = 4시간 갱신 + 히스테리시스 1칸.** 근거: 히스테리시스가 교체율을 34.8%→**20.1%(−42%)**로
줄이는데 t 는 3.45→3.01 로만 떨어진다. 턴오버 대비 효율이 가장 좋고 문헌 원칙과 정합.
1h 는 신호가 너무 약하고(스프레드 0.0057% — 수수료 근처도 못 감), 24h 는 교체율 77.8% 로 거의 매번 갈아탄다.
→ 대표님 질문 "그 시간대? 그 날?" 의 답은 **시간대(4h)** 다.

**규칙:** 4시간마다 RS 재계산 → 현 롱 후보가 **상위 2위 안**이면 유지, 밖으로 밀리면 교체.
숏 후보는 **하위 2위** 기준 동일.

**부수 확인:** 숏 후보가 롱 후보보다 일관되게 강하다(12h 기준 롱 +0.034 vs 숏 −0.110).
§5 의 랭크 비대칭이 갱신 주기를 바꿔도 유지된다 — **숏 후보 지정이 이 계층의 주된 알파원**이다.

## 12-A. 스위칭(reverse) 기각 — 논제 H 확정 (대표님 2026-07-29)

> "구조 무효화되면 스위칭은 좀 위험한거같다. 예를들어서 **하락장에 지지선 롱 했다가 구조 무효화까지
> 떨어져버려서 손절나갔는데 거기서 다시 숏 치면 너무 리스크가 크다** 애초에 그건 실패한 진입이라고 치고
> 다시 신호 대기하는게 나을거같다. **스위칭 해버리면 또다시 끝물진입의 근거가 생겨버려.**
> 어차피 숏 신호가 우세해지면 숏 들어갈거니까 굳이 스위칭으로 전환 강제하거나 그럴 필요는 없을거같아.
> **계속 판단을 해야해** 손절 나갔지만 그래도 롱 들어갈수 있는거고 손절나가서 이제 숏 들어갈수 있는거고
> 그거는 이제 **그 상황 시나리오랑 발화하는 전략이 말해주지않을까**"

**논리:** 구조 무효화까지 떨어진 지점이 바로 하락의 *끝물*일 수 있다. 거기서 숏으로 자동 전환하면
07-28 에 지적된 "숏을 끝물에서만 들어가고 손절치고 또 들어간다" 패턴을 **코드로 제도화**한다.

**확정:**
- **`reverse.py`(1,174) + `reverse_store.py`(611) = 1,785줄 제거.** 원장 2테이블(`reverse_proposals`·
  `reverse_proposal_transitions`) 라이브 **0행**·발화 0건이므로 데이터 손실 없음.
- 제거 영향범위(정확 실측 — `reversed()` 등 오탐 제외): **`app/entry_execution.py`**(import 6종 + port 배선
  L275~678) · **`app/bootstrap.py`**(L86 import · L555 store 생성 · L772 주입) · `manage/priority.py` 주석 1줄.
  즉 **실제 결합은 2파일**이다.
- **재진입 쿨다운은 만들지 않는다.** 대표님 "계속 판단을 해야해" — 손절 후에도 같은 방향/반대 방향
  둘 다 가능하고, 그 판단은 시나리오와 발화 전략이 한다. 시간 게이트로 막을 문제가 아니다.
- **끝물 진입 문제는 진입 좌표·시나리오 품질로 푼다**(RS 후보 계층 + 2차 판단 신설). 실측상 현재
  손절 후 재진입을 막는 기구는 **아무것도 없다**(쿨다운·무효화 도면 재발행 억제 모두 부재) — 그러나
  대표님 판정에 따라 **막는 방향이 아니라 판단 품질을 올리는 방향**으로 간다.

**논제 H 종결:** 감사에서 "원인 미확인 — 살릴지 걷어낼지 미정"이었던 1,785줄은 **걷어낸다**.
발화 0건의 원인 규명은 불필요해졌다(기능 자체가 기각되었으므로).


---

# 13. 계층별 현행 → 개선 (전체판 · 대표님 2026-07-29 요청)

> 각 계층마다 **① 지금 도는 것 ② 정의만 되고 배선 안 된 것 → 배선하면 뭐가 되나 ③ 이번 설계 변경**.
> ②는 감사 §"확정된 ③(정의만 됨) 주요 목록" + 논제 A~L 을 계층에 매핑한 것이다. 손대지 않는 것도 명시했다.

---

## 00 app — 오케스트레이션

**① 도는 것**
`app/scan.py:556 run_scan` 이 심볼별 `scan_one` 을 `asyncio.gather`(L580) 병렬 실행 → L588 취합.
틱 시작에 **전역 1회** 계산해 각 심볼에 주입하는 축이 이미 있다: `_refresh_event_window()`(L558) ·
`_refresh_gamma_pins()`(L562) → `gamma_pin=...`(L577). 심볼끼리는 서로를 모른다.

**② 배선 안 된 것 → 배선하면**
| 항목 | 현재 | 배선 후 |
|---|---|---|
| `RuntimePhase.STARTING/RECONCILING/STOPPING` · `WorkerState` 4종 | Enum 멤버 미사용(문자열 경유 가능성 — 개별 확인 필요) | 부팅·정지 단계가 관측 가능해져 재시작 신뢰성(논제 B4) 진단 가능 |

**③ 이번 설계**
- RS 후보를 **`gamma_pins` 와 똑같은 패턴**으로 주입 — `_refresh_rs_candidates()` 1회 → 각 `scan_one` 에 `rs_role` 전달.
  **새 계층 신설 아님**(기존 전역-축 재사용).
- `bootstrap.py` reverse store import(L86)·생성(L555)·주입(L772) **삭제**.

**불변:** 병렬 스캔 구조 · per-symbol deadline · ScanReport 계약.

---

## 01 observe — 관측

**① 도는 것**
`observe/capture.py` 가 **단일 심볼** `SymbolSnapshot` 조립(계약 자체가 심볼 1개). regime(ADX·Hurst) ·
VPVR · 추세 · 변동성을 매 tick 전 심볼 계산. `observations.sqlite3` 113,685행 · `observation_snapshots`
28,277행(levels_json 100% 채워짐).

**② 배선 안 된 것 → 배선하면 — 논제 I (대표님이 지적한 "TF 관측 일자 늘리는 것")**
```
현재 최장 관측  = H1 264봉 (11일)
판단 실사용 최장 = 2일
미사용          = Timeframe.D1 / W1 / MO1 / M30   ← 정의만 되고 생산 0
필요 데이터      = 이미 보유 (1분봉 15,494,400행 · 2021-08~2026-07)
비용            = 갱신을 봉 마감에 묶으면 D1 하루 1회 · W1 주 1회 → 사실상 0
```
**배선하면:** 주봉·월봉 구조선이 생겨 **스윙 판단의 지평이 2일 → 수개월로 확장**된다.
현재 무기가 "11일 안에서만" 구조를 보므로 상위 추세와 어긋난 자리에 진입할 수 있다.
07-28 끝물 숏도 이 계열일 가능성이 있다(**미확인** — 배선 후 하니스로 검증).
**선행:** 관측층 TF 배선(D1/W1 캔들 빌더 + 갱신 스케줄).

**③ 이번 설계:** RS 자체는 01 계약(단일 심볼)을 넘으므로 **01 변경 없음**. RS 입력(종가 시계열)은 01이 이미 만든다.

**불변:** 단일-심볼 계약 · PIT 규율 · freshness/health 판정.

---

## 01.5 RS 후보 지정 — 신규 (00 의 전역축으로 구현)

**① 현재: 없음.** 실측 `relative_strength`/`cross_symbol`/`rs_score`/`peer` grep **0건**.

**③ 이번 설계**
```
4시간마다 · 히스테리시스 1칸
  ├ 6종목 24h 수익률 → BTC 베타(직전 720h 롤링) 조정 → 잔차 랭킹
  ├ 롱 후보 = 최상위 1 (현 후보가 상위 2위 안이면 유지)
  ├ 숏 후보 = 최하위 1 (현 후보가 하위 2위 안이면 유지)
  └ BTC = 항상 메인 (랭킹 제외)
```
실측 t=3.01 · 교체율 20.1%(§11-A). 롱 후보는 BTC 상승 국면에서만 유효(§5), 하락 국면엔 폴백.
룩어헤드 차단 = 베타는 직전 720h 만 사용.

---

## 02 levels — 좌표

**① 도는 것**
VPVR major SSOT · immutable LevelBook · 좌표 쿼리. 2-leg 시나리오의 1차↔2차 앵커가 **100% 서로 다른
구조점**(전부 `1h:swing`) — 구조 좌표 자체는 정상이다.

**② 배선 안 된 것 → 배선하면**

**(a) `LevelKind` 4종 생산 0 — SESSION · ROUND · AVWAP · PROJECTED_LIQUIDATION**
현재 쓰는 것은 `vpvr_hvn` 과 `swing` 둘뿐이다. 4종을 켜면 **좌표의 종류가 2 → 6**이 된다.
특히 `PROJECTED_LIQUIDATION`(청산 클러스터)은 대표님이 여러 번 언급한 축이고, 현재 **생산이 0이라
잴 수조차 없다**(감사 실측). 켜야 비교가 시작된다.

**(b) 논제 F — 레벨 가중치를 "유지율"이 아니라 "반응 크기 × 유지율"로**
```
kind          역할          테스트   유지율   중앙반응%   수수료 차감 기대값
swing         supports        110   84.5%    0.374    +0.138%  ← 최선
vpvr_hvn      supports      2,077   94.5%    0.224    +0.084%
swing         resistances      84   64.3%    0.398    −0.023%
vpvr_hvn      resistances   1,877   84.8%    0.165    −0.036%  ← 최악
```
**유지율이 높다 ≠ 좋다.** `vpvr_hvn` 지지는 94.5% 유지하지만 반응이 얇아 수수료 뺀 순익이 작다.
`swing` 이 `vpvr_hvn` 보다 반응 약 2배 → **가중치를 반응×유지로 바꾸면 우선순위가 뒤집힌다.**
**배선하면:** 진입 좌표가 "잘 버티는 선"에서 "**움직임이 큰 선**"으로 옮겨간다 = 수수료 대비 순익 개선.

**(c) 논제 E — 구간 주체 전환 (선행: A·F 확정)**
현재 04 는 무기1=시나리오1(bijection)이라 **같은 구간에 여러 무기가 각각 시나리오를 낳는다**
(실측 중복 122건). 주체를 무기가 아니라 **구간(레벨 사이 공간)**으로 뒤집으면 중복·돌파 미표현·재진입이
동시에 풀린다. 규모가 커서 A·F 확정 후 착수.

**③ 이번 설계:** 변경 없음(구조 좌표는 이미 정상).

**불변:** immutable LevelBook · VPVR SSOT.

---

## 03 strategy — 무기

**① 도는 것**
무기 19종, 각자 고유 detector·trigger. 점수는 **계산되나** disposition 에 쓰이지 않는다
(`disposition = ABSTAIN if disqualifiers else CANDIDATE`).

**② 배선 안 된 것 → 배선하면**

**(a) `AnchorKind` 5종 무기 소비 0** — 무기가 참조할 수 있는 앵커 종류가 정의만 되어 있다.
02(b) 의 LevelKind 4종과 쌍이다 — 좌표를 켜도 무기가 안 쓰면 의미 없다.

**(b) 논제 J — `EvidenceGroup.CROSS_ASSET_MACRO` 소비 0 (대표님: 예측력부터 측정)**
```
macro_observations 38,903행 수집 중
무기 96파일 소비 0 · required_evidence 요구 무기 0
단, 관리층은 소비한다 — macro_favorable_hold 1,047건
```
**프로젝트 선언 목적("미국 지수 관계성")이 무기층에 미배선이다.**
대표님 판정 = **예측력부터 하니스로 측정 → 확인되면 배선.**

**(c) 논제 D — 점수 임계(req) 도입**
`scan_dispositions.first_group_scores_json` ↔ `calibration_observations.net_r` 조인 **15건**뿐이라
"점수가 성과를 예측하는가"를 답할 수 없었다. **하니스가 생겨 이제 측정 가능** — 과거 전체에서 점수↔성과를
직접 잰다. 예측력이 있으면 **점수 하한을 걸어 약한 후보를 걸러낸다**(현재는 disqualifier 만 본다).

**③ 이번 설계 — 2차 진입 판단 신설**
```
현재 트리거 전이 (전수)
  c1_topping_neckline_retest  → ladder_add_rung   507
  a6_breakdown_retest_limit   → ladder_add_rung   221
  a5_pullback_breakout_limit  → ladder_add_rung   101
  touch_anchor                → ladder_add_rung    81
```
1차는 전략별 고유 판단인데 **2차는 전수가 범용 사다리 하나**("닿으면 추가").
2차를 쓰는 무기 4종에 **각자의 2차 트리거**를 정의한다.

**불변:** 1차 detector·trigger · fail-closed 레지스트리 · 무기 수직 플러그인 구조.

---

## 04 scenario — 도면

**① 도는 것**
무기1:시나리오1. leg1+add 구성 **50.1%**(842/1682). 배분 **leg1 68.3% / add 31.7%**.
1차↔2차 간격 중앙 0.730%.

**② 배선 안 된 것 → 배선하면**

**논제 B — `EdgeEstimate`(173줄)가 06에서 소비되나 `graduated=False` 로 무력**
```
calibration.py 설계상 record-only — "applying nothing … every cell is ungraduated"
푸는 스위치가 코드에 없음 → 06 기대값 게이트 영구 잠금
```
**대표님 확정 = 하니스로 5년치 셀을 채우고 수동 승인.**
**배선하면:** 06 이 "이 셀은 과거에 기대값이 양수였다"를 사이징에 반영한다 —
**현재는 06의 핵심 안전장치가 꺼진 채로 도는 것**이다.

**③ 이번 설계**
- 배분 **1차 40% / 2차 60%** — 단 **03의 2차 판단 신설이 선행조건**.
  판단 없는 현 구조에서 비중만 옮기면 나빠진다(실측 68:32 +0.062R → 40:60 +0.016R).
- 손절선은 **구조 무효화선 고정**(대표님 확정) — 평단 따라 옮기지 않는다.

**불변:** bijection(E 전까지) · 앵커 선정 · invalidation 산출.

---

## 05 entry — 진입

**① 도는 것**
`EntryIntent`(quantity-free) 생성 · 트리거/무효화 판정 · 멱등 키.

**② 배선 안 된 것 → 배선하면 — 논제 K (상태기계가 절반에서 멈춘다)**
```
전이표 19개 정의, 실제 도달  = waiting → approaching → armed → intent_emitted + invalidated/expired
0건 도달                    = approved · working · filled · risk_denied 등 11종
그런데 체결은 실제로 난다     = shadow_account_fills 421행
intents 테이블              = 0행
EntryEventType 7종          = 미도달
```
**체결 경로가 leg lifecycle 을 갱신하지 않는다.**
**영향: 복기의 1차 재료("왜 들어갔나")가 통째로 없다.** 지금 우리가 진입 품질을 논할 때
`calibration_observations` 176건에 의존하는 이유가 이것이다.
**배선하면:** 모든 진입이 "어떤 시나리오·어떤 트리거·어떤 근거로 들어갔는지" 원장에 남아
논제 D(점수↔성과)·전략별 성적표가 **라이브 데이터로도** 가능해진다.

**③ 이번 설계 — 신호 흡수 라우팅**
```
같은 방향 추가 신호 도착
  ├ 슬롯 비어있음             → 1차 진입 (슬롯 시드 40%)
  ├ 포지션 있음 + 2차 예산 有  → 2차 진입 (슬롯 시드 60%)
  ├ 포지션 있음 + 2차 소진     → 홀딩 근거로 기록 (08 청산 억제 입력)
  └ 후보 방향과 불일치         → 진입 불가
```
+ reverse proposal 소비 배선(import 6종 · L275~678) **삭제**.

**불변:** quantity-free 계약 · 멱등 키.

---

## 06 risk — 사이징·승인 **(최대 수술 지점)**

**① 도는 것 — 실측 (라이브 9,623건 전수)**
```
lane    verdict     n
add     deny    5,040     ← 2차 진입 99.1% 거부
add     allowed    47
entry   deny    4,413     (89.0% symbol_position_exists)
entry   allowed   123

no_addable_quantity 2,148건 binding cap 전수:
  100.0% group_budget = 0.0 · 100.0% trade_risk = 0.0
  (증거금은 여유: symbol_notional 10,002 · venue_bracket 991,780)
entry 승인 123건 binding cap: margin_capacity 48.0% · trade_risk 26.0% · group_budget 26.0%
```
`risk/sizing.py:250 remaining_group_risk_cash = group_risk_cap_cash − existing_group_risk_cash`
→ **1차가 그룹 R 예산을 전부 쓰므로 2차에 남는 게 0.** 통과 47건은 전부 트레일/BE 로 예산이
되살아난 경우 = **되돌림 2차는 구조적으로 불가능**.

**② 배선 안 된 것 → 배선하면**
- **`EdgeEstimate.graduated` 가 항상 False** → 기대값 게이트 무력(04② 와 동일 뿌리).
  09 의 승인 CLI 가 생기면 이 게이트가 **처음으로 켜진다**.
- **논제 G — maker 경로**: 07의 `simulate_passive_fill` 이 배선되면 06 의 비용 가정
  (`cost_r` 0.10R → 0.04R)이 바뀌어 **현재 `target_reward_under_fee_floor` 로 거부되는 자리가 살아난다**
  (실측 거부 157건).

**③ 이번 설계**
1. **1차에 예산 40% 상한** — `resolve_leg_sizing` 의 `group_budget` 후보를 leg 역할별로 분할.
2. **2차 예산 회수 안 함**(대표님 확정) — 안 와도 유휴로 둔다.
3. **슬롯 사전 고정** BTC 50% / 동행 25% / 역행 25%. 현행은 사후 min-combine 이라 **먼저 온 신호가 선점**.
4. **슬롯 상한 6 → 3.** 실측 6개 동시 57.4% · 순 베타노출 ±6.62 요동.
5. **후보 방향 불일치 차단** — 숏 후보 종목의 롱 신호는 승인 안 함.
6. 시드·배율 상향은 **⑦ 하니스 기대값 양수 확인 후**(현재 표준관리 +0.035R ≈ 0).

**불변:** min-combine 구조 · 하드 안전선 · kill authority · 청산버퍼 게이트.

---

## 07 execute — 체결

**① 도는 것**
paper 섀도우 fill(공개 호가 기반 결정론적). 네트워크 발주 capability **0**.

**② 배선 안 된 것 → 배선하면 — 논제 G (maker 경로)**
```
simulate_passive_fill   399줄 완성 · 호출 0
실측                    maker 0건 / taker 351건
수수료가 총손실의 71%
산술                    taker 0.05% → maker 0.02% ⇒ 왕복 cost_r 0.10R → 0.04R
                        기대값 −0.122R → −0.062R
미측정                  **미체결률** — maker 는 안 잡히면 기회 자체를 잃는다
```
**배선하면:** 오늘 실측한 "R폭 0.5% 미만 구간(비용 0.539R · gross 0.001R)"이 **살아날 수 있다**.
지금은 그 구간이 순손실이라 통째로 버려야 하는데, 수수료가 반토막 나면 판정이 바뀐다.
**선행:** 하니스로 미체결률 측정(이제 가능).

**③ 이번 설계:** 변경 없음.

**불변:** 실거래 차단 · 단일 mutation 경로.

---

## 08 manage — 관리 (최대 계층, 상당 부분 미발화)

**① 도는 것**
`manage/service.py` 1-tick 오케스트레이션 · 분류 · 우선순위 lattice · SL no-retreat · 라쳇 ·
`SCALE_IN_INVALIDATED`(L295,1111) · `flow_facts.py`(WIRED·LIVE) · macro_favorable_hold 1,047건.

**② 배선 안 된 것 → 배선하면 — 🔴 가장 무거운 사실**
```
26,977개 관리 결정 동안 미발화 상황:
  tp1_reached          0건
  breakeven_earned     0건
  target_zone_reached  0건
  pyramid_proof_ready  0건
  (+ reverse 0건 — 제거 확정)
```
**포획률 39%는 "목표를 못 잡는" 문제가 아니라 "목표까지 못 가는" 문제다.**
TP·본절·목표존에 **한 번도 도달하지 않았다.** 이 5종이 발화하기 시작해야 관리층의 절반이 처음 돈다.
**배선(=발화 조건 완화/수정)하면:** 익절·본절·불타기 경로가 처음으로 살아난다. 다만 이건
"배선"이 아니라 **"왜 도달을 못 하는가"의 원인 규명이 먼저**다 — 진입 좌표가 목표를 너무 멀리 잡았거나,
관리층이 그 전에 잘랐거나(07-24 조기컷 캠페인). 오늘 표준관리 재채점이 그 분리 작업이다.

**③ 이번 설계**
- **reverse 1,785줄 제거**(§12-A). 실제 결합 2파일(`entry_execution.py`·`bootstrap.py`), 원장 0행.
- **홀딩 근거 입력 신설** — 2차 예산 소진 후 도착한 같은 방향 신호를 청산 억제 입력으로.
- **재진입 쿨다운 만들지 않음**(대표님 "계속 판단을 해야해").

**불변:** SL no-retreat · 라쳇 · payoff · kill-exit 보호경로.

---

## 09 learn — 학습

**① 도는 것**
append-only 원장 · PIT 가용시계 · attribution · `calibration_observations` 176건 · `manage_decisions` 26,977행.

**② 배선 안 된 것 → 배선하면**

**(a) 논제 B — 이중 잠금 (record-only + 표본 부족)**
```
graduation_proposals        0행
calibration_transitions     0행
calibration_monotonicity    0행
표본 176건 / 7.6일 · 졸업선 minimum_cell_n_eff=100 → 중앙 셀 3~5개월
```
**대표님 확정 = 하니스로 5년치 셀을 채우고 수동 승인.** `graduation_proposals` 가 이미
"approval queue 의 read source"로 설계돼 있으므로 **승인 CLI 만 신설**하면 된다.
**배선하면:** 06 기대값 게이트가 **처음으로 켜진다**(현재는 안전장치가 꺼진 채 운행 중).

**(b) 논제 C — 셀 차원 축소**
```
차원별 판별력  style −0.633 · side −0.362 · regime −0.161  ← regime 이 가장 약함
4차원 → 3차원  셀 21 → 14, 중앙 도달 144일 → 119일
```
단 이 자료는 **조기컷 오염**(net_r 기반)이다. **하니스 재측정 후 자동 판정**한다.

**(c) 논제 D 재개** — 점수↔성과 조인이 15건뿐이었으나 하니스로 무제한 확보 가능.

**③ 이번 설계:** RS 후보 역할(롱후보/숏후보/해당없음)을 셀 차원에 추가할지는 **측정 후 판단**
(차원이 늘면 셀이 희석된다 — C 와 상충).

**불변:** PIT 규율 · append-only · no-lookahead(S0).

---

## 10 infra — 인프라

**① 도는 것**
typed `RuntimeConfig`(NUMERIC_TUNING_KEYS/BOUNDS · 오타 시 부팅 실패) · kill authority ·
effect/scenario/decision store · REST allowlist · `ExchangeClock`(1.0s 안전 한계, 07-20 사고 대응) ·
텔레그램 4종 · `binding_telemetry` 29,284행 · **`clock` 주입 이음새(오늘 배선)**.

**② 배선 안 된 것 → 배선하면**
| 항목 | 처리 |
|---|---|
| `reverse_store.py` 611줄 · 0행 | **제거**(§12-A) |
| `RecoveryAction.ALLOW_NEW` · `RecoveryState` 4종 | Enum 멤버 미사용 — 문자열 경유 가능성, **개별 확인 필요**(미확인) |

**③ 이번 설계**
`NUMERIC_TUNING_KEYS` 신규 등록: RS 룩백(24h) · 갱신주기(4h) · 히스테리시스(1) ·
슬롯 배분(0.50/0.25/0.25) · 1차 예산 비율(0.40) · 장기 TF 갱신 주기(D1/W1).

**불변:** kill authority · **ExchangeClock 안전 한계(절대 불가침)** · 공개 GET allowlist · 실거래 차단.

---

# 14. 전체 변경 요약

| 계층 | 이번 설계(RS·슬롯·2차) | 배선 대기(③·논제) | 규모 |
|---|---|---|---|
| 00 app | RS 전역축 주입 · reverse 배선 삭제 | RuntimePhase/WorkerState 확인 | 소 |
| 01 observe | 없음 | **I: 일·주·월봉**(지평 2일→수개월) | 중 |
| 01.5 RS | **신규**(전역축) | — | 중 |
| 02 levels | 없음 | **F: 가중치=반응×유지** · LevelKind 4종 · **E: 구간 주체** | 중~대 |
| 03 strategy | 무기 4종 2차 트리거 | **J: 매크로** · **D: 점수 임계** · AnchorKind 5종 | 중 |
| 04 scenario | 배분 40:60 · 2차 트리거 | **B: EdgeEstimate 졸업** | 중 |
| 05 entry | 신호 흡수 라우팅 · reverse 삭제 | **K: 상태기계 하류 + intents**(복기 재료 0) | 중 |
| **06 risk** | **1차 40% 상한 · 슬롯 사전배분 · 3슬롯 · 방향 게이트** | 기대값 게이트 개방 · maker 비용 반영 | **대** |
| 07 execute | 없음 | **G: maker**(cost_r 0.10→0.04R) | 중 |
| 08 manage | reverse 제거 · 홀딩근거 | 🔴 **미발화 4종**(TP·본절·목표존·불타기 전부 0건) | 대 |
| 09 learn | 셀 차원 판단 보류 | **B: 승인 CLI** · **C: regime 축** · **D 재개** | 중 |
| 10 infra | 다이얼 등록 · store 정리 | Recovery/Enum 확인 | 소 |

**두 갈래를 구분한다:**
- **이번 설계(RS·슬롯·2차 판단)** = 대표님이 오늘 확정한 뼈대. 구현 순서 ①~⑧.
- **배선 대기(③·논제)** = 이미 만들어져 있거나 정의만 된 것들. **만드는 게 아니라 켜는 것**이라 비용이 작다.

**우선순위 판단 (자료가 말하는 것):**
1. 🔴 **08 미발화 4종** — 26,977 결정 동안 TP·본절·목표존 도달 0건. 다른 무엇을 고쳐도 이게 0이면 못 먹는다.
2. **06 예산 40/60 + 슬롯** — 2차가 구조적으로 불가능한 상태를 푼다.
3. **K 상태기계 + intents** — 복기 재료가 없으면 나머지 판정을 라이브로 못 한다.
4. **B 기대값 게이트 개방** — 06 안전장치가 꺼진 채 운행 중.
5. **I 장기 TF · F 레벨 가중치** — 진입 좌표 품질(끝물 문제의 유력 후보).
6. **G maker** — 버려지는 R폭 0.5% 미만 구간이 살아날 수 있다.
7. **J 매크로 · D 점수 임계 · C 축 축소 · E 구간 주체** — 전부 하니스 측정 후.

---

# 15. 진행 중인 측정 — 전략 성적표 (2026-07-29 착수 · **결과 대기 중**)

> 대표님 지시(2026-07-28): *"기존 포지션관리가 너무 일찍 컷하는 경향이 있어서 전략의 승률과 수익,
> 타당성은 지금 매매 결과로는 좀 판단하기 힘들거같고, 그거는 이제 앞에 구현해둔 백테스팅 방식으로
> 우리 전략 다시 시뮬레이션 해보면서 보는게 맞을거같다."*

## 무엇을 측정하는가

**관리층을 의도적으로 전부 제거한 상태에서 진입 좌표의 품질만 잰다.**

| 축 | 설정 |
|---|---|
| 진입 | 시나리오 leg1 **기준가 관통** 시 체결(밴드 스침 아님 — 공짜 이득 차단) |
| 손절 | 무기가 그린 `invalidation.boundary` 그대로 |
| 익절 | 진입 ± **2R** 고정 |
| 조기청산 | **없음** (트레일·신호청산·시간청산·부분익절 전부 미적용) |
| 비용 | taker 0.05%×2 + 레이턴시 1bp×2 = 0.12% → R폭으로 나눠 R 환산 |
| 동시 터치 | SL 우선(보수적) |
| 중복 제거 | 같은 (심볼·전략·방향·좌표) 60분 내 재발행 1건으로 |

**실행:** 리플레이 하니스(`build_runtime(transport=Historical, clock=Simulated)`) — 실제 무기 코드를
과거 데이터로 구동. 재구현 0줄.

## 진행 상태 (2026-07-29 기준)

| 구간 | 기간 | tick | 상태 |
|---|---|---|---|
| 6월 | 2026-06-01 ~ 06-28 | 2,000 / 2,592 | 🟡 진행 중(77%) — 중간 채점 완료 |
| 4~5월 | 2026-04-01 ~ 05-31 | 1,800 / 5,856 | 🟡 진행 중(31%) — **약 4시간 소요 예상** |

**대기 사유:** 4~5월 완주 후 최종 수치로 **R폭 하한 임계를 확정**한다.
지금 중간값으로 임계를 정하면 표본 31%에 맞춘 과최적화가 된다.

## 중간 결과 (⚠️ 미완주 — 최종 아님)

```
                  6월(1,119건)    4~5월(1,009건)
평균 netR           −0.185          −0.414
합계               −207R           −417R
승률                41.7%           34.6%
gross 평균          +0.078          −0.065
비용 평균            0.263           0.349

종료 사유         6월      4~5월
  target        17.1%    15.4%
  stop          38.2%    45.6%
  time_cap      44.7%    39.0%
```

### 🔴 발견 1 — 조기컷이 주범이 아니다

**관리층을 완전히 제거했는데도 목표 도달이 15~17%뿐이고 손절이 38~46%다.**
07-24 진단("관리가 너무 일찍 컷한다")은 주된 원인이 아니다.
→ **§13 의 08 미발화 4종(`target_zone_reached`·`tp1_reached`·`breakeven_earned`·`pyramid_proof_ready`
전부 0건)이 관리층 버그가 아니라 "실제로 목표까지 안 간다"는 뜻임이 확인됐다.**

### 발견 2 — 두 레짐에서 일관된 신호는 R폭 하나뿐

```
R폭 구간      6월                          4~5월
            n    gross   비용     합계R      n    gross   비용     합계R
~0.4%      308  −0.019  0.557  −177.2     431  −0.076  0.598  −290.4   ← 손실의 75%
0.4~0.7%   303  −0.031  0.225   −77.6     242  −0.098  0.230   −79.3
0.7~1.2%   285  +0.188  0.134   +15.2     222  −0.137  0.133   −59.9
1.2%~      223  +0.219  0.071   +33.0     114  +0.187  0.079   +12.3   ← 유일하게 둘 다 +
```
R폭 0.4% 미만 구간은 **gross 가 −0.019/−0.076 으로 방향성이 아예 없는데 비용만 0.557~0.598R** 낸다.
두 구간 합 −467.6R = 전체 손실 −624R 의 **75%**.
**1.2% 이상만 남기면 두 구간 모두 플러스**(+33.0R / +12.3R) — 대표님 A 답변 "적게·크게"와 일치.

### 발견 3 — 두 구간 공통 최대 손실 전략

```
전략                      6월 합계R   4~5월 합계R   R폭%(중앙)
A_pullback_swing           −85.4      −151.5      0.42 / 0.32
L1_fvg_reclaim_day         −79.7       −78.0      0.27 / 0.18
L3_trendline_bounce_day     −5.8       −20.8      0.09 / 0.07  ← 비용 1.34~1.76R
```
L3 는 손절폭이 수수료의 절반도 안 된다 — **2R 을 먹어도 비용을 못 넘는다.**

## 완주 후 확정할 것

1. **R폭 하한 임계값** — 임의 0.4% 가 아니라 **수수료 바닥에서 이론적으로 유도**하고 두 구간으로 검증.
   (사후 필터라 과최적화 위험 있음 — 두 독립 구간 일관성 + 인과 메커니즘(비용/R폭)으로 방어)
2. **전략별 존폐** — 두 구간 모두 마이너스인 전략의 처분(수정 vs 비활성)
3. **§8 시드·배율 선행조건 판정** — 현재 **미충족**(기대값 음수). 완주 수치로 확정
4. **논제 C(regime 축)·D(점수 임계)** — 오염 없는 데이터가 생겼으므로 재측정

## 이 측정이 무효화하지 않는 것

전략 성적이 음수라는 사실은 **RS·슬롯 설계를 무효화하지 않는다.** 오히려:
- 전략 자체에 edge 가 없으면 **종목·방향 선택(RS)의 몫이 커진다**
- 슬롯 6→3 은 비용(최대 항목 0.263~0.349R)을 직접 줄인다
- R폭 하한은 대표님 "적게·크게" 지시의 구체적 구현 형태다

**다만 "시드·배율 상향"은 기대값이 음수인 상태에서 손실만 곱한다** — §8 선행조건이 여기서 확정된다.
