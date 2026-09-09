# S12 — 총비용 기반 maker/taker 배선 (V2 rebuild 슬라이스 12)

- 일시: 2026-09-09 (KST) · 브랜치 `feature/v2-rebuild` · 착수 HEAD `6990bde8`(clean)
- 계약: `01_flow_V3/DESIGN_V2_REBUILD.md` §7 집행(S12)·§11 S12 행 · 사전 지도 =
  `01_flow_V3/07_execute/research.md` "2026-09-08 — S12 사전 지도"
- 커밋 없음(지시). 봇·`./ctl`·`data/auto_trade_runtime/**`·`config/runtime_tuning.json`·`.env` 무접촉.
- 동시 작업자 경계 준수: `P/replay/**`·`P/levels/**`·`P/observe/builder.py`(S06) ·
  `P/learn/paired_block.py`(S10) 는 **읽기만** 했다 — 작업트리에서 그 파일들이 M 으로 보이는 것은
  타 작업자의 편집이며 이 슬라이스의 diff 가 아니다.

---

## (1) 비용 모델 축·주입 지점

**경로 인지형 요율 (`P/execution_costs.py`).** `RoundTripCostRates` 에 진입 다리 전용 축
`entry_fee_leg_fraction: Optional[float] = None` 을 추가했다. `None` = 진입도 `fee_leg_fraction`
(taker) = **기존 전 소비자 byte-identical**. 청산 다리는 손대지 않았다(보호 STOP/TP 는 시장가
taker 라 경로가 갈리지 않는다). 진입 배수 두 개(`entry_multiplier`·`entry_credit_multiplier`)만
새 `entry_fee_leg_rate` 를 읽는다.

`RoundTripCostRates.as_maker_entry(maker_fee)` = 같은 거래를 maker 진입으로 다시 읽는 변환.
수수료가 maker 로 바뀌는 것에 더해 **진입 lambda 가 0** 이 된다(`entry_latency_realized=True`) —
resting 지정가는 선언된 가격에서만 체결되므로 "결정→집행 사이 불리한 mid 이동"이라는 lambda 의
정의가 성립하지 않고, 섀도우도 maker 체결을 전량 `limit_price` 로 기록한다
(`app/entry_execution._record_passive_delta`).

**maker 요율의 주입 경로(이원화 0).** `app/fees.resolve_maker_fee` → `FeeInjectedStores.maker_fee_rate`
→ `app/bootstrap` → `EntryExecutionPipeline(maker_fee_rate=...)` → 총비용 비교. 이 인자는 이미
존재했고(슬라이스 C 의 passive delta 수수료), S12 는 **같은 값**을 판정에도 쓴다 — 새 요율 상수·
새 env·새 다이얼 0.

**06 승인의 요율은 taker 로 남겼다(의도적 보수 — 리터럴 지시와의 차이를 여기 명시한다).**
사전 지도가 지목한 `bootstrap.py` 의 `round_trip_fee_fraction = fee_stores.taker_fee_rate * 2.0`
는 그대로다. 이유: `PASSIVE_THEN_TAKER` 승인은 "만료 시 잔여를 taker 로 채울 권한"까지 포함한
승인이므로(계약 13), 승인 시점에 손익분기를 maker 요율로 낮추면 **폴백으로 끝난 거래가 갚지 못할
목표**를 통과시킨다. 청산 다리는 어차피 taker 이므로 왕복 합에서 바뀔 수 있는 것은 진입 다리뿐이고,
그 진입 다리의 경로는 승인 시점에 확정되지 않는다. 04 소비자
(`scenario/geometry_primitives/structural_target.cost_rates`)와 06(`risk/models.RiskLimits.cost_rates`)
은 같은 값 계약을 계속 공유한다(둘 다 `entry_fee_leg_fraction` 미선언 = taker) — 이원화 0.
maker 요율을 `RiskLimits` 에 **넣지 않은** 것도 같은 이유다: 소비자 없는 필드는 배선이 아니라
장식이다(§3-O).

## (2) maker 항 추정기 · 표본 하한 유도 · 현 원장 표본 수(실측)

**원재료 판독 (`P/infra/effect_store.py`).**
`SqliteEffectStore.passive_entry_execution_samples(symbol, *, as_of) -> tuple[PassiveEntrySample, ...]`.
종결(`working=0`) passive 주문 한 건 = 한 표본이며, 그 행이 체결분(`cumulative_filled_quantity`·
`worst_markout_bps`)을 갖고, 만료 뒤 폴백 taker 체결가는 **같은 client_order_id 의 taker 체결**에서
조인한다(폴백은 새 주문을 만들지 않는다). PIT 컷 2중: passive 행 `coverage_as_of <= as_of`,
폴백 체결 `available_at IS NOT NULL AND available_at <= as_of`(NULL 제외 = 보수).
조인 비용 가드로 `idx_shadow_fills_client_order (client_order_id, liquidity_role, observed_at)` 추가
— 없으면 종결 주문마다 전체 체결 원장을 훑어 진입 tick 이 원장 크기에 비례해 느려진다.

**추정 (`P/learn/effective_n.py`, 순수).**
`passive_fill_statistics(samples, *, alpha=DEFAULT_ALPHA) -> PassiveFillStatistics | None`

- `fill_probability` = 수량 가중 `sum(filled) / sum(requested)` — 비교식의 p 정의가 "maker 로
  채워질 기대 비중"이므로 건수 비율이 아니라 수량 비율이 그 정의다.
- `adverse_selection_bps` = 체결 주문의 `max(0, -worst_markout_bps)` 평균. **`worst_markout_bps` 는
  생산만 되고 소비자가 0 이던 값이고 여기가 그 첫 소비자다**(§3-O 배선 완결).
- `wait_loss_bps` = 폴백 taker 체결가와 limit 의 불리 거리 평균. *정직 표기: 폴백이 어차피 냈을
  스프레드를 포함한 **상한**이다(결정 시점 반대편 터치가 passive 행에 없어 분리 불가). 상한 =
  maker 에 불리 = 요구된 보수 방향.*

**표본 하한 = `minimum_passive_sample_count(alpha) = ceil(log2(1/alpha))`** — 상수 선택이 아니라
이항 해상도에서 유도했고, `learn.paired_block.minimum_sign_resolution_days` 와 **같은 유도**라
그 함수를 그대로 부른다(하한을 두 벌 쓰지 않는다). 귀무(체결 여부가 동전) 하에서 n 건이 전부 같은
결과일 확률 `0.5^n <= alpha`. alpha = 0.0125(단계당 오류예산) → **7 건**.

**fail-closed 3중**: 표본 < 하한 · 체결이 있는데 markout 관측 0 · 미체결이 있는데 폴백 관측 0 →
어느 하나라도 참이면 `None`(= 미측정 = taker). 값을 지어내 채우는 경로 없음.

**현 원장 실측(2026-09-09, `data/auto_trade_runtime/runtime.sqlite3` 사본에 read-only 조회):**

| 표 | 건수 |
|---|---|
| `passive_order_projections` 전체 / 종결 | **0 / 0** |
| `worst_markout_bps IS NOT NULL` | **0** |
| `shadow_account_fills` 전체 / taker / maker | 143 / 143 / **0** |
| `execution_order_facts` | 510 |

→ **현재 maker 항은 전량 미측정이고, 따라서 오늘 배선된 총비용 비교는 라이브에서 전부 taker 를
낸다.** 계약대로의 거동이며, 그 결과인 부트스트랩 공백은 (10) 에 적었다.

## (3) resolver 결정 표 · durable 근거 필드

`P/entry/execution_policy.py` — 5분기 표 → **하드 거절 6 + 총비용 비교**.

| # | 단계 | 조건 | 결과 | `comparison` |
|---|---|---|---|---|
| 1 | 하드 | `AGGRESSIVE_REQUIRED` | TAKER `aggressive_required` | `None` |
| 2 | 하드 | 호가 비유한/비양수/교차 | TAKER `quote_unusable` | `None` |
| 3 | 하드 | passive 예산 비정상 | TAKER `passive_wait_unconfigured` | `None` |
| 4 | 하드 | 잔여 intent TTL <= 대기 예산 | TAKER `ttl_shorter_than_passive_wait` | `None` |
| 5 | 하드 | 스프레드 < 하한 | TAKER `spread_below_passive_floor` | `None` |
| 6 | 하드 | post-only join 이 반대편 교차 | TAKER `post_only_would_cross` | `None` |
| 7 | 비교 | 비용 입력 미주입 | TAKER `cost_inputs_unavailable` | `None` |
| 8 | 비교 | maker 항 미측정 | TAKER `passive_terms_unmeasured` | 값 있음(미측정 표기) |
| 9 | 비교 | `E[cost_maker] >= E[cost_taker]` | TAKER `taker_cost_cheaper` | 값 있음 |
| 10 | 비교 | `E[cost_maker] < E[cost_taker]` (`PASSIVE_PREFERRED` 는 `<=`) | PASSIVE_THEN_TAKER | 값 있음 |

**무조건 maker-first 는 1번 분기가 구조적으로 막는다.** 하드 거절은 비용으로 뒤집히지 않고, 그
경우 비교는 **수행되지 않는다**(테스트가 `comparison is None` 으로 잠금). 소멸 속도 축은 4번
(잔여 TTL)과 무기 선언이지 strategy_id 가 아니다.

비교식(`execution_costs.compare_entry_execution_cost`, 벤치마크 = 결정 시점 mid):

```
E[cost_taker] = (반대편 터치 - mid) + 진입다리 수수료·지연 + book-walk 임팩트
E[cost_maker] = p*[(limit - mid) + maker 수수료 + 역선택] + (1 - p)*[E[cost_taker] + 대기손실]
passive  <=>  p*(절감 - 역선택) > (1 - p)*대기손실
```

미측정 항의 방향은 언제나 maker 에 불리하다: maker 3항이 없으면 판정 자체를 내지 않고(taker),
taker 임팩트가 없으면 0 으로 둔다(taker 를 싸게 보이게).

**durable 근거** = `execution_order_facts.execution_cost_basis`(신규 컬럼, additive migration).
resolver 사유 라벨 + 비교 항별 수치 + `unmeasured:<항>` 표기를 이어 붙인다. **어떤 digest 에도
들어가지 않는다**(관측 전용 — 같은 승인을 재생해도 그때의 북은 다른 값이라 digest 재료가 되면
재현이 깨진다). `ApprovedOrder.execution_cost_basis` 도 payload digest 필드 밖이라 **저장된
digest 전부 byte-identical**. taker 로 간 비교도 남으므로 "언제 maker 가 졌나"를 SQL 로 셀 수 있다.

## (4) 무기 선언 표

분기 축은 **트리거 커널**(`mark_inside_band_evaluator` vs `new_closed_reclaim_evaluator`)이다 —
패밀리도 strategy_id 도 아니다(사전 지도 §2: family 로 나누면 오분류).

**ADAPTIVE 9 (mark-inside-band leg1 — 논지가 밴드 안에서 살아 있는 동안 유효, 대기가 곧 기회
소실이 아님):** BM2_vol_contraction_scalp · BM3_day5m_transition_day · L1_fvg_reclaim_day ·
L2_naked_poc_magnet_scalp · L4_scalp3m_mr_scalp(leg1) · RF1_band_fade_scalp · RF3_crowd_fade_scalp ·
RF4_funding_fade_scalp · RF6_lsr_flat_funding_scalp.
(실검증: `grep -rn "execution_preference=EntryExecutionPreference.ADAPTIVE" weapons/*/blueprint.py`
= 9 파일 9 선언. 각 무기 evaluator 가 `mark_inside_band_evaluator` 임을 파일 단위로 재확인.)

**AGGRESSIVE_REQUIRED 10 유지 + 사유 주석(closed-bar 확정 = 확정 순간 시장이 이미 밴드 밖이라
대기가 곧 기회 소실):** A_pullback_swing · A5_htf_day_pullback · A6_breakdown_short_swing ·
BM1_momentum_burst_scalp · L3_trendline_bounce_day · R_gex_reversal_scalp(각 blueprint) ·
B_breakout_day · C1_topping_reversal_swing · C2_bear_continuation_swing · S_sweep_reversal_swing
(공용 프리미티브 `scenario/geometry_primitives/{single_leg,pattern_retest}.py` 가 leg 를 만든다).
추가로 L4 leg2(closed reclaim)와 모든 ADD rung(`geometry_primitives/ladder.py` — ADD 는 설계 §①
대로 항상 taker)에도 사유 주석을 남겼다.

**digest 영향(정직 표기):** `execution_preference` 는 leg payload · scenario digest v4 ·
intent digest 재료다(`entry/idempotency.py` · `infra/scenario_store.py`). 따라서 이 9 무기의
**시나리오/intent digest 는 바뀐다** = "선언이 바뀌면 다른 거래"라는 기존 계약 그대로다. 회귀
테스트는 리터럴 digest 를 박아 두지 않고 계약(선언이 다르면 digest 가 다르다)만 잠그므로 갱신이
필요한 테스트는 없었다 — `tests/auto_trade/entry/test_models_idempotency.py`·
`tests/auto_trade/strategy/test_promoted_parameters.py` 무수정 green((8)).

## (5) 테스트 (a)~(g)

| 요구 | 테스트 | 파일 |
|---|---|---|
| (a) maker 절감 < 대기 손실 → taker | `test_wait_loss_above_saving_routes_taker` | `T/entry/test_execution_policy.py` |
| (b) 스프레드 넓고 TTL 충분·측정 우호 → passive | `test_wide_spread_with_favourable_measurements_routes_passive` | 〃 |
| (c) 요율 delta 0 → passive 선택 안 됨 | `test_zero_fee_delta_removes_the_passive_choice` | 〃 |
| (d) 미측정 → taker 유지 | `test_cost_inputs_absent_routes_taker` · `test_unmeasured_maker_terms_route_taker_and_say_so` | 〃 |
| (e) 같은 트리거·다른 strategy_id → 같은 결정 | `test_resolver_signature_carries_no_strategy_identity`(판정 입력에 전략 식별자 부재를 API 로 잠금) + 기존 `test_adaptive_and_passive_preferred_share_the_policy_table` | 〃 |
| (f) 수명주기 23건 무수정 green | 기존 23 테스트 전부 무편집 — 파일에 S12 테스트 2건만 **추가**(25 passed). 증거: `git diff --numstat` = **59 insertions, 0 deletions** | `T/app/test_passive_entry_lifecycle.py` |
| (g) 보호 무장 지연 0 | 보호 경로 무수정 + `test_realized_wait_loss_beyond_the_comparison_budget_refuses_the_fallback`(거절 시 노출 0·활성 보호 0·예약 released) | 〃 |

(c) 는 **같은 운용점에서 요율만 바꿔** 판정이 뒤집히는 형태로 잠갔다: 스프레드 2bps·p 0.6·역선택
3bps·대기손실 4bps 에서 delta 3bps 면 passive, delta 0 이면 taker. 스프레드 포획만으로는 못 넘는
지점을 골라 "수수료 축이 판정에 실제로 들어간다"를 증명한다.

추가: 하드 거절 6종이 비교보다 앞선다는 잠금(`test_hard_refusals_precede_the_cost_comparison`),
동률 tie-break 계약(`test_declaration_only_breaks_the_exact_tie`), 임팩트 실측이 taker 를 비싸게
만든다(`test_measured_impact_makes_the_taker_leg_more_expensive`), census durable
(`test_the_route_decision_basis_is_durable_on_the_order_facts`), 추정기 7건
(`T/learn/test_effective_n.py` — 하한 유도·하한 미달 None·체결/미체결 코호트·markout 부재 None·
유리 markout 은 0·SHORT 방향), 원장 판독 3건(`T/infra/test_passive_order_projection.py` — 조인·
PIT 컷·working 행 제외).

**하니스 변경 1건(정직 표기):** `T/app/test_entry_execution.py` 의 `_build` 에
`passive_statistics=` 인자를 추가하고 기본값으로 "이미 측정된 상태"를 명시 주입했다. 이 하니스의
store 는 매 테스트 새로 만들어져 표본이 0 이므로, 주입 없이는 **경로 기계**(수명주기·부분체결·
fallback)를 검증하는 23 테스트가 전부 "미측정 → taker" 로 갈려 검증 대상 자체가 사라진다. 판정
계약 자체는 `T/entry/test_execution_policy.py` 가 따로 잠근다.

## (6) A/B 결과 (재생 한계 명시)

**A/B 러너를 두 팔로 돌리지 않았다.** 사전 지도 §3 의 MISSING 이 이번 슬라이스에서 실측으로
재확인됐기 때문이다:

- 리플레이 아카이브에 aggTrades 시리즈가 없고(`P/replay/dataset.py`), 호가는 상수 모델북이다
  (`P/replay/book_model.py` — 스프레드 1bp 고정). maker 체결을 재생할 tape 자체가 없다.
- 그래서 리플레이의 `passive_order_projections` 는 구조적으로 0 이고, maker 항은 항상 미측정이며,
  B 팔(총비용)의 판정은 **전량 taker** 다 = A 팔(현행)과 거래 경로가 동일하다. 같은 창의 일별
  로그수익 차는 정의상 0 이고, 그것은 "정책 우열"이 아니라 "재생 불가"의 그림자다. paired_block
  판정을 내면 그 0 을 통계로 포장하게 되므로 내지 않았다.

대신 **단일 팔 리플레이로 비교 판정 분포**를 산출했다(성과 주장 없음).

- 데이터셋 `data/replay/datasets/ETHUSDT_2026-08-02_2026-08-31_02afe139a22d` · step 5m ·
  warmup 6048 ticks · max 1500 ticks · runs-root = scratchpad(`%TEMP%`) · run_id
  `replay-93dff92391bf145c` · **`funnel.scan_errors = 0`**(고장이 아니라 측정).
- 진입 주문 14건 = B_breakout_day 2(AGGRESSIVE 선언 → 비교 없음) · L1 8 · RF3 4(둘 다 ADAPTIVE).
- ADAPTIVE 12건 중 **7건이 총비용 비교에 도달**(`execution_cost_basis` 기록), 5건은 그 전에 하드
  거절로 끝났다.
- **passive 로 갈린 비율 = 0/7 = 0%.** 7건 전부 사유가 같다:
  `expected_maker_cost_bps=unmeasured` + `unmeasured:fill_probability` ·
  `unmeasured:adverse_selection_bps` · `unmeasured:wait_loss_bps` — 즉 원장에 종결 passive 표본이
  0 이라 maker 항이 미측정. `passive_order_projections` 행 수 = 0.
- 기록된 비교 좌표(모델북이라 두 값만 나온다): `taker_cost_bps ~ 6.50` vs
  `maker_filled_cost_bps ~ 1.50`(절감 ~5.0bps = 상수 1bp 스프레드의 절반 + 수수료 delta 3bps +
  lambda 1bp). **이 절감 수치는 모델북의 산물이지 실시장 스프레드가 아니다 — 성과 근거로 쓰지 않는다.**
- 절차 주의: 이 런은 census 문자열에 resolver 사유 라벨을 앞에 붙이기 **전** 코드로 돌았다.
  라우팅 로직은 그 뒤 변경이 없고(문자열 조립만 바뀜), 따라서 위 분포는 현재 코드의 분포와 같다.

## (7) 변경 파일

**소스(11):**

- `00_auto_trade/src/auto_trade/execution_costs.py` — 진입 다리 maker/taker 축 · `PassiveEntrySample` ·
  `PassiveFillStatistics` · `EntryExecutionCostComparison` · `compare_entry_execution_cost`
- `00_auto_trade/src/auto_trade/entry/execution_policy.py` — resolver 재설계 ·
  `EntryExecutionCostInputs` · `EntryExecutionPlan.comparison`
- `00_auto_trade/src/auto_trade/learn/effective_n.py` — `minimum_passive_sample_count` ·
  `passive_fill_statistics`
- `00_auto_trade/src/auto_trade/infra/effect_store.py` — `passive_entry_execution_samples` ·
  `execution_order_facts.execution_cost_basis`(+마이그레이션) · `idx_shadow_fills_client_order`
- `00_auto_trade/src/auto_trade/execute/models.py` — `ApprovedOrder.execution_cost_basis`(digest 밖)
- `00_auto_trade/src/auto_trade/app/entry_execution.py` — 비용 입력 조립 · feasibility 를 resolver
  앞으로(순수 계산이라 거동 중립) · 폴백 전 총비용 재비교
- `00_auto_trade/src/auto_trade/app/entry_service.py` — 경로 근거를 주문 사실에 기록
- `00_auto_trade/src/auto_trade/app/bootstrap.py` — 원장 기반 통계 소스 주입(최소 줄)
- `00_auto_trade/src/auto_trade/scenario/geometry_primitives/{single_leg,pattern_retest,ladder}.py`
  — 사유 주석만(코드 무변경)

**무기(15 파일, 전부 순수 추가 — `git diff --numstat` 삭제 0):** ADAPTIVE 선언 9(BM2·BM3·L1·L2·
L4·RF1·RF3·RF4·RF6) · 사유 주석 전용 6(A·A5·A6·BM1·L3·R). L4 leg2 주석은 L4 파일 안이다.
식별자·다이얼 키 동결 — 바뀐 것은 `execution_preference` 선언 한 줄과 주석뿐이다.

**테스트(5):** `T/entry/test_execution_policy.py` · `T/app/test_entry_execution.py`(하니스 인자) ·
`T/app/test_passive_entry_lifecycle.py`(추가만) · `T/learn/test_effective_n.py` ·
`T/infra/test_passive_order_projection.py`

**문서(2):** `01_flow_V3/07_execute/Goal.md` §3.6 신설 · 본 세션결과.

**신규 파일 0 · TODO/placeholder 0 · env 토글 0 · 전역 플래그 0 · 신규 다이얼 0**
(`P/infra/config.py`·`config/runtime_tuning.example.json` 무수정 — 기존 4 키
`execution.{taker_fee_rate, maker_fee_rate, latency_adverse_move_bps, passive_*}` 재사용).

## (8) 검증 (요약행 인용)

- 지정 스위트(지시문 명령 그대로): `900 passed in 41.38s`
- 지정 스위트 + 신규 테스트 파일 2종(`learn/test_effective_n.py` ·
  `infra/test_passive_order_projection.py`): `928 passed in 54.76s`
- 전체 `tests/auto_trade`: `6894 passed, 1 skipped in 911.96s (0:15:11)` — 최종 코드로 한 번 더
  독립 재실행: `6894 passed, 1 skipped in 880.17s (0:14:40)`(동일 통과 수, flake 0)
  (참고: 작업트리에 S06·S10 의 동시 편집·신규 테스트가 함께 있으므로 이 총계는 이 슬라이스
  단독 수가 아니다. 이 슬라이스가 더한 테스트는 (5) 의 목록이다.)
- 구간 확인(최종 코드 기준): `tests/auto_trade/app` `1040 passed in 377.32s (0:06:17)` ·
  `tests/auto_trade/infra tests/auto_trade/learn` `1156 passed, 1 skipped in 84.90s (0:01:24)`
- `python scripts/diagnostics/safety_invariant_check.py` → `safety invariant check: PASS`
- `python scripts/diagnostics/prompt_drift_audit.py` → `prompt drift audit: PASS`

## (9) A+ 5개 자기채점

| # | 기준 | 판정 |
|---|---|---|
| 1 | 같은 창 A/B `paired_block` 판정 제출 | **미달** — 두 팔 실험을 돌리지 않았다. 근거(리플레이가 maker 체결을 재생 못 함)를 (6) 에 명시하고 대안(단일 팔 판정 분포 0/7)으로 대체했다. 성과 주장 0. |
| 2 | 경로 차이는 선언 + `confirmed_beyond_band` 로만, 전역 플래그·strategy_id 분기 0 | **충족** — resolver 시그니처에 전략 식별자 부재(테스트 잠금), 신규 env·플래그 0, 선언은 `weapons/<id>/blueprint.py` 뿐. |
| 3 | 비용 대칭 반례 3건(a·b·c) | **충족** — 3건 모두 단위 테스트. |
| 4 | 부분체결·TTL 반례 보존 + 보호 무장 지연 0 | **충족** — 수명주기 23건 무수정 green, 보호 경로 무수정. |
| 5 | 정직성 잠금(발명 상수 금지) | **충족** — maker 3항은 원장에서만 오고 미측정이면 `None`, 하한은 alpha 에서 유도, `unmeasured:<항>` 이 durable 로 남는다. 새 상수 0. |

## (10) 미해결

1. **maker 레인 부트스트랩 공백(가장 중요).** 현 원장의 종결 passive 주문 = 0 이고, 통계가 없으면
   passive 가 선택되지 않으므로 **표본이 스스로 생기지 않는다**(닫힌 고리). 필요한 것은 기능
   철회가 아니라 **구현**이다: 과거 taker 진입 각각에 대해 "같은 순간 같은 편 터치에 걸었다면
   tape 가 우리를 채웠는가"를 X7 큐 모델로 사후 재생하는 **반사실 체결 census**. 이 호스트에서
   실현 가능한 근거 = passive tape collector 가 이미 REST `/fapi/v1/aggTrades` 를 쓴다
   (`app/passive_tape.py`; WS 는 이 호스트에서 aggTrade 프레임 0 — memory 실측). 비용 = 그
   엔드포인트의 weight 예산(현재는 working maker 가 있을 때만 폴링). **S12 범위 밖이라 별도
   슬라이스로 올린다.**
2. **`wait_loss_bps` 는 상한이다.** 결정 시점의 반대편 터치가 passive 행에 저장되지 않아 "대기 중
   이탈"과 "폴백이 어차피 냈을 스프레드"를 분리할 수 없다. 분리하려면 accept 시 그 터치를 행에
   남기면 된다(1 컬럼). 현재는 maker 에 불리한 방향이라 안전하지만 보수 편향의 크기는 **미측정**.
3. **통계 조건화 축이 심볼뿐이다.** 트리거 종류(`confirmed_beyond_band`)별 조건화는 passive 행에
   그 축이 없어 못 했다. 소멸 속도는 선언·TTL 게이트가 이미 나누므로 판정은 성립하지만, 체결확률이
   트리거별로 다르다면 지금 추정은 그 평균이다(미측정).
4. **폴백 대기손실 게이트의 발화율 미측정.** `passive_wait_loss_exceeded_budget` 은 통계가 있을
   때만 발화하고(fail-open — 진입을 없애는 게이트라 그 방향으로 뒀다) 현재 통계가 0 이라 라이브
   발화율은 0 이다. 표본이 쌓인 뒤 과차단 여부를 `effect_outbox.reason` census 로 재봐야 한다.
5. **모델-독립 검수 미수행.** 이 슬라이스는 `self-reviewed, no cross-model` 이다(codex/grok 미호출).
   review_priority 영역(entry·risk·execute)이 바뀌었으므로 교차 검수를 권고한다.


## (11) Codex 인수·GPT Web 검수 및 교정 (2026-09-09)

원 작성자의 (0)~(10)은 당시 기록이다. 위의 `self-reviewed, no cross-model`, 비용 추정·PIT·
폴백 설명 중 이 절과 충돌하는 내용은 아래 교정이 대체한다. 원 구현 32개 tracked 파일과 세션
기록을 인수했으며 기존 변경을 버리지 않았다.

### 실행 계약과 역할

목적은 S12를 완료로 가정하는 것이 아니라 미검수 구현의 실제 오류를 재현·보완하는 것이다.
`execution_costs` → `entry/execution_policy` → `entry_service` → `entry_execution` →
`effect_store`의 단일 경로를 유지한다. 검증은 순수 함수와 임시 SQLite/리플레이 경로만 사용했다.

- Popper(researcher): dirty 소유와 코드·테스트·원 세션의 실행 연결을 매핑.
- Socrates(code-reviewer): 원장 시점·COMMIT·동시 작성·폴백·보호 경로 REFUTE.
- Dalton(worker): 경험 통계와 최초 폴백 예산·거절 사유 보완. lead가 코드와 검증 결과를 재대조.
- lead(Codex): 시점 반례와 공유 가시성 봉인 경쟁을 실제 실패로 재현하고 보완, 통합/검증/보드 반영.
- [GPT Web 실제 검수](https://chatgpt.com/c/6aa14f3a-7300-83e9-a91e-2b793db490d2): 제공된 비용식과
  표본 정의를 검수, 7m18s 응답. API 브리지의 native `chatgpt-web/*` 모델 호출은 런타임에서 거절돼
  로그인된 웹 화면을 사용했다. Codex/GPT Web은 동일 계열이므로 모델 독립 검수로 과장하지 않는다.
- 로컬 Gemma4:12b: 이미 로딩된 모델로 시점 계약/실제 함수 발췌를 검토했다. 첫 기존 CLI 호출은
  빈 응답으로 유효 검수가 아니었다. `reasoning_effort=none` 호출은 계약 내 반례 없다고 답했고,
  코드 응답은 주로 구조 설명이라 포괄적 sign-off로 사용하지 않았다. 외부 credential 전송 없음.

### 확인·반영한 결함

| 항목 | 재현과 반영 |
|---|---|
| S0 시간대 문자열 비교 | 같은 순간 KST 조회가 미래 terminal/fallback을 포함하고 UTC−7은 알려진 표본을 누락. UTC instant 정규화로 교정. 마이크로초 정밀도 유지. |
| S0 늦게 수신한 과거 tape | coverage는 3분, 실제 종결 기록은 10분인데 5분 조회에 포함. `terminal_available_at`을 별도로 저장. |
| S0 COMMIT 전 지식·미봉인 fill | terminal과 fallback 모두 실제 `visible_at` cutoff가 필요. nullable `terminal_visible_at` + 기존 post-commit sealer 재사용, readonly 미봉인 제외·crash 후 늦은 시각 봉인·legacy 소급 금지. |
| S0 다른 writer의 늦은 COMMIT | writer B가 잠금을 쥐고 있을 때 A가 11초를 읽고 기다림 → B 12초 COMMIT → A가 B를 11초로 봉인. 두 SQLite 연결/Event 반례가 실제 실패. 공유 sealer가 `BEGIN IMMEDIATE` 획득 **후** 시각을 읽고 하나의 트랜잭션으로 봉인하도록 교정, 실패 시 rollback. |
| S1 가중치 불일치 | p만 수량 가중이고 AS/wait는 주문 단순평균. AS는 체결량, wait는 잔량 가중으로 교정. 주문 분할·합산 항등식 검사. |
| S1 누락 비용의 부분 제외 | 하나의 valid 값만 있어도 나머지 누락 행을 건너뜀. 양의 노출의 비용이 하나라도 누락·비유한이면 통계 전체 `None`. 수량 clamp도 제거. |
| S1 최초 예산 확대·자기 표본 오염 | 현재 호가·통계로 과거 limit의 예산을 다시 계산하면 이탈이 커질수록 한계가 커지고, 방금 만료된 자기 주문의 wait 누락이 검사 자체를 해제. 최초 비교를 quote 가격 거리로 환산해 acceptance에 영속하고 그대로 소비. |
| S2 거절 이유 소실 | 비용 거절이 `None`이 되어 `passive_expired` 등으로 덮임. 기존 terminal 정산에 구체적 거절 사유를 전달. |
| 통계적 확신 표현 | 최소 7건은 경험 점추정의 운영상 하한이다. 부호검정 alpha·독립성·비용 추정 정밀도 보증이라는 설명을 제거. |

GPT Web 반례를 코드에서 재검증했다: T=10/M=0, 큰 주문 q188/f94/AS20 + 작은 6개 q2/f1/AS0은
기대비용 **6.429 → 14.4bps**로 maker 선택이 뒤집힌다. 같은 수량에서 큰 주문 wait0, 작은 6개
wait30은 **17.857 → 5.9bps**다. 기존 상한 대용치를 유지하면서 가중치만 교정한 결과다.

### 이번 세션의 실행 증거

- 최초 교차 스위트 **110 passed in 9.93s**.
- UTC/KST/UTC−7 반례: 수정 전 **2 failed, 1 passed**, 실제 미래 표본 반환 확인.
- 늦은 terminal/offset fill 반례: 수정 전 **2 failed, 1 passed**.
- writer 경쟁 반례: 수정 전 **1 failed**(11.5초 조회가 12초 COMMIT 표본 반환).
- 공유 봉인 교정 후 `tests/auto_trade/infra/test_passive_order_projection.py` +
  `tests/auto_trade/infra/test_effect_store.py`: **120 passed in 9.51s**.
- passive conflict/기존 생애 경로: **56 passed in 8.30s**(예산 보완 전 시점 검증).
- 통계·최초 예산·거절 사유 최종 표적 회귀: 생애/원장/통계/집행 정책/진입 실행 **262 passed in
  18.96s**. worker가 해당 소스·테스트 9파일의 실행 전후 hash 동일성을 확인했고 lead가 변경을
  읽었다. 작성자 외 Socrates의 최종 재검수에서는 이 수정 범위의 새 결함이 발견되지 않았다
  (`PROVISIONAL`; 아래 markout 문제는 잔여 S1이며 전체 S12 완료 판정이 아니다).
- 안전 정적 검사와 prompt drift 검사: 각각 **PASS**. 전체 회귀 결과는 아래 후속 검증 기록이 소유한다.

### 아직 완료하지 않은 계약

초기 maker 표본 0 → taker만 선택 → 표본 0의 순환, maker 재생/A·B, 최초 taker 기준값을 저장하지
않은 wait 상한 대용치, trigger 조건화는 남아 있다. 추가 S1: 전량 체결 후 collector가 종료되어
같은 tape의 markout이 poll 배치 경계에 따라 0/−100bps로 갈린다(기존 `test_passive_fill.py`의
동일 배치 반례와 실제 collector 종료 경로). 체결 종료와 고정된 측정 완료를 분리한 공통 표본
생산 계약 및 분할 불변성 검증이 필요하다. 이 때문에 **S12 전체는 진행 중**이며 maker 경로의
성과·부트스트랩 완료·운영 반영을 주장하지 않는다. 본 교정에서 실계좌·주문/서명 경로는 없다.

## (12) 최종 통합 검증 및 현재 커서 (2026-09-09)

최종 작성자를 모두 종료하고 S06·S10·S12 통합 트리를 고정해 실행했다.

```powershell
& '.\.venv-win\Scripts\python.exe' -B -X utf8 -u -m pytest -o addopts='' -q -p no:cacheprovider --basetemp "$env:TEMP\crypto-v2-full-20260909" tests/auto_trade tests/test_crypto_desk.py tests/test_daily_self_review.py
```

**7194 passed, 1 skipped in 629.60s (0:10:29), exit 0.** 구현·테스트 645파일의 실행 전후
SHA256을 비교해 변경·추가·삭제 모두 0을 확인했다. 파일별 hash 지도의 canonical digest는
`4f44436e5721ef14363a8c6cc3af349a4413cddab89d15b321f221b7acfb7a6f`다.
원 로그와 지도는 `%TEMP%/crypto-v2-handoff-review-20260909/`의 `full-pytest.log`,
`full-source-before.json`, `full-source-after.json`, `full-source-comparison.json`에 있다.

후속 `git diff --check`에서 테스트 파일 EOF 빈 줄 1개를 발견해 제거했다. Python AST 동일성을
확인했고 최종 `test_passive_order_projection.py`를 재실행해 **34 passed in 4.44s**를 얻었다.
실행 코드의 행동 변경은 없다.

- `python -B scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --skip-env-keys`: **PASS**.
- `python -B scripts/diagnostics/prompt_drift_audit.py`: **PASS**.
- 전체 검증 동안 봇/collector를 시작하거나 재기동하지 않았으며 실행 원장·운영 설정을 변경하지 않았다.

PHASE·CHECKLIST·중앙 PLAN·소유 layer plan을 같은 증거로 동기화했다. 현재 완료 단위는 기존
S06·S10·S12 구현의 인수·결함 교정·통합 회귀이며 세 슬라이스 전체 완료가 아니다. 다음 구현
커서는 `07_execute/plan.md`의 S12 공통 표본 생산/측정 완료 계약이다. S10의 미측정 R 단위
계수와 S06의 나머지 가속은 각 소유 plan에 유지한다.

## 13. 공통 MODEL 측정 배선 (09-09~09-10 KST 후속, 통합 검증 반영)

대표님 후속 지시의 전체 범위는 S01~S18와 Desk 실화면 검수다. 이번 변경은 S12의 공통
측정 계약이며 S12 전체나 봇 목표 달성으로 간주하지 않는다. 이전 §12의 7194개 전체 회귀는
이 후속 변경 **이전** 트리의 증거다. 새 전체 회귀는 통합 검수 후 별도 기록한다.

- `execute/passive_measurement.py`: `paper_queue_model_v1`, provenance `MODEL`.
  최초 depth·승인 수량·join 가격·taker 기준값·요율·120초 기본 지평을 불변 spec으로 보존한다.
  전량 체결 뒤에도 지평까지 markout을 수집하며, 실제 체결/수익/edge 원장에 기록하지 않는다.
- `infra/passive_measurement_store.py`: root별 immutable spec, CAS와 원시 tape/book/revision,
  최초 postdeadline book 고정, 실제 UTC 마이크로초 및 post-COMMIT visibility를 보존한다.
  빈/밀린 page는 coverage와 receipt/evaluation을 구분하며 inclusive deadline의 full-page tail을
  완결로 오인하지 않는다. 미측정·실패·정상 종결은 명시적이고 종결 뒤 변경은 거부한다.
- `entry/watcher.py`가 실제 trigger event/confirmation/timeframe을 intent facts로 운반한다.
  선택 방식과 관계없는 `PassiveExecutionCandidate` → 최종 승인 직후 측정 birth → 기존 collector
  → 조건이 같은 완료 표본 → 비용 비교의 경로를 연결했다. 옛 intent의 트리거를 추측하지 않는다.
- AS는 체결량, wait는 잔량 가중이며 최초 decision mid로 정규화한다. wait는 최초 full-quantity
  taker VWAP 대비 추가 가격/수수료만 잰다. fallback도 같은 최초 기준값과 영속 예산을 사용한다.
  모델 버전·context digest·표본 수를 기존 주문의 `execution_cost_basis`에 기록한다.
- `app/ticks.py`는 완료·미측정·오류 보고를 소비한다. 별도 주문 경로나 runtime 토글은 만들지 않았다.

### 검수에서 실제 보완한 항목

| 항목 | 재현 및 반영 |
|---|---|
| X7 전량 체결 종결 회귀 | 후속 빈 poll에서 FILLED가 EXPIRED로 바뀌던 롱/숏×분할 8개 반례 → 관련 23 passed. |
| 미세 수량 반올림 | X7의 1e-9 snap이 관측 거래량보다 많이 채운 경우 MODEL 측정을 `passive_quantity_unmeasured`로 종결. X6도 깊이·전량·유한값을 확인. |
| codec 값 변조 | 보존한 book과 불일치하는 양수 initial/fallback VWAP가 복원되던 2개 반례 → from_dict에서 X6 원입력 재검증. |
| 수수료·지연의 impact 곱항 | bid99/ask101, VWAP102에서 LONG 비교403.01bps vs X6 405.02bps 불일치. SHORT도 반대 부호 오차. touch가 아닌 전체 VWAP에 비용 적용, 양방향 반례 통과. |
| 늦은 호가와 tape 시각 혼동 | tape coverage20, book receipt30, deadline10의 경우 coverage를30으로 발명하지 않음. pure book 검증은 evaluation 시각, markout은 실제 coverage/지평으로 분리. |
| SQLite 비정수 clock | INTEGER 열에 REAL1.5가 들어간 손상 반례 6개 → 모든 PIT clock에 typeof(integer) 검사. |
| 비교 수량과 승인 수량 불일치 | capacity용 q2의 T200/M175로 maker를 고르지만 승인 q1은 T100/M125인 반례. entry service의 순수 risk preview 수량으로 경로를 계산하고 전체 risk를 재검한 뒤 저장. 수량 동일성 assert, effect 이전 callback·불법 resting 경로 재거부 3개 테스트 통과. |
| collector 실제 기본 예산 | 기존15초와 요청8초에서 두 집단 슬롯 예약이 발동하지 않음. 17초로 보완 후 요청 7.1/8초 + DB 시간 조건에서 주문 우선·양쪽 전진·비중첩 cadence 검증. |
| 평가불가 후보 제외 편향 | 7전량체결+7thin residual에서 7건만 반환(p=1)하는 반례를 1 failed로 재현. 시점상 알려진 성숙 후보의 latest-visible revision을 조회하고 결측 ID를 유지. 하나라도 필요 비용 미측정이면 비교 미측정과 원장 사유, 진입은 taker. 미래 완료/실패가 과거 pending을 지우지 않는 경계 포함. |

### 실행 증거와 역할

- pure Faraday + 독립 Pascal: 5개 소유 파일. 최초226 passed; codec 반례 채택. comparator는 lead가
  수정했다. store Planck + 독립 Linnaeus: 소유2파일 **47 passed**, 숫자 clock 손상 발견을 채택했다.
  최종 store+pure+collector snapshot은 담당자 실행 **133 passed in4.48s**다. Linnaeus의 마지막
  정적 재검수는 비정수 clock 교정·완전 지평 ready_book·20/30 PIT 반례를 확인했고 추가 발견0이다.
  Linnaeus는 테스트를 독립 실행하지 않았으므로47/133을 검수자 실행으로 계산하지 않는다.
- collector Wegener: 기존 수집 lane에 별도 측정 cursor·공유 예산·첫 book 보존을 연결. 실제 기본
  예산 문제를 safety reviewer Dewey가 추가 발견해 수정했고 최종 관련 **157 passed in5.72s**.
- lead: producer/consumer/bootstrap/tick 연결, 수량/비용/시계 경계 반례와 통합.
  `tests/auto_trade/{app,entry,execute,infra,learn}` 표적13파일 **543 passed in39.54s**.
  이후 sized resolver 교정의 entry/service/passive lifecycle **149 passed in17.92s**,
  q1/q2·effect 이전 확정·최종 risk 재검 반례 **3 passed**.
  각 실행은 `-B -X utf8 -p no:cacheprovider -o addopts=''`와 OS TEMP의 고유 basetemp를 사용했다.
- Beauvoir quant/QA: 수량 재배선 정적 해소, 실제 consumer 테스트 부족과 평가불가 제외 편향을
  채택. Mill이 `run_once→prepare→저장 주문→MODEL spec` LONG/SHORT × q1/q2, real cohort와
  final DENY/callback 예외의 실제 capture/effect/reservation 경계를 보강해 추가9건 및 관련
  **139 passed in17.83s**. service/risk를 모킹하지 않고 과거 비용 입력만 주입했다.
- cohort 수정 뒤 저장소·pure **98 passed in1.98s**, 추가 horizon/history/context 검증을 포함한
  store/entry policy/entry pipeline **173 passed in13.31s**. all-history 동일 context에서 영구
  미측정 한 건이 비교를 계속 미측정으로 남기는 제한은 명시하며 임의 망각 창을 만들지 않았다.
- Dewey safety/PIT 최종 정적 재검수: 신규 S0/S1 후보0, 수량·예산·선택편향 수정 해소. 정적
  검수를 독립 실행 검증으로 기록하지 않는다. 각 역할은 소유 파일을 동결하고 종료했다.
- 로컬 Gemma4:12b에 계약과 실제 함수 발췌를 각각 전달했다. 계약 반례는 지평 이전 소비를
  가정해 실제 PIT 필터와 충돌하므로 기각. 코드 답변은 구조 설명과 존재하지 않는 `REF_bps`를
  포함해 유효 sign-off로 쓰지 않는다. 원문은 OS TEMP의 `crypto-s12-gemma-*-20260910.json`.
- GPT Web 실제 [위젯 이미지 생성](https://chatgpt.com/c/6aa16e93-a218-83e8-9a85-4aefd900f103)
  완료를 화면으로 확인했다. 촘촘한 표와 짧은 빈 상태 안내를 참고하며 글자 크기를 그대로
  복제하지 않는다. Desk 수정/실화면 검수 증거는 기존 S16-d 세션에 누적한다.

### GPT Web 후속 경합 반례 대조 (09-10)

[실제 GPT Web 정적 계약 검수](https://chatgpt.com/c/6aa17b4d-75cc-83ee-b407-13477cf793a8)는
seal 시각 기록과 seal COMMIT 사이 read-only 조회의 동일 cutoff 결과가 사후 바뀌는 반례를
제시했다. lead는 실제 SQLite 연결 두 개와 지연 COMMIT으로 재현했다. 원본 revision COMMIT10,
seal clock12, seal COMMIT14, cutoff13에서 read-only는 COMMIT 전에 미측정1, 뒤에 완료1이다.
반면 운영의 writable `sample_cohort`는 SELECT 전에 `_seal_visibility`의 `BEGIN IMMEDIATE`를
거쳐 COMMIT까지 대기하며 같은 cutoff에서 완료1을 반환했다. 원본 자료도10에 이미 COMMIT됐다.
따라서 미래정보 유입/운영 비용 결정 오염이라는 판정은 이 반례로 입증되지 않았다. **채택한 제한:**
동시 seal 중 read-only 결과는 보수적 미완결일 수 있고, 당시 실제 조회 결과까지 정확히 재현하려면
당시 revision 집합의 witness가 필요하다. 현재 `visible_at`을 SQLite seal-COMMIT의 정확한 물리
시각으로 표현하지 않는다. 후속 재생 계약에서 이 차이를 유지한다.
원본 probe는 `%TEMP%/s12-seal-commit-review.py`, 실행 증거는
`%TEMP%/s12-seal-commit-review-_j3entix/result.json`이다. 테스트용 SQLite 외에는 쓰지 않았으며
source 수정 없이 실제 writable/read-only 경로의 차이를 확인했다.
GPT Web에 실제 writable 함수 경로와 재현 결과를 다시 전달했다. 후속 판정은 추가 S0/S1
미입증이며 처음 반례의 범위를 read-only 동일-cutoff 재현성 제한으로 좁혔다. 이 검수는 발췌한
계약의 정적 검수이고 전체 코드 검수나 독립 테스트 실행을 대신하지 않는다.

### 실제 재생 잔여

실제 archive aggTrades/captured book을 existing loader/transport/driver로 연결하고 같은 시계·
자본에서 maker/taker 재생을 실행해야 한다. 현재 아카이브에는 aggTrades 등록이 없으며 모델북
기존 재생을 실제 maker 체결 증거로 바꿔 쓰지 않는다. S06·S10 잔여와 S11·S13~S18은 중앙 PLAN에
유지한다. §13 구현·검수 시점까지 운영 봇/collector 재기동·운영 데이터·`.env` 변경은 하지 않았다.


## 14. 후속 통합 회귀 확정 (2026-09-10 00:52 KST)

모든 작성자의 source/test 변경을 동결한 뒤 프로젝트 `.venv/Scripts/python.exe`로 실행했다.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -o addopts='' -q -p no:cacheprovider tests/auto_trade tests/test_crypto_desk.py tests/test_daily_self_review.py tests/test_desk_route_contract.py tests/test_desk_direction_axes.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py --basetemp "$env:TEMP\crypto-s12-integration-20260910-final\pytest"
```

**7462 passed, 1 skipped in 782.86s, exit0.** `PYTHONDONTWRITEBYTECODE=1` 및 고유 OS TEMP를
사용했다. source/test/UI 671파일 SHA256을 실행 전후 비교해 변경·추가·삭제0을 확인했다.
증거는 `%TEMP%/crypto-s12-integration-20260910-final/`의 `pytest.log`, `result.json`,
`source-before.json`, `source-after.json`이다. 첫 시스템 Python 실행은 환경 선택 오류와 메모리
압박을 확인해8%에서 중단했으며 통과 증거로 쓰지 않는다. 그 로그는 별도 초기 디렉터리에 보존했다.

- safety invariant checker: PASS.
- prompt drift audit: PASS.
- `git diff --check`: PASS.
- 운영 인터프리터 `.venv-win`에서 bootstrap·측정 store import: PASS(인스턴스 생성 없음).
- GPT Web 발췌 계약 검수 및 실제 seal 경합 대조: §13. read-only 재현성 제한은 보존한다.
- Desk 밀도·자정 fixture·실화면 증거: S16-d 세션 §9. 25화면 조합 error/overflow0,
  상태60/60·차트56/56 및 해당197테스트가 이번 전체 회귀에도 포함된다.

새 archive/실제 depth 재생은 미실행이다. 공개420KB archive schema/checksum 확인과 Locke의
기존 loader/provider/transport seam 지도만 다음 소유 plan에 흡수했다. 현재 디스크 여유 약10GB로
§15.5의 실제 재생 여유20GB 조건에 미달한다. **S12 전체 및 S01~S18 완료는 아니다.**

## 15. 커밋·paper 반영 및 재기동 경계 보완 (09-10)

UI `e40a3bee`, S12 `44e7c817`을 `feature/v2-rebuild`에 커밋하고 origin push했다. main merge는
하지 않았다. 커밋 후에도 §14의671개 소스 hash와 일치했다. 기존 위임표 §15.5에 따라
`ctl.ps1 bot restart --grace 40`을 실행했다. 이전 PID45136은 graceful 종료했고 실제 새 runtime
PID38968의 단일 cwd+lock, 하트비트12초, kill_entries0/epoch42와 열린 포지션2건을 확인했다.
BNB short1.5845108695652175 및 BTC short0.0539069744494384의 ID·수량·버전은 직전 read-only
snapshot에 보존했다. 새 런은 두 포지션의 manage tick을 재개했다.

첫 scan에서 `force-order coverage_end cannot precede coverage_start`가5심볼에 발생했다.
`capture.py`는 예외를 잡아 관측을 계속했으므로 프로세스 정상만으로 이 결함을 닫지 않았다.
`root-cause-trace`·`safe-probe`로 `binance_ws.py` producer→cascade→capture를 추적했다.
현재 연결의 시작을 직전 닫힌 분의 시작으로 쓰면서 끝은 그 분 종료로 고정한 것이 원인이었다.

- cold-start/분 경계/미래 receipt/late event 반례6개를 먼저 실패로 재현했다. coverage의 실제
  교집합이 없으면 None이며, 시작을 소급하거나 끝을 늘리지 않는다. 실제 알려진 부분량은 보존하되
  usable cascade로 승격하지 않는다.
- **S0 채택·교정:** 과거 event의 실제 receipt가 cutoff 뒤인데 현재 bucket을 과거 `as_of`로
  라벨링했다(6M 노출 재현). bounded 분별 receipt witness와 미래 epoch/receipt 거부로 교정했다.
  다른 현재 분에 새 event가 왔다는 이유로 이미 알려진 직전 분을 숨기지 않는다.
- **S1 채택·교정:** 관측 SELL6M이어도 누락 BUY7M이면 우세 방향과 반전 판단이 바뀐다. 부분합
  하한은 방향 확정의 증거가 아니므로 부분 관측은 금액과 무관하게 명시적으로 abstain한다.
- 퇴출된 과거 분과 유지 중인 빈 분의 첫 late print가 모두 `NO_EVENT`로 바뀌는2개 실패도 재현했다.
  내부 빈 분은 시간순 삽입하여 실제량을 반영하고, 보관 밖 분은 bounded 폐기 경계로 MISSING이다.
- `ForceOrderRead`의 시계 상한과 classifier의 future-read 거부를 NO_EVENT 지름길보다 먼저 적용한다.
  새 계산 버전은 `force_order_closed_minute_v3`/`liquidation_cascade_v3`. 공개 WS의 throttle 때문에
  관측량이 실제 총청산량·실제 우세 방향 전체를 증명한다는 주장은 하지 않는다.
- 기존 테스트의 실시간 receipt를 고정 fixture로 교체했다. `or True` 무효 assertion과 실제 WS 접속
  가능성도 제거하고, mocked async loop의 실제 thread 두 번 start/stop을 검증한다.

소스2파일·테스트2파일의 검증: cascade/capture **61 passed in2.03s**, 전체 observe+bootstrap+scan
**1103 passed in31.91s**. safety checker와 diff check PASS. 새 전체 회귀는 별도로 진행하며
§14의7462개 결과를 이 후속 소스의 전체 회귀로 소급하지 않는다.

Bohr safety 정적 재검수는 기존 finding 해소·새 CRITICAL/MAJOR0이다. Gibbs QA는 새 MAJOR0,
엄격한 capture 경합과 동일 bucket 두 번 수신의 MINOR 검증 갭2개를 지적했다. 두 경우는 소스
동결을 유지한 채 git44e7c817과 현재 함수를 OS TEMP에서 직접 대조해 추가 검증했다. 연결BASE+10/
captureBASE+30에서 old는 read_failed+unwired, new는 명시적 coverage gap+read_failed0. 동일 분
1M을 NOW−1,5M을 NOW+1에 받은 경우 old read(NOW)=6M, new=MISSING0, new read(NOW+1)=6M이다.
이는 추가 단발 대조 증거이며 committed suite의 테스트 수에 합산하지 않는다. 증거 =
`%TEMP%/s12-cascade-qa-probe-20260910.py` 및 동명 폴더 `result.json`.
두 검수자는 테스트를 독립 실행하지 않았다. 로컬 모델은 현재 로드된 모델0, 가용 RAM약3.1GB로
재기동하지 않았으며 모델-독립 검수 통과라고 기록하지 않는다. GPT Web 후속 계약 검수는 별도다.

### 최종 paper 재기동·Desk 반영·GPT Web 후속 (09-10 01:27 KST)

관측 보완 `b521e76d`를 같은 feature branch에 커밋·origin push한 뒤, 승인된 `ctl.ps1 bot restart
--grace 40`으로 PID38968을 graceful 종료했다. 01:18:17부터 새 실제 runtime PID47544가 단일
cwd+lock을 소유한다. Desk 갱신 후에도 PID47544·kill_entries0/epoch42는 유지됐고 하트비트23초다.

- 재기동 직전3포지션을 read-only snapshot으로 기록했다. 재기동 후3건 모두 manage tick을 재개했다.
  BNB short1.5845108695652175/version10, BTC short0.0539069744494384/version2는 그대로 복구됐다.
  SOL long88.22는 이후 보호 스톱으로 전량 청산됐다(`observed_at=16:21:00Z`,
  `available_at=16:21:26.786100Z`, `close_reason=protective_stop`). 재시작 누락으로2건이 된 것이 아니다.
- 직전 로그 offset부터 읽은 새 구간에 ERROR/Traceback/force-order read-failed/역전 coverage 오류0.
  `.env` 및 `autotrade_enabled` 파일 SHA256은 전후 동일하다. 가동 중 원장의 정상 변경을
  테스트에 의한 불변으로 주장하지 않는다. SQL은 URI `mode=ro`로만 조회했다.
- Desk의 소유 확인된 구 PID16220을 `crypto_desk.py --teardown`으로 종료하고 `--ensure`로 갱신했다.
  해당 경로는 Desk만 정리한다. `/api/status`, `/api/trade`, `/api/overview`, `/api/funnel`,
  `/api/portfolio`는 모두 HTTP200이고 기존 `DEFAULT_MAX_GROSS_R`/`EvidenceStatus` NameError0이다.
- 실제 backend GET으로 기회1440·운영1440·포트폴리오320 화면을 렌더하고 PNG를 직접 검수했다.
  세 화면 pageerror0·page 가로 overflow0. 외부 chart CDN과 non-GET은 차단했으므로 외부 차트의
  실제 장착 검증은 아니다. 기존 fixture25조합 검수와 구분되는 배포 후 검증이다.
- GPT Web 후속 답변(2m12s)은 제공된 관측4파일 계약에서 새 S0/S1 반례 미입증이다.
  [실제 대화](https://chatgpt.com/c/6aa17b4d-75cc-83ee-b407-13477cf793a8).
  발췌 계약 정적 검수의 범위이며 전체 소스 검수·독립 테스트 실행을 뜻하지 않는다.

증거는 `%TEMP%/crypto-s12-boot-final-20260910/`의 `pre-restart-state.json`,
`post-restart-state.json`, `post-restart-log.txt`, `sol-fill-recovery.json`, `desk-http-results.json`,
`desk-live-browser.json`, `desk-live-*.png`에 보존했다. 원본 로그·거래 원장·kill·설정은 되돌리지 않았다.

## 16. 최종 통합 회귀 확정 (2026-09-10 01:27 KST)

관측 보완 `b521e76d`까지 포함한 동결 소스를 운영 인터프리터 `.venv-win`에서 검증했다.

```powershell
.\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts='' -q -p no:cacheprovider tests/auto_trade tests/test_crypto_desk.py tests/test_daily_self_review.py tests/test_desk_route_contract.py tests/test_desk_direction_axes.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py --basetemp "$env:TEMP\crypto-s12-boot-final-20260910\pytest"
```

**7479 passed, 1 skipped in786.79s (13:06), exit0.** `PYTHONDONTWRITEBYTECODE=1`, 고유 OS TEMP를
사용했다. source/test/UI671파일의 실행 전후 SHA256 변경·추가·삭제0이다. 증거 디렉터리의
`pytest.log`, `result.json`, `source-before.json`, `source-after.json`이 실제 실행을 보존한다.
이 결과가 §14의7462개 이후 추가된 관측 경계17개까지 포함하는 최신 통합 증거다.

최종 추가 검사: `scripts/diagnostics/safety_invariant_check.py --paths`(관측2파일·pure/store),
`scripts/diagnostics/prompt_drift_audit.py`, `git diff --check` 모두 PASS. Desk의 새 listener는
127.0.0.1:9103/PID42800이며 runtime PID47544와 분리되어 있다.

실제 archive/captured-depth 재생과 maker/taker A/B는 아직 미실행이다. 01:26 호스트 실측 RAM
가용3,444,012KiB/전체32,811,500KiB(사용 약89.5%), C: 여유10,285,162,496bytes(약9.58GiB)로
§15.5의 RAM≤50%·디스크 여유≥20GB 조건을 충족하지 못한다. 공개 archive29,604행 schema/checksum
확인과 다음 입력 계약 정리는 이 실제 재생의 대체 증거가 아니다. S12 및 S01~S18은 진행 중이다.
