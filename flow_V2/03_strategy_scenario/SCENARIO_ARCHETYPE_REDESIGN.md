---
type: design
status: active
updated: 2026-07-14
component: 03_strategy_scenario
campaign: scenario-archetype-redesign (진입 시나리오 기하 archetype 분기)
approved_by: 대표님 2026-07-14 (전면 재설계 승인 — AskUserQuestion: 시나리오층 전면 재설계 · 관리 §8 대기)
basis: [3-layer researcher(manage a3aa·entry aa0e·scenario a43d) 종합, 외부 archetype SOTA(a1d44e26), thesis_type.py taxonomy, trade_style_policy StyleSLGeometry, POSITION_MGMT_REDESIGN §2-D]
supersedes_note: 현행 zone_scenario "단일 MR-retest + tight SL" 획일 기하(step4 named scenarios)를 archetype 분기로 대체. 진입 SSOT=zone_scenario, exit archetype SSOT=types.py(재사용).
---

# 시나리오 생성층 전면 재설계 — archetype 분기 기하 (설계문서 v1)

> **대표님 진의(2026-07-14):** 라이브 관찰 "스윙인데 SL 너무 가깝다 + 2차매수 왜 안 하냐" → "관리/시나리오/진입 어디 결함인지 근본파악, 결함이면 전부 재설계." 3-researcher 종합 = **근본=시나리오 생성층(zone_scenario)+큐, 관리·진입실행 무결(증상 상속).** 대표님 결정: 시나리오층 전면 재설계.
>
> **진짜 목표:** 시장의 거의 모든 추세/상황에 대응해 진입(빈도↑) + 각 진입유형(archetype)에 맞는 진입방식·SL 폭·다중레그·target. **단일경로(Observe→Scenario→진입→관리)라 시나리오 기하 하나가 56엔진 어느 진입이든 적용 = 최상류 레버.**

## 0. 근본원인 (3-researcher 실코드 확정 — 재설계 대상)

현행 zone_scenario 는 **모든 엔진 신호를 단일 `_build_meanreversion`(MR-retest) 기하**로 처리(tight/deep 만 차이). 이게 3중 결함:

1. **진입방식 획일 = retest-only.** born_pct 불변식(`zone_scenario.py:265` long `enter1<mark`)이 "현재가 아래로 되돌아옴"을 강제 → breakout/momentum(되돌림 없이 달아남)은 시나리오 자체가 안 생김(`_blk("born_pct")`) = **진입 빈도 squeeze**. 외부 SOTA: retest-only 는 **강한 돌파를 놓치고 약한(실패) 돌파만 fill 하는 selection filter**(Moskowitz TSM=continuation drift 실재, peer-rev) — 이론적으로 breakout/momentum 을 굶긴다.
2. **SL style-blind.** `structural_sl = zone.lo − 0.25×ATR`(`:279`) 고정 buffer, style 은 sr_tfs(어느 TF zone)만 바꿀뿐 **폭 무관**. swing 전용 확장 `STYLE_SL_GEOMETRY.width_mult`(swing 2.0, trade_style_policy.py:76)는 zone_scenario 서 **import조차 안됨=완전 dead**. 외부 SOTA: 고정 tight SL 은 timeframe 노이즈 스케일 무시 — 1m 에 맞는 stop 이 4h 스윙 노이즈 band 안 → 정상 진동에 stop-out. **SL 은 archetype invalidation × style ATR 함수여야**(swing ≫ scalp by construction).
3. **tight-라우팅이 swing 엔진에 tight+single-leg 강제.** `_route_scenario_type`(`:162`)가 엔진명으로 tight 화이트리스트 판정 → tight면 `deeper_zone=None`→SL=진입zone 근접, **leg2 미계획**. tight 화이트리스트 다수가 `trade_style="swing"`(차트패턴·Wyckoff·HTFSwingFailure) → **스윙 진입 전부 tight-SL+single-leg** = 대표님이 본 그 현상.

+ **큐 결함**: leg2 창=style-blind 고정 30분(`queue.py:156`, TTL/cooldown 만 style-aware), 트리거=leg1 역방향 도달 → **정상 승리(즉시반등)시 leg2 영영 미체결.**

## 1. 외부 SOTA archetype→기하 (설계 근거 — a1d44e26)

**핵심 결론: 현행 "retest+tight SL" 은 TREND_PULLBACK·RANGE_REVERSAL 에만 옳다. BREAKOUT·MOMENTUM 엔 진입방식이 반전(stop-entry/immediate 여야) + retest 강제가 승자를 버린다.**

| archetype | 진입 트리거 | SL 앵커 | 다중레그 | target | 근거 tier |
|---|---|---|---|---|---|
| **TREND_PULLBACK** | retest/limit into zone (현행 옳음) | pullback swing 아래(ATR-scaled) | **scale-in ladder**(risk-fixed) | 다음 구조 / trail | TSM peer-rev + 관행 |
| **BREAKOUT** | **stop-entry / immediate**(retest 아님) | broken level 안쪽 | **pyramid**(강세 add) | measured-move(보수=½높이) | Zarattini WP + Bulkowski 관행 |
| **LIQUIDITY_SWEEP** | immediate on reclaim | sweep wick 너머(최타이트) | single-leg | move origin / 반대 pool | 관행(ICT) + 크립토 overreaction peer-rev |
| **RANGE_REVERSAL** | limit at boundary(fade, 현행 유사) | boundary 밖 | single / light scale-in | 반대 boundary | 크립토 reversal peer-rev |
| **MOMENTUM** | **immediate / stop-entry** | ATR/chandelier trail | **pyramid** | trailing(고정 TP 없음) | TSM peer-rev + Turtle 관행 |

**크립토 caveat(파라미터 데이터유도 강제):** ①Bulkowski measured-move %(46/82)=일봉 주식, 크립토 5m 미전이 → 구조(높이 projection)만 쓰고 **hit-rate 는 크립토 데이터 추정**. ②Turtle/TSM=일~월봉, 원리(강세 add·continuation drift)만 일반화·주기 아님 — 1m/5m 는 비용後 edge 얇음(MNQ preprint null) → **momentum/breakout 은 느린 TF(1h+)로**. ③크립토 microstructure 는 sweep/range 단기 TF 를 오히려 강화(overreaction·청산 캐스케이드, Wen JIMF peer-rev). ⇒ **archetype 분기 자체는 크립토서 견고, 파라미터(SL폭·target·add간격)는 크립토 실측**(하드코딩 금지, 0-A).

## 2. 재설계 아키텍처 (기존 재사용 — 신규 taxonomy 발명 금지)

> **불변 원칙:** 새 분류체계 안 만든다. **ThesisType(thesis_type.py — 엔진 이미 분류됨) = archetype SSOT** 로 재사용, exit archetype(types.py ARCH_*)과 정합. zone_scenario 를 **ThesisType별 진입 기하 dispatcher** 로 확장.

### 2-A. archetype dispatcher (zone_scenario 확장)
`build_zone_scenario` → 엔진의 ThesisType 조회(thesis_type.ENGINE_THESIS_MAP) → archetype별 builder 분기:
```
thesis = thesis_type_for_engine(engine)   # 기존 map 재사용
build = {
  TREND_PULLBACK:  _build_pullback,     # 현행 _build_meanreversion(deep) ≈ 유지
  RANGE_REVERSAL:  _build_range_fade,   # 현행 유사, boundary 밖 SL 명시
  BREAKOUT:        _build_breakout,     # ⭐신규: stop-entry/immediate, SL=broken level 안쪽, pyramid, measured-move
  MOMENTUM:        _build_momentum,     # ⭐신규: immediate, ATR-chandelier SL, pyramid, trailing
  LIQUIDITY_SWEEP: _build_sweep_reclaim,# reclaim 확인 즉시, tight SL wick 너머, single-leg
}[thesis]
```
- `_build_meanreversion` 은 pullback/range builder 로 분화(공통 primitive 재사용). breakout/momentum builder 는 **born_pct(retest 강제) 미적용** — stop-entry(long: enter1>mark=돌파 위) 또는 immediate.
- 미인식 thesis → TREND_PULLBACK 보수 폴백(현행 MR 동형, 안전).

#### ⭐ 슬라이스2 구현 blueprint — `_build_breakout`(long, 실코드 정합 2026-07-14)
> **핵심 반전**: MR long 은 nearest_support(hi<mark)에 진입 → 강추세엔 support 부재=no_target_zone(69% 병목). **breakout 은 nearest_resistance(lo>mark, 돌파 대상)를 앵커** → support 불필요 → 병목 회피. select_style_sr(api.py:256, GradedZone .lo/.hi/.tf/.center) 재사용.
- **anchor** = `res = ssr.nearest_resistance`. None(돌파할 저항 없음=이미 완전돌파/무구조) → **MR 폴백**(fail-safe, 현행 이상 악화 0).
- **enter1(stop-entry)** = `res.hi`(저항 band 상단 확정돌파 = 매수 stop). `res.lo>mark ⇒ res.hi>mark` ∴ born_pct 자연 반전(retest 강제 없음).
- **structural_sl** = `res.lo − _sl_buffer_atr()×width_mult×atr`(돌파레벨 안쪽 = 되돌아 range 안이면 void). **style-aware 폭 여기서 holistic 적용**(TP 도 range 스케일이라 RR 정합 = slice1 고립문제 회피). atr=`_atr_of(res.tf)`.
- **tp(measured move)** = `enter1 + height`, height = `res.hi − sup.hi`(sup=nearest_support 있으면 = 돌파 range 높이) 아니면 `res.hi − res.lo`(band 높이 보수 폴백). height≤0 → MR 폴백.
- **enter2 = None**(single-leg; pyramid=slice4). **target 참조**(ZoneScenario.target_lo/hi) = res(앵커 zone).
- **coord 불변**: `structural_sl < enter1 < tp`(res.lo−buf < res.hi < res.hi+height ✓). min_sl·room·EV 게이트 **동일 재사용**(아래 assembly).
- **RR 정합(slice1 교훈)**: SL 거리=(res.hi−res.lo)+buf, TP 거리=height. 둘 다 range 스케일 → 넓은 SL 이 RR 깨지 않음(고립 SL 실패 회피). EV 게이트(is_negative_ev, p_win)가 최종 판정.

#### 공통 assembly 리팩터(신규 아님 — 중복 회피)
현행 `_build_meanreversion` 의 **room 게이트(compute_expected_net_r)+EV 게이트(is_negative_ev)+ZoneScenario 생성**(zone_scenario.py:341-436)을 `_assemble_scenario(*, enter1, structural_sl, tp, enter2, side_l, ssr, target, atr, density, engine, trade_style, out_scenario_type, snapshot, p_win, decision_id, carry, block_reason)` 헬퍼로 추출 → MR·breakout 공유(추출 범위=341-436만; 좌표 불변식 315-328·min_sl 330-339 는 각 builder 잔류=archetype별 상이). **MR 은 byte-identical**(추출만, 로직 무변경 — pytest 54 + 좌표 불변식 전수로 회귀0 확인 필수).
> **⚠️ 구현 subtlety(2026-07-14 발견): room 게이트는 MR-geometry 전용.** `compute_expected_net_r(enter1, structural_sl, side_l, ssr, fav_target=tp)` 는 enter1<mark(되돌아옴) 전제로 "다음 반대 zone 까지 room" 산출 — breakout(enter1=res.hi>mark, stop-entry)엔 부적합(res 가 이미 enter1 아래=room 오산). ⇒ **breakout 은 room 게이트 skip, EV(is_negative_ev, 순수 RR geometry)+min_sl+coord 불변식만 재사용**(EV 게이트가 RR<breakeven 을 이미 거름). `_assemble_scenario` 에 `apply_room_gate: bool=True` 파라미터 → breakout 은 False. MR=True(byte-identical). = room 게이트 이원화 아님(단일 함수, archetype-aware 플래그).

#### 안전 배선(§9② offline-verify-before-live)
- **env 플래그 `CRYPTO_ARCHETYPE_BREAKOUT_ENABLED` default OFF** = 현행 거동(BREAKOUT 엔진 여전히 MR tight). = 라이브 무변경.
- ON 으로 **backtest EV 게이트**(momentum_immediate_entry_backtest struct_trail arm + frequency Δ) 측정 → no_target_zone↓ 확인 + "진입+우리관리 EV" +EV 확인 → **그때만 default ON flip**(과거 momentum -EV STOP 재판정). +2-lens(order-path)+pytest(breakout geometry 단위테스트).
- short breakout(breakdown) = mirror, 후속 슬라이스(short-edge-unproven [[feedback_short_edge_unproven]] 유의).

### 2-B. style-aware SL (StyleSLGeometry 재사용 — dead 배선 부활)
현행 `structural_sl = anchor ∓ 0.25×ATR` → `anchor ∓ base_buf × style_width_mult × ATR`:
- `style_width_mult = get_style_sl_geometry(trade_style).width_mult`(scalp 1.0 / day ~1.5 / swing 2.0 — 이미 존재, trade_style_policy.py:76).
- anchor = archetype별(pullback swing / broken level / sweep wick / range boundary / impulse origin).
- **swing SL ≫ scalp SL by construction** = 대표님 "스윙인데 SL 타이트" 직접 해결. carve-out(stops.py) 는 별개(zone 이 SL 소유) — zone 내부서 style 반영.
- 최소거리 게이트(`_min_sl_pct` 0.35%)도 style-scale(swing 하한↑) 검토.

> **⚠️⚠️ 실측 발견(2026-07-14 slice1 시도→revert): style-aware SL 버퍼를 *고립*해서 넓히면 역효과.** `_sl_buffer_atr × width_mult` 만 넣어 pytest 하니 day/swing 시나리오가 **RR/room 게이트에서 reject(None)** 됨(test_long_tp_anchors 등) — 넓은 SL → RR↓ → room 게이트 탈락 → **진입 제거(빈도↓ = 증상#2 악화).** ⇒ **style-aware SL 은 RR/TP 와 분리 불가** — SL 만 넓히면 RR 이 깨져 오히려 진입이 준다. **교훈: (a) SL·TP·RR 을 archetype 단위로 *함께* 설계(holistic geometry), 또는 (b) RR/room 게이트 자체를 style/archetype-aware 화**(현재 style-blind RR 게이트가 빈도 억제의 숨은 주범 — [[project_entry_zero_scalp_squeeze]] no_target_zone/rr_poor 와 정합). 고립 SL 버퍼 슬라이스는 **폐기**, archetype builder(SL+TP+RR coherent)로 흡수.

### 2-C. archetype별 다중레그 (position_mgmt §2-D 정합)
- **pullback**: scale-in ladder(계획 눌림 add, 역방향 더 좋은 평단) — 현행 leg2 유지·개선. risk-fixed(구조 invalidation 고정, 마틴게일 아님).
- **breakout/momentum**: **pyramid**(강세 순방향 add) — [[project_position_mgmt_redesign]] §2-D Turtle ½N. leg2 트리거 방향 = **순방향**(현행 역방향과 반대).
- **sweep/range**: single-leg(또는 light).
- **큐 leg2 style-aware**: `_leg2_window_min` 을 TTL/cooldown 처럼 style-aware(swing=수시간, scalp=분). 트리거 방향 archetype별 분기(scale-in=역방향·pyramid=순방향).

### 2-D. target archetype별
measured-move(breakout, 보수 ½높이·hit-rate 크립토실측) · 다음 구조/trail(pullback·momentum) · 반대 boundary(range) · move origin(sweep). 기존 targets.py/compute_tp2 확장.

## 3. 검증 = archetype별 "진입+우리관리 EV" 게이트 (⚠️치명 caveat — 반복금지)

> **과거 사고(2026-07-13):** born_pct/즉시진입 unblock 은 momentum_immediate_entry_backtest 서 **net-negative(엔진 나쁜신호)라 STOP**됐다. 단 그 백테는 **강제 tight 기하**로 측정 — 오늘 밝혀진 style-aware SL 폭·archetype 다중레그 차원 미격리.

- **각 archetype 기하를 offline 재검증**: `momentum_immediate_entry_backtest.py`(struct_trail arm = 우리관리 근사) 확장 — 새 archetype 기하(stop-entry·style SL·pyramid)로 재측정. **+EV 확인된 archetype·엔진만 라이브**(born_pct unblock=엔진-조건부). §9② 교체 전 offline 완료.
- **replay(manage_replay.py)** = 관리층 EV, **backtest** = 진입+관리 EV. 두 하니스 병용.
- 각 슬라이스: offline EV Δ + 2-lens(safety+quant REFUTE, order-path review_priority) + `/deep-review`+`/indie-review`(진입/SL 최고위험) + pytest + 마틴게일/no-retreat/lookahead 회귀가드.
- **파라미터 데이터유도**(§1 크립토 caveat): SL 폭·target hit-rate·add 간격은 크립토 실측/shrinkage, 문헌값 직접대입 금지(0-A).

## 4. 슬라이스 계획 (holistic archetype geometry — SL 고립 폐기, 2026-07-14 실측 반영)

> **재편(slice1 revert 교훈):** SL·TP·RR 은 분리 불가 → **archetype builder 가 SL+TP+RR+진입방식을 *함께* 산출**하는 게 유일 정합 단위. 고립 style-SL 슬라이스 폐기. 추가로 **style-blind RR/room 게이트가 빈도 억제 숨은 주범** 확인 → 게이트 archetype/style-aware 화가 증상#2 핵심 레버.

0. **archetype dispatcher 골격** — resolve_thesis_type(engine) 배선 + builder 분기(현행 로직=TREND_PULLBACK/RANGE 유지, breakout/momentum/sweep 는 현행 폴백 스텁). **거동 무변경**(기존 fire 불변식 전수). = 후속 builder 교체 seam.
1. **RR/room 게이트 빈도 억제 측정** ✅**완료(2026-07-14)** — funnel_events.jsonl 291K(최근30k) enqueue-block 분포: **no_target_zone 8,215(68.6%)** ≫ min_sl_distance 1,794(15%) > rr_poor 1,314(11%) > room 649(5.4%). born_pct≈0(momentum/breakout 은 born_pct 아니라 **no_target_zone 으로 차단** — MR-retest 는 S/R zone 필수인데 강추세/돌파엔 zone 부재). **판정: 압도적 병목=no_target_zone(archetype)** → BREAKOUT/MOMENTUM builder(retest zone 불필요=stop-entry)가 69% 직접 해소 = 최고가치. min_sl+rr+room(31%)=품질 게이트, holistic SL+TP+RR 로 흡수(고립 SL=rr_poor 악화 실증).
2. **BREAKOUT builder(2-A, holistic)** — stop-entry/immediate(born_pct 미적용) + broken-level SL(style-aware 폭) + measured-move TP + **RR 이 이 geometry 에 정합**(넓은SL 이면 먼TP). EV 게이트 재검증(과거 momentum -EV STOP 재판정 — 이번엔 geometry 정합). frequency Δ + EV Δ 둘 다 측정.
3. **MOMENTUM builder** — immediate/stop-entry + ATR-chandelier SL + trailing TP. EV 게이트.
4. **다중레그 archetype 분기(2-C)** + 큐 leg2 style-aware/방향 — **2차매수 = 증상 #2**. pyramid(breakout/momentum 순방향)·scale-in(pullback 역방향).
5. **SWEEP/RANGE builder 정련** + PULLBACK builder 에 style-aware SL(RR 정합 확인된 형태로) 흡수 — **swing SL 넓힘 = 증상 #1**, 단 RR/TP 와 coherent 하게(고립 아님).
- 각 슬라이스: backtest frequency Δ + "진입+우리관리 EV" Δ(둘 다) + 2-lens(order-path) + pytest(거동변경분 테스트 갱신 = §9② replace).

## 5. 안전 불변식 (교체 대상 아님)
실거래 차단 · kill_switch/청산버퍼/MAX_LOSS_R · no-retreat SL(set_stop_loss 단일락) · **마틴게일 차단**(scale-in=risk-fixed 구조 invalidation 고정이라 정당·마틴게일 아님, loser rescue add 금지) · 단일 발주경로(submit_order_with_risk_gate, leg2/pyramid=risk 재통과) · reduce_only 출구 · lookahead 0. **born_pct 제거는 retest archetype 에서만 유지**(breakout/momentum 은 stop-entry 로 대체 — FOMO 차단은 archetype 확증으로).

## 6. 재사용 지도 (신규 최소)
- **재사용**: thesis_type.ENGINE_THESIS_MAP(archetype 분류) · types.py ARCH_*(exit 정합) · StyleSLGeometry(width_mult, dead 부활) · get_style_spec.sr_tfs · zone/pool primitive(_build_meanreversion 분화) · queue 상태기계(leg2 style-aware 확장) · targets.compute_tp2 · momentum_immediate_entry_backtest(struct_trail arm=EV 게이트) · pyramiding_engine(§2-D).
- **수정**: zone_scenario(dispatcher+builder 분화+style SL) · queue(_leg2_window_min style-aware+방향) · fire(archetype 좌표 전달).
- **신규 최소**: archetype builder 3종(breakout/momentum/sweep-reclaim 정식) · measured-move target helper.

## 7. 조사 근거 (SSOT)
- 내부 3-layer = manage(a3aa)·entry(aa0e)·scenario(a43d) · 외부 archetype SOTA = a1d44e26. 종합 = session_20260714_manage_winner_timing.md.
- 캠페인 메모리 = [[project_entry_orderpath_redesign]] · 관리 정합 = [[project_position_mgmt_redesign]].

## 8. 슬라이스2 완성 — swing 확증돌파 라이브 활성화 (2026-07-15)

**착수 계기:** "봇이 매매를 안 한다" 라이브 funnel 진단 → enqueue ~95% 차단, no_target_zone 49~69% 최대병목(전 엔진 MR-retest 강제). 대표님 "다중 아키타입 빌더" 승인.

**핵심 발견(§7-8④ 슬리피지 민감도 = phantom 검증):** `_build_breakout`(resistance 앵커 stop-entry + confirm_mode=retest_reclaim)은 no_target_zone을 기하적으로 풀지만, EV는 **슬리피지에 민감**:
- 백테(breakout_archetype_ev_backtest.py, day90+swing500, 5심볼, lookahead-safe, 증거=pipeline/results/bo_ev_*_20260715.txt):
  - **swing retest-확증**: 1bps +0.85/+0.58R → **20bps +0.64/+0.36R(WR62~67%,be33%)** = 견고한 +EV.
  - **day retest-확증**: 1bps +0.14/+0.21R → **20bps −0.22/−0.11R = phantom-fragile**(reclaim 후 stop-entry 실체결 반영 시 −EV).
  - raw/HTF/immediate/own-level 돌파 = day·swing·cond·uncond 전부 −EV. own-level +0.12R은 스크립트 자가기각(lookahead 착시).
- setup_primitives.py:24 "realizable −EV, +EV=phantom" 경고 존중 → 슬리피지 민감도로 day(phantom)/swing(real) 분리.

**구현(라이브 활성화):**
- `build_zone_scenario`: BREAKOUT auto-route에 **swing-only 게이트**(day/scalp=MR 유지, phantom 배제).
- `_archetype_breakout_enabled` default **OFF→ON**. 롤백=CRYPTO_ARCHETYPE_BREAKOUT_ENABLED=0.
- 확증 배선은 이미 완결: `_build_breakout`이 confirm_mode=retest_reclaim+confirm_level=res.hi 설정, 워처 queue.py:462-504가 evaluate_retest_reclaim로 ENTER_1 게이트(raw 미발화). 확증식(low≤res.hi∧close≥res.hi) = 백테 retest_confirmed와 byte-등가.
- pytest 6763 pass(1 fail=기존 add-on 무관). 2-lens(safety+quant, order-path) 진행.

**남은:** day/scalp 돌파(phantom)·short breakout(mirror 미구현)·momentum 빌더(MISSING)·min_sl(38% 별개 레버)는 후속. 순효과=swing long 돌파가 MR no_target_zone 대신 확증-돌파 시나리오 형성→빈도↑·+EV. 라이브 확정=paper forward reconstruct net-R.

### 8.2 ⚠️ 활성화 철회 — swing 돌파 +EV = phantom CONFIRMED (2026-07-15, 2-lens)

**2-lens(safety S0=0 / quant S1) 적대검수가 §8 활성화를 기각.** quant-reviewer 핵심 반증: 백테 retest-확증 arm 은 **res.hi 에 체결**(first_hit_net_r fill_px=enter1+slip)하나 **라이브(fire.py:173)는 확증봉 close@MARKET 진입**(entry=mark≥res.hi). own-level phantom 과 동일 결함, funnel arm 엔 정직 대응 arm 이 없었을 뿐.

**결정적 probe(stop_retest_live arm 추가, fill=확증봉 close·risk=fill−sl·overshoot 제외):** swing500·slip20·window16:
- res.hi 체결(phantom): +0.48R(cond)/+0.34R(uncond)·WR62/61%·RR2.10/2.08.
- **라이브-등가 close 체결: −0.38R(cond)/−0.27R(uncond)·WR42/49%·RR0.82/0.84** ❌−EV.
- phantom 3원: ①진입 res.hi→close = RR 반토막 ②overshoot 34%(백테 win 을 라이브 미진입, coord 불변식) ③WR 20pt 하락.

**판정: 구조레벨 돌파 stop-entry 는 realizable −EV → 활성화 철회.** flag default OFF 유지(라이브 무변경). 배선(swing-gate·엔진 화이트리스트·confirm)은 dormant 완결. 증거=pipeline/results/bo_ev_swing_LIVEFILL_20260715.txt.

**교훈:** no_target_zone(빈도 병목)을 푸는 돌파 기하는 −EV — 약한 크립토 돌파는 realizable edge 0. 빈도↑는 "기하"가 아니라 "진짜 edge"에서 와야 함([[project_alpha_factory_cycle1]] 메이저 edge≈0 정합). **첫 진단 결론 재확인: 봇의 낮은 빈도는 상당부분 −EV 셋업 회피(정상).** 후속 = momentum 빌더도 동일 phantom 위험 선검증 · min_sl(38%) pullback 게이트 완화(genuine pullback 이라 +EV 여지) 별개 조사.

### 8.3 우리 실관리 적용 판정 — 여전히 −EV (2026-07-15, 대표님 지시)

대표님 표준 지시([[feedback_ev_test_with_full_system_management]]): EV 판정은 우리 실제 TP·SL 공식 + 포지션관리(구조트레일·부분익절·no-retreat) 모두 적용해서. 고정TP first-hit 는 winner 버려 오판. → breakout_archetype_ev_backtest 에 arm 추가: 진입=라이브-등가(확증봉 close@market), 관리=`manage_replay.policy_structure_trail`(swing_frac3·struct_buf0.5·partial0.5, FEE 0.0008), coord 불변식(sl<entry<tp) 만.

**swing500·slip20·window16 (conditioned n=97 / uncond n=1093):**
| 청산 방식 | cond net-R | uncond |
|---|---|---|
| 고정TP(원판정) | −0.38R | −0.27R |
| TP 재앵커(RR보존) | −0.23R | — |
| let-it-run(오버슈트) | −0.11R | — |
| **우리 실관리(structure_trail)** | **−0.27R** | **−0.19R** |

**판정: 모든 실현가능 변형 −EV.** 우리관리가 고정TP(−0.38)보다 개선(−0.27)했으나 여전히 음수 — 지시대로 실관리 적용해도 결론 불변. **근본=진입**(확증돌파 close 추격 → RR 0.82~1.25 붕괴), 청산관리로 회복 불가. 구조트레일이 빠른 모멘텀 돌파를 조기청산(WR 19%)해 crude-run(−0.11)보다도 러너 덜 잡음. **활성화 철회 확정**(flag OFF). 증거=pipeline/results/bo_ev_swing_MANAGE_20260715.txt.

### 8.4 진입 메커니즘 전수 (대표님 아이디어 검증) — retest-limit이 유일 non-phantom, 단 breakeven (2026-07-15)

대표님 연속 질문으로 진입 메커니즘 전수 테스트(swing500, slip20, w16, **우리 실관리 policy_structure_trail 적용**, conditioned=실 돌파신호):
| 진입 방식 | cond net-R | uncond | 성격 |
|---|---|---|---|
| raw stop(확인전) | −0.49R | — | fakeout 물림 |
| HTF-filter | −0.48R | — | −EV |
| chase 고정TP(원 phantom) | −0.38R | −0.27R | 진입가 나쁨(RR붕괴) |
| chase + 재앵커/run/우리관리 | −0.23~−0.11 / −0.27R | −0.19R | 청산관리로도 회복불가 |
| **retest-limit(res.hi 지정가 되돌림 체결) + 우리관리** | **+0.095R(noisy)** | **−0.15R** | **유일 non-phantom, ~breakeven** |

**판정:** 대표님 "돌파하고 리테스트 진입"이 방향 정답 — chase 대비 양쪽 개선(RR 0.82→2.26 보존, 지정가 realistic 체결·survivorship0·lookahead0). **단 conditioned +0.095R은 통계 노이즈 안(WR22%·n202·SE±0.085), uncond −0.15R = 실질 breakeven, 견고한 +EV 아님.** 2-leg(돌파1차+되돌림2차)는 thin retest를 −EV chase leg로 희석 → 순수 retest 열위. **결론: breakout 진입은 retest-limit이 최선 primitive(현 chase-based retest_reclaim보다 우월)지만 as-is ~breakeven — 신호선별(어느 돌파를 retest)·param 정련 없이는 라이브 edge 미확정.** 청산/기하 아닌 **어느 돌파가 되돌림서 홀드하나(신호품질)**가 다음 레버. flag OFF 유지.

---

## 9. TREND-CONTINUATION 아키타입 (side-symmetric) — 강추세 no_target_zone 근본 해법 (설계 v1, 2026-07-15)

> **트리거(대표님 2026-07-15):** "전략 50개인데 강추세에서 시나리오 0개, 왜 다 현재가 아래(풀백)에서만 진입하냐? 상승 후 눌림 대기 같은 건 없냐?" + 정정 "상승추세로 고정 말고 **강한 추세(방향 대칭)**로." — 클로드 long-편향 교정.

### 9.0 근본 (funnel 실측 2026-07-15, 봇 라이브)
enqueue block 6,909건 중 **no_target_zone 67%**(9,734/최근4만) · enqueue pass 1.4%뿐. 근본 3층:
1. 진입 좌표 소유권이 엔진(50개) 아니라 **단일 공장 `build_zone_scenario`** — 엔진은 side만 제공(ownlevel 경로 default OFF, `pipeline.py:722`).
2. 지배 아키타입 MR의 `born_pct` 불변식(`zone_scenario.py:497` long `enter1<mark` / `:527` short `enter1>mark`)이 **정적 S/R zone**을 요구.
3. 강추세(markup/markdown)엔 그런 정적 지지/저항 zone이 없음 → `select_style_sr.nearest_support(hi<mark)` None → no_target_zone. **long·short 완전 대칭 병목**(SOL markdown_early 실측).

### 9.1 핵심 차이 (MR vs continuation — 이원화 아닌 앵커 소스 분기)
MR = **정적 S/R band** 앵커(강추세에 부재→no_target_zone). continuation = **동적 앵커**(EMA/추세선 — 항상 존재) → no_target_zone 원천 우회. 나머지 machinery(2-leg 큐·`_assemble_scenario` room+EV·불변식·confirm)는 breakout 아키타입과 **공유**(신규 taxonomy 발명 금지, §2 정신).

### 9.2 트리거 게이트 (강한 추세 + 미소진 — 공장이 처음으로 trend_phase 소비)
`snapshot.trend_phase`(`classify_trend_phase`, 이미 `scan.py:400`서 주입, 공장은 0회 참조=배선 갭) 소비:
- **long:** `phase==markup` ∧ `direction=="up"` ∧ `not is_exhaustion` ∧ `adx>25`
- **short:** `phase in {markdown_early, markdown_mid}` ∧ `direction=="down"` ∧ `not is_exhaustion` ∧ `adx>25`
- `is_exhaustion`(High ADX + Low Hurst, `trend_phase.py:97`) = **소진 추세 배제** keystone. adx 임계 25 = [실무통설] prior(재측정 대상, env 노출·shrinkage).
- **whitelist 아닌 trend_phase 게이트**로 라우팅 → 추세방향 신호 낸 모든 엔진 커버(breakout swing+9엔진 협소 커버리지 문제 회피). 엔진 side가 추세방향 정렬 필수.

### 9.3 진입 좌표 (동적 앵커, side-symmetric)
1차 앵커 = **EMA20**(`technical.ema_series`, 가장 싸고 lookahead-safe·결정론). style 세분(scalp EMA9 / swing EMA50)은 후속.
- **long:** `enter1 = EMA20`(현재가 아래 얕은 눌림). `enter2 = EMA50`(더 깊은 되돌림 = 평단, 2-leg). `structural_sl = min(직전 swing_low, EMA50) − sl_offset×ATR`. `tp = enter1 + measured_move`(직전 impulse 높이 투영) 또는 직전 스윙고.
- **short:** 미러(`enter1=EMA20>mark` 반등, `enter2=EMA50`, `sl=max(swing_high,EMA50)+off×ATR`, `tp` 하방 투영).
- **⚠️ 양방향 처음부터 작성**(breakout의 long-only 비대칭 상속 금지 — researcher S2 gotcha). 모든 불변식 양쪽 복제.

### 9.4 거짓 continuation 배제 (거래근거 강도순, 조사 §4)
- **눌림 깊이 캡(하드):** 직전 impulse 대비 되돌림 `>61.8%` = continuation 무효 → `_blk("pullback_too_deep")`(reversal 재분류). **깊이=강도 read(얕을수록 강)·진입품질=RR read(깊을수록 유리) 별개 축** — 단일 임계 하드코딩 금지, >61.8%만 게이트(조사 유일 tension 해소).
- HTF 정렬·ADX>25 = trend_phase 게이트가 이미 흡수.
- 극단 funding(>0.1%/8h + OI↑) tail-cut = 기존 `CRYPTO_EXTREME_FUNDING` 재사용(soft de-risk 밴드는 후속).

### 9.5 불변식·게이트 (breakout 재사용 — `_assemble_scenario`)
`apply_room_gate=False`(MR-geometry 전용 아님) + `is_deep_negative_ev`(얕은 −EV 통과·deep만 block) + `coord_invariant`(sl<enter1<tp) + `min_sl_distance`(**동적 EMA 앵커=tight SL 위험 → load-bearing**) + `sl_too_wide`. born_pct 미적용(자체 geometry). confirm = `retest_reclaim` 재사용(`confirm_level=EMA20`, "EMA 터치 후 추세방향 종가 복귀"=확인봉, 새 mode 불요).

### 9.6 사이징·관리 (후속 슬라이스 — Kelly가 숏 tail 자동 흡수)
[연구합의] 추세추종 payoff=저승률·positive-skew. 숏 방향 hit-rate는 롱과 대칭이나 tail(스퀴즈·relief·funding) 나쁨 → **방향 veto 금지**, `f=EV/rr`이 낮은 p̂→작은 사이즈로 자동 흡수(대표님 대칭 요구·[[feedback_short_edge_unproven]] 정합). 관리 = measured-move + Fib ext(1.272/1.618) 부분익절 + Chandelier(22, 2.5~3×ATR) 트레일로 right-tail 포획(진입 아키타입 라이브 후).

### 9.7 슬라이스 계획 (behavior-preserving, 검증 교체 전 완료)
- **S1** `types.py`: `ST_TREND_CONTINUATION_LONG/_SHORT` + sync 4곳(상수·`__all__`·`_ARCH_BY_SCENARIO_TYPE`→새 `ARCH_TREND_CONTINUATION`·`observe_family_for_scenario_type`→새 `OBS_FAMILY_TREND_CONTINUATION`). §6 일괄.
- **S2** `zone_scenario.py`: `_build_continuation`(side-symmetric) — EMA 앵커 helper·measured-move·trend_phase 게이트·깊이 캡·2-leg·전 불변식.
- **S3** 디스패처(`build_zone_scenario` breakout route 옆 sibling, trend_phase 게이트) + `confirm.py` 매핑 2곳(`resolve_confirm_mode`·`default_confirm_mode_for_builder`).
- **S4** env flag `CRYPTO_ARCHETYPE_CONTINUATION_ENABLED`(default OFF) + tests(long/short/깊이캡/불변식/미소진배제).
- **S5** 오프라인 검증(`pytest -q` EXIT=0 + funnel replay: no_target_zone block-rate↓ 실증) + 2-lens REFUTE(safety-auditor+quant-reviewer) → **페이퍼 ON**([[feedback_run_on_paper_not_kill_on_offline]]: 오프라인은 크래시·불변식·계산오류만, on/off는 페이퍼 실관리로).

### 9.8 미검증 lock (shrinkage 대상 — 페이퍼 실측 확정)
(a) 눌림깊이→승률 정량매핑 없음 (b) 강추세 격리 long/short 대칭 clean study 없음(설계 가정) (c) EMA/ATR/ADX/Fib 임계 전부 크립토 perp 재측정 안 된 [실무통설] prior → env 노출 + 이론 prior + 소표본 실측 가중(`prior+(raw−prior)·n/(n+k)`). 직관 하드코딩 금지(0-A).

### 9.9 구현 완료 + 2-lens 검수 반영 (2026-07-15, S1~S5)
구현: `types.py`(라벨/매핑 4곳)·`zone_scenario.py`(`_build_continuation`·`continuation_trend_gate`·헬퍼)·`confirm.py`(retest_reclaim 매핑). 테스트 `tests/test_continuation_scenario.py` 11개 + 회귀(zone/pipeline 122) PASS. env: `CRYPTO_ARCHETYPE_CONTINUATION_ENABLED`(default OFF)·`_EMA_FAST/SLOW`(20/50)·`_ADX_MIN`(25)·`_MIN/MAX_RETRACE`(0.236/0.618)·`_LOOKBACK`(30).

**2-lens REFUTE (safety-auditor + quant-reviewer) — S0=0**(실거래·kill_switch·lookahead 없음, default OFF inert 확인). 채택 수정:
- **[safety S2] 디스패처 우선순위 교정** — continuation 을 st==MR 자리로 이동(sweep/breakdown/breakout 큐레이션 보존, 다양성 도리). named archetype 있는 엔진은 continuation 이 안 가로챔.
- **[quant S2] min-retrace floor 추가** — measured-move `tp=enter1+impulse` 는 얕은 눌림(r→0)서 `RR=1/((1−r)+off/impulse)<1`. `_continuation_min_retrace`(0.236)로 `pullback_too_shallow` 차단 → RR 하한(비대칭) 확보.
- **[quant S2] enter2 glue-floor 이식** — strong markup(swing_low>EMA50)서 leg2 가 SL 바로 위 붙어 즉시청산 → MR `scenario_enter2_glue_floor` 재사용, single-leg 강등. (glue→enter2=None target None-safe 봉합.)

**추적(페이퍼 후속, S2~S3):** (1) **p_win archetype-blind**(quant S2) — EV 게이트 p_win 이 (engine,style)-keyed 라 continuation 이 엔진 native(MR) geometry 학습값 상속. observe_family=trend_continuation 로 cohort 는 분리됐으니 실측 후 archetype-keyed p_win 배선(learning-loop). (2) **confirm_level frozen EMA20@enqueue**(quant S3) — "동적 지지" 라벨이나 enqueue 값 고정(refresh 는 tp 만) → 빠른 시장서 fill 미스타이밍 가능(lookahead 아님, 안전). (3) **gate-TF vs coord-TF 불일치**(uncertain) — 불일치 시 coord_invariant_leg2→MR 폴백(fire-rate↓, correctness 무해). scalp/swing 은 candles_5m/4h 미populate 시 silent inert(fail-closed).
