---
type: session-result
slice: S09 — 패밀리 ①② 구현·검증
date: 2026-09-08
branch: feature/v2-rebuild
base: 298ff8dc (S09 사전 지도 커밋)
role: coder (opus) · 계약 = DESIGN_V2_REBUILD §6·§11 S09·§12-3 · 사전 지도 = `01_flow_V3/03_strategy/research.md` "2026-09-08 — S09 사전 지도"
status: 구현 완료 · 커밋 없음(지시대로)
---

# S09 — 패밀리 ①② (미러 병합 · 조립 범위검증 · invariant 범위 · family 타입 · 러너 번들 축 · 완화 A/B 1회)

> **동시 작업자 주의**: 같은 워킹트리에서 S07(상관 인지 공동 배분)이 진행 중이다.
> `P/app/{bootstrap,opportunity_gate,entry_execution,entry_service,manage_execution,scan,watch}.py` ·
> `P/replay/{driver,report}.py` · `P/risk/**` · `P/observe/market_view.py` · `P/scenario/arbiter.py` ·
> `P/infra/{config,effect_store,observation_snapshots}.py` · `P/execute/models.py` · `scripts/ops/desk_data.py`
> 및 그 테스트는 이 세션이 **무접촉**이며, 아래 전체 회귀에서 그 경로의 실패는 이 슬라이스의 것이 아니다.

## ① 미러 detector 5쌍 병합 — 등가 그리드 전수 대조

**무엇을 합쳤나.** C1 의 `double top/bottom` · `head&shoulders/inverse` · `rising/falling wedge`,
C2 의 `bear/bull flag` · `descending/ascending triangle` — 열 개 detector 가 다섯 개의 **가격축 미러 쌍**이다.
종전에는 쌍마다 판정이 통째로 복제돼 있어, 한쪽만 고친 수정이 다른 쪽에 닿지 않는 이원화가 열려 있었다.

**어디에 두고 무엇을 남겼나** (S08 §⑤(b) 처방 그대로):

- 공용 = `P/strategy/pattern_primitives.py` 의 `MirrorAxis` + `solve_double_pattern` ·
  `solve_head_shoulders` · `solve_wedge` · `solve_flag` · `solve_triangle` + `directional_prior_trend` ·
  `flag_edge_pivots`. 축은 `MirrorAxis` **하나**로 받고, 부호(`sign`)·비교(`broke`)·극점 종류
  (`pivot_kind`/`counter_kind`)·선 역할(`boundary_line`/`counter_line`)만 다르다.
- 무기 잔류 = `detector_id` · **abstain 가드 코드명** · `parameter(...)` 다이얼 읽기 ·
  마지막 height/measured 가드(쌍마다 코드가 다르다) · `PatternGeometry`/앵커/emit 조립.
  커널은 가드 코드를 **모른다**: 실패는 중립 key(`MirrorReject`)로 돌아오고 무기가 자기 코드로 옮긴다.
  매핑이 커널 어휘 전량을 덮는지는 테스트가 잠근다(누락 = 사유 없는 런타임 KeyError).

**등가 증명 (실행 출력 인용).** 병합 전(HEAD `298ff8dc`) 소스를 그대로 임포트해 같은 컨텍스트로 두 트리를
돌린 그리드 전수 대조 — **91 시리즈**(형상 픽스처 20 + 그 가격축 반사 20 + 평탄/무변동 3 + 시드 난수보행
24 + 그 반사 24) × **다이얼 변주 24** × 레짐 3 × 오버레이 3(없음 / 관측전용 `event_window` / 게이트
`liquidity_drought`) × detector 10 = 91×24×3×3×10 = **196,560 셀**:

```
grid comparisons: 196560/196560 identical
  detections fired in the baseline: 2036
  distinct baseline guard codes observed: 34
     55146  blocked_overlay
     36764  regime_not_usable:range
     11648  regime_not_usable:transition
      6384  wedge_pivots_insufficient
      4448  pivot_highs_insufficient
      4448  pivot_lows_insufficient
      4352  adx_below_min
      4252  head_not_above_shoulders
      4252  head_not_below_shoulders
      4164  no_falling_wedge_slope
      4164  no_rising_wedge_slope
      4124  no_prior_downtrend
      3640  no_prior_uptrend
      2940  pivots_not_equal_within_tolerance
      2184  candles_insufficient:15m
      2128  pivots_insufficient
      1428  no_neckline_breakout
      1368  no_neckline_breakdown
       880  pole_below_min
       736  pivot_separation_below_min
       656  atr_unavailable
       520  pivot_age_above_max
       488  shoulder_age_above_max
       466  highs_not_descending
       466  lows_not_ascending
       376  apex_beyond_horizon
       212  shoulders_not_level_within_tolerance
       200  flag_range_above_max
       180  no_neckline_break
       134  highs_not_flat
       134  lows_not_flat
        96  shoulder_separation_below_min
        16  apex_out_of_horizon
         8  apex_behind_confirmation
EQUIVALENT: every (detector x series x dials x regime x overlay) cell matches
```

대조 대상은 (예외 종류·메시지 | `None` | `SignalDetection` 전체 `repr`) + near-miss trace 의 (첫 사유, 마진)
이다 — 즉 **발화 여부·기하 좌표·앵커·census 코드·마진** 전부.

**detector 별 발화(기하·앵커·emit 경로가 실제로 대조됐는가 — 0 이면 그 경로는 등가에서 빠진 것):**

```
per-detector baseline firings (all cells identical after merge):
      468 /  19656  c1_double_top_structure
      572 /  19656  c1_double_bottom_structure
      336 /  19656  c1_head_shoulders_structure
      272 /  19656  c1_inverse_head_shoulders_structure
      104 /  19656  c1_rising_wedge_structure
      104 /  19656  c1_falling_wedge_structure
       32 /  19656  c2_bear_flag_structure
       32 /  19656  c2_bull_flag_structure
       58 /  19656  c2_descending_triangle_structure
       58 /  19656  c2_ascending_triangle_structure
```

*중간 실측 정정*: 내가 처음 만든 합성 시리즈만으로는 **C2 플래그 두 detector 가 0 발화**였다(기하·앵커
경로가 대조에서 빠진 상태). 무기 단위 테스트가 실제로 발화시키는 픽스처(`test_c2_bear_continuation._bear_flag`
· `_descending_triangle` + 그 반사·변형 7종)를 그리드에 넣어 10/10 이 발화하게 메운 뒤의 값이 위 표다.

**의도한 계약 강화 1건(침묵 금지, §3-J)**: `MirrorReject.__post_init__` 이 비유한 margin 을 **trace 유무와
무관하게** 거절한다. 종전에는 비유한 margin 이 `DetectionTrace.note` 에서만 거절됐으므로 trace 가 없는 직접
호출(단위 테스트·직접 구성)에서는 조용히 통과했다. 라이브·리플레이 경로는 evaluator 가 항상 trace 를 붙이므로
**거동 차이 0**이고, 위 그리드도 trace 를 붙인 채 돌았으므로 이 차이는 대조에서 관측되지 않았다(= 그 경로는
등가로 **증명된 것이 아니라** 논증된 것이다).

**커버리지 한계(정직 표기)**: 이 그리드가 실제로 도달한 가드는 34 종이고, 병합된 커널이 낼 수 있는 나머지
가드(`flag_not_counter_trend`·`flag_lines_not_parallel`·`pattern_line_unfit`·`wedge_lines_crossed`·
`wedge_line_unavailable`·`support_not_flat`·`resistance_not_descending`·`resistance_not_flat`·
`support_not_rising`·`apex_missing`·`window_below_minimum`·`pattern_height_nonpositive`·
`measured_move_nonpositive`)는 이 시리즈 모집단에서 **도달하지 않았다**. 그 가드들은 기존 무기 단위 손계산
테스트(`test_c1_topping_reversal.py`·`test_c2_bear_continuation.py`)가 잡고 아래 ⑦ 에서 green 이지만,
등가가 **그 13종에서 실측된 것은 아니다**(⑨-4 로 이월).

**가드-순서 반례 테스트 (무기당 1개).** `pattern_strength` 는 `_emit` 에서 읽히므로 **모든 가드 뒤**다.
범위 밖 값(1.5)을 얹고 ⓐ 기권 프레임은 여전히 기권하고 ⓑ 발화 프레임은 `DetectorConfigurationError` 로
죽는 것을 쌍으로 단언한다(ⓑ 가 없으면 이 테스트는 공허하다) —
`test_emission_dials_are_read_after_the_guards_not_before`(C1 6 케이스 / C2 4 케이스).
S08 Codex S2 회귀(다이얼 읽기가 가드 앞으로 이동)의 잠금이다.

**B `BreakoutFlowQualityDetector` 는 병합하지 않았다** — 같은 계열(볼륨 확장)이나 **다른 산식**이다:
baseline 이 `median(series[break_index-21:break_index-1])`(`B/detectors.py:317`)이고 기준봉이 **돌파봉**인 반면
공용 `primitives.volume_expansion_flow` 는 `prior_window_mean_volume` + 트리거봉이다. 병합하면 median→mean
산식 변경 + 가드 코드명 변경(`volume_ratio_below_min` → `volume_expansion_below_min`)이라 44% 병목 지표의
census 계보가 끊긴다. → "같은 계열·다른 산식, 병합 비권장"으로 고정(사전 지도 §2-2 유지).

**줄 수(과장 금지).** 코드 라인(주석·docstring 제외) 기준 C1 1085→844(−241) · C2 943→746(−197) 로 무기
파일은 438 줄 줄었고, 공용 커널은 719→1359(+640) 늘어 **합계는 +202 줄**이다. 이 병합의 이득은 "줄이
줄었다"가 **아니라** 같은 판정이 한 곳에만 존재한다는 것(미러 드리프트가 구조적으로 불가능)이고, 그 대가는
중립 reject 어휘·solution 데이터클래스·키워드 시그니처의 배관이다.

## ② 조립 다이얼 범위 검증 · invariant 적용 범위 · family 타입

**(a) 접근자 AST 추출기 SSOT 이동 (중복 0).** `T/strategy/test_promoted_parameters.py:134-176` 에 있던
추출기를 `P/strategy/promoted_parameters.py`(**이 슬라이스가 만든 유일한 새 파일**)로 옮겼고, 테스트는 그
SSOT 를 import 해 소비한다(`_accessor_defaults = accessor_defaults`) — 사본 0.
추출 대상은 무기 폴더의 `detectors.py`/`blueprint.py`/`evaluators.py` 뿐(AST 인구조사 가시성 계약 유지 —
다이얼 읽기를 공용 프리미티브로 옮기면 이 인구조사가 조용히 눈이 먼다).
실측: **19 무기 347 판독 지점**, 범위(lower/upper)를 정적으로 못 읽는 지점 **0**, default 를 정적으로 못
읽는 지점 2(`a6_lookback_bars_1h`·`a6_lookback_bars_4h` = 표현식 default, 종전 추출기도 동일 제외).

> **2026-09-09 보강(Codex astra S2 — 잠재).** 첫 판의 인구조사는 `func.id in ("parameter","integer_parameter")`
> + `len(args) >= 3` + 리터럴 키만 봤으므로 **별칭 import**(`import parameter as dial`)·**키워드 호출**
> (`name=`/`default=`)·**모듈 속성 호출**을 통째로 놓쳤고, 놓친 지점은 "제약 없음"으로 조용히 통과했다 —
> 인구조사의 눈먼 자리가 곧 검사 면제가 되면 이 게이트는 있으나 마나다. 셋 다 보게 넓히고, 그래도 못 읽은
> 것은 **fail-closed** 로 바꿨다: 범위를 못 읽은 지점은 그 키의 오버라이드를, 다이얼 **이름**조차 못 읽은
> 지점은 그 무기의 오버라이드 전부를 사유 `accessor_unresolved` 로 거절한다
> (`weapon_unresolved_accessor_sites`). 넓힌 뒤 실측도 **347 지점·미해석 0**(라이브 거동 불변).

**(b) 조립이 범위를 본다.** `P/app/composition.py::_apply_parameter_overrides` 가 spec 재검증 **뒤**에
`parameter_bound_violations(strategy_id, overrides)` 로 detector 접근자 도메인을 대조해 거절한다.
종전에는 범위 밖 값이 조립을 통과해 런이 시작되고, 매 틱 전 셀이 `DetectorConfigurationError` 로 강등된 뒤
드라이버의 **사후** 게이트(`replay/driver._refuse_misconfigured_run`)에서만 잡혔다 — 몇 시간짜리 런을 버린
뒤에야 오타를 아는 순서였다. 사전 게이트 `validate_parameter_overrides` 도 같은 함수를 통과하므로 두 경로가
갈라지지 않는다(순서: spec 계약이 먼저 말하고 그 뒤 접근자 도메인 — 기존 메시지 계약 보존).

실증(테스트): L3 `trendline_volume_ratio` 하한 1.0(포함, `L3/detectors.py:245-247`) — 20% 완화 0.96 은
**조립에서 거절**, 5% 완화 1.14 는 통과해 spec 에 착륙. 정수 접근자의 소수 오버라이드도 거절.
판정식 동일성은 접근자 **전수**(347 지점 × 경계 5 프로브 = 1,700+ 케이스)를 런타임
`parameter`/`integer_parameter` 에 직접 먹여 부등호가 같은지 대조해 잠갔다.
부수 실측: **19 무기가 선언한 값 자체는 자기 detector 도메인을 전부 통과**(위반 0).

**(c) invariant 적용 범위 확장 (1~9 전량).** `validate_arsenal(manifests)` 의 검사 범위를 **발견 전량**
(disabled 포함)으로 넓혔다 — 무기 단위 invariant 1~9 도, 무기고 단위 중복(strategy/blueprint/detector
id·family variant)도 같은 한 범위다. `composition.assemble_weapons` 가 `validate_arsenal(copied)` 로 부른다.

> **2026-09-09 정정(opus 검수 S2).** 첫 판은 `validate_arsenal(manifests, *, entering=None)` 2인자화로
> 중복 검사만 **진입분**에 걸었는데, 그 조립은 네 줄 뒤 `StrategyRegistry(specs=발견 전량)` 를 세우고
> 그 생성자가 id 유일성을 전량에 요구한다 — 비활성 무기가 활성 무기와 blueprint/detector id 를 나눠
> 가지면 무기고 검증은 통과하고 레지스트리가 `ValueError("duplicate blueprint owner")` 로, 그것도
> `except WeaponInvariantError` 밖에서 죽는다(실측 재현: `test_the_live_assembly_never_lets_the_registry_
> raise_an_untyped_duplicate_error` 가 수정 전 그 ValueError 로 실패). 계약을 하나로 고정했다:
> **중복 id 는 disabled 라도 금지**. `entering` 인자는 제거.

현재 로스터는 disabled 0 이라 **라이브 거동 불변**이고, 테스트가 ⓐ 합성 disabled 무기의 도메인 밖 family 를
부팅이 잡는 것과 ⓑ 대기 중 무기의 중복 id 를 부팅이 **무기고 어휘로** 죽이는 것(조립 경로 포함)을 함께 잠근다.

**(d) `family` 타입 승격.** `StrategySpec.family: StrategyFamily` — 도메인 안의 값은 `__post_init__` 이
멤버로 승격한다. `str, Enum` 이라 **값 비교·JSON 직렬화·dict 키·str 연산 무변경**이고, 그 무변경을
`test_every_weapon_family_is_a_typed_enum_member_not_a_bare_string` 이 항목별로 단언한다
(`json.dumps(family) == json.dumps(family.value)` · `family.strip() == family.value` ·
`{family: 1}[family.value]`; `_FAMILY_KR.get(spec.family)` → 한글 라벨, `StrategyOpinion.situation_hint`
도 종전과 같은 문자열).

> **2026-09-09 정정.** "무변경"에 f-string 을 넣으면 거짓이다 — 파이썬 3.12 실측으로 `str, Enum` 은
> `StrEnum` 이 아니라서 `f"{family}"` 는 값이 아니라 `"StrategyFamily.<NAME>"` 을 준다(`json.dumps` 는
> 값 그대로). 그래서 테스트는 그 **차이 자체를** 단언한다(`f"{family}" != family.value`) — 보간 소비자가
> 새로 생기면 이 계약을 다시 보게 하는 잠금이다. 전 트리 `str(family)`/f-string 보간 소비자는 **0 건**
> (유일 매치는 invariant 9 위반 메시지의 `!r`, 그리고 `registry.specs_in_family` 의 비-멤버 분기).
도메인 **밖** 문자열은 생성자가 죽이지 않고 정규화 문자열로 남긴다 — 무기고 계약은 부팅 invariant 9 가
지고 `StrategySpec` 은 무기 아닌 픽스처에도 쓰이기 때문(기존 테스트가 잠근 설계).
`manifest` invariant 9 는 값 목록 대신 `isinstance(spec.family, StrategyFamily)` 로,
`registry.specs_in_family` 는 멤버 동일성 비교로 타입화했다. `variant` 는 `str` 유지 + **소문자
snake_case 토큰** 검증 추가(19 무기 전부 통과 실측). 19 SPEC 은 이미 `StrategyFamily.*` 멤버로 선언돼
있었으므로 선언 변경 0.

## ③ 실험 러너 팔 축 — API 와 동일성 검사

`P/replay/driver.py` 는 **무수정**이다(S07 소유). 팔의 두 번째 축은 `run_replay` 의 **기존 인자** `bundle` 을
자식 스크립트가 구성해 넘기는 방식으로 얹었다 — 변경은 `P/replay/experiment.py` 하나.

- `_arm_script()` = `bundle_from_document(options['bundle'])` → `run_replay(..., bundle=bundle, ...)`.
  번들 문서도 **그 팔의 트리**가 파싱한다(부모가 대신 해석하면 팔이 무엇을 돌렸는지 부모 어휘로 위조된다).
- `run_experiment(..., arm_a_bundle=None, arm_b_bundle=None)` · CLI `--arm-a-bundle/--arm-b-bundle`.
- `ArmResult.bundle_id`/`bundle_digest` 추가, `ARM_REPORT_KEY_PATHS` 에 `("bundle","bundle_id")`·
  `("bundle","digest")` 추가 — 리포트 키가 다른 자리로 옮겨가면 **런이 끝난 뒤 KeyError** 가 아니라 계약
  테스트가 먼저 잡는다(2026-09-08 `window_start` 실사고와 같은 계열).
  **2026-09-09 정정(검수 S3)**: 이 두 키만 *필수*에서 내려 기본값 `""`(축 없음)로 읽는다
  (`ARM_REPORT_OPTIONAL_KEY_PATHS`) — 번들 블록이 없는 **옛 판 리포트**를 A 팔로 쓰면 팔이 완주한
  뒤에 거절돼 몇 시간이 버려졌다. 값이 실제로 돈 그것인지는 계보 대조가 계속 본다.
- `assert_arm_assembles(..., bundle_document=)` = 그 번들의 실제 조립(전략 좁힘 + `parameter_overrides` +
  `force_state`)을 **실행 전에** 시도한다 → ②(b) 범위 검증이 여기서 걸리므로 오타난 다이얼은 런 밖에서 죽는다.
  (조립 스모크의 무기 열거를 `active_weapon_ids` → `weapon_ids` 로 바꿨다: 이 스모크가 묻는 것은
  "조립되는가"이지 "이번 스캔에 도는가"가 아니기 때문이다. **2026-09-09 정정** — 종전 문장은 사유를
  "PASSIVE 무기를 강제하지 않은 번들이면 활성 집합이 비어 ZERO 오판"이라 적었으나 **거짓**이다:
  `active_weapon_ids` 는 `strategy_registry.active_specs` = `StrategyState.runs_detectors` 라
  PASSIVE_OBSERVE 를 **포함**한다. 실제로 활성 집합이 비는 경우는 `force_state` 가
  `DISABLED_MAINTENANCE` 인 번들이고, 그때도 "조립은 된다"가 맞는 답이다.)

**동일성 검사(유지 + 확장).**

- 동일성 거절 = "**소스도 번들 거동도 같음**"일 때만(사전 비교 + 사후 비교 둘 다).
  **2026-09-09 정정(검수 S2)**: 첫 판은 비교 축이 `StrategyBundle.digest` 였는데 그 digest 는
  `bundle_id` 를 담으므로 **내용이 같고 이름만 다른 두 번들이 정당한 A/B 로 통과**했다(Δℓ≡0 성적표가
  "차이 없음"이라는 측정으로 읽힌다). `bundle.behavior_digest`(라벨 제외 = 전략·매뉴얼·오버라이드·
  강제 상태)를 신설해 동일성 판정과 trial 키를 그 축으로 옮겼다. 런 저장소를 가르는 identity 는
  `digest` 가 그대로 지고, 계보 대조(리포트가 말한 digest ↔ 부모가 적은 digest)를 **동일성 판정보다
  먼저** 돌려 부모가 계산한 거동 축을 쓸 근거를 세운다.
- 창(`window_start`/`window_end`) · 좌표 수(`planned_total`) · `config_digest`(두 팔 동일 + 계보 행과 동일)
  · `scan_errors` 0 — **네 검사 전부 종전 그대로 유지**.
- 신설: 팔이 실제로 돈 번들 digest 가 **계보 행에 적은 것과 같은지**(config 축과 같은 계약).
- 계보 trial 행 키 = (캠페인·데이터 정체성·코드 digest·config digest·**번들 거동 digest**·평가창·팔) —
  같은 코드·같은 창의 다른 다이얼이 한 시험으로 흡수되면 DSR 분모가 훼손되고, 반대로 이름만 바꾼
  반복 시험이 새 행으로 늘어도 분모가 훼손된다.
- 오타난 번들 문서는 **팔이 돌기 전에** `BundleDocumentError` 로 죽는다(부모가 digest 를 계산하며 파싱).

## ④ census 마진 기반 완화 A/B 1회

### 선택 근거 (직관 0 — 원장 실조회)

사전 지도가 준 후보 3(L3 `volume_ratio_below_min` · C2 `pole_below_min` · S `reclaim_quality_below_min`)을
`data/auto_trade_runtime/scan_dispositions.sqlite3` **사본**(읽기 전용 복사 후 `%TEMP%` 에서 조회, 라이브
파일 무접촉)의 `near_miss_json`·`near_miss_margin_json` 으로 KST 일자별 재집계했다. `relax_admits` 산식은
일일 리포트와 같은 누적 빈(5% = `>1.00`+`0.95-1.00`, 20% = +`0.80-0.95`, 50% = +`0.50-0.80`).

| 후보 (detector:사유) | KST 09-07 프레임(무기 내 점유) | relax 5% / 20% / 50% | KST 09-08 프레임(점유) | relax 5% / 20% / 50% |
|---|---|---|---|---|
| **L3 `trendline_bounce_structure:volume_ratio_below_min`** | **3,614 (83.9%)** | **106 / 492 / 1,268** | **5,738 (65.1%)** | **272 / 1,264 / 3,864** |
| C2 `c2_bear_flag_structure:pole_below_min` | 442 (3.3%) | 0 / 0 / 0 | 720 (9.0%) | 0 / 120 / 280 |
| C2 `c2_bull_flag_structure:pole_below_min` | 482 (3.6%) | 0 / 0 / 0 | — | — |
| S `sweep_reclaim_quality:reclaim_quality_below_min` | 198 (1.4%) | 10 / 122 / 122 | 192 (0.8%) | 90 / 192 / 192 |

**판정**: L3 `volume_ratio_below_min` 만이 ⓐ 그 무기의 **지배적** 첫 가드이고 ⓑ 5% 완화에서도
`relax_admits` 하한이 0 이 아니다(106 / 272 프레임). C2 `pole_below_min` 은 5% 에서 0 이고(C2 의 마진 보유
병목은 `pole_below_min` 이 아니라 `adx_below_min` = 966/760 프레임, relax 5% 200/120), S
`reclaim_quality_below_min` 은 모집단이 198/192 프레임으로 작다. → **L3 선택**.
*사전 지도의 점유율(L3 62%·C2 52%·S 21%)은 09-07 예비 판독(6차 재기동 후 50분·115 run)이고 위 표는 KST
일자 전량 재집계라 값이 다르다 — 순위(L3 우위)는 같다.*

**완화 폭 = 5%(1.2 → 1.14)**, 20% 가 아니다. 근거: `trendline_volume_ratio` 의 detector 도메인이
`lower=1.0`(포함)이라 **20% 완화 0.96 은 접근자 도메인 밖**이고, 이번 슬라이스가 넣은 조립 범위
검증(②(b))이 그것을 조립에서 거절한다(그 거절 자체를 테스트로 고정). 도메인 안에서 census 가 직접 숫자를
주는 지점은 `relax_admits` 의 5% 열 하나뿐이다(최대 허용 완화는 1.2→1.0 = 16.7%인데 그 지점의
`relax_admits` 값은 계측되지 않는다 — 빈 경계가 0.95/0.80 이라 5%와 20% 사이는 하한만 안다).

**다이얼 값은 바꾸지 않았다** — 두 팔 모두 번들 `parameter_overrides` 로만 다르고
`weapons/L3/manifest.py` 와 `test_promoted_parameters` 의 승격 목록은 무수정이다. `evidence_status` 상향 0.

### 실행 (`%TEMP%` 격리)

- 데이터셋 `data/replay/datasets/ETHUSDT_2026-08-02_2026-08-31_02afe139a22d`(30일·392파일·missing 0), 읽기 전용.
- 두 팔 모두 `--arm-a-source/--arm-b-source = 00_auto_trade/src`(**같은 트리**), 번들만 다름:
  - A `l3-volume-base` = `{"strategy_id":"L3_trendline_bounce_day","parameter_overrides":{},"force_state":"active"}`
  - B `l3-volume-relax5` = 위 + `{"trendline_volume_ratio":1.14}`
  - `force_state:"active"` 는 **양팔 동일** — L3 는 PASSIVE_OBSERVE 라 강제하지 않으면 04 에서
    `REJECT:passive_observe` 로 멈춰 성적표 자체가 없다(§16-f 심의 용도 그대로).
- `--step 5m --warmup-ticks 0`, `max_ticks` **미지정 = 창 전체**(리포트 실측 `planned_total` = **8,682** 좌표,
  틱 10,853). 두 팔 합계 약 2 시간(같은 기기, 앞부분은 전체 회귀와 CPU 경합).

### 팔 정체 (동일성 검사가 실제로 통과한 값)

| | A | B |
|---|---|---|
| `run_id` | `replay-5a4b68df1332d0d3` | `replay-95576b1817cacf96` |
| 번들 | `l3-volume-base` / `ce96dd4b5953…` | `l3-volume-relax5` / `ebe3bbf5a20f…` |
| `runtime_source_digest` | `30d1983fdfa7…` | `30d1983fdfa7…` (**같은 트리**) |
| `config_digest` | `ba898d115097…` | 동일 (계보 행과도 동일) |
| `universe_digest` | `fdc9cd981074…` | 동일 |
| 창 | `2026-08-02T00:05:00+00:00 .. 2026-09-01T00:00:00+00:00` | 동일 |
| `planned_total` | 8,682 | 8,682 |
| `scan_errors` | **0** | **0** |
| `evaluation_mode` | `research_replay` | `research_replay` |
| 리포트 `bundle.effect` | `strategy_filter+forced_state` | `strategy_filter+forced_state+parameters` |

**소스 digest 가 같은데 실험이 성립한 것 자체가 이번 슬라이스의 팔 축 확장이다** — 종전 러너였다면
"both arms point at the SAME runtime source bytes" 로 거절됐다.

### 판정 (러너 산출 그대로)

```
verdict=INCONCLUSIVE  n_days=29  mean_diff=0.0  lcb_one_sided=0.0  ucb_one_sided=0.0
unpaired_days=0  bankrupt_days=0  block_length=3  resamples=10000  alpha=0.0125  minimum_days=7
verdict_reason=degenerate_resample_interval
```

`INCONCLUSIVE` 는 **정상**이고, 그 사유가 표본 부족이 아니라 `degenerate_resample_interval` 인 이유는
아래대로 **두 팔 모두 체결 0** 이라 Δℓ_d 가 29 일 전부 정확히 0 이었기 때문이다(성과 주장 0).

### 완화가 실제로 만든 것 (깔때기·근접실패 census)

| 지표 | A (1.2) | B (1.14) | Δ |
|---|---|---|---|
| `volume_ratio_below_min` 프레임 | 9,618 | 9,370 | **−248** |
| ┗ 그 가드의 마진 `0.95-1.00` 빈 | **248** | 214 | — |
| `trendline_slope_against_side` | 800 | 902 | +102 |
| `trendline_not_touched` | 1,762 | 1,852 | +90 |
| `no_fitted_trendline` | 708 | 748 | +40 |
| `scan_candidates` | 28 | **36** | **+8** |
| `scenarios_materialized` | 28 | 36 | +8 |
| `risk_evaluations` / `entry_fills` | 0 / 0 | **0 / 0** | 0 |
| `economics.realized_pnl` | 0.0 | 0.0 | 0 |

**세 가지 사실 (해석 아님)**

1. **마진 빈이 완화의 admission 을 정확히 예측했다** — A 의 `0.95-1.00` 빈 248 프레임 = B 에서 그 가드가
   줄어든 양 248. 라이브 census 의 `relax_admits` 정의(5% 완화 = 그 빈)가 리플레이에서 **수치까지 재현**됐다.
   (RF3·BM1 파일럿에서 확인된 "마진 빈이 완화 결과를 예측한다"의 세 번째 사례.)
2. **이번엔 통과가 생겼다** — RF3(z 완화)·BM1(형상 완화)이 후보 +0 이었던 것과 달리 L3 는 **후보 +8 (28→36,
   +28.6%)** · 시나리오 +8. 즉 census 근거로 고른 이 다이얼은 **공급을 실제로 늘린다**.
   풀려난 프레임의 대부분은 다음 가드가 다시 잡았다(추세선 기울기 역행 +102 · 미터치 +90 · 미적합 +40 =
   +232 프레임). *단위 주의*: 근접실패는 **프레임** 가중 합이고 후보 수는 **셀**(무기×심볼×사이드) 단위라
   248 = 232 + 후보증가 로 등식을 세우지 않는다 — 두 축을 더해 하나로 만들지 않았다.
3. **그런데 경제적 효과는 측정되지 않았다** — 두 팔 모두 `risk_evaluations` 0 · 체결 0 이다. L3 의 병목이
   03 볼륨 가드 **다음에** 하나 더 있다: 04 에서 28/36 시나리오가 만들어졌는데 05 트리거
   (`trendline_retest_hold` + LADDER)가 이 창에서 **한 번도 발화하지 않아** 06 에 도달한 인텐트가 0 이다.
   따라서 이 A/B 는 "완화가 공급을 늘린다"까지만 말하고 **"그 공급이 돈이 되는가"는 말하지 않는다**.

**결론 = 다이얼 값 변경 0.** 판정은 `INCONCLUSIVE` 이고 그것이 정상이다(§12-3). 승격·`evidence_status`
상향 0. 다음 질문은 "완화 폭을 더 키울까"가 **아니라** "L3 의 04→05 가 이 창에서 왜 0 인가"이며, 그것은
다이얼이 아니라 트리거 계약의 문제다.

**계보**: 두 팔 모두 `%TEMP%/s09ab/trials.sqlite3` 캠페인 `s09-l3-volume-relax` 에 trial 로 기록됐다
(키에 번들 digest 포함 → 같은 코드·같은 창의 두 다이얼이 **두 개의 시험**으로 센다). 최종 홀드아웃은 열지
않았다(`final_holdout=False`, `evaluation_mode=research_replay`). 산출물·번들·원장은 전부 `%TEMP%` 이며
저장소에 커밋하지 않았다(`data/` 는 gitignore, 재현용 원문은 아래).

```json
A: {"bundle_id":"l3-volume-base","strategy_id":"L3_trendline_bounce_day","parameter_overrides":{},"force_state":"active"}
B: {"bundle_id":"l3-volume-relax5","strategy_id":"L3_trendline_bounce_day","parameter_overrides":{"trendline_volume_ratio":1.14},"force_state":"active"}
```

## ⑤ 식별자·계보 동결 증명

`git diff HEAD -- P/weapons P/strategy | grep -E '^[-+].*(strategy_id|blueprint_id|detector_id|style=|abstain\()'`
에서 **식별자 토큰을 건드린 줄은 주석 3줄뿐**이다(선언 변경 0):

```
+#   * 무기(남김) = ``detector_id`` · **abstain 가드 코드명**(census 계보 키) · ``parameter(...)``
+#: (detector_id → 매핑, 커널 key 집합) — 전수성 계약의 SSOT (테스트가 읽는다).   [C1]
+#: (detector_id → 매핑, 커널 key 집합) — 전수성 계약의 SSOT (테스트가 읽는다).   [C2]
```

나머지 매칭 줄은 전부 `-            return abstain(context, "<code>")` 형태 = **가드 코드 리터럴의 이동**
(무기 파일 안 매핑표로)이며, 이동 뒤 사라진 코드는 0 이다(제거된 19 리터럴 전부 새 파일에 존재).
AST 로 두 판의 가드 코드 어휘를 직접 비교:

```
C1_topping_reversal_swing: HEAD 25 codes | now 25 | lost [] | added []
C2_bear_continuation_swing: HEAD 25 codes | now 25 | lost [] | added []
```

`T/strategy/test_passive_observe_roster.py`(ACTIVE 7 / PASSIVE 12 리터럴) · `test_near_miss_trace.py`
(코드명 잠금) **무수정 green**. `test_promoted_parameters.py` 는 추출기를 SSOT import 로 바꾼 것 외에
승격 다이얼 리터럴 목록 무수정(다이얼 값 변경 0). 세 파일 표적 실행:

```
113 passed in 3.13s
```

## ⑥ 변경 파일 (이 슬라이스 소유분)

프로덕션

- `P/strategy/pattern_primitives.py` — 미러 커널 5 + `MirrorAxis`/`MirrorReject`/solution 5 + `directional_prior_trend`/`flag_edge_pivots`
- `P/strategy/promoted_parameters.py` — **신규(허용 1개)**: 접근자 AST 인구조사 SSOT + 범위 판정
- `P/strategy/spec.py` — `family: StrategyFamily` 승격 · `variant` 토큰 검증
- `P/strategy/manifest.py` — invariant 9 타입화 · `validate_arsenal` 검사 범위 = 발견 전량
- `P/strategy/registry.py` — `specs_in_family` 타입화
- `P/app/composition.py` — 오버라이드 범위 검증 · `validate_arsenal(copied)`
- `P/replay/experiment.py` — 팔의 번들 축(스크립트·조립 스모크·계보 키·동일성 검사·CLI) ·
  거동 축 동일성(`behavior_digest`)·선택 리포트 키·`_arm_result` 분리
- `P/replay/bundle.py` — `behavior_digest`(라벨 제외 거동 축) 신설
- `P/weapons/C1_topping_reversal_swing/detectors.py` · `P/weapons/C2_bear_continuation_swing/detectors.py` — 커널 소비 + 가드 매핑

테스트

- `T/strategy/test_promoted_parameters.py` · `T/strategy/test_weapon_manifest.py` ·
  `T/strategy/test_c1_topping_reversal.py` · `T/strategy/test_c2_bear_continuation.py` ·
  `T/app/test_composition.py` · `T/replay/test_experiment.py` ·
  `T/replay/test_driver.py`(지정 테스트 1개의 판별식 보강 — 2026-09-09 검수 반영)

**문서**: `01_flow_V3/CHECKLIST.md`·`PLAN.md`·`PHASE.md`·`research.md` 는 **건드리지 않았다** — 이 슬라이스의
지시 산출은 이 세션결과 파일 하나이고, 권위 계획 갱신은 통합 담당(lead) 몫이다(0-DOC 의 "권위 계획 먼저
갱신" 순서를 동시 작업자 2인이 각자 쓰면 충돌한다).

**새 파일 = 1개**(`promoted_parameters.py`). **커밋 없음.** `data/auto_trade_runtime/**` 는 **읽기 전용 사본
조회만**(라이브 파일 무수정), `config/**`·`.env`·봇·`./ctl` 무접촉, `P/execute/**`·`P/infra/kill.py`·
`transport.py`·`clock.py` 무수정, S07 소유 파일 무접촉.
ruff 신규 위반 **0**(변경 파일별 HEAD 대비 동수: pattern_primitives 44=44 · C1 3=3 · C2 4=4 · spec 23=23 ·
manifest 8=8 · registry 8=8 · composition 11=11 · experiment 19=19 · promoted_parameters 신규 0).

## ⑦ 검증 — pytest 요약행(내 실행 인용) · safety

**지정 집합** (`tests/auto_trade/strategy` + `tests/auto_trade/weapons` +
`tests/auto_trade/replay/test_experiment.py` + `tests/auto_trade/app/test_bootstrap_runtime.py`):

```
799 passed in 35.38s
```

**최종 재실행**(위 지정 집합 + `tests/auto_trade/app/test_composition.py`, **현 워킹트리 최종 상태**):

```
822 passed in 37.56s
```

**전체 회귀** (`tests/auto_trade tests/test_crypto_desk.py tests/test_daily_self_review.py`) — **2회 실행**:

```
1차:  6 failed, 6951 passed, 1 skipped in 714.50s (0:11:54)
2차:  3 failed, 6961 passed, 1 skipped in 837.32s (0:13:57)     ← 현 워킹트리 최종
```

⚠️ **두 회귀 사이에 워킹트리가 움직였다** — S07 이 동시에 작업 중이라 1차의 실패 5건 중 4건
(`test_crypto_desk.py`)과 1건(`test_report.py`)이 2차에서 **사라졌고**(그쪽이 고쳤다), 대신 S07 소유
`app/entry_execution.py`+그 테스트의 in-flight 상태에서 **새 실패 2건**이 생겼다. 내 것으로 남은 실패는
**1건뿐이며 두 회귀에서 동일**하다.

**안전 불변식**:

```
safety invariant check: PASS
```

(`python -B scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --skip-env-keys`.
훅이 `scripts/ops/desk_data.py` 2건을 warning 으로 띄웠으나 그 파일은 **S07 소유**이며 이 세션 무접촉이다.)

### 실패 6건 귀속 (§3-N: 남의 것으로 떠넘기지 않고 내 것을 먼저 짚는다)

| 실패 | 회귀 | 귀속 | 근거 |
|---|---|---|---|
| `replay/test_driver.py::test_an_out_of_domain_override_refuses_to_score_instead_of_writing_a_clean_report` | 1·2차 | **이 슬라이스가 원인** | 아래 🔴 |
| `app/test_entry_execution.py` 2건 (`..._partial_fill_with_no_recorded_binding...` · `..._approval_binding_reaches_the_durable_order_facts`) | 2차 | S07 | `entry_fill_reallocation_required` · `('alloc-v2','dist-2')` = 공동 배분 재배분 판정. `app/entry_execution.py` 와 그 테스트 **양쪽이 S07 수정 상태**(`git status` M/M) |
| `replay/test_report.py::test_same_inputs_produce_byte_identical_json` | 1차만 | S07 | 리포트 문서에 `'allocation'` 키가 새로 생김(`Extra items in the left set: 'allocation'`) — 2차에서 해소됨 |
| `test_crypto_desk.py` 4건 | 1차만 | S07 | `exposure_from_claims() got an unexpected keyword argument 'max_side_r'` · `KeyError: 'long_short_names'` · 데스크 JS `function budgetBar(` 미배선 — 2차에서 해소됨 |

🔴 **ACTION REQUIRED (통합 담당에게)**: `test_an_out_of_domain_override_refuses_to_score_instead_of_writing_a_clean_report`
는 **내 변경이 원인**이고 계약상 의도된 것이다 — 그 테스트는 "도메인 밖 값이 **조립을 통과해** 런이 끝까지
돌고 사후 게이트가 성적표를 막는다"를 잠근다. ②(b) 이후 그 값은 **런이 시작되기 전에** 거절되므로
(`driver._refuse_invalid_parameter_overrides` → `ReplayRefused`) `pytest.raises(ReplayMisconfigured)` 가 깨진다.
거동은 **더 이르고 더 강해졌다**(부작용 0·store 디렉터리 생성 0, 그 테스트의 `report.json` 부재 단언은 여전히 참).
`tests/auto_trade/replay/test_driver.py` 는 **S07 소유(무접촉 지시)** 라 제가 고치지 않았습니다. 필요한 수정 2줄:

```python
-    with pytest.raises(ReplayMisconfigured) as exc_info:
+    with pytest.raises(ReplayRefused) as exc_info:
...
-    assert "detector_configuration_error:a5_htf_trend_alignment" in message
+    assert "outside the detector bound" in message and "a5_htf_min_separation_atr" in message
```

> **2026-09-09 후속(검수 S3).** lead 가 위 2줄을 반영했는데 `ReplayMisconfigured` 는 `ReplayRefused` 의
> **서브클래스**라 `pytest.raises(ReplayRefused)` 만으로는 구 거동(런 완주 후 사후 거절)도 통과한다 —
> 그 아래 `assert isinstance(exc_info.value, ReplayRefused)` 는 `raises` 가 이미 보장하는 것이라 공허했다.
> 두 거동을 가르는 판별식으로 **`assert not runs_root.exists()`**(런 밖 거절 = 부작용 0)를 넣고 공허한
> `isinstance` 단언은 제거했다.

**`_refuse_misconfigured_run` 은 "도달 불가에 가깝다"는 서술 — 2026-09-09 철회(거짓).**
사후 게이트는 그대로 살아 있고, 조립이 **정적으로 볼 수 없는 실패 계열**을 여전히 진다. 반례가 실재한다:
`pattern_formation_lookback = 20` 은 접근자 도메인 `[20, 200]` 안이라 조립을 통과하지만, C1 기본
`prior_uptrend_lookback=12`·`pattern_pivot_width=3` 과 만나면
`weapons/C1_topping_reversal_swing/detectors.py:209-217` 의 `minimum = max(atr+1, 2*pivot+3, prior+2*pivot+3) = 21`
을 밑돌아 **매 틱 `DetectorConfigurationError`** 가 난다. 조립 AST 인구조사는 다이얼 **하나씩의** 범위만
읽으므로 이런 **다이얼 간 교차 제약**은 원리상 못 본다 — 그 계열이 사후 게이트의 소관이고, 도달 불가가
아니라 **살아 있는 남은 커버리지**다.

## ⑧ A+ 기준 자기채점 (사전 지도 §7)

| # | 기준 | 채점 | 근거 / 미달분 |
|---|---|---|---|
| 1 | 승격 금지 준수 | **PASS** | `evidence_status` 변경 0 · 19 무기 전부 `OPERATIONAL`(`test_every_weapon_declares_a_mechanism_and_claims_only_operational_evidence` green) · §1.1 의 B/L1 +0.37R 인용 0. **정직 표기**: "invariant 9 가 근거 없는 상향을 거절함"의 뮤테이션 증명은 **기존** 테스트(`test_invariant_9_requires_an_evidence_ref_above_operational` — `RESEARCH_ADOPTED` + 빈 `evidence_ref` → 위반)가 하고 있고 나는 그것을 새로 만들지 않았다. 내가 한 것은 그 검사의 **적용 범위를 disabled 포함 전량으로 넓힌 것**(②(c))이다. |
| 2 | 완화는 census 마진에서만 | **PASS** | ⓐ 마진 빈 분포 = ④ 표(원장 실조회) ⓑ `relax_admits` 하한 = 라이브 5% 106/272 프레임 ⓒ **그 완화가 실제로 통과를 만든 리플레이 런 id = `replay-95576b1817cacf96`**(후보 28→36, 가드 통과 +248 프레임 = A 의 `0.95-1.00` 빈과 정확히 일치). 직관 완화 0건 · 후보 3 중 선택 근거를 수치로 제시 · 완화 폭(5%)도 census 열과 detector 도메인에서 유도 · **다이얼 값 변경 0**. |
| 3 | 식별자·계보 동결 증명 | **PASS** | ⑤ — 선언 변경 0, 가드 코드 어휘 25/25 무손실, `test_passive_observe_roster`·`test_near_miss_trace`·승격 다이얼 목록 무수정 green. |
| 4 | 미러 병합 등가 증명 | **PASS(조건부)** | 196,560/196,560 셀 일치, 10/10 detector 발화(32~572), 무기당 가드-순서 반례 1개. **미달분**: 커널 어휘 중 13 가드가 그리드에서 미도달(①), `MirrorReject` 비유한 margin 계약 강화 1건은 논증이지 실측 아님. |
| 5 | 비교는 러너를 통과 | **PASS** | ④ — `run_experiment` 가 조립 스모크 2회 + 사전/사후 동일성(소스+번들)·창(`2026-08-02..09-01` 동일)·좌표(8,682=8,682)·`config_digest`(동일 + 계보 행과 동일)·`scan_errors`(0/0) 검사를 **실제로** 통과했고, 두 팔이 trial 원장에 각각 기록됐다. 판정은 `INCONCLUSIVE` 를 그대로 냈다(성과 주장 0). |
| 6 | 범위 갭 정직 보고 | **PASS** | ⑨ — 비용 축·기간 슬라이싱·F6/F3·등가 미도달 가드를 각각 (누가·어느 파일·어느 판정)으로 명시. 추가로 ⑦ 의 실패 6건을 **내 것 1 / S07 5** 로 귀속하고 내 것의 수정안을 제시했다. |

**냉정 자문 2줄(§3-N)**

- *이 숫자·인과를 1차 출처로 확인했나?* — 등가 그리드·접근자 347 지점·가드 어휘 25/25·`relax_admits`
  마진 빈·A/B 깔때기는 **전부 내가 실행하거나 원장을 직접 조회해** 얻은 값이다. 반면 사전 지도가 인용한
  §1.1 원장 수치(무기별 n·ΣR)와 census 점유율 예비 판독은 **재확인하지 않았고** 이 문서의 판단에 쓰지 않았다.
- *내 작업의 효과를 측정 없이 부풀리지 않았나?* — 미러 병합은 **줄 수를 줄이지 못했고**(+202) 그렇게 적었다.
  조립 범위 검증의 효과는 "런 몇 시간 뒤 → 조립 시점"이라는 **시점 이동**이지 새 결함 탐지가 아니며, 실제로
  그 이동 때문에 기존 테스트 1건이 빨간불이 됐다(⑦). 완화 A/B 는 **다이얼을 바꾸지 않았고** 성과 주장 0 이다.

## ⑨ 미해결 + 해결 경로 (누가 · 어느 파일 · 어느 판정)

1. **비용 축 A/B (§4 갭 4) — 미해결.** `execution.taker_fee_rate`/`maker_fee_rate` 는 `numeric_tuning` 에
   들어가 `config.digest` 를 바꾸는데(`infra/config.py:574-583`), `run_experiment` 는 두 팔의
   `config_digest` 동일을 **강제 거절**한다. 이 슬라이스는 그 계약을 손대지 않았다(S05 정책 스냅샷 고정의
   핵심 불변식이라 임의 완화는 계약 개정이다).
   → 누가 = **두 PM 판정**(§12 절차) · 어느 파일 = `P/replay/experiment.py`(config 축 허용 조건) +
   `P/replay/report.py`(`by_cost` 분해) · 어느 판정 = "비용은 정책인가 환경인가" — 정책이면 동일 강제를
   유지하고 비용 축은 **다른 캠페인**으로, 환경이면 비용 키에 한해 완화하고 그 완화를 계보 행에 명시.
2. **기간 슬라이싱(월·분기·창) — 미해결.** 리포트는 `by_year`(청산 UTC 연도)만 있고 30일 창에서는 셀 1개다.
   신설 지점이 `P/replay/report.py` 인데 이 파일은 **S07 소유라 이 슬라이스에서 무접촉**이었다.
   → 누가 = S07 착륙 후 별도 슬라이스(또는 S14 담당) · 어느 파일 = `P/replay/report.py` `QuantReport`
   집계축 · 어느 판정 = 기간 축을 **런 파라미터**로 둘지(다른 기간 = 다른 런 = 다른 trial, 현행 계약)
   **리포트 분해**로 둘지 — 후자는 한 런 안에서 다중 시험을 만드는 것이라 DSR 분모 규약과 함께 판정.
3. **F6/F3 (사전 지도 §3) — 범위 밖, 미착수.** F6 은 재료 3(H1 TREND organ · ADD 레인 다이얼 ·
   PYRAMID 적격 판정)이 DONE 이고 **05 LEG2 진입 배선만 미구현**(`manage/adds.py:69` 주석 실측:
   "no producer currently emits a `LegRole.ADD` ENTRY intent").
   → 누가 = S13 과 경계 협의 후 그 담당 · 어느 파일 = `P/entry/**` + `P/app/entry_service.py` ·
   어느 판정 = 피라미딩 진입을 05 레인으로 낼지 08 관리 레인으로 낼지.
   F3 은 **세션 경계(순수 시계 계산 = 재현 가능)**와 **발표 서프라이즈(달력 하드코딩·2026-12 소진 = 재현
   불가)** 두 가설을 분리해야 하고 후자는 S02 공식 fetch 배선에 의존한다.
   → 어느 파일 = `P/observe/macro_calendar.py` + `P/strategy/detector.py`(`DetectionContext` 에
   `session_state`/`EventContext` **부재**) · 어느 판정 = "F3 세션 축만 먼저 무기화할 것인가".
4. **미러 등가 그리드가 도달 못 한 가드 13종 — 부분 미해결.** ① 커버리지 한계 절 참조. 무기 단위 손계산
   테스트가 그 가드들을 덮지만 **병합 등가는 거기서 실측되지 않았다**(지금은 무해하나 미래 회귀 감지력이
   낮은 자리 = latent, S2).
   → 누가 = 다음 무기 슬라이스 담당 · 어느 파일 = 등가 프로브의 시리즈 생성기(세션 산출물, `%TEMP%`) ·
   어느 판정 = 그 13 가드에 도달하는 합성 시리즈를 추가할지, 무기 단위 테스트로 충분하다고 볼지.
5. **L3 의 04→05 공급 절단 — 이번 A/B 가 새로 드러낸 미해결.** 강제-ACTIVE 로 30일 ETH 창에서 시나리오
   28(A)/36(B) 이 만들어졌는데 `risk_evaluations` 가 **양팔 0** 이다 = 05 트리거
   (`trendline_retest_hold` + LADDER, `weapons/L3/evaluators.py`)가 이 창에서 한 번도 발화하지 않았다.
   완화가 공급을 늘려도(후보 +8) 그 다음 관문이 100% 막혀 있으면 경제적 효과는 **측정 불가**다.
   → 누가 = S09 후속 또는 S13(관리·트리거 경계) · 어느 파일 = `P/weapons/L3_trendline_bounce_day/evaluators.py`
   + `P/entry/{trigger,watcher}.py`(트리거 창·TTL) · 어느 판정 = "이 0 이 시장이 안 준 것인가(정상),
   트리거 창/TTL 이 구조적으로 짧은 것인가(결함)" — 05 깔때기 census(`watch_dispositions`)를 리플레이에서
   읽어 EVENT/NOOP 단계를 보면 갈린다. **이것을 확인하기 전에는 이 다이얼의 완화 여부를 판정할 수 없다.**

END_OF_S09


---

## lead 통합 — 검수 원문·판정

### Codex astra (모델-독립 REFUTE) — sign
> S2 accepted(잠재·비차단): AST가 별칭·키워드 호출·미해석 하한을 놓쳐 0.96 오버라이드를 허용하는 반례를 재현했습니다. 현재 347지점은 정상입니다([promoted_parameters.py:141](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/strategy/promoted_parameters.py:141)).  
> S2 rejected: 병합 전후 독립 비교 7,140건에서 기하·앵커·facts 순서·expires_at·가드·다이얼 평가 순서가 일치하며 식별자 선언도 불변입니다([C1 detectors.py:365](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/weapons/C1_topping_reversal_swing/detectors.py:365)).  
> S3 uncertain: 전분기 등가는 미증명입니다. 작성자 미도달 가드 13종 중 일부만 추가 반례로 확인했습니다([산출:111](/C:/Users/ddolm/orca/crypto/pipeline/results/session_20260908_s09_family_1_2.md:111)).  
> S1 rejected: `build_runtime`에서도 0.96 거절·1.0/1.14 조립 통과를 확인했습니다. 저장소·통신 생성 전에 종료했습니다([bootstrap.py:834](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/bootstrap.py:834)).  
> S1 rejected: config 동일성 검사 유지·trial 번들 해시 재계산 일치. 원장 재집계도 9,618−9,370=248이며 후보 28→36·체결 0·INCONCLUSIVE가 일치합니다([experiment.py:574](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:574), [산출:280](/C:/Users/ddolm/orca/crypto/pipeline/results/session_20260908_s09_family_1_2.md:280)).  
> 검증: 지정 회귀 773 passed·임시파일 권한 제한 5 errors; 실험 러너 assertion 20개는 메모리에서 통과했습니다.  
> PM-B S09: sign
> END_OF_PMB_S09

### opus code-reviewer — apply now with fixes (S2 3건 #1 invariant/registry 이원화 · #3 라벨 우회 · #6 판별식 + 문서 정정 3건) → 교정 회차 전부 반영(위 §교정 절). #4(가드 순서 등가) 는 Codex 의 독립 7,140건 대조로 닫힘.

### lead 전체 회귀 (S09 교정 + S07 1회차 교정 합본 트리)
`6997 passed, 1 skipped in 515.91s` · `safety invariant check: PASS` · `prompt drift audit: PASS`
