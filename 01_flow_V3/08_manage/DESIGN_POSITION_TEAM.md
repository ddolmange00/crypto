---
type: design
status: proposal
updated: 2026-07-27
component: 08_manage
tags: [crypto, flow_v3, manage, charter, outlook, signal-flow, position-team]
authority: 설계 제안 — PLAN/PHASE 편입은 lead 소관(§9 제안만)
code_target: 00_auto_trade/src/auto_trade/manage/ · scenario/ · infra/
---

# 포지션 전담팀 — 관리 아키텍처 설계

> **이 문서는 설계 제안이다.** 코드는 한 줄도 바꾸지 않았다. 현행 서술은 전부 실코드
> `file:line` 대조다. **기준 커밋 = `ccea0ece`(배치-14 ADD 규율 수술) / 문서 `a7b530f2`** — 이 문서를
> 쓰는 동안 배치-14(ADD-1+ADD-2)가 착륙했고, 조사는 그 코드(당시 워킹 트리 = 현 HEAD)를 읽었으므로
> 모든 `file:line` 은 HEAD 기준으로 유효하다. 미확인 항목은 `미확인`으로 표기했다.
> 성능·효과 주장은 하지 않는다(§3-N — 페이퍼가 심판).

---

## 0. owner 비전 (원문 그대로)

### 0.1 3요소 발화 (2026-07-27)

> "포지션 관찰 -> 진입 -> 포지션 관리 이렇게 큰 틀로 진행되는데 포지션 관리할때는 각각
> 포지션관리 전담팀이 붙는다고 생각을 하면 될거같아. 동일한 알고리즘과 포지션관리북을 가진
> 포지션관리 팀이 그 포지션에 딱 알맞게 값이 변형되어서 관리를 하는거지 물타기던 불타기던
> 손절이던 익절이던, 홀딩이던 조기청산 조기 익절이던 등등 그 포지션에 알맞게 딱 적용하는거야
> 뭐 어디 닿으면 딱 하는게 아니라 포지션을 관찰하면서 시장도 파악하면서 큰 그림을 계속 대충
> 그리면서 그 그림대로 포지션 관리를 할 수 있도록."

### 0.2 4번째 요소 — 신호 흐름 (2026-07-27 추가)

> "포지션관리중에 그 포지션에 뭐 어떤 전략신호가 계속 들어올거잖아? 그거도 하나의
> 포지션관리의 정보라고 할수있지. 예를들어서 도지 롱 들고있는데 계속 롱 전략신호가 발화된다?
> 그러면 뭐 롱 홀딩의 근거로 쓸수있고 근데 숏 전략신호가 계속 발화된다? 그러면 한번 검토후에
> 조기청산하거나 햇징 포지션 구축할수도 있고 아니면 스위칭할수도있고 뭐 이런식으로
> 창의적으로 해보자"

### 0.3 불타기의 상황 의존성 (2026-07-27 추가)

> "불타기도 그냥 오를때 해도 돼. 근데 그거도 좀 애매한게 오를때 하다가 꼭대기에서 불타서 평단 올리고
> 올린 평단과 손절선때문에 바로 손절나가고 그런걸 조심해야해 롱 쳤는데 지지선 매물대 바로 위에서
> 롱쳐서 그다음 저항선이 높게 있다던가 그럴땐 뭐 그냥 불타기? ok야 추세 초입에 불타서 수익
> 극대화하는거니가 그게 아니라면 뭐 수익 좋고 평단 좋은데 저항선 닿아서 잠깐 꺾였다. 근데 추세가
> 좋다? 그럴때 불타기 이렇게 진짜 여러가지 상황이 많잖아. 뭐 저항선 돌파했다가 한번 꺾이면서 지지선
> 닿았다 그러면 또 불타도 되는거고 이런 상황들"

→ §4.2 F5 의 상황표(P1~P4) + 평단↑×손절선 결합 위험의 기계화.

### 0.4 🦴 등뼈 — 시발점과 판단의 분리 (2026-07-27 추가)

> "ATR 뿐만아니라 어디 선 닿으면 무조건 발화가 아니라 상황 판단을 해야해 ATR? 뭐 무슨무슨 선?
> 그건 다 그 판단의 시발점 느낌이야"

→ **이 발화가 설계 전체의 등뼈다**(§3.2). ①②③④는 이 원칙의 구현체이고, §3.3 이 현행 위반 6곳을
전수 열거한다.

### 0.5 lead 해석 (owner 발화와 분리 표기 — §3-M)

owner 발화를 4개 구성물 + 1개 원칙으로 번역한다. 아래 이름은 **lead 가 붙인 것**이고, owner 가
말한 것은 §0.1~§0.4 의 인용문 넷 뿐이다.

| 원칙 | owner 표현 | 이 설계의 이름 | 위치 |
|---|---|---|---|
| **등뼈** | "그건 다 그 판단의 시발점" | **2층 분리**(층1 벨 / 층2 판단) | §3.2 · 현행 위반 전수 §3.3 |

| # | owner 표현 | 이 설계의 이름 | 한 줄 정의 |
|---|---|---|---|
| ① | "동일한 알고리즘과 포지션관리북" | **ManagementBook** | 전 포지션 공유 알고리즘·상수 레퍼토리 — **이미 존재**(`ManageConfigs`, §1.1) |
| ② | "그 포지션에 딱 알맞게 값이 변형되어서" | **PositionManagementCharter** | 탄생 시 1회, 북의 값들이 그 포지션의 지형으로 해소된 durable 전용 도면 |
| ③ | "큰 그림을 계속 대충 그리면서 그 그림대로" | **PositionOutlook** | tick 간 지속·갱신되는 전개 서사 — 액션이 개별 트리거가 아니라 그림↔도면 정합에서 나옴 |
| ④ | "전략신호가 계속 들어올거잖아" | **SignalFlow** | 그 포지션에 도착하는 SAME/OPPOSITE 신호의 **흐름**(지속성·빈도·다양성) 집계 |

**북극성 재확인:** 이 설계의 목적은 관리 코드를 예쁘게 만드는 것이 아니라 **기대값 −0.122R → 양수**다
(`DESIGN_PROFIT_BREAKTHROUGH.md:130`·`:258`). §8 완료 게이트에서 각 슬라이스가 이 지표에 어떻게
기여하는지 1줄로 답하지 못하면 그 슬라이스는 미완료다.

> **⚠️ 포획률 39% → 70% 목표에 대한 정직 정정 (문헌 조사 결과 · 부록 D-4).** 이 문서는 포획률을
> **진단 지표로만** 쓰고 **최적화 대상으로 쓰지 않는다.** 근거 4개:
> ① **외부 벤치마크가 존재하지 않는다** — realized-R / MFE-R 의 학술·업계 기준값 조사 결과 0건.
> 유통되는 "0.5 이상이 건강"류는 전부 저널링 SaaS 블로그이고 데이터·방법론이 없다.
> ② **인과적 규칙에는 100% 미만의 하드 천장이 있다** — MFE 는 사후 경로 최대값이고, 버퍼 `b` 를 가진
> 트레일은 구조적으로 매 승자에서 ≈`b` 를 반납한다.
> ③ **고변동성이 포획률을 기계적으로 낮춘다** — 청산 품질이 동일해도 크립토 perp 는 주식보다 항상
> 나쁘게 보인다.
> ④ **포획률을 올리면서 net EV 를 낮출 수 있다** — +0.01R 에서 즉시 청산하는 규칙은 포획률 만점,
> 기대값 최악이다.
> 그리고 이 프로젝트가 벤치마크로 쓸 수 있는 가장 가까운 1차 근거는 반대 방향을 가리킨다 —
> Turtle 원전(2003)이 **자기 설계로서** 명시한다: *"Early in a trend this can often mean watching
> decent profits of **10% to 30%** fade to a small loss. In the middle of a trend, it might mean
> watching a profit of **80% to 100%** drop by **30% to 40%**."* **낮은 MFE 포획률은 추세추종 청산의
> 내재 속성이고, 역사상 가장 성공한 추세 시스템은 peak 의 20~40% 반납을 입장료로 취급한다.**
> **⇒ 이 문서의 실제 판정 지표 = 기대값(net R) · 수수료 대비 gross edge · 승자당 net-R 분포.**
> 포획률은 §7.4 의 반증 조건에서 *보조* 지표로만 쓴다.

---

## 1. 현행 실측 — 무엇이 이미 있고 무엇이 없나

### 1.1 ① ManagementBook 은 이미 존재한다 (`ManageConfigs`)

9개 config dataclass 가 **런타임당 1회** 조립되어 모든 포지션의 모든 tick 에 같은 인스턴스로 주입된다.

- 번들 정의 = `app/bootstrap.py:266-285` (`ManageConfigs`: payoff · signal_exit · profit_barrier ·
  soft · add · evidence · disqualifier · reversal · adverse_flow)
- 조립 = `app/bootstrap.py:288-326` (`_manage_configs_from_tuning`), 호출 1곳 `app/bootstrap.py:566-578`
- 보관 = `app/manage_execution.py:895`·`938-948`; 매 포지션 tick 주입 = `app/manage_execution.py:1339`·
  `1354`·`1361`·`1372-1373`·`1378`·`1386-1387`
- **심볼별·스타일별·무기별·포지션별 변종은 이 경로 어디에도 없다**(전수 확인).

즉 owner 가 말한 "동일한 알고리즘과 포지션관리북"은 이미 구현되어 있다. 각 상수는 문헌·계보
근거 주석을 달고 있다(0-A 규율). 없는 것은 ②③④다.

> **운영 상태 실측:** `config/runtime_tuning.json` 은 **부재**(`config/runtime_tuning.example.json` 만
> 존재). 로더 = `app/__main__.py:182-192`. 따라서 아래 모든 값은 현재 **코드 기본값**으로 가동 중이며,
> 등록된 22개 `manage.*` 다이얼도 전부 미주입 상태다.

### 1.2 이미 포지션별로 인스턴스화되는 값 (전수)

**A. 탄생 시 확정되어 `PositionSnapshot` 으로 매 tick 운반 (04/06 소유, 08 은 읽기만)**

계약 원문 (`manage/ports.py:9-14`):
> `PositionSnapshot` — the position identity + geometry that persists across ticks: entry, side,
> quantities, the protective stop, and the *original scenario* boundaries (structural invalidation,
> TP1, liquidation guard) plus the fixed deadlines. **Owned upstream (04 Scenario / 06 Risk); 08 only
> reads these (§3-J), never re-derives or moves them.**

| 값 | 정의 → 생산 | 유도식 | 영속 위치 |
|---|---|---|---|
| `invalidation_price` (무효화 경계) | `manage/ports.py:76` → `app/manage_execution.py:2326` | `= candidate.invalidation.boundary` (`scenario/models.py:90-106`). 기하 lock: LONG `boundary < leg1.band.low` (`scenario/geometry.py:49-66`) | `scenarios.candidate_json` |
| `invalidation_judgment_price` | `ports.py:80` → `manage_execution.py:2330-2341` | LONG `boundary + noise_buffer` / SHORT `−`; entry↔boundary 사이 강제 (`ports.py:168-183`) | 매 tick 재유도 (birth `noise_buffer` 기반) |
| `invalidation_closed_confirmed` | `ports.py:86` → `manage_execution.py:2356-2360` | 무효화 TF 마지막 **닫힌봉** 종가 이탈 (`entry/invalidation.py:75-83`) | tick |
| `invalidation_decisive` | `ports.py:93` → `manage_execution.py:2365-2385` | `breach >= atr_mult × wilder_atr(14)`; `atr_mult` = 0.5(RANGE/TRANSITION) / 0.25(그 외) (`manage_execution.py:737-754`) | tick |
| `invalidation_held` | `ports.py:101` → `manage_execution.py:2395-2401` | 직전 닫힌봉도 경계 밖 = 2연속 이탈 (`entry/invalidation.py:130-169`) | tick |
| `liquidation_guard_price` (청산버퍼) | `ports.py:74` → `manage_execution.py:2315`·`2812-2851` | `liq = projected_liquidation_price(...)` (`risk/liquidation.py:12-55`), LONG `guard = liq + buffer×(entry − liq)`; `buffer = liquidation_buffer_fraction` **0.01** (`risk/models.py:46`) | tick(venue bracket mmr + durable leverage) |
| `current_stop` (실제 SL) | `ports.py:73` → `manage_execution.py:2314`·`2853-2871` | 활성 `STOP_MARKET` leg 중 가장 보호적인 값(LONG max / SHORT min) | `execution_order_facts.stop_price` (`infra/effect_store.py:840`) |
| `exit_policy` | `ports.py:110`; 타입 `scenario/models.py:175-202` | §1.3 | `scenarios.candidate_json` (`infra/scenario_store.py:211-235`) |
| `take_profit_1` | `ports.py:75` → `manage_execution.py:2421-2431` | `targets[0].band.reference`, gain-side 만. **`exit_policy` 있으면 `None` 로 억제** | durable `tp1_consumed` 마커 |
| `scenario_expiry` | `ports.py:108` → `manage_execution.py:2414` | `None if exit_policy is not None else candidate.expires_at` | `ScenarioCandidate.expires_at` (`scenario/models.py:313`, 설계상 `None` 허용) |
| `time_budget_deadline` | `ports.py:109` → `manage_execution.py:2437-2440` | `first_fill_at + max_holding_seconds`. **`exit_policy` 있으면 억제** | durable `first_fill_at` |
| `initial_quantity` (R/MFE 앵커) | `ports.py:107` → `manage_execution.py:2471` | 최초 진입 주문 수량 | `execution_order_facts.order_quantity` (`effect_store.py:844`) |
| `has_filled_add` | `ports.py:116` → `manage_execution.py:2444-2450` | `bool(filled_add_rung_ids(...))` | durable(파생) |
| `partial_episode_consumed` | `ports.py:124` → `manage_execution.py:2479` | `tp1_residual_floor is not None` | `shadow_account_positions.tp1_residual_floor` (`effect_store.py:873`) |
| `birth_regime` | `effect_store.py:534` → 소비 `manage_execution.py:1352` | 진입 주문의 `CellKey.regime` = `snapshot.market_conditions.primary_regime.value`, 스탬프 지점 `entry/watcher.py:262-267` | `execution_order_facts.regime` (`effect_store.py:836`) |
| `birth_strategy_id` / `birth_style` | `effect_store.py:538-539` | 동일 CellKey 축 | `execution_order_facts.strategy_id/style` (`:835`·`:837`) |
| `initial_risk_cash` (R 분모) | `effect_store.py:522` | `order.risk_cash` (`effect_store.py:5061`) | `execution_order_facts.initial_risk_cash` (`:845`) |

**B. tick 마다 그 포지션의 지형으로 재계산되는 값 (= 이미 "값이 변형되어" 관리되는 부분)**

| 값 | 위치 | 유도식 |
|---|---|---|
| `favorable_r` / `max_favorable_r` | `manage_execution.py:270-317`(호출 `:1954`)·`1940-1963` | `stop_distance = initial_risk_cash / initial_quantity`; `favorable_r = sign·(mark − avg_entry)/stop_distance`. **ADD 후에도 분모는 최초 진입 리스크에 pin**(`:287-293`) |
| 트레일 버퍼 | `manage/payoff.py:482-487` | `ATR(14) × trail_atr_buffer_mult(0.5) × _conviction_scale(delta) × runner_slack_mult`; `_conviction_scale = 0.6 + (delta+1)/2 × 0.8` (`payoff.py:386-391`) |
| runner slack tier | `manage/service.py:1657-1712` | 1.0 / 1.5 / **3.0**(proven runner + TREND + continuation intact). `EXHAUSTION_GIVEBACK` 이 1.0 으로 단락 |
| 노이즈 바닥 | `manage/payoff.py:535-560` | `max(mark × round_trip_cost × (1/0.33), ATR(14) × 0.5)` |
| barrier room | `manage/barrier_facts.py:252-276` | `room >= continuation_min_room_atr(1.0) × ATR(14)`; 미판정 구조 = fail-closed |
| 트레일 앵커 | `payoff.py:421-532` | LONG `max(최근 확정 스윙저점, 최근접 major VPVR 지지 .lo) − buffer`; major = `{VPVR_HVN, VPVR_POC}` (`payoff.py:57`). **ATR-only 폴백 없음** |
| net breakeven | `payoff.py:790-835` | LONG `entry·(1+f)/(1−f)`, `f = round_trip_cost()/2` (closed form) |
| `signal_exit_fraction` | `manage/signal_exit.py:277-369`(재계산 `service.py:1064-1088`) | `alive = min(1, health/hold_full_health)`; MR `desired = runner + (1−runner)·alive^γ`; MOM/CONT `desired = 1 − (1−runner)·(1−alive^γ)·price_confirm` |
| `tp1_scaleout_fraction` | `payoff.py:911-920` | conviction 변조, base 0.5, clamp [0.3, 0.7] |
| `add_quantity_cap` | `manage/adds.py:379-418`(호출 `service.py:1180`) | `q ≤ Q·(fav/0.5 − 1)·(1−1e−9)`; `fav < 0.5` → `None` |
| `add_favorability` | `adds.py:532-569` | conviction(1.0) · regime alignment(0.5) · macro bias(0.3) 의 present-only 가중평균; 전부 결측 → `None` → fail-closed |
| `conviction` | `manage_execution.py:1288-1295` | `build_group_evidence` → `synthesize_conviction`; §1.4 |
| `signal_health` | `service.py:657-668` | thesis_kind 별; §1.4 |

**판정: "값이 변형되어 관리"의 절반은 이미 구현되어 있다.** 단 그 변형은 **stateless per-tick
재계산**이고, **선언되지도 영속되지도 감사되지도 않는다**. 이것이 ②③이 메울 갭이다(§4.1).

### 1.3 `ExitPolicy` — 현존하는 유일한 "선언된 per-position 파라미터화"

정의 `scenario/models.py:175-202` — 4필드:

| 필드 | 줄 | 유도 |
|---|---|---|
| `thesis_kind` | `:187` | **무기 클래스 속성** (`scenario/materializer.py:148-150`). 3 MOM / 8 CONT / 7 MR (18무기, §부록 A) |
| `style` (`ExitStyle`) | `:188` | **탄생 맥락 유도** — `determine_exit_style(htf_trend_aligned, volatility_shock)` (`scenario/models.py:152-172`), 입력 조립 `materializer.py:162-166`. `SWING` iff `candidate.style ∈ {swing, day}` and not `VOL_SHOCK` |
| `runner_fraction` | `:189` | **무기 클래스 속성** — 0.35(MR 7종) / 0.5(MOM 3종) / 0.6(CONT 8종) |
| `structural_ceiling` | `:190` | `candidate.payoff.targets[0].band if targets else None` (`materializer.py:167-169`) |

**`determine_exit_style` 는 이 설계의 씨앗이다** — "탄생 시점 맥락으로 값을 정하고, 그 뒤에는 그
선언으로 단일 관리 경로를 파라미터화"라는 charter 의 패턴이 이미 1개 필드에 대해 구현되어 있다.
charter 는 이 패턴의 **일반화**이지 신설 아이디어가 아니다.

### 1.4 Outlook 의 재료 — 이미 계산되는 합성 스칼라 (신규 지표 발명 불필요)

| 부품 | 타입·위치 | 출력 |
|---|---|---|
| `signal_health` | `manage/signal_health.py:106-114` | `Optional[float]` ∈[0,1]; `None`=abstain. **구조체 아님 — 사유 코드·분해 없음**. MOM `clamp01(momentum)` (`:130-134`) / CONT `clamp01(structure_pos × (0.75 + 0.25·trend_ramp(momentum)))` (`:136-149`) / MR `clamp01((span−travelled)/span)` (`:151-175`) |
| `Conviction` | `manage/conviction.py:124-147` | `delta` ∈[−1,+1] · `n_groups` · `contributions: Mapping[str,float]` · `reason` ∈ {`no_evidence`,`weighted`} · `is_alive(θ=0)` |
| `ConvictionGroup` | `conviction.py:68-77` | 6군 MOMENTUM·STRUCTURE·VOLUME_FLOW·DERIVATIVES·LIQUIDITY·EVENT. **생산자는 4군만 발화**(`manage/evidence.py:544-584`; LIQUIDITY·EVENT 미배선 `evidence.py:13-16`) |
| freshness 반감기 | `conviction.py:164-183` | `w_eff = w · 0.5^(age/half_life)`; 결측군은 drop + 재정규화 |
| `LifecycleState` | `manage/lifecycle.py:42-49` | 7상태 SEED·PROOF·TREND_ALIVE·EXHAUSTION·EXIT_PENDING·CLOSED·UNKNOWN_RECONCILE |
| `PyramidStructureReads` | `manage/barrier_facts.py:193-241` | `continuation_break`·`barrier_room_ok`·`forward_barrier`·`forward_barrier_near_edge`·`barrier_room_unjudged`·`continuation_caution` |
| 발화 `Situation` 집합 | `manage/models.py:16-62` | 26개(21-lattice 하한 + MF6/S3b/S4/B4/MF7 확장) |

**갭:** 이 스칼라들 중 **어떤 것도 합성체로 영속되지 않는다.** 저널에 남는 것은 선출된
`ManageDecision` + `LifecycleTransition` 뿐(`manage_execution.py:1411-1423`).

### 1.5 전역 고정값인데 포지션별이어야 할 후보 (실측 상위 12)

각 항목: 현재 값 → 소비자 → "이 포지션의 무엇으로 인스턴스화해야 하나".

| # | 상수 | `file:line` | 값 | 소비자 | 인스턴스화 축 |
|---|---|---|---|---|---|
| 1 | `min_stop_atr_mult` | `payoff.py:210` | `0.5` | `payoff.py:559`(← `:608`·`:698`) | **다이얼조차 없음.** 생존 스톱 거리는 심볼 변동성 × 보유지평 속성. → `charter.noise_floor_atr_mult` (§4.2 F3) |
| 2 | `min_proven_r` | `payoff.py:234` | `0.5` | `payoff.py:637`·`service.py:1702`·`:1821` | 스톱 전진 허가선. `style_base_r` 는 이미 스타일별(scalp 0.005 / swing 0.01, `infra/config.py:172-174`)인데 proof 는 단일 → `charter.proof_r` |
| 3 | `_DEFAULT_GIVEBACK_CAP` | `lifecycle.py:55` | `0.5` | `lifecycle.py:226`·`:286`·`soft_facts.py:196`·`:291`·`adds.py:168`·`:202` | MR 페이드와 CONT 추세승차에 같은 반납 허용. `signal_exit` 은 이미 thesis 별 관용을 인정(`signal_exit.py:263-274`) → `charter.giveback_cap_r` |
| 4 | `trail_runner_slack` / `_strong` | `payoff.py:168`·`183` | `1.5` / `3.0` | `service.py:1711-1712` | tier **선택**은 이미 per-tick 인데 **배수**는 전역. scalp runner 는 chandelier ATR×3 방을 원하지 않음 → `charter.runner_slack_ladder` |
| 5 | `be_earn_r` | `soft_facts.py:113` | `1.0` | `soft_facts.py:276`(분류 `service.py:633`) | 기대값 전부가 1R 아래인 scalp 에 BE 를 1.0R 에 무장 = proof 의 2배. 코드가 "더 이른 BE"를 보류로 명시(`soft_facts.py:106-112`) → `charter.be_earn_r` |
| 6 | `min_bars_before_breakeven` | `payoff.py:184` | `3` | `payoff.py:883`(봉수 `manage_execution.py:2134-2151`) | **전역 M3 케이던스**(`manage_execution.py:845`·`:2147`)로 계산 → 스윙엔 9분 보호 지연, scalp 엔 수명의 1/3 → `charter.min_bars` (무효화 TF 기준) |
| 7 | `pyramid_max_adds` / `secondary_max_adds_per_position` | `adds.py:141`·`156` | `3` / `3` | `adds.py:459`·`secondary.py:453` | 스타일·국면·심볼 무관 동일 유닛 예산. 두 계열이 같은 숫자를 사용(근거 `adds.py:149-155`) → `charter.add_ladder` (§4.2 F5) |
| 8 | `giveback_floor_r` / `giveback_span_top_r` | `signal_exit.py:139`·`140` | `0.25` / `0.75` | `signal_exit.py:350-351` | 절대 R. 목표가 ~0.3R 인 페이드는 g1 에 영구 미도달, 추세 러너는 일상 흔들림에 뱅크 → `charter.giveback_confirm_span` (목표거리 정규화) |
| 9 | `partial_ceiling` / `min_exit_fraction` | `signal_exit.py:101`·`100` | `0.90` / `0.05` | `signal_exit.py:366-367` | "항상 러너를 남긴다"를 고정 비율로 표현하는데 `runner_fraction` 은 이미 per-weapon(0.35~0.6) → `charter` 가 `runner_fraction` 에서 유도 |
| 10 | `continuation_min_room_atr` | `barrier_facts.py:70` | `1.0` | `barrier_facts.py:276`(← `:328`, `service.py:807`) | M3 ATR 기준. 코드가 지평 불일치를 자인(`barrier_facts.py:316-330`) → `charter.min_room_atr` (thesis TF ATR) |
| 11 | 무효화 결정성 밴드 | `manage_execution.py:738-739` | `0.25` / `0.5` | `manage_execution.py:750-754` | 국면만 분기, 그 포지션의 무효화 TF 는 미반영 → `charter.decisive_atr_mult` |
| 12 | `DEFAULT_GROUP_WEIGHTS` | `conviction.py:95-102` | MOM 1.0·STRUCT 0.6·VOL 0.4·DERIV 0.4·LIQ 0.3·EVENT 0.3 | `conviction.py:196`·`:210`(합성 `manage_execution.py:1295`) | `synthesize_conviction` 은 **per-call `weights` 오버라이드를 이미 받는데 호출자가 아무도 안 넘긴다**(`manage_execution.py:1295`) → `charter.conviction_weights` (thesis_kind 별) |

준-후보: `_THESIS_ALIVE_HOLD_FLOOR_R = -1.0` (`manage/service.py:313`, 소비 `:985`) — 다이얼도 스타일
변종도 없는 맨 모듈 리터럴.

**다이얼 등록 현황 (`infra/config.py:91-219`):** `manage.*` 22키 등록(+`macro.hold_floor_r`·
`risk.min_add_fraction_of_open`). 위 12후보 중 등록된 것 = #4·#5·#6·#7·#8·#10·#11. **다이얼조차
없는 것** = #1·#2·#3·#9·#12 (+`min_proven_r`·`_DEFAULT_PROOF_R` 는 의도적 비노출 — 노출하면 상수가
갈라진다고 명시: `payoff.py:326-329`·`signal_exit.py:206-209`·`infra/config.py:258-264`).

### 1.6 tick 간 지속 상태 전수 — "그림"의 재료가 어디까지 있나

**A. DURABLE (재시작 생존)**

| 필드 | 테이블 · DDL | 쓰기 | 읽기 |
|---|---|---|---|
| `position_version` | `shadow_account_positions.position_version` `effect_store.py:870`(마이그레이션 `:1116-1120`) | `_record_shadow_fill` `+1` `:4506`·`:4684` | `ports.py:66`; 스톱 CAS `stops.py:57-83`; 06 stale 게이트 `risk/management.py:258-259` |
| **`peak_favorable_price`** (MFE 앵커) | `shadow_account_positions.peak_favorable_price` `:871`(마이그 `:1121-1125`) | `note_position_mark` 단조 `max/min` `:2712-2723` (매 tick `manage_execution.py:1239`) | `:2679-2681`·`manage_execution.py:1955-1962` |
| `tp1_consumed_at` | `:872`(마이그 `:1126-1130`); 마커맵 `_POSITION_MARKER_COLUMNS` `:278-281` | `PositionMarker` COALESCE first-write-wins `:2928`; 발행 `manage_execution.py:3914-3915` | `:2682`; TP1 억제 `manage_execution.py:2430-2431` |
| `tp1_residual_floor` | `:873`(마이그 `:1134-1138`); 숫자 마커 `_NUMERIC_MARKER_KINDS` `:283` | `manage_execution.py:3916-3920`, pin `:3753-3757` | `:2691-2693`; 캡 `:3753-3763`; `partial_episode_consumed` `:2479` |
| `first_fill_at` | 파생 `MIN(observed_at)` over `shadow_account_fills` (DDL `:875-893`, 쿼리 `:2613-2621`) | fills append | `_bars_held` `manage_execution.py:2144-2151`; 시간예산 `:2437-2440` |
| **`filled_add_rung_ids`** | **전용 컬럼 없음 — 파생 JOIN**: `execution_order_facts.planned_add_leg_id`(`:847`, 마이그 `:1034-1041`) × `effect_outbox.action='add'` × `cumulative_filled_quantity > 0` (`:3252-3279`) | `_ensure_order_facts:5069-5084` (fill 과 동일 트랜잭션) | `manage_execution.py:1316`·`:2447`·`secondary.py:426-453`·`adds.py:433` |
| `birth_regime`/`strategy_id`/`style` | `execution_order_facts.regime/strategy_id/style` `:835-837`(마이그 `:1042-1048`) | `_ensure_order_facts:5016-5018` | `:2583-2593`·`manage_execution.py:1352`·`_birth_cell_key:3666-3700` |
| `stop_price` (스톱 라쳇의 기억) | `execution_order_facts.stop_price` `:840` | 재무장 주문마다 `manage_execution.py:4314-4315`·`5293-5294` | 최보호 선택 `:2853-2871` |
| **lifecycle `prior`** | `manage_decisions.record_json` sparse key (DDL `infra/decision_journal.py:159-167`; sparse 집합 `manage/journal.py:503-516`) | `SqliteDecisionJournal.record` `:220-300` | `latest_record_for_position` `:323` ← `manage_execution.py:2007-2036` |
| pending-exit provenance | `effect_outbox`(`:794-806`, 마이그 `:951-961`·`:1053-1061`) + `execution_projections.status` | `claim` `:1792`·`record_execution*` | `read_pending_exit_effect` `:3014` → `_lifecycle_pending` `manage_execution.py:2038-2068` |
| `protection_version` | 파생(`execution_projections.protection_event_digests` `:817`) | `apply_protection_event` | `_protection_version` `manage_execution.py:2104-2109` |
| scenario leg runtime | `scenario_legs.runtime_json`+`revision` `scenario_store.py:567-574` | `apply_leg_event`/CAS `manage_execution.py:3625` | `read_leg` `:3588` |
| reverse proposal | `reverse_proposals`+`reverse_proposal_transitions` `infra/reverse_store.py:59-101` (PK `:84`) | `open_candidate` `:310`, CAS `:394-477` | `read_reverse_proposal` `:501`·`manage_execution.py:3353`·`:3426` |
| funding accrual | `shadow_funding_accrual`/`_settlements` `:915-928` (PK `(position_id, settlement_grid)`) | `accrue_position_funding` `:2735`(호출 `manage_execution.py:1251`) | 청산 fill `net_pnl` 에 fold |

**B. STATELESS — 매 tick 재계산 (그림의 갭)**

| 값 | 근거 |
|---|---|
| **signal-exit 라쳇 상태(peak health·rung)** | `manage/signal_exit.py:6-8`; `manage_execution.py:2260-2261` 원문 "No durable floor is persisted — the live `open_quantity` is the ratchet's memory" |
| **스톱 라쳇(no-retreat)** | `manage/stops.py:27-34`·`:52-83` — stateless clamp, 기억은 durable 스톱 가격 |
| 보호부채(protection debt) | SQL 집계, 저장 안 함 (`effect_store.py:547-598`·`:2627-2646`·`:3820-3823`) |
| lifecycle 상태 자체 | 매 tick reduce; `prior` 만 복원 (`lifecycle.py:275-326`) |
| `invalidation_*` 확인 3종 · `take_profit_1` · `scenario_expiry` · `time_budget_deadline` | 매 tick 시나리오 행에서 재유도 (`manage_execution.py:2356-2401`·`:2414`·`:2421-2440`) |
| ADD frame latch `(position_id, family) → frame_id` | **in-process dict**, 재시작 소멸 (`manage_execution.py:981-983`·`:998-1009`) |
| `_pyramid_retired` | in-process set (`manage_execution.py:984-986`) |
| recovery 상태 | `infra/recovery.py:46-117` — 이 모듈에 durable 상태 0 |

**C. 부재 확인 (§3-E 전수 후)**

- `sl_basis` — **V3 에 존재하지 않음.** `rg sl_basis 00_auto_trade` → 0건. V2 역사 문서와 검수 프롬프트
  텍스트에만 있다(`.claude/rules/review_stack.md:72`·`pipeline/prompts/quant_reviewer.md:42`). V3 등가물 =
  durable protective-leg `stop_price` + `PositionSnapshot.current_stop`.
- 포지션별 신호 도착 이력·카운터 — §5.2.
- 포지션별 관리 계획(charter) 테이블 — 부재. 아래 §1.7 이 그 자리를 대신하고 있는 것을 설명한다.

### 1.7 최근 감사 결과의 반영 (전제로 삼는 4가지 사실)

**(a) 관리 계획 좌표 3종이 현대 무기 전부에서 미발화** (`DESIGN_PROFIT_BREAKTHROUGH.md:847` 이월 3f).
실코드 확인 — `exit_policy` 가 선언되면 3좌표가 모두 억제된다:

```python
# app/manage_execution.py:2414
scenario_expiry = None if exit_policy is not None else candidate.expires_at
# app/manage_execution.py:2421-2431
if exit_policy is None and candidate.payoff.targets:
    ...  # take_profit_1
# app/manage_execution.py:2437-2440
if exit_policy is None and position.first_fill_at is not None:
    time_budget_deadline = position.first_fill_at + timedelta(seconds=candidate.payoff.max_holding_seconds)
```

억제 근거 원문 (`manage_execution.py:2406-2413`): 신호 기반 시나리오는 **SIGNAL DECAY 또는 하드
라인으로만** 죽어야 하고 시계로 죽으면 즉시 재진입되는 churn 이 난다(대표님 "글러거면 청산 왜한거임").
18무기 전부가 `thesis_kind` 를 선언하므로(§부록 A) **실운영 계획 좌표는 무효화 경계 + LADDER rung 뿐이다.**

> 이것은 결함이 아니라 S6 신호청산 재설계의 의도된 결과다. 단 **"관리가 계획을 참조하는 면적이
> 좁다"**는 사실은 이 설계의 직접 입력이다: charter 는 제거된 3좌표를 되살리는 것이 아니라,
> 그 자리에 **thesis-정합 좌표**(§4.2)를 놓는 것이다.

**(b) SECONDARY 무계획 — 실측 판정.** SECONDARY 신호는 **포지션을 열 수 없다**(ADD 만 가능). 따라서
"SECONDARY 로 열린 포지션"은 존재하지 않고, 결과 노출은 **부모 포지션의 계획·`exit_policy` 로 전부
지배된다.** 신선 secondary 시나리오의 자기 `exit_policy` 는 **한 번도 읽히지 않는다.**

- `secondary.py:91-93` 원문: "No I/O, no env, no order construction, no quantity: this module produces
  a relation, a `SituationFact`, a band, and a … `PlannedAddLeg` permission."
- ADD 의 물리 정체성 = **부모** 의 `scenario_id:leg_id:symbol:side` (`manage/intent.py:201-211`·`:435-455`);
  secondary rung id 는 `planned_add_leg_id` 부기로만 이동
- 프레임의 `exit_policy` 는 부모 `position.scenario_id` 에서 읽는다 (`manage_execution.py:2323` → `:2405`)
- **부작용:** 체결된 secondary ADD 가 `has_filled_add=True` 를 세워 **부모의 SIGNAL_DECAY 라쳇을 남은
  생애 전부 abstain** 시킨다 (`manage_execution.py:2444-2450`·`:2475`; `signal_exit.py:33-39`·`:408-409`).
  즉 secondary 추매 1회가 그 포지션의 신호기반 익절 기계를 영구히 끈다 — charter 가 add 를 계획으로
  선언하면 이 절벽을 "계획된 유닛 추가 후에도 라쳇은 blended base 로 계속"으로 바꿀 수 있다(§4.2 F5).

**(c) ADD 계열 캡의 현재 상태 — 관습해가 이미 적용됨(배치-14 `ccea0ece`, 4961 passed·codex S0=0).**
ADD-1 이 다이얼로 캡을 메웠다:
`manage.secondary_max_adds_per_position = 3` 등록(`infra/config.py:132-136`, 소비 `adds.py:156` →
`secondary.py:453`). 라이브 사고 = 07-26 원장에서 **DOGE 1포지션 15 ADD · ETH 2포지션 각 10 ADD, 전부
secondary**(`adds.py:142-155` 주석). 그 주석 자신이 관습해의 한계를 명시한다:

> "a second, looser number for the same physical thing would just be the old defect with a dial on it."

**(d) 라쳇 census (배포 후 실측).** `floor_no_improvement 275(48%) > below_proof 216(38%) > 생산자
no_improvement 84(15%)` (`DESIGN_PROFIT_BREAKTHROUGH.md:828-831`). 현행 1위 차단자는 증명 문턱이 아니라
**노이즈 바닥 클램프**다. 그리고 라쳇 실발화율 권위값 = **tighten 전용 0.32%**(`:823`).
⚠️ 바닥은 07-22 스톱압착 참사의 정당한 수정이므로 **노브 왕복 금지** — 이 설계는 바닥의 *값*을
낮추지 않고 *분모*를 그 포지션의 지형으로 바꾼다(§4.2 F3·§7.2).

### 1.8 결정적 실측 — R 은 이미 포지션-정규화 단위인가? (아니다, 대부분)

`risk/engine.py:252`:

```python
stop_fraction = max(policy_stop_fraction, invalidation_fraction)
```
`policy_stop_fraction = policy_risk_fraction / limits.target_notional_fraction` (`risk/engine.py:239`).

**라이브 실측: 120 진입 중 71% 는 정책바닥이 스톱**(`DESIGN_PROFIT_BREAKTHROUGH.md:790`).
즉 대다수 포지션의 R 은 **구조에서 유도된 거리가 아니라 가격의 고정 비율**이다.

이것이 이 설계의 수학적 근거다:

- "R 단위로 쓰면 이미 포지션별로 정규화된 것"이라는 반론은 **71% 코호트에서 성립하지 않는다** —
  R ≈ (고정 비율) × price 이므로 R-정규화는 사실상 price-정규화이고, **변동성·구조와 무관**하다.
- 따라서 그 포지션마다 실제로 다른 관측량은 **`ATR/price`(변동성)**, **`invalidation_fraction /
  stop_fraction`(실제 리스크 대비 구조 방)**, `thesis_kind`, `style`, `regime`+overlays, `conviction`,
  barrier room 이다. charter 의 인스턴스화는 이 축들로만 한다.
- ⚠️ **R-UNIT-1 반증 인용(반드시 존중):** "사망선을 R 분모로 통일"하는 수술은 07-27 에 구현자가
  라이브 durable store 실측으로 **반증했다** — 사이징 R = 관리 R = 학습 R 전부 `initial_risk_cash`
  단일 분모이고 이원화가 없으며, 무효화 사이징 전환은 07-21 참사(수수료 게이트 통과율 18.9%)를
  복원한다(`DESIGN_PROFIT_BREAKTHROUGH.md:784-798`). **이 설계는 R 분모를 건드리지 않는다.**
  charter 는 *분모를 바꾸는 것이 아니라, R 단위 문턱에 붙일 두 번째 정규화 인자(ATR·구조방)를
  탄생 시 계산해 박아두는 것*이다.

---

## 2. 진단 — 왜 지금 구조가 owner 비전에 미달하는가

네 문장으로 요약된다. 4번이 나머지 셋의 상위 원인이다.

1. **북은 있고 팀은 없다.** `ManageConfigs` 는 런타임당 1 인스턴스이고, 어떤 값도 "이 포지션의
   전용 도면"으로 **선언·영속·감사**되지 않는다(§1.1). 지금의 per-position 변형은 전부 tick 마다
   흔적 없이 재계산된다(§1.2 B) — 사후에 "이 포지션의 팀은 어떤 값으로 관리했나"를 물을 수 없다.
2. **그림이 없다.** 액션은 매 tick의 `Situation` 집합 → 우선순위 격자 → 1개 선출이다
   (`manage/priority.py:275-513`, resolver 자체는 완전 stateless — §부록 B). 전개 서사가 없으므로
   "지금 어느 단계이며 그림대로 가고 있나"를 판정할 주체가 없고, 모든 완화는 그 tick 의 conviction
   불리언 하나에 실린다(`service.py:961`).
3. **신호는 1건만 보고 흐름은 안 본다.** SAME 신호는 "가장 신선한 1건"만 소비되고, OPPOSITE 신호는
   청산·축소 판단에 **0% 기여**한다(§5). owner 의 "계속 발화된다?"는 정확히 그 갭을 지목한다.
4. **🦴 시발점과 판단이 분리되어 있지 않다 (상위 원인).** 안전 계층이 아닌데도 벨이 곧 액션인
   지점이 **6곳**이고 그중 4곳이 실현(축소·청산) 액션이다(전수 = §3.3). 그리고 5년 실측으로 검증된
   판단 입력(접근의 성격)이 코드에 **생산자로 존재하는데 관리층 소비자가 0**이다(§3.4). 1~3 은 이
   분리 부재의 세 가지 증상이다 — ②charter 는 문턱의 소유자를, ③outlook 은 판단의 주체를,
   ④signalflow 는 판단 입력 하나를 각각 세우는 일이다.

---

## 3. 아키텍처 — 4구성물과 그 경계

```text
     ┌─────────────────────── ① ManagementBook (기존 ManageConfigs · 런타임 1개) ────┐
     │  payoff · signal_exit · profit_barrier · soft · add · evidence · disqualifier │
     │  reversal · adverse_flow          (bootstrap.py:266-326 — 변경 없음)          │
     └──────────────────────────────────┬───────────────────────────────────────────┘
                                        │  탄생 1회: 북 × 그 포지션의 지형
                                        ▼
   ② PositionManagementCharter  (durable · immutable · 감사가능 · 진입 체결과 동일 트랜잭션)
     proof_r · giveback_cap_r · noise_floor_atr_mult · runner_slack_ladder · be_earn_r
     min_bars · add_ladder(유닛 수·간격·크기) · giveback_confirm_span · min_room_atr
     decisive_atr_mult · conviction_weights · early_exit_conditions · time_budget
                                        │
        ┌───────────────────────────────┴──────────────────────────────┐
        │                        매 tick                               │
        ▼                                                              ▼
   ③ PositionOutlook (durable · 갱신)  ◄──── ④ SignalFlow (durable 집계)
     stage · alignment · pressure               same/opposite 발화 흐름
        │                                       (지속성·빈도·최근성·무기 다양성)
        └──────────────┬───────────────────────────────┘
                       ▼
        기존 classifier → 26 Situation facts
                       ▼
        기존 PriorityResolver (P0/P1 불변 · P2~P5 는 outlook×charter 가 degree 결정)
                       ▼
        ManageDecision → 06 → 07  (단일 mutation 경로 불변)
```

### 3.1 불변식 (이 설계가 손대지 않는 것)

`08_manage/Goal.md:196-208` 의 10 불변식 전부 유지. 특히:

1. **실거래 차단 · kill authority · lookahead** — 3대 red line. charter/outlook/signalflow 는 전부
   read-only 판단 산출물이며 주문 capability 0.
2. **P0/P1 은 트리거 즉응이 옳은 계층** — `priority.py:194-221` 이 P0/P1 에 `conviction_action` 이
   존재할 수 없음을 import 시점에 강제한다. charter/outlook 은 P0/P1 에 **입력조차 되지 않는다**
   (타입으로 차단 — `synthesize` 계열에 하드팩트 멤버가 없는 것과 같은 패턴, `conviction.py:69-70`).
3. **mutation 단일 경로** — 리스크-증가 `(05|08)→06→07`, 리스크-감소 `08→07`. 신설 경로 0.
4. **04 소유 기하는 08 이 재유도하지 않는다** (`ports.py:9-14`). charter 는 04 가 낳는다(§4.3).

---

### 3.2 🦴 등뼈 원칙 — 2층 분리 (시발점 ≠ 판단)

> owner (2026-07-27): "**ATR 뿐만아니라 어디 선 닿으면 무조건 발화가 아니라 상황 판단을 해야해 ATR?
> 뭐 무슨무슨 선? 그건 다 그 판단의 시발점 느낌이야**"

이것이 이 설계 전체의 등뼈다. 4구성물은 이 원칙의 구현체일 뿐이다.

| 층 | 이름 | 무엇인가 | 산출 |
|---|---|---|---|
| **층 1** | **시발점(벨)** | ATR 문턱 · 레벨 터치 · 신호 발화 · 소진 징후 · 시간 경과 | **검토 개시 후보 제기.** 어떤 액션도 직접 유발하지 않는다 |
| **층 2** | **판단(전담팀)** | Outlook 종합 — 접근의 성격 · 추세 건재 · SignalFlow 방향 · 구조 여유(runway) · charter 대비 정합 | **액션 선택.** 같은 벨이 그림에 따라 다른 액션이 된다 |

**"같은 이벤트, 다른 액션"의 구체 예 (이 설계가 만들려는 것):**

| 벨 | 그림이 좋을 때 | 그림이 나쁠 때 |
|---|---|---|
| 저항선 터치 | 되돌림 대기 → 불타기(§4.2 F5 P2) | 부분 익절(P3) |
| 지지선 접근 | 홀드(질서 접근 → 유지 74%) | 조기청산(패닉 접근 → 붕괴 69%) |
| ATR 반납 문턱 | 트레일만 타이트(P4) | 부분 축소(P3) |
| 반대 신호 1건 | 기록만(§5.6) | 지속·다양 → 축소·스위칭 |

**검증된 선례 — "판단이 시발점을 이긴다"의 자체 실증**
(memory `project_support_bounce_study`, 5년 데이터 · scripts/support_bounce_study.py · Codex quant 검증
+ 결함 2건 교정 반영):

| 발견 | 수치 |
|---|---|
| 지지선 base rate | 유지 60% / 붕괴 38% / timeout 2% (pooled n=5,009) — 즉 **레벨 자체는 1.6:1 유지** |
| **붕괴 시그니처 = 패닉 접근** | RSI<30 + vol≥2× + 6h내 ≤−3% → **breakdown 69%** (n=264) |
| **반등 시그니처 = 질서 접근** | RSI≥45 + 정상 거래량 + 완만 → **bounce 74%** (n=652) |
| 추세는 거의 무관 | DOWNTREND 유지 58% vs UPTREND 64% (Δ~5pp) |
| 저항선 대칭 확인 | 거부 59.1% (n=5,189); 최악 = RSI≥70+vol2×+급등 → **돌파 82.0%** |
| **TF 의존성 (필수 제약)** | 같은 capitulation 셀: **1h/일 레벨 69%** · 15m ~35% · 5m ~31%(무변별) |

즉 **"레벨 터치"라는 벨만으로는 방향 정보가 사실상 없고(60/38), 접근의 성격이라는 판단이 그것을
69~82% 로 만든다.** owner 발화의 정량 근거다. ⚠️ caveat 원문 유지: 이벤트 시간중첩(인접 67.6% 24h내)
→ naive CI 과신 · unconditional 가격행동이지 실제 엔진 진입 아님 · 소n 셀 순위는 noise.

### 3.3 현행 관리 액션 재분류 — 어디가 1층 직결인가

기준: **"벨이 울린 tick 에 판단 없이 액션이 확정되는가."** `conviction_action` 대체가 없고 다인자
판정도 없으면 1층 직결이다.

**정당한 1층 직결 = 안전 계층뿐** (그림을 기다리면 안 되는 층):

| Situation | 액션 | 트리거 | `file:line` | 판정 |
|---|---|---|---|---|
| `LIQUIDATION_IMMINENT` | P0 `FULL_EXIT` | intra-bar mark vs 버퍼 가드 | `manage/classifier.py:63-71` | ✅ **정당** — 닫힌봉·결정성 필터를 의도적으로 거치지 않음(`ports.py:84-85`·`:91-92`) |
| `EXCHANGE_DEGRADED_WITH_POSITION` | P0 `PROTECT_OR_EXIT` | 가드가 `None` | `classifier.py:72-81` | ✅ 정당 |
| `PROTECTION_DEBT` | P0 `REARM_PROTECTION` | `open > protected` (tol 1e-12) | `classifier.py:125-141` | ✅ 정당 |
| `KILL_EXIT_REQUIRED` | P1 `FULL_EXIT` | kill authority | `classifier.py:83-84` | ✅ 정당 |

**이미 2층(부분/전부) — 유지 또는 강화 대상:**

| Situation | 현재 판단 인자 | `file:line` | 갭 |
|---|---|---|---|
| `STRUCTURAL_INVALIDATION` | 닫힌봉 확인 ∧ `decisive`(ATR 밴드) ∧ `held`(2연속) | `classifier.py:86-123`·`entry/invalidation.py:75-169` | **구조 판단만** — 접근의 성격·흐름 미반영 |
| `THESIS_DISQUALIFIER_FIRED` | hysteresis 0.5 · `min_dwell_bars` 3 | `manage/disqualifiers.py:109`·`:114` | 자체 축 내 판단만 |
| `SCENARIO_EXPIRED` / `TIME_BUDGET_EXHAUSTED` | `time_axis_hold_permitted`(수익 게이트 + macro/thesis-alive grant) | `service.py:974-996`·`priority.py:428-448` | (18무기에선 애초에 억제됨 — §1.7 a) |
| `EVENT_WINDOW_APPROACHING` · `REGIME_TRANSITION` | `conviction_permits_alternate` 로 `PARTIAL→TIGHTEN` 완화 | `priority.py:137-141`·`:150-154` | **불리언 1개**로 붕괴(§6.4) |
| `SIGNAL_DECAY` | health × proof 게이트 × price-peak 확인 램프 | `signal_exit.py:277-369`·`:403-429` | 신호 축 내 판단만 |
| `TREND_ALIVE` · `HEALTHY_PULLBACK` | 스톱 생산자 자체 abstain(4단 파이프) | `service.py:1715-1844` | (트레일은 monotone 이라 위해 작음) |
| **`TARGET_ZONE_REACHED` · `INVALIDATION_ZONE_APPROACHED`** | **P4 `HOLD` 관측 사실 — 액션 유발 0** | `manage/zone_facts.py:18-67` | ✅ **원칙이 이미 구현된 유일한 지점**(MF7, 2026-07-26) |
| `MACRO_FAVORABLE_HOLD` · `NO_MATERIAL_CHANGE` | P4 `HOLD` | `priority.py:187`·`:190` | ✅ |
| `PLANNED_LADDER_READY` · `PYRAMID_PROOF_READY` | proof·retrace·room·forward-barrier·역맥락 배제·favorability | `adds.py:604-756` | 다인자이나 **그림 없음**(§4.2 F5) |
| `SECONDARY_SIGNAL_SUPPORTS` | base `HOLD`, conviction 시 `ADD` | `priority.py:175-179` | **1건만 봄**(§5.1) |

**🔴 1층 직결이면서 안전 계층이 아닌 것 — 전부 이행 대상:**

| # | Situation | 액션 | 벨(트리거) | `file:line` | 왜 문제인가 | 이행 |
|---|---|---|---|---|---|---|
| 1 | `TP1_REACHED` | P3 `PARTIAL_EXIT` | **순수 가격 터치** | `manage_execution.py:2421-2431` → `priority.py:92` | 판단 0. owner 가 지목한 "어디 닿으면 딱"의 원형 | **라이브 영향 ~0**(18무기 전부 `exit_policy` 선언 → `take_profit_1` 억제). `exit_policy=None` 레거시 경로만 남음 → §8 S3 에서 zone-fact 로 강등 |
| 2 | `EXHAUSTION_GIVEBACK` | P3 `TIGHTEN_STOP` | `giveback > cap` R 문턱 | `soft_facts.py:291`·`priority.py:111-114` | 반납 문턱 도달 = 즉시 타이트닝. 접근의 성격·추세 건재 미반영. **`trail_runner_slack` 을 1.0 으로 단락**시키는 것이 이 fact 다(`service.py:1707-1712`) → 강추세 정상 눌림에서 러너를 조인다 | §8 S4 — charter `giveback_cap_r`(thesis 별) + outlook 조건부 tier |
| 3 | `BREAKEVEN_EARNED` | P3 `TIGHTEN_STOP` | `favorable_r ≥ be_earn_r(1.0)` ∧ `bars ≥ 3` | `soft_facts.py:276`·`priority.py:108-110` | R 문턱 도달 = 즉시 net-BE 무장. **평단↑ 결합 위험의 발화점**(§4.2 F5-①) | §8 S4 |
| 4 | `ADVERSE_LIQUIDITY_SHIFT` | P2 `PARTIAL_EXIT` | flow 3인자 중 2 (`adverse_min_factors=2`) | `flow_facts.py:104`·`:273`·`priority.py:77-80` | `conviction_action` **없음** → 완화 경로 0. 실현 액션인데 판단층 부재 | §8 S4 — conviction_action 추가(구조상 P2 는 허용됨, `priority.py:210-221` 은 P0/P1 만 금지) |
| 5 | `REVERSAL_EVIDENCE` | P2 `EXIT_ONLY` | 이질 카테고리 ≥3 합류 | `flow_facts.py:426-427`·`priority.py:89-91` | 합류는 다인자이나 `conviction_action` 없음. 라이브 발화 0회(`flow_facts.py:48`)라 현재 무해하나 §5.7 이 점화원을 붙이면 **즉시 위해로 전환** — latent coupling(§3-J) | §8 S7 과 동시 |
| 6 | `PROFIT_BARRIER_REJECTION` | P3 `PARTIAL_EXIT` | 배리어 관통 후 되돌림 종가 ∧ `min_favorable_r(0.3)` ∧ self-latch | `barrier_facts.py:120-175`·`priority.py:105-107` | **레벨 터치 판정의 정확한 사례** — 접근의 성격이 여기 있어야 한다(§3.4). 지금은 거절 사실만 보고 즉시 뱅크 | §8 S3 |

**요약 판정: 6건 중 실현(축소·청산) 액션이 4건**(1·4·5·6)이고 보호(타이트닝)가 2건(2·3)이다.
타이트닝은 no-retreat 로 monotone·유계라 위해가 작으므로 **이행 우선순위는 4·6 → 1 → 2·3 → 5**다
(5 는 §5.7 배선과 반드시 동시).

### 3.4 "접근의 성격" 배선 판정 — 생산자는 있고 08 소비자가 없다

**실측:**

| 항목 | 사실 | `file:line` |
|---|---|---|
| 생산자 | `classify_approach_character(series, side) -> Optional[ApproachCharacter]` — **순수 함수** | `strategy/pattern_primitives.py:684-730` (모델 `:639-680`) |
| 계보 | V2 `trade/observe/analysis/approach_character.py::classify_approach_character:50-140` 의 parity port. **연구 임계값 그대로** | `pattern_primitives.py:643-649` |
| 임계 | `_APPROACH_VOL_PANIC=2.0` · `_APPROACH_VOL_CALM=1.3` · `_APPROACH_SPEED_SHARP_PCT=3.0`(6봉) · `_APPROACH_RSI_OVERSOLD=30` · `_APPROACH_RSI_CALM_LO=45` · `_APPROACH_RSI_OVERBOUGHT=70` · `_APPROACH_RSI_CALM_HI=55` | `pattern_primitives.py:620-633` |
| 출력 | `rsi` · `vol_ratio` · `approach_speed_pct` · `approaching`∈{support,resistance} · `character`∈{panic,orderly,neutral} · `predicts`∈{break,hold,ambiguous} · `thesis_aligned` | `pattern_primitives.py:661-668` |
| 최소 표본 | 21봉 미만 → `None`(명시적 결측, 침묵 neutral 아님) | `pattern_primitives.py:694-696` |
| **소비자 전수** | **A6 진입 detector 1곳뿐** — `weapons/A6_breakdown_short_swing/detectors.py` | 전수 grep 확인 |
| **관리층 소비** | **0건** | 전수 grep 확인 |

**→ §3-O① 클래스 그대로다: 검증된 판단 입력의 생산자가 있는데 그것을 소비해야 할 표면(08 판단층)이
배선되지 않았다.** support bounce 연구가 5년 데이터로 "레벨 터치의 결정 변수"라고 확정한 organ 이,
진입 무기 1개에서만 쓰이고 관리에서는 쓰이지 않는다.

**배선 계층 판정: 08 내부에서 순수 호출한다. 앱 조립·frame 필드 추가 불필요.**

근거 — `run_manage_tick` 이 이미 필요한 전부를 받는다:

| 필요 입력 | 이미 전달됨 | `file:line` |
|---|---|---|
| 캔들 시리즈 | `candles: Sequence[CandleBar]` (manage 케이던스, 기본 M3) | `service.py:535`; 주입 `manage_execution.py:1336` |
| **HTF 캔들 시리즈** | `htf_candles: Sequence[CandleBar]` — **`Timeframe.H1`** | `service.py:554`; 주입 `manage_execution.py:1370`, TF 기본값 `:846` |
| `side` | `frame.position.side` | `ports.py:68` |
| 닫힌봉 보증 | `_validate_closed_bars` 가 `candles` 와 `htf_candles` **양쪽** 검증 | `service.py:486-500`·`:604-617` |
| I/O 계약 | 순수 함수 호출은 I/O 아님 — `ports.py:16-19` 위반 없음 | — |

**🔴 TF 판정 (연구가 강제하는 제약): `htf_candles`(H1)를 먹인다. `candles`(M3)를 먹이면 안 된다.**
support bounce 연구의 TF 재연구가 명시적으로 측정했다 — 같은 capitulation 셀의 breakdown 변별력이
**1h/일 레벨 69% · 15m ~35% · 5m ~31%(거의 무변별)**. 이유도 기록되어 있다: 일/주 major 레벨은 널리
관찰돼 capitulation 붕괴가 진짜 regime event 지만, intraday swing-low 는 노이즈라 평균회귀(~70% 반등)
뿐이다. **M3 로 호출하면 organ 은 실행되지만 정보는 0이고, 그것이 판단을 오염시킨다**(가짜 확신).
따라서 배선은 `classify_approach_character(htf_candles, position.side)` 단일 형태로 lock 하고,
`htf_candles` 가 21봉 미만이면 `None` → Outlook 의 해당 축 결측(§6.2 present-only drop).

또한 **A6 는 15m 으로 호출한다**(`bars_15m`) — 연구가 15m 을 약변별(~35%)로 측정했으므로 이것은
**별개의 잠재 결함(S2, latent)** 이다. 이 문서의 범위가 아니므로 §9 에 관측 항목으로만 등재하고,
"진입 detector 의 TF 선택이 연구 근거와 어긋난다"는 사실을 침묵하지 않는다(§3-J).

---

## 4. ② PositionManagementCharter — 전담팀 도면

### 4.1 무엇이 charter 이고 무엇이 아닌가 (경계 먼저)

**charter 는 "전역 상수를 포지션별 dict 로 바꾼 것"이 아니다.** 그것은 §7.3 이 기각하는 관습해다.
charter 의 정의는 하나다:

> **북의 각 문턱을, 그 포지션의 탄생 지형으로 나눈(정규화한) 결과를 탄생 시 1회 계산해 durable 로
> 박아두고, 그 값으로 관리 전 생애를 파라미터화한다.** 자유도는 늘지 않는다 — 문턱의 *단위*가
> 바뀔 뿐이다(§7.1).

**⭐ 이 판정의 이론적 근거 (문헌 조사 최상급 결과 — 부록 D-5):**
**Lipton & López de Prado (2020), "A closed-form solution for optimal mean-reverting trading
strategies," arXiv:2003.10502** 이 유한만기 OU 과정의 최적 익절/손절 회랑 `{π̲, π̄, T}` 를 heat
potentials 로 닫힌 형식으로 푼다 — AFML ch.13 p.192 가 열어둔 문제의 해석해다. 저자들의 동기 문장이
이 설계의 명제와 동일하다:

> Rather than deriving an 'all-weather' execution algorithm, which supposedly works under every market
> regime, traders can use our analytical solution for deploying the algorithm that **maximizes the SR
> under the prevailing market regime**.

그리고 결과는 프레임워크가 아니라 **방향**을 준다 (§7·Conclusions 원문):

> in the case when the original mispricing is **strong** (θ = 1) it is **not optimal to stop the trade
> early**. When the mispricing is **weaker** (θ = 0.5) or there is no mispricing in the first place
> (θ = 0) it is not optimal to stop losses, but it **might be beneficial to take profits**.

**강한 논지 → 만기까지 홀드·넓은/무 배리어. 약한 논지 → 조기 익절.** 즉 **청산 공격성은 진입 논지의
추정 강도에 조건해야 한다** — charter 가 `thesis_kind` × `conviction δ₀` 로 문턱을 인스턴스화하는 것이
정확히 이것이다. 그리고 저자들의 스케일링이 정규화 논증을 수식으로 보여준다: `t = κ't'`,
`x = √κ'/σ' · x'` — **배리어가 평균회귀 속도와 변동성 단위에서 무차원**이다.
⚠️ 저자들의 자기 caveat: *"one needs to use a highly reliable estimation of the O-U parameters."*
우리는 OU 파라미터를 추정하지 않으므로 이 논문을 **방향의 근거로만** 쓰고 수치를 옮기지 않는다.

**§3.2 등뼈와의 관계:** charter 는 **양쪽의 계약서**다 — 층 1 의 벨을 *어느 문턱에서 울릴지*(그
포지션의 지형으로 정규화된 값)와 층 2 가 *무엇을 보고 판단할지*(조건·가중·우선순위)를 함께 선언한다.
따라서 이 절의 모든 조건은 **`벨(트리거)` + `판단 조건` 쌍으로 표기**한다 — 단일 문턱만 적힌 항목은
1층 직결이라는 뜻이므로 그 자체가 결함 표기다.

포함하지 않는 것(명시적 제외):
- **하드 안전선** — `invalidation_price` · `liquidation_guard_price` · kill · resting SL. 이들은 04/06
  소유이고 charter 는 읽지도 쓰지도 않는다. (via-negativa 렌즈의 영구 제외 대상 — PRINCIPLES §7-3)
- **수량·레버리지** — 06 전속. charter 의 add ladder 는 **유닛 수·점화 조건·상대 크기 비율**만 선언하고
  절대 수량은 06 이 min-combine 으로 결정한다(`ADD_PARTIAL` 은 수량 없는 intent — `Goal.md:123`).
- **R 분모** — §1.8 R-UNIT-1 반증 존중. `initial_risk_cash` 단일 분모 불변.

### 4.2 charter 필드와 인스턴스화 공식

**공통 탄생 관측량** (전부 진입 체결 시점에 이미 가용 — `entry/watcher.py:244-270` 이 `snapshot` 을
들고 있고 `entry/watcher.py:262-267` 이 이미 `market_conditions` 를 스탬프한다):

| 기호 | 정의 | 산출 |
|---|---|---|
| `E` | 진입 참조가 | `execution_order_facts` / `average_entry_price` |
| `S` | 실제 스톱 거리 = `initial_risk_cash / initial_quantity` | `manage_execution.py:270-317` 와 동일식 |
| `A_t` | thesis TF ATR(14) | `observe/indicators.py:80` `wilder_atr(series, 14)` |
| `V = A_t / E` | 변동성 비율 | 파생 |
| `κ = S / A_t` | **스톱이 몇 ATR 인가** (핵심 정규화 인자) | 파생 |
| `D_inv` | 무효화 경계까지 거리 `|E − boundary|` | `candidate.invalidation.boundary` |
| `ρ = D_inv / S` | **구조 방 / 실제 리스크** (>1 = 스톱이 구조보다 안쪽 = §1.8 의 71% 코호트) | 파생 |
| `C` | 왕복 비용 비율 | `app/fees.resolve_round_trip_cost_fraction` |
| `φ = C·E / S` | **R 당 비용** (= 06 의 `entry_cost_r` 와 동일 양) | `risk/engine.py:273` |
| `K` | `thesis_kind` · `style` · `birth_regime` · `overlays` | 기존 birth facts |
| `δ₀` | 탄생 conviction delta | `synthesize_conviction` (진입 시점) |

`κ`·`ρ`·`φ` 가 이 설계의 신규 정규화 인자다. 셋 다 **관측 파생량이며 새 자유도가 아니다**(§7.1).

---

**F1. `proof_r` — 무엇이 "증명됐다"인가**

```
charter.proof_r = clamp( book.min_proven_r × g(κ) , [0.25, 1.0] )
   g(κ) = clamp( κ_ref / κ , [0.6, 1.6] ) ,  κ_ref = 2.0
```

- 계보: `book.min_proven_r = _DEFAULT_PROOF_R = 0.5` — "V2 ats-validated calibration"
  (`lifecycle.py:52-53`). **값을 바꾸지 않는다**; `κ_ref` 에서만 스케일한다.
- `κ_ref = 2.0` 의 근거: Turtle 원전의 초기 스톱이 **2N**(N=ATR)이고 유닛은 +0.5N 마다 들어간다
  (`adds.py:126-130` 이 이미 이 계보를 인용: "1R = 2N, so the units go on at +0.25R / +0.5R / +0.75R").
  즉 0.5R = 1N 은 "1 ATR 만큼 유리하게 갔다"와 등가일 때만 성립하는데, 정책바닥 스톱(κ≈0.3~0.8, §1.8)
  포지션에서는 0.5R 이 0.15~0.4 ATR 밖에 안 된다 — **노이즈**를 증명으로 오인한다. `g(κ)` 가 그 착시를
  제거한다.
- 방향 검증: κ 가 작을수록(스톱이 타이트) `g>1` → proof 문턱이 **올라간다**(더 많이 가야 증명).
  κ 가 클수록 `g<1` → 문턱이 내려간다. 부호가 직관과 일치.
- clamp 하한 0.25 = `giveback_floor_r`(`signal_exit.py:139`)와 같은 값에 붙여 "증명 문턱이 반납 확인
  문턱보다 낮아질 수 없다"를 보존. 상한 1.0 = `be_earn_r` 기본값(`soft_facts.py:113`).
- **소비 재배선 전수**: `payoff.py:637`(스톱 전진) · `service.py:1702`·`:1821`(slack tier) ·
  `signal_exit.py:403-407`(라쳇 proof) · `adds.py:740`(pyramid) · `adds.py:413-415`(쿠션 캡) ·
  `lifecycle.py:225`·`:285`(payoff 분류) · `soft_facts.py:196`. **8 소비자 전부** — 하나라도
  남으면 상수가 갈라진다(§3-O①).

**F2. `giveback_cap_r` — 러너가 반납해도 되는 양**

```
charter.giveback_cap_r = book._DEFAULT_GIVEBACK_CAP × h(thesis_kind) × g(κ)
   h(MEAN_REVERSION) = 0.6 ,  h(MOMENTUM) = 1.0 ,  h(CONTINUATION) = 1.4
```

- 계보: `h` 의 순서·크기는 **이미 코드에 존재하는 관용 서열의 재사용**이다 —
  `hold_full_health`: MR 0.25 < CONT 0.45 < MOM 0.6 (`signal_exit.py:110`·`115`·`124`). 단 그 서열은
  *health 밴드*에만 적용되고 *giveback cap* 에는 적용되지 않아 이원화 상태다. `h` 는 그 이원화를 없앤다.
  ⚠️ 방향 주의: health 밴드는 MR 이 가장 **낮고**(목적지 근처까지 홀드), giveback 관용은 MR 이 가장
  **작아야** 한다(페이드는 반납 = 논지 실패). 두 축의 부호가 반대이므로 `h` 를 health 밴드에서 직접
  베끼면 안 된다 — 위 값은 "MR 은 엄격, CONT 는 관용"이라는 **thesis 의미**에서 유도했다.
- 미검증 표기: `0.6/1.0/1.4` 는 **forward-reweight prior**(09 IC 대상)이며 실측 근거 없음. 순서만
  원칙적이다(`signal_exit.py:95-97` 과 동일한 정직 규약).
- 소비 재배선: `lifecycle.py:226`·`:286` · `soft_facts.py:196`·`:291` · `adds.py:168`·`:202`
  (`effective_retrace_max_r` = `min(declared, cap)` 이므로 pyramid 재추매 대역도 함께 움직인다 —
  의도된 결합, `adds.py:161-168`).
- **⭐ 문헌이 제시하는 더 나은 형태 — 이익 마일스톤 라쳇(LeBeau 1999, Traders Club Bulletin #35, 저자
  1차 문서):** 초기 **3 ATR** → 1차 이익 수준 도달 후 **1.5 ATR** → 2차 후 **1.0 ATR** → 매우 수익성
  높은 트레이드에선 *"as close as half an ATR"*. 즉 giveback 관용은 **thesis_kind 별 상수 하나가 아니라
  달성 이익의 단조 함수**여야 한다. charter 는 이것을 스칼라 대신 **사다리**로 선언한다:
  ```
  charter.giveback_ladder = ((peak_r ≥ 1·proof_r) → cap × 1.0,
                             (peak_r ≥ 2·proof_r) → cap × 0.6,
                             (peak_r ≥ 4·proof_r) → cap × 0.33)
  ```
  현행 코드에도 그 씨앗이 있다 — `trail_runner_slack` 3-tier(1.0/1.5/3.0)가 lifecycle+regime 으로
  선택된다(`service.py:1657-1712`). **차이: 현행 tier 는 상태(TREND/proven)로 고르고 LeBeau 는 달성
  이익(마일스톤)으로 고른다.** 두 축은 직교하며 charter 는 **둘을 곱한다**(tier × ladder). ⚠️ LeBeau
  문서에 **성과 통계가 0건**이므로(부록 D-1) 이 사다리는 구조 형태만 채용하고 배수는 09 IC prior 다.
- **⭐ 그리고 max-of-two-ATRs 가드(같은 1차 문서):** *"calculate a short average and a longer average
  (maybe **four bars and twenty bars**) and use the average that produces the **widest** stop."*
  이것은 §4.2 F3 이 다루는 3m 격자·수수료 바닥 문제에 **직접 적용 가능한 노이즈-붕괴 방지 장치**다 —
  단기 ATR 이 압착될 때 장기 ATR 이 바닥을 지킨다. charter 의 `A_t` 를 단일 ATR(14) 대신
  `max(ATR(4), ATR(20))` 으로 정의하는 것을 S1 census 에서 두 값 모두 기록해 판정한다(값 변경 아님 —
  계측 먼저).

**F3. `noise_floor_atr_mult` / 노이즈 바닥의 분모 (라쳇 1위 차단자 — §1.7 d)**

현행 (`payoff.py:535-560`):
```
floor = max( mark × round_trip_cost × (1/0.33) ,  ATR(14) × 0.5 )
```
바닥 자체는 **이미 그 포지션의 mark·ATR 로 계산**된다. 결함은 바닥의 값이 아니라 **바닥이 R 의 몇
%를 먹는지가 포지션마다 극단적으로 다른데 아무도 그것을 모른다**는 것이다:

```
charter.floor_r = floor / S = max( φ × (1/0.33) , 0.5/κ )
```

- 정책바닥 포지션(κ≈0.4, φ≈0.1) → `floor_r ≈ max(0.30, 1.25) = 1.25R` — **바닥이 R 보다 넓다.**
  스톱을 1.25R 안쪽으로 전진시키는 것이 구조적으로 불가능하므로 `floor_no_improvement` 가
  48% 나오는 것은 당연하다(§1.7 d 의 census 를 이 식이 설명한다 — **가설, 미측정**).
- 구조 스톱 포지션(κ≈2.5, φ≈0.04) → `floor_r ≈ max(0.12, 0.20) = 0.20R` — 정상 작동.
- **설계 판정: 바닥 값을 낮추지 않는다**(07-22 스톱압착 참사의 정당한 수정 — 노브 왕복 금지). 대신
  charter 가 `floor_r` 를 탄생 시 계산해 **박고, 그것을 두 곳에 쓴다**:
  1. `charter.proof_r` 의 **추가 하한**: `proof_r ≥ floor_r + charter.giveback_floor_r`.
     `floor_r` 가 R 보다 넓은 포지션은 "스톱 전진으로 보호"가 물리적으로 불가하므로, 그 포지션의
     러너 관리는 **트레일이 아니라 부분익절(P3 ratchet)로만** 한다 — outlook 의 `trail_available=False`.
  2. **진입 게이트 관측 신호**(집행 아님): `floor_r > 1.0` 인 셋업은 "스톱 전진 기제가 원천적으로
     안 켜지는 진입"이라는 사실을 durable 로 남긴다. 이 값의 분포를 보고 나서야 06 이 그것을
     거부해야 하는지 판정할 수 있다(§8 슬라이스 S1 = 계측만).
- ⚠️ 이 항목이 이 설계에서 **포획률에 가장 직접 기여할 후보**다. 단 효과는 **미측정**이며,
  §1.7 d 의 census 는 "바닥이 1위 차단자"라는 *빈도*만 말하고 이 인과를 증명하지 않는다.

**F4. `be_earn_r` / `min_bars` — 손실 고정 시점**

```
charter.be_earn_r = clamp( book.be_earn_r × g(κ) , [charter.proof_r × 1.5 , 2.0] )
charter.min_bars  = max( 2 , ceil( book.min_bars_before_breakeven × timeframe_seconds(thesis_tf)
                                    / timeframe_seconds(manage_tf) ) )
```

- `be_earn_r` 하한이 `proof_r × 1.5` 인 이유: 현행 코드가 이미 `be_earn_r > _PROOF_R` 를 floor-lock
  한다(`soft_facts.py:135-139`). charter 는 그 lock 을 **비율로** 승격한다(0.5→1.0 = 2배였으니
  1.5배는 완화가 아니라 보수적 유지).
- `min_bars` 는 현재 **전역 M3 케이던스**로 센다(`manage_execution.py:845`·`:2147`). 스윙 무기의 3봉 =
  9분(무의미), scalp 의 3봉 = 수명의 1/3(과대). thesis TF 로 환산하면 "3봉"의 *의미*가 균일해진다.
  이것은 값 변경이 아니라 **단위 정정**이다.
- **⭐ 근거 (문헌 1차 확인 + 자체 유도 — 부록 D-2):** López de Prado 의 triple-barrier 는 수평 배리어를
  변동성으로 스케일하고(`upper = p·(1 + pt·σ)`, σ = **EWM std of daily returns, span=100** — snippet 3.1,
  ATR 이 아니다) **수직(시간) 배리어는 변동성으로 스케일하지 않는다**(snippet 3.4 `numDays` = 고정 봉수).
  그것이 누락이 아닌 이유를 자체 유도로 확인했다: **무편류 확산에서 ±k·σ 배리어의 최초 도달 기대시간은
  `E[τ] = k² 봉`이고 σ 에 무관하다**(시뮬레이션 검증: k=3 에서 σ=0.005/0.02/0.05 각각 13.39/13.16/13.34;
  서브스테핑으로 k²=9 로 수렴). 즉 **가격 문턱을 ATR 단위로 두면 기대 보유시간이 이미 변동성-정규화된다.**
  ⇒ **시간 문턱은 봉 수로 표현하고 ATR 을 곱하지 않는다.** 우리 결함은 정확히 그 반대였다 —
  가격 문턱은 R/ATR 단위인데 시간 문턱은 **전역 M3 케이던스**(`manage_execution.py:845`·`:2147`)라
  두 시계가 불일치했다. `min_bars` 를 thesis TF 봉으로 환산하는 것이 그 정정이다. (이 유도는 문헌에
  문장으로 없다 — de Prado 본인은 시간 정규화의 답을 **시계 시간을 활동 시간으로 대체**하는 것으로
  제시한다: AFML ch.2.3 information-driven bars, dollar bars 가 *"the most stable of the 4 types"*.
  활동 봉 전환은 이 설계의 범위 밖 — §9 등재.)

**F5. `add_ladder` — 물타기·불타기의 계획 (owner "미리 계획" 지시의 종단형 · 이월 3e)**

현재: pyramid 는 `pyramid_max_adds=3`, secondary 는 `secondary_max_adds_per_position=3`, 크기는
**계획 없이 06 min-combine 잔여 예산이 결정**하고, 최소 유닛만 `min_add_fraction_of_open=0.25`
(`risk/models.py:127`)로 방어한다. LADDER 계열만 04 가 `LegSpec(role=LegRole.ADD)` 로 사전 선언한다
(`scenario/models.py:45-48`; 생산 `scenario/geometry_primitives/ladder.py:297-323`).

```
charter.add_ladder = (
    units:        n = charter_units(thesis_kind, regime),           # CONT/TREND 3 · MOM 2 · MR 1 · RANGE −1
    spacing:      0.5 × A_t  (Turtle 원전 +0.5N)  →  R 단위 0.5/κ,
    size_ratio:   (1.0, 0.5, 0.25) 의 앞 n개 — anti-martingale,
    ignition:     favorable_r ≥ charter.proof_r  AND  outlook.stage ∈ {PROOF, TREND_ALIVE},
    family_budget: n 은 pyramid+secondary **합산** 예산 (계열별 별도 3+3 폐지)
)
```

- **핵심 판정 1 — 계열 통합 예산.** 현행은 pyramid 3 + secondary 3 = 최대 6 유닛이 한 포지션에 들어갈
  수 있고, 두 계열이 같은 물리량("한 포지션에 더한 유닛")을 세면서 별도 카운터를 쓴다
  (`adds.py:142-155` 가 그 부조리를 자인). charter 는 **하나의 유닛 예산**을 선언하고 두 계열이 그것을
  공유한다. ⚠️ **배치-14 의 ADD-2 와 혼동하지 말 것** — 그 ADD-2 가 한 일은 (i) 프레임 래치를
  `(position_id, family)` 로 일반화(연사 차단) (ii) secondary 에 품질 게이트(확인봉·pullback존) 편입
  (iii) `target_near_edge` 배선으로 06 수수료 실익 게이트 활성화 였고, **유닛 예산 자체는 여전히
  계열별 별도 3+3 다이얼**이다(`adds.py:141`·`:156`). charter 의 통합 예산은 배치-14 **위에 얹는
  다음 단계**이지 그것의 재서술이 아니다.
- **핵심 판정 2 — 간격을 ATR 로.** Turtle 원전은 +0.5**N**(ATR) 마다 유닛을 넣는다. 현행
  `pyramid_retrace_min_r/max_r`(0.2/0.5 R, `adds.py:167-168`)은 **R 단위**여서 §1.8 의 71% 코호트에서
  0.2R = 0.08 ATR = 노이즈다. `0.5 × A_t` 는 원전 복원이며 새 숫자가 아니다.
  **1차 출처 확인(부록 D-6):** *"added to those positions at **½ N intervals** following their initial
  entry. This ½ N interval was based on the **actual fill price of the previous order**"* — 즉 간격은
  진입가가 아니라 **직전 체결가** 기준 누적이므로 유닛 k 는 진입 위 `(k−1)·0.5N` 에 놓인다. `N` =
  **20일 EMA of True Range**, `Unit` 은 `1N = 자본 1%` 가 되도록 산정. ⚠️ 원전은 **N 을 주간 1회만
  갱신**했다(*"a Unit size sheet on Monday of each week"*) — 변동성 확장기에 유닛이 stale-large 해진다.
  **크립토로 이식할 때는 N 을 봉마다 재계산한다**(charter 는 탄생 시 고정이므로 이 문제를 애초에
  갖지 않는다 — 유닛 크기가 탄생 지형에 고정된다).
  🔴 **그리고 원전의 총리스크는 2%가 아니라 ~5%다.** 문서 자체 표에서 유닛별 스톱 거리
  0.5N+1.0N+1.5N+2.0N = **5.0N ≈ 자본 5%**(roll-up 반영). 2% 는 *Whipsaw* 변형(각 유닛 자기 진입가
  −0.5N, 4×0.5N = 2.0N)만의 성질이다. 유통되는 "최악 8%" 는 roll-up 을 무시한 **오류**다.
  ⇒ **charter 의 유닛 예산은 "총 리스크 몇 R" 로 명시 선언해야 한다** — 유닛 수만 세면 리스크가
  2.5배로 조용히 커진다. `charter.add_total_risk_r = n × 0.5`(Turtle roll-up 등가) 를 함께 박고,
  06 의 blended-R 예산(`sizing.py:154`·`:223`)이 그것을 집행하는지 S5 에서 대조한다.
- **핵심 판정 2-b — 유닛 크기는 시간에 따라 줄어야 한다 (Kelly 정식화).**
  Hsieh · Barmish · Gubner (2020), *IEEE Control Systems Letters*, DOI 10.1109/LCSYS.2020.3004029
  (arXiv:2003.02743) 이 시간 상관이 있는 베팅으로 Kelly 를 확장한다: `K_n = 2·{E(H_n(X))/n} − 1`,
  i.i.d. 이면 고전 `K* = 2p−1` 로 정확히 붕괴. 워크드 예(ω₀=0.55, ω₁=0.20, 승리 직후 조건):
  `K* ≈ 0.167` 인데 `n=1` 에서 **0.50 — 승리 직후 약 3배**, 그 뒤 `1/n` 으로 `K*` 로 감쇠.
  **함의 3개:** ① 불타기는 **그 봉 지평에서 `ω₁ > 0` 인 만큼만** Kelly-최적이다 — `ω₁ ≈ 0` 이면
  성장률 정당화 없는 순수 분산 추가 ② **추가 크기는 확증 직후가 가장 크고 보유시간이 길어지면
  줄어야 한다**(1/n 감쇠) ③ Turtle 의 균등 ½N 사다리 + 하드 4유닛 캡은 그 감쇠를 **캡이 대신하는
  거친 근사**다. ⇒ charter 의 `size_ratio = (1.0, 0.5, 0.25)` 는 이 감쇠의 이산 근사이며 방향이
  문헌과 일치한다(우연이 아니라 근거 있는 형태). ⚠️ `ω₁` 은 **우리 봉 지평에서 미실측** — §8 S1
  census 에 `lag-1 승/패 전이율` 을 추가해 측정 가능하게 만든다(측정 없이 불타기의 Kelly 정당성을
  주장하지 않는다).
- **핵심 판정 3 — MR 은 불타기 없음.** 이미 코드가 그렇게 동작한다
  (`manage_execution.py:3012`: MOM/CONT 만 pyramid permission). charter 는 그것을 **선언으로 승격**해
  secondary 계열에도 같은 규율을 적용한다(현재 secondary 는 thesis_kind 무관하게 추매 가능 — 갭).
- **핵심 판정 4 — 물타기(add-to-loser)는 계획된 LADDER rung 만.** 기존 계약 유지
  (`Goal.md:123-124` "손실 만회를 위한 unplanned averaging 은 영구 금지"). charter 는 04 가 낳은
  `LegSpec(role=ADD)` 을 그대로 ladder 의 첫 rung 으로 흡수하고, **셋업 재판정 게이트**(2차 도달 시점에
  셋업이 살아있나 — memory `feedback_scale_in_conditional_not_martingale`)를 charter 의 ignition 조건에
  명시한다. 즉 물타기는 "계획 + 재판정" 둘 다 만족할 때만.
- **부작용 해소:** §1.7 b 의 절벽(secondary ADD 1회 → SIGNAL_DECAY 영구 abstain)을 charter 가 없앤다 —
  **계획된 유닛**의 체결은 예상된 사건이므로 라쳇을 끄는 대신 라쳇의 base 를 blended 로 갱신한다.
  이것은 `has_filled_add` 의 의미를 "예상 밖 증량"으로 좁히는 것이고, 계획 외 ADD 는 여전히 라쳇을 끈다.
  ⚠️ 이 변경은 `signal_exit.py:408-413`(quant REFUTE C 로 들어온 가드)을 건드리므로 **2렌즈 + 모델독립
  검수 필수**이고, 슬라이스를 독립시킨다(§8 S5).

---

#### F5-A. 불타기 상황표 — owner 열거의 구조화 (벨 + 판단 조건 쌍)

> owner (§0.3): "롱 쳤는데 지지선 매물대 바로 위에서 롱쳐서 그다음 저항선이 높게 있다던가 그럴땐 뭐
> 그냥 불타기? ok야 추세 초입에 불타서 수익 극대화하는거니가 … 저항선 닿아서 잠깐 꺾였다. 근데 추세가
> 좋다? 그럴때 불타기 … 저항선 돌파했다가 한번 꺾이면서 지지선 닿았다 그러면 또 불타도 되는거고"

§3.2 등뼈대로 **모든 행이 `벨` + `판단 조건` 쌍**이다. P4 는 P1~P3 전부의 **하드 전제**다.

| # | 상황 | 벨 (층 1 — 검토 개시) | 판단 조건 (층 2 — 이것이 참일 때만 추가) | 현행 대응 |
|---|---|---|---|---|
| **P1** | **추세 초입 모멘텀 추가** | 가격이 진입 위로 전진(신고가 갱신 또는 `favorable_r` 상승) | ①`charter.born_above_support = True`(탄생 시 확정: 진입 밴드 하단−최근접 major 지지 거리 ≤ `charter.support_hug_atr`) ②`next_resistance − mark ≥ charter.runway_atr`(넓은 runway) ③추세 개시 증거(`momentum > 0` ∧ `birth_regime = TREND` 또는 `continuation_break`) ④P4 통과 | ⚠️ **충돌** — 현행 pyramid 는 `fav ≥ 0.5R` 필수(`adds.py:740`)이고 ADD-1 최소유닛과 상호작용해 **실효 하한 0.625R**(`risk/models.py:122-124`). 초입 창을 놓친다. 해법 = F5-C |
| **P2** | **되돌림 추가** (owner "수익 좋고 평단 좋은데 저항선 닿아서 잠깐 꺾였다. 근데 추세가 좋다") | 최근접 저항 터치 후 되돌림 — `giveback = peak − fav` 가 `charter.add_retrace_band` 진입 | ①`_pyramid_retrace_ok`: `0.2R ≤ giveback ≤ min(declared, 0.5R)`(`adds.py:506-529`·`:191-202`) ②확인봉 `_resume_bar`(LONG `close > open`, `adds.py:464-472`) ③`barrier_room_ok` ④`momentum > 0` ⑤P4 통과 | ✅ **이미 구현** — PYRAMID pullback 모드(`adds.py:733`·`:738-746`). charter 는 밴드를 R→ATR 로 재단위화만 |
| **P3** | **돌파-리테스트 추가** (owner "저항선 돌파했다가 한번 꺾이면서 지지선 닿았다") | `continuation_break`: 닫힌봉 종가가 최근접 major 저항 `mid` 관통 (`barrier_facts.py:303-313`) | ①`forward_barrier is not None`(그 앞에 또 다른 major 노드 존재 — blue-sky 추격 금지, `barrier_facts.py:334`) ②`barrier_room_ok` ③확인봉 ④P4 통과 | ✅ **이미 구현** — PYRAMID continuation 모드(`adds.py:736`). ⚠️ 단 **`bar.open` 기준 앵커**라 fresh-break 만 잡고 "돌파 후 되돌림하여 구저항=신지지 홀드"의 *리테스트 확인*은 별 술어가 없다 — dip-hold-resume(`adds.py:480-503`)이 LADDER·SECONDARY 에만 쓰이고 PYRAMID 엔 미적용. **갭** → F5-D |
| **P4** | **🔴 꼭대기 금지 (하드 전제)** | 다음 저항 근접 / 소진 징후 | `barrier_room_ok`: `barrier.mid − mark ≥ continuation_min_room_atr(1.0) × ATR(14)`, 측정 불가·구조 미판정 시 **fail-closed** (`barrier_facts.py:252-276`) ∧ `pyramid_blocked_by_adverse_context` = `{EXHAUSTION_GIVEBACK, PROFIT_BARRIER_REJECTION, REGIME_TRANSITION, TIME_BUDGET_EXHAUSTED, EVENT_WINDOW_APPROACHING}` 중 무발화 (`service.py:324-332`·`:815-828`) ∧ 06 `target_reward_under_fee_floor` 통과 (`risk/management.py:284-302`) | ✅ **PYRAMID 는 구현** / ⚠️ **SECONDARY 는 room 게이트 없음**(역맥락 배제만 공유, `service.py:1255`) / ❌ **LADDER 는 배리어 술어 전무** |

**🔴 P4 커버리지 갭 = 이 표의 가장 큰 실측 결함.** owner 가 "꼭대기에서 불타지 마라"를 명시했는데
**3 계열 중 1 계열만 그 게이트를 갖는다.** charter 의 `add_ladder` 가 계열 통합 예산을 선언하면
P4 도 **계열 무관 단일 전제**가 되어 이 갭이 구조적으로 닫힌다(핵심 판정 1 의 부수 이득).

**⚠️ 층 정합 결함 (S2 latent, 침묵 금지 — §3-J):** P4 의 room 게이트는 **3분봉 격자 노드**를 배리어로
읽고 **M3 ATR** 로 재는데, 트레일 앵커는 **H1 필터**를 통과한 레벨만 읽는다
(`payoff.py:497`·`:519` 가 `min_timeframe=STRUCTURAL_MIN_TIMEFRAME` 전달 / `barrier_facts.py` 는 미전달).
이 비대칭은 **의도된 것으로 문서화**되어 있다 — `barrier_facts.py:316-323` 원문:

> 구조 TF 필터를 여기에 걸지 않는 이유 (2026-07-26, 2렌즈 수렴 결론 — 침묵하면 다음 세션이 다시 건다):
> 이 파일의 판정은 전부 **M3 봉이 레벨을 심판하는** 형태다 … 레벨만 H1+ 로 올리면 심판자(M3 봉·M3 ATR)와
> 피심판자(H1 레벨)의 스케일이 어긋나 ① room 게이트 여유가 ~20배로 벌어져 사실상 무력화되고
> ② "3분봉 하나로 1시간 레벨 돌파를 확정"하는 터치≠확정 안티패턴이 된다. 지평 정합(심판 봉/ATR 도
> 배리어 지평으로 승급)은 **별도 슬라이스**다.

즉 **room 게이트와 트레일 앵커가 서로 다른 구조 모집단을 읽는다.** 3m 격자 최소 간격 ~0.100%
(`query.py:48-53`)는 수수료 바닥 0.303%(`query.py:20-65`) **안쪽**이므로, P4 의 "1 ATR 여유"는 수수료로
갈 수 없는 노드를 배리어로 삼을 수 있다. **charter 는 이 비대칭을 고치지 않는다**(지평 정합 = 별 슬라이스,
문서의 판정 존중) — 대신 `charter.runway_atr` 를 **수수료 바닥 대비로 정규화**해 최소한 P1 의 runway
판정은 갈 수 있는 거리만 세게 한다(F5-C).

**상황표 × Outlook × SignalFlow 결합** (각 행이 판단층의 무엇을 소비하나):

| # | Outlook 결합 | SignalFlow 결합 | 접근의 성격(§3.4) 결합 |
|---|---|---|---|
| **P1** 추세 초입 | `stage ∈ {SEED, PROOF}` ∧ `conformance ≥ 0` — 초입은 아직 증명 전이므로 **정합도만** 요구하고 진행도(`c_progress`)는 요구하지 않는다 | `same_pressure` 가 **필수 가산 증거**(단일 유닛의 완화된 proof 를 정당화하는 독립 증거). `effective_count ≥ 2`(다양성 가중 후) 요구 — §5.5-3 의 "증량 방향엔 최대 보수 할인" | 진입 지지선으로의 **직전 접근이 `orderly`** 였으면 가산(질서 접근 → 유지 74%). `panic` 이면 P1 자격 박탈 |
| **P2** 되돌림 | `conformance ≥ 0` ∧ `drift < 1.0`(giveback 이 charter cap 안) ∧ `stage = TREND_ALIVE` — owner 의 "추세가 좋다?"가 정확히 이것 | `same_pressure` 가 **가산 증거**(되돌림 중 같은 방향 신호 재발화 = 되돌림이 아니라 재진입 셋업). `opposite_pressure` 高면 P2 **차단** | 저항 터치 후 되돌림의 **접근 성격**: 저항으로 `panic` 접근(FOMO)이었으면 그 되돌림은 소진이므로 차단(연구: RSI≥70+vol2×+급등 → 돌파 82%지만 그것은 *돌파*이고 우리는 *추가*를 판정한다 → 보수) |
| **P3** 돌파-리테스트 | `stage = TREND_ALIVE` ∧ `room > 1.0`(forward barrier 여유 확보) | `same_pressure` 가산. 특히 **돌파 후 새 SAME 시나리오 발화**는 신지지 확인의 독립 증거 — `secondary` 계열이 이 자리에서 자연 발화한다(현행도 그렇다) | 구저항으로의 **되돌림 접근이 `orderly`** = 신지지 홀드 예측(연구의 지지선 반등 74% 셀 그대로). `panic` 이면 실패 리테스트 → 차단 |
| **P4** 꼭대기 금지 | **Outlook 무관 — 하드 전제.** conformance 가 아무리 좋아도 room 부재는 추가를 허용하지 않는다(§3.1-2 와 같은 성격: 판단이 하드 전제를 상쇄하지 못한다) | **무관** | **무관** |

**P4 가 Outlook 과 무관한 이유를 명시한다:** owner 가 이것을 "조심해야해"로 지목했고, room 부재는
"판단으로 완화할 여지"가 아니라 **물리적으로 갈 곳이 없다**는 사실이다. 판단층이 상쇄할 수 있게
만들면 그것이 곧 owner 가 경고한 "꼭대기에서 불타기"의 재현 경로가 된다. 따라서 P4 는 §3.1 의
불변식 목록에 준하는 취급을 받는다(단 안전 red line 은 아니므로 P0/P1 과 동급은 아니다 — 자금
불변식이 아니라 **품질 하드 전제**다).

#### F5-B. 🔴 평단↑ × 손절선 결합 위험 — 실측 판정 (owner 경고의 기계화)

> owner: "오를때 하다가 꼭대기에서 불타서 평단 올리고 올린 평단과 손절선때문에 바로 손절나가고"

**실측 결과: owner 가 경고한 기전은 부분적으로만 실재하고, 실재하는 부분은 "즉시 손절"이 아니라
"레그1 이익의 영구 반납"이다.** 정확한 회계:

`PositionSnapshot.entry_price` 는 ADD 후 **blended 평단**이다 (`ports.py:70` → `manage_execution.py:2313`·
`:2459`; 가중 blend `effect_store.py:4493-4496`).

**① 평단이 스톱 *수준*에 들어가는 곳은 단 하나 — net-BE 선.**

| 스톱 생산자 | blended 평단 소비? | 실제 앵커 | `file:line` |
|---|---|---|---|
| `runner_trail_stop` (대부분 tick 의 실제 생산자) | **아니오** | 확정 스윙 + 최근접 H1 major VPVR − 버퍼 | `payoff.py:406-532`(LONG `:489-509`) |
| `noise_floored_stop` | 아니오 | `mark ∓ noise_floor_distance` | `payoff.py:563-658`(`:641`·`:651`) |
| **`breakeven_stop` → `net_breakeven_price`** | **예 — 유일** | `E'·(1+f)/(1−f)`, `f = round_trip_cost/2` | `payoff.py:891` → `:790-835`(식 `:831-835`) |
| `rung_preserving_stop` | 아니오 | `invalidation_price` 캡 | `payoff.py:710-787`(`:775`·`:777`) |
| `scaling_cap_active` | 예(게이트만, 수준 미발행) | — | `payoff.py:701` |
| no-retreat CAS | 아니오 | 단조 clamp | `stops.py:27-34`·`:52-83` |

**② 상승분 = `Δnet_BE = w·(P−E)·(1+f)/(1−f) ≈ w·r_P`** (`w = q/(Q+q)`, `r_P = (P−E)/d`).
`enforce_no_retreat`(`stops.py:30-33`)가 LONG 에서 `max` 만 취하므로 **이 상승은 영구적**이다.

**③ 그런데 무장 문턱이 같은 항만큼 움직여 상쇄된다 — owner 걱정의 "즉시 손절" 부분은 반증.**
`BREAKEVEN_EARNED` 는 `fav ≥ be_earn_r`(`soft_facts.py:274-283`)에서 발화하고 `fav` 는 같은 blended
평단으로 매 tick 재계산된다(`manage_execution.py:314`):

```
fav_post(mark) = fav_pre(mark) − w·r_P
⇒ BE 무장 시점의 mark−stop 간격 ≈ be_earn_r·d − E'·2f/(1−f)  =  ADD 없는 경우와 동일
```

이 상쇄는 `soft_facts.py:44-54` 가 giveback 계열에 대해 문서화한 것과 **같은 entry-invariant 성질**이다.

**④ 그리고 phase-2 캡이 "체결 직후 스톱이 add 가격 바로 아래로 도약"을 막는다.**
`scaling_cap_active`(`payoff.py:689-707`): `open_quantity > initial·(1+1e-9)` 인 동안 스톱을
`invalidation_price` 에 **고정**하고, 확대 포지션이 **새 blended 평단 기준으로** `noise_floor` 를
넘어 수익권에 들어갈 때까지 유지한다. 설계 근거 원문 (`payoff.py:669-685`)이 owner 의 2026-07-22
동일 지적("2차 체결하고나서 뭐 바로 0.001퍼만에 손절나가지 않도록 잘해")을 인용하고 있다.

**⑤ 🔴 그래서 실재하는 위해는 이것이다 — 레그1 이익의 영구 반납.**
쿠션 캡(`adds.py:379-418`)이 `w = 1 − 0.5/fav_pre` 를 강제하므로:

```
Δnet_BE = (fav_pre − 0.5) R        (쿠션 캡에서 정확히)
fav_post = 0.5R                     (캡의 정의 — 항상 proof 선에 착지)
```

| `fav_pre` | 유닛 크기 | net-BE 상승 | 스톱아웃 시 반납되는 레그1 이익 |
|---|---|---|---|
| 0.625R (실효 하한) | 0.25Q | +0.125R | 0.125R |
| 1.0R | 1.0Q | +0.5R | **0.5R** |
| 2.0R | 3.0Q | +1.5R | **1.5R** |
| 3.0R | 5.0Q | +2.5R | **2.5R** |

즉 **`fav_pre` 가 클수록 추가가 커지고, 스톱아웃 시 반납액도 선형으로 커진다.** 쿠션 캡은 `w` 를
묶지만 `fav_pre` 에 대해 **상한이 없다**. 필요한 되돌림은 peak 대비 ≥0.7R 인데(추가 시 retrace 밴드가
[0.2, 0.5]R), `EXHAUSTION_GIVEBACK` 이 0.5R 초과에서 발화해 trail slack 을 1.0 으로 되돌리며 조이기
시작하므로(`service.py:1697-1698`) 즉시 절벽은 아니다 — 그러나 **크립토에서 0.7R 되돌림은 비정상이
아니다.**

**⑥ 🔴 그리고 알려진 구멍이 워킹 트리에 여전히 열려 있다 — partial-then-add.**
`payoff.py:695-696`:
```python
if position.open_quantity <= initial * (1.0 + 1e-9):
    return False  # never added — normal management
```
부분청산(TP1 / `SIGNAL_DECAY` / barrier) **후** ADD 하면 `open ≤ initial` 이 되어 **phase-2 캡이 아예
발화하지 않는다** → invalidation 캡 부재, `noise_floored_stop` 만 backstop. B1 설계문서가 이것을
잔여 위험으로 lock 해 뒀고(`B1_structure_pyramid_design.md:153-154` 원문):

> (S2) partial(TP1)-then-add로 `open<initial`이면 scaling_cap phase-2 미발동 → invalidation-캡 부재.
> 단 noise_floored_stop이 노이즈-내부 스탑을 backstop(즉시털림 최악은 방지, 추가 캡만 결여).

**이것을 탐지할 수 있는 필드가 이미 존재한다 — `PositionSnapshot.has_filled_add`**(`ports.py:111-116`).
소비자는 **1곳뿐**(`signal_exit.py:408`)이고 `exit_policy is not None` 일 때만 채워지며
(`manage_execution.py:2445-2450`), **`scaling_cap_active` 는 그것을 읽지 않는다.** §3-O① 클래스
(생산자 있고 소비자 미배선)의 또 다른 인스턴스다.

**⑦ Turtle 식 "추가 후 총리스크 ≤ 1R 스톱 재계산"은 V3 에 없다 — 그리고 없는 것이 옳다.**
`total_1r`·`pyramid_new_stop` 전수 grep → **0건**. 이유가 구조적이다: 총리스크를 1R 로 유지하려고
스톱을 **넓히는 것은 retreat** 이고 `enforce_no_retreat`(`stops.py:30-33`)가 범주적으로 금지한다.
동등 불변식은 **사이징 축에서** 달성된다 — `risk/sizing.py:154`·`:223`("the blended position owns one
per-trade R; net the open risk out") + `risk/management.py:355-375`(`existing_leg_risk_cash` 가 후속 add
예산을 깎음). **판정: 스톱 재계산으로는 MISSING, 리스크 불변식으로는 DONE.**

**⑧ charter 의 처방 3개 (owner 경고의 기계화):**

| # | 처방 | 무엇을 고치나 | 슬라이스 |
|---|---|---|---|
| ⑧-1 | **`charter.add_fav_ceiling`** — [정정 2026-07-27, S5 구현: 3채널 REFUTE] fav 입력 클램프로는 유계가 되지 않음이 반증됨(희석 = fav/2 로 여전히 선형). 실구현 = **희석 바운드** `q ≤ Q·g/(fav−g)`, `g` = **그 tick 의** `effective_giveback_cap_r`(milestone ladder 적용 — 같은 tick 한 숫자) → 반납 ≤ g 가 실제 불변식. 저장 필드 `favorable_ceiling_r` 는 census(바운드가 물리는 지점 문서) | ⑤의 무한 선형 증가 | §8 S5 ✅ |
| ⑧-2 | **`scaling_cap` 을 `has_filled_add` 로 승격** — `open > initial` 대신 `has_filled_add or open > initial`, 그리고 `has_filled_add` 를 `exit_policy` 유무와 무관하게 채운다 | ⑥의 partial-then-add 구멍 (B1 잔여 S2 해소) | §8 S5 — **stop_loss_logic review_priority, 2렌즈+모델독립 필수** |
| ⑧-3 | **되돌림 허용폭을 구조 기준으로** — [정정 2026-07-27, S6 3렌즈 반증] "돌파당한 레벨 앵커 생산자 없음" 전제는 **거짓**: `build_level_book`이 role을 빌드시점 mark 대비 위치로 배정하므로(`levels/book.py` — `SUPPORT if price<mark`) 돌파당한 구저항은 다음 빌드에서 이미 SUPPORT로 flip되어 기존 `nearest_support` 앵커가 공급한다(신규 생산자 = dead code — 1차 구현이 실제로 프로덕션 no-op이었고 3렌즈가 적발). S6 실구현 = ①positional-role 계약 producer-lock ②리테스트 밴드(포지션 뒤 구조) + 2-닫힌봉 break→retest 전용 술어(밴드 위 되마감 = S3b 미러) ③구조-우선 add 밴드(스톱 위 클립) | 확대 포지션의 스톱이 구조 대신 가격에 붙는 문제 | §8 S6 ✅ (재설계) |

#### F5-C. P1(추세 초입) 점화 조건 — proof 대기 문제의 해법

**문제:** P1 은 "추세 개시 시점에 추가해 수익을 극대화"인데 현행 실효 하한이 **0.625R** 이다
(`adds.py:740` proof 0.5R × ADD-1 최소유닛 0.25Q 상호작용 → `risk/models.py:122-124` 가 이 값을 자기
문서화). 초입에서 0.625R 은 이미 초입이 아니다.

**해법 = 탄생 시 구조로 자격을 주고, 크기·스톱 규율로 오판 비용을 캡한다.** 새 임계 발명 없음:

```
charter.early_add_permitted = (
    born_above_support  AND  runway_wide  AND  thesis_kind in {MOMENTUM, CONTINUATION}
)
  born_above_support = (entry_band.low − nearest_support(book, entry, kinds=MAJOR,
                        min_timeframe=STRUCTURAL_MIN_TIMEFRAME).mid) ≤ charter.support_hug
  runway_wide        = (nearest_resistance(book, entry, kinds=MAJOR,
                        min_timeframe=STRUCTURAL_MIN_TIMEFRAME).mid − entry) ≥ charter.runway_min

  charter.support_hug = max( 0.5 × A_t ,  C·E × (1/0.33) )      # = 노이즈 바닥과 동일 식(§4.2 F3)
  charter.runway_min  = max( 2.0 × A_t ,  3 × C·E × (1/0.33) )  # 아래 근거

  # early_add 가 켜졌을 때만 유효한 완화 + 강화 쌍:
  early_add_proof_r   = charter.proof_r × 0.4          # 0.5R → 0.2R (완화)
  early_add_size_cap  = 0.30 × charter.add_unit_size   # 첫 유닛을 정상의 30% (강화)
  early_add_stop_rule = "invalidation 캡 유지 — scaling_cap 을 풀지 않는다"  (강화)
```

**근거 (직관 임계 금지 — 전부 기존 정규화 재사용):**
- `support_hug` = **노이즈 바닥과 같은 식**(`payoff.py:557-560`: `max(cost_floor, atr_floor)`). "지지선
  바로 위"의 정의를 새로 만들지 않고 "그 시장의 노이즈 폭 안"으로 둔다. 이것이 owner 의 "지지선 매물대
  **바로 위**"의 유일한 비임의적 해석이다.
- `runway_min` 의 `3 × 수수료 왕복` = 06 `max_entry_cost_r = 0.33` 의 역수(`risk/models.py:81`)와 같은
  축 — "갈 수 있는 거리"의 시스템 정의를 재사용한다. `2.0 × A_t` 는 P4 의 `1.0 × ATR` 여유의 2배로,
  "추가할 만큼 넓다 > 추가해도 되는 만큼 넓다"의 서열을 보존한다(새 숫자가 아니라 기존 값의 2배 서열).
- `early_add_proof_r × 0.4` → 0.2R = 현행 `rebound_retrace_min_r`(0.2R, `adds.py:167`)과 **같은 값**.
  즉 "되돌림으로 인정하는 최소 폭"을 "초입으로 인정하는 최소 전진"으로 재사용한다.
- `size_cap 0.30` — ADD-1 최소유닛 0.25Q(`risk/models.py:127`) **바로 위**의 최소 의미 유닛. 즉 초입
  추가는 "가능한 가장 작은 진짜 유닛"이다. 오판 비용 = `0.3 × 0.2R ≈ 0.06R` 의 net-BE 상승(§F5-B ⑤ 식).

**🔴 구조 재료 가용성 판정 (실측):**

| 필요 | 상태 | 근거 |
|---|---|---|
| `nearest_support` / `nearest_resistance` API | ✅ 존재 | `levels/query.py:169-183`·`:186-200` (`kinds`·`min_timeframe` 인자 포함) |
| `LevelKind` major 종류 | ✅ 8종 (`VPVR_HVN`·`VPVR_POC`·`VPVR_LVN`·`SWING`·`SESSION`·`ROUND`·`AVWAP`·`PROJECTED_LIQUIDATION`) | `levels/models.py:38-46` |
| H1 구조 하한 상수 | ✅ `STRUCTURAL_MIN_TIMEFRAME = Timeframe.H1` | `levels/query.py:84` |
| **04 에서 계산 가능?** | ✅ **가능** — `build_level_book` 산출이 materializer 로 직행 | `app/scan.py:693` → `:736-742` → `scenario/materializer.py:249-254` |
| **05(진입 시점)에서 계산 가능?** | ❌ **불가** — `entry/` 전체에 `level_book` 참조 **0건** | 전수 grep |
| 진입-지지 앵커가 이미 기록되나? | 🟡 **부분** — `LegSpec.anchor_id` 는 필수(`scenario/models.py:75`·`:83`)이고 A 계열은 진입 레벨 id 를 넣지만(`weapons/A_pullback_swing/blueprint.py:167`), **일부 무기는 detection 단계에서 `anchor_id=None`** (`A_pullback_swing/detectors.py:160`·`BM1/detectors.py:428`) |
| **수치 거리가 영속되나?** | ❌ **아니오** — `anchor_id` 문자열만 round-trip 되고(`infra/scenario_store.py:167`·`:186`·`:205`) 레벨 id 는 frame-scoped. 사후 재해석 불가 | 전수 확인 |

**→ 따라서 P1 판정은 04 에서 계산해 charter 에 수치로 박아야 한다.** 05 에서 재계산할 수 없고
(level_book 부재), 08 에서 사후 재해석할 수 없다(id 가 frame-scoped, 거리 미영속). 이것이 §4.3 의
소유권 판정("04 가 낳고 체결 시점이 해소")을 **독립적으로 재확인**한다 — charter 없이는 P1 이
구현 불가능하다. `DESIGN_PROFIT_BREAKTHROUGH.md:844`(이월 3c: "invalidation 경계·entry_band 미영속")과
**같은 뿌리의 갭**이며, charter 가 그것을 함께 봉합한다.

#### F5-D. P3(돌파-리테스트)의 미구현 갭

현행 continuation 모드는 `bar.open` 기준 **fresh-break** 만 잡는다
(`continuation_break = obstacle is not None and bar.close > obstacle.mid`, `obstacle =
nearest_resistance(book, bar.open, MAJOR)` — `barrier_facts.py:303-313`). owner 의 P3 는 그 다음 단계다:
**돌파 → 되돌림 → 구저항=신지지 홀드 확인 → 추가.**

- 필요한 술어는 **이미 존재한다** — `_ladder_dip_hold_resume`(`adds.py:480-503`). 그런데 소비자는
  LADDER(`adds.py:703`)와 SECONDARY(`secondary.py:499`)뿐이고 **PYRAMID 는 `_resume_bar` 단독**
  (`adds.py:745`)이다. 즉 또 하나의 §3-O① 인스턴스다.
- charter 의 P3 조건 = `dip_hold_resume(broken_level)` — 되돌림 밴드를 **돌파당한 레벨 기준**으로 잡고
  그 위에서 hold-resume 을 확인한다. 이것이 F5-B ⑧-3(구조 기준 되돌림 폭)과 **같은 앵커를 공유**하므로
  두 처방이 한 슬라이스로 묶인다(§8 S6).

**F6. `early_exit_conditions` — 조기청산·조기익절의 선언**

owner 열거("홀딩이던 조기청산 조기 익절이던")를 기존 Situation 위에 **선언으로** 매핑한다. 신규
Situation 을 만들지 않는다(26개로 충분 — §부록 B).

```
charter.early_exit = (
    signal_pressure_exit:  SignalFlow 반대압력 ≥ charter.opposite_pressure_threshold  (§5)
    stall_exit:            bars_held ≥ charter.stall_bars  AND  max_favorable_r < charter.proof_r
    barrier_bank:          PROFIT_BARRIER_REJECTION 의 min_favorable_r = charter.proof_r × 0.6
    giveback_bank:         giveback ≥ charter.giveback_cap_r
)
```

- `stall_exit` 은 **현재 부재한 기능**이다. `TIME_BUDGET_EXHAUSTED` 는 `exit_policy` 선언 시 억제되고
  (`manage_execution.py:2437-2440`), 그 결과 "죽은 돈"(dead money — 손실도 winner 도 아닌 채 앉아 있는
  자본)을 해방할 축이 **18무기 전부에서 없다**. charter 의 `stall_bars` 는 시계 청산이 아니라
  **MFE 조건부**다(`max_favorable_r < proof_r` — winner 는 절대 안 자름). 이것이 07-22 churn 수정과
  충돌하지 않는 이유: churn 은 *유효한* 포지션을 시계로 죽인 것이고, 이것은 *한 번도 증명하지 못한*
  포지션만 대상으로 한다.
  - `charter.stall_bars` = `ceil(thesis TF 기준 max_holding_seconds / timeframe_seconds(thesis_tf))`
    — 즉 04 가 이미 선언한 `max_holding_seconds`(`scenario/models.py:218`)를 **버리지 않고
    재해석**한다(억제된 좌표를 살리는 것이 아니라, 그 값을 조건부 축으로 옮긴다).
  - ⚠️ 이 항목은 §1.7 a 의 "3좌표 억제는 의도된 설계"와 **정면으로 접점**이 있다. 판정: 시계
    **단독** 청산은 계속 금지, 시계 **AND 미증명**만 허용. 억제 해제가 아니라 조건 추가다.
- `barrier_bank` 의 `× 0.6`: 현행 `profit_barrier_min_favorable_r = 0.3`(`barrier_facts.py:64`)이
  proof 0.5 의 0.6배라는 **기존 비율을 보존**하는 것 — 새 숫자가 아니다.

**F7. `conviction_weights` — 이미 있는 미사용 seam**

`synthesize_conviction(evidence, weights=None)` 는 per-call 가중 오버라이드를 **이미 받는데 호출자가
아무도 넘기지 않는다**(`conviction.py:186`, 호출 `manage_execution.py:1295`).

```
charter.conviction_weights = book.DEFAULT_GROUP_WEIGHTS  ×  w(thesis_kind)
   MEAN_REVERSION: STRUCTURE ↑ (페이드의 논지는 구조·과열이지 모멘텀이 아니다)
   MOMENTUM:       MOMENTUM ↑
   CONTINUATION:   기본값 유지
```
- 미검증 prior. 배수 값은 슬라이스 착수 시 09 IC 로 확정하고, 그 전에는 **1.0(=기본값 그대로)로
  두어 byte-identical 로 배포**한다(seam 만 배선 — `charter` 의 다른 필드와 달리 이것은 값 없이 먼저 켠다).

### 4.3 소유권 — 04 가 낳나 08 이 낳나

**판정: 04(scenario materializer)가 charter 의 *선언부*를 낳고, 진입 체결 시점의 app 레인이 *해소된
값*을 durable 로 스탬프한다.** 근거 3개:

1. **`ports.py:9-14` 계약**: `PositionSnapshot` 의 기하는 "Owned upstream (04 Scenario / 06 Risk);
   **08 only reads these, never re-derives or moves them**". charter 는 그 기하와 같은 성격(탄생 시
   확정, 생애 불변)이므로 08 이 낳으면 이 계약을 깬다.
2. **`ManageFrame` 조립은 I/O 금지** (`ports.py:16-19` 원문: "No I/O happens here"). charter 를 08 이
   낳으면 08 이 ATR·레벨을 읽어야 하고 그 계약이 깨진다. 조립은 이미 app 레인이 한다
   (`_assemble_frame` — `manage_execution.py:2301-2507`, src 내 유일 생산자).
3. **`determine_exit_style` 선례** (`scenario/models.py:152-172`, 조립 `materializer.py:162-166`):
   탄생 맥락으로 관리 파라미터를 정하는 일을 **04 가 이미 하고 있다.**

**분업:**

| 단계 | 주체 | 산출 | `file:line` (확장 지점) |
|---|---|---|---|
| 선언 | 04 materializer | `ManagementCharterSpec` — thesis_kind/style 유래 **비율·서열**만 (κ·φ 미포함, 아직 진입가·체결이 없으므로) | `scenario/materializer.py:127-175` 옆에 `_build_management_charter` 신설 |
| 해소 | 진입 체결 app 레인 | `PositionManagementCharter` — spec × 체결 지형(`E`,`S`,`A_t`,`κ`,`ρ`,`φ`,`δ₀`) | `app/entry_service.py:266` 부근(ENTRY/ADD action 결정 지점) |
| 스탬프 | effect store | 진입 fill 과 **동일 트랜잭션** | `PositionMarker` 기제 확장(§4.4) |
| 소비 | 08 | `PositionSnapshot.charter` 로 매 tick 운반(읽기만) | `manage/ports.py:110` 옆에 필드 추가 |

### 4.4 durable 스키마와 마이그레이션

**charter 는 `scenarios` 에 두면 안 된다** — 이것이 이 절의 가장 중요한 판정이다.

근거(실측 latent coupling): `exit_policy` 는 오직 `scenarios.candidate_json` 에만 있고
(`scenario_store.py:211-235`·`:243`·`:253`), 매 tick 그 행에서 재읽는다(`manage_execution.py:2405`).
행이 사라지면 `stored is None`(`manage_execution.py:2323-2324`)이 되어 `exit_policy` ·
`invalidation_price` · `take_profit_1` · `scenario_expiry` · `time_budget_deadline` 이 **전부 한 번에
`None`** 이 된다. 유일한 방어는 reaper protect-set(`manage_execution.py:1083-1089` →
`scenario_store.py:672-689`·`:988-1003`·`:1056-1114`). 그리고 P2-D0-c 가 이미 같은 이유로
결정 저널에 birth-cell 축을 스탬프했다 — **`scenarios` 는 reaper 대상이라 사후 join 이 0/108 이었다**
(`manage/journal.py:157-165` 원문).

**결정: `shadow_account_positions` 에 컬럼 추가 + `PositionMarker` 기제 확장.**

| 항목 | 내용 |
|---|---|
| 테이블 | `shadow_account_positions` (PK `position_id`, DDL `infra/effect_store.py:864-874`) |
| 추가 컬럼 | `charter_json TEXT` (해소된 charter 전체, 정렬 키 JSON) · `charter_digest TEXT` (sha256, 감사·replay 링크용) |
| 마이그레이션 | 기존 4선례와 동일한 `PRAGMA table_info` 가드 + `ALTER TABLE ... ADD COLUMN` (`effect_store.py:1110-1138`). 레거시 행 = `NULL` → **charter 부재 → 전 소비자가 book 기본값으로 폴백 = byte-identical** |
| 쓰기 | `PositionMarker(kind="charter", ...)` — `_POSITION_MARKER_COLUMNS`(`effect_store.py:278-281`) 에 kind 추가. **COALESCE first-write-wins** 이므로 재실행·크래시 재시도가 첫 값을 보존(= 불변성이 기제로 강제됨). 진입 fill 과 동일 트랜잭션(`record_execution_batch` 키워드) → fill 은 있고 charter 는 없는 창이 구조적으로 없음 |
| 읽기 | `OpenProtectedPosition`(`effect_store.py:513-546`)에 필드 추가 → `_build_open_position`(`:2673-2693` 패턴) → `_assemble_frame`(`manage_execution.py:2454`) → `PositionSnapshot.charter` |
| 저널 | `ManageDecisionRecord` 의 `_SPARSE_KEYS`(`manage/journal.py:503-516`)에 `charter_digest` 추가 — **lossless append** 규약이라 기존 커밋된 행의 `payload_digest` 가 유효하게 남는다(`journal.py:520-525` 원문 "sparseness is what keeps an already-committed row's payload_digest valid") |

`PositionMarker` 는 이미 "generic marker — the recorder never learns the marker's meaning"으로
설계됐다(`effect_store.py:286-299`). charter 는 그 기제의 3번째 kind 이고 새 인프라가 아니다.

### 4.5 🔴 charter 는 불변인가 개정 가능한가 — 판정

**판정: 탄생 시 1회 해소 후 완전 불변(immutable). 개정 경로 0.** 근거 5개:

1. **결정론·감사가능성.** charter 가 변하면 "이 결정이 왜 이 문턱을 썼나"가 시점 의존이 되어
   `decision_id` 재처리 멱등성(`Goal.md:56` "한 tick 의 `decision_id` 는 결정적이고 재처리해도 효과가
   하나")과 replay(`learn.attribution.replay_decision_journal`)가 깨진다. `charter_digest` 를 저널에
   싣는 것이 의미를 갖는 유일한 조건이 불변성이다.
2. **역할 중복 제거.** "상황 변화에 대한 적응"은 ③ Outlook 의 일이다. charter 가 재변형되면 두
   구성물이 같은 일을 하고, 어느 쪽이 이겼는지 사후에 알 수 없다. owner 발화도 이 분업을 그대로
   말한다 — "값이 변형되어서"(1회, ②) + "큰 그림을 계속 대충 그리면서"(지속, ③).
3. **과적합 표면 최소화.** 개정 가능하면 "언제 개정하나"라는 새 정책 표면이 생기고 그것이 곧
   추가 자유도다(§7.1 의 방어가 무너진다).
4. **기제 정합.** `PositionMarker` 의 COALESCE first-write-wins(`effect_store.py:293`)가 불변성을
   **코드로 강제**한다. 개정 가능하게 하려면 그 기제를 버려야 한다.
5. **선례.** `birth_regime`(`execution_order_facts.regime`)·`initial_risk_cash`·`initial_quantity` 모두
   불변 birth fact 이고, 08 은 그것과 **현재값의 차이**로 판단한다(`REGIME_TRANSITION` =
   `current_regime ≠ birth_regime`, `soft_facts.py:333-339`). charter 도 같은 패턴 — 불변 기준선이
   있어야 "그림에서 벗어났다"를 정의할 수 있다.

**단 하나의 예외(안전 방향):** ADD 체결로 `blended_entry` 가 바뀌면 `S`(스톱 거리) 분모는 §1.8 대로
**최초 진입에 pin 된 채 유지**되고(`manage_execution.py:287-293`), charter 도 재계산하지 않는다.
대신 charter 의 `add_ladder` 가 **소비된 유닛 수**를 durable 로 추적할 뿐이다(`filled_add_rung_ids` 재사용
— 새 상태 0). 즉 charter 는 불변, 그 *소진 상태*만 변한다 — 계획서와 체크리스트의 관계.


## 5. ④ SignalFlow — 포지션별 신호 흐름 (Outlook 의 1급 입력)

**§3.2 등뼈와의 관계:** 신호 **1건의 도착**은 층 1 의 벨이다(그 자체로는 아무것도 아니다 — 우리
무기 18개가 상시 발화한다). 층 2 의 입력이 되는 것은 **집계된 흐름**(지속성·빈도·다양성)이다. 즉
SignalFlow 는 "벨을 세어서 판단 재료로 바꾸는 층"이며, 그것이 owner 의 "계속 발화된다?"와 정확히 같다.

### 5.1 현행 실측 — 신호는 1건만 보고, 반대 신호는 아무것도 안 한다

**분류기 (SSOT):** `classify_secondary_relation` — `manage/secondary.py:230-263`

```python
# manage/secondary.py:251-256
if read.symbol == position.symbol:
    return (SecondaryRelation.SAME if read.side is position.side
            else SecondaryRelation.OPPOSITE)
```

`SecondaryRelation` (`secondary.py:125-130`): `SAME` `:128` · `OPPOSITE` `:129` · `CORRELATED` `:130`.
**4번째 결과가 enum 밖에 있다** — `None` = 무관 *또는 판정불가* (`:260`·`:263`; 원문 `:22-24`
"An unmapped symbol is NOT silently declared correlated (결측 = 발화 없음)").

| 관계 | 현재 소비 | 근거 |
|---|---|---|
| **SAME** | `SECONDARY_SIGNAL_SUPPORTS` (P5, base `HOLD` / conviction 시 `ADD_PARTIAL`) → 추매만 | 정책행 `manage/priority.py:175-179`; 체인 §5.1.1 |
| **OPPOSITE** | **계산 후 폐기. 소비자 0.** | `secondary.py:287-291` 이 유일한 호출이며 `is not SAME: continue` 로 버린다 |
| **CORRELATED** | **라이브에서 도달 불가.** | 앱 투영이 분류기 전에 same-symbol 필터를 건다 — `manage_execution.py:3516` |
| `None` | 없음 | — |

`classify_secondary_relation`/`SecondaryRelation` 의 전 출현(전수 grep, `00_auto_trade/src`) =
`manage/secondary.py` 의 9·13·17·125·230·235·253·255·262·287·290·349·509·510 **단일 파일**. 다른 어떤
모듈도 두 심볼을 import 하지 않는다.

**5.1.1 SAME 체인 (분류 → fact → ADD)**

1. 활성 시나리오 맵 1회 read — `manage_execution.py:1084-1089`; 저장소 필터 `scenario_store.py:668-705`
2. `FreshScenarioRead` 투영 — `manage_execution.py:3486-3548` (심볼 필터 `:3516`, 탄생 시나리오 제외
   `:3518`, LEG1 밴드 필수 `:3520-3524`, `available_at = candidate.created_at` `:3532`,
   `evidence_digest = candidate.input_digest` `:3535`)
3. durable 소진 rung 집합 — `manage_execution.py:1316-1321` → `effect_store.py:3252-3279`
4. frame latch(in-process) — `manage_execution.py:1396-1398`(구현 `:988-1009`)
5. **선출** — `elect_secondary_read` `secondary.py:309-333`(호출 `service.py:742-747`)
6. 게이트 — `_eligible_same_reads` `secondary.py:274-306`
7. fact — `secondary_support_fact` `secondary.py:336-353`(호출 `service.py:748-752`)
8. **thesis-intact drop** — 이 tick 에 ≤P2 fact 가 어디든 있으면 read·fact 전부 소거
   (`service.py:761-771`·`:777-779`)
9. 권한 — `secondary_permission` `secondary.py:456-503`(호출 `service.py:858-870`)
10. 증량 조립 — **LADDER/PYRAMID 시도가 아무것도 못 냈을 때만** (`service.py:1251-1256`)

**멱등 키 원문** (`secondary.py:266-271`, prefix `:122`):
```python
def secondary_rung_id(scenario_id: str) -> str:
    """``secondary:<scenario_id>`` — the durable consumption identity of a secondary add."""
    return f"{SECONDARY_LEG_PREFIX}:{scenario_id}"
```

**🔴 갭 1 — 흐름이 집계되지 않는다. "가장 신선한 1건"만 소비된다.**

```python
# manage/secondary.py:305
surviving.sort(key=lambda item: (item.available_at, item.scenario_id), reverse=True)
# manage/secondary.py:333
return eligible[0] if eligible else None
# manage/secondary.py:381
return () if elected is None else (secondary_support_fact(frame, elected),)
```
계약 원문 (`secondary.py:37-38`): "**One fact per tick** — the lattice takes one action per tick, so
the freshest (latest `available_at`, `scenario_id` as the deterministic tiebreak) surviving read wins."

**동의하는 시나리오의 *개수*는 이 경로 어디에서도 계산되지 않는다** — count·consensus·breadth 항 전무.

**신선도 상한 다이얼 부재:** 유일한 두 경계는 (a) PIT `secondary.py:293-294`
`if read.available_at > frame.observed_at: continue  # lookahead` (b) 저장소의 liveness/expiry
(`scenario_store.py:704`). 관측된 age 는 **게이트가 아니라 증거로만** 실린다 —
`age_seconds:{age_seconds}` (`secondary.py:340`·`:350`; 원문 `:40-41` "freshness is *preserved as
evidence* rather than collapsed into a boolean").

**🔴 갭 2 — OPPOSITE 신호가 청산·축소에 0% 기여. "검토 후 조기청산" 경로 부재.**

두 독립 증명:

(a) 분류값의 유일 소비자가 그것을 버린다 (`secondary.py:287-291`).
    선언 의도 원문 (`secondary.py:13-16`):
    > `SecondaryRelation.OPPOSITE` — same symbol, opposite side. **Emits NOTHING here.** An opposite
    > signal is a REVERSE candidate, owned end-to-end by `auto_trade.manage.reverse` … Emitting any
    > 08 fact for it would smuggle a hedge into the support lane.

(b) reverse 기계도 반대 *시나리오*로 점화되지 않는다. `_open_reverse_proposal` 은
    `Situation.REVERSAL_EVIDENCE` 에서만 발화하고(`manage_execution.py:3337`), 그 상황은
    캔들+모멘텀+flow z 에서 유도되며 **시나리오/의견 입력이 전혀 없다**(`flow_facts.py:393-441`).
    그리고 코드 내 라이브 probe 주석: **`REVERSAL_EVIDENCE` 는 0회 발화**(`flow_facts.py:48`).

**따라서 평서문으로: 이미 롱을 든 심볼에 고확신 숏 시나리오가 새로 떠도 축소·트림·타이트닝·조기청산이
일어나지 않고, reverse proposal 조차 열리지 않는다.** 유일하게 도달 가능한 효과는 *나중에 진입
게이트에서 거부되는 것*이고, 그조차 다른 생산자(`REVERSAL_EVIDENCE`)가 이미 proposal 을 열어둔
경우에만 존재한다(`reverse.py:993-996`·`:1029-1032`).

**부수 확인 — reverse 평면(1,785행)의 라이브 지배 이력:** 코드 주석 증거상 0. 즉 §5 의 스위칭 설계는
"새 기계 신설"이 아니라 **이미 만들어졌으나 점화원이 없는 기계에 점화원을 붙이는 일**이다.

**🔴 갭 3 — 신호 도착의 durable 집계가 전무.**
`signal_count`·`arrival`·`signals_fired`·`fire_count`·`opposite_count` 전수 grep → **0건.**

durable 로 남는 것 / 안 남는 것:

| 항목 | 상태 |
|---|---|
| `manage_decisions.record_json` 의 `situation`·`suppressed_situations` | **남는다** — `secondary_signal_supports` 문자열이 tick 당 최대 1회 (`manage/journal.py:123`·`:127`·`:430`·`:434`) |
| 체결된 secondary 유닛 수 | **남는다** — `execution_order_facts.planned_add_leg_id` × fills (`effect_store.py:3252-3279`). 단 이것은 *행동한* 신호이지 *도착한* 신호가 아니다 |
| 선출된 read 의 정체·digest·관계·age | **안 남는다** — `evidence_refs` 는 `SituationFact` 로만 흐르고 `ManageDecisionRecord` 에 **`evidence_refs` 필드가 없다**(전 필드 `journal.py:109-192`). `secondary_scenario:<id>`·`evidence_digest:<...>`·`age_seconds:<...>` 전부 소실 |
| 비발화 사유 3종 | **안 남는다** — `logger.info` 만 (`service.py:1283-1312`·`:1408-1428` → `manage_execution.py:1400-1408`) |
| OPPOSITE·CORRELATED 분류 전부 | **아무것도 안 남는다** |
| `scan_dispositions` | 존재하나 **`position_id` 컬럼이 없다**(`learn/scan_disposition.py:631-669`) — "포지션 X 에 대해 몇 건이 발화했나"를 답할 수 없다 |

### 5.2 SignalFlow 설계

```
SignalFlow (durable, per position_id, append-only 관측 + 파생 요약)
  arrivals:  (observed_at, available_at, scenario_id, strategy_id, side, relation,
              evidence_digest, cell_graduated, cell_band, weapon_family)
  derived:   same_count_w · opposite_count_w      (창 w 내 고유 evidence_digest 기준)
             same_last_at · opposite_last_at
             same_diversity · opposite_diversity  (고유 strategy_id 수 / 발화 수)
             same_pressure · opposite_pressure    (§5.3 정규화)
```

**설계 결정 6개:**

1. **관측 대상 = 도착한 모든 관계** (SAME·OPPOSITE·CORRELATED·`None`). 현재 SAME 만 살아남는 필터
   (`secondary.py:290-291`)는 **선출용 필터로 유지**하고, SignalFlow 는 그 앞에서 전량을 기록한다 —
   필터를 완화하는 것이 아니라 **관측을 필터 앞으로 옮기는 것**.
2. **CORRELATED 를 도달 가능하게 만든다.** 현재는 `manage_execution.py:3516` 의 same-symbol 필터가
   분류기 앞에 있어 구조적으로 불가하다. SignalFlow 의 투영은 심볼 필터 **없이** 읽고, 그 대신
   현재 상관 맵이 전 심볼 단일 상수(`bootstrap.py:123`·`:206-207` `"crypto-majors"`)라는 사실을
   **정직하게 기록**한다(`cluster_map_degenerate=True`). 즉 CORRELATED 는 **관측만** 켜고 액션에
   쓰지 않는다 — 진짜 상관 맵이 없으면 그 신호는 정보가 아니다(§5.4-④).
3. **PIT 불변.** `available_at > frame.observed_at` 인 도착은 그 프레임의 흐름에 **집계되지 않는다**
   (`secondary.py:293-294` 규율을 집계에 그대로 승계). 창 w 내 집계는 **`available_at` 기준**이며
   wall `now` 를 쓰지 않는다.
4. **중복 제거 = `evidence_digest`.** 스캐너가 몇 tick 마다 새 `scenario_id` 를 발행하므로
   (ADD-1 사고의 근본 — `adds.py:143-147`) `scenario_id` 로 세면 같은 관측을 반복 계수한다.
   `evidence_digest = candidate.input_digest`(`manage_execution.py:3535`)가 **같은 관측인지**를
   구분하는 유일한 durable 키다. tick 내 dedup 은 이미 그렇게 한다(`secondary.py:299-301`) —
   SignalFlow 는 그것을 **창 전체로 확장**한다.
5. **durable 위치.** 새 테이블 `position_signal_arrivals(position_id, evidence_digest)` PK,
   `runtime.sqlite3`(effect store 파일 — reverse_store 와 같은 이유: `reverse_store.py:1-13`).
   `scenarios` 에 두지 않는다(reaper 대상 — §4.4). 파생 요약은 **저장하지 않고** 매 tick 이 테이블에서
   창 쿼리로 계산한다(보호부채와 같은 규약 — `effect_store.py:547-598`: 입력만 durable, 집계는 파생).
6. **저널.** `charter_digest` 와 같은 `_SPARSE_KEYS` lossless append 로 `signal_same_count` ·
   `signal_opposite_count` · `signal_opposite_pressure` 를 결정 행에 싣는다(`journal.py:503-516`).
   이것이 §5.1 갭 3(선출 read 정체 소실)을 함께 봉합한다.

### 5.3 "지속 발화"의 정의 — 기저율 정규화 (직관 하드코딩 금지)

**문제:** "몇 건/어느 창"을 상수로 박으면 그것은 즉시 §7.3 의 관습해다. DOGE 는 시간당 40건이
발화하고 BTC 는 3건일 수 있으며, TREND 국면은 RANGE 국면의 몇 배다.

**해법 = 그 (심볼 × 국면) 의 평상 발화율 대비 초과.** 분모는 이미 durable 로 존재한다:

```
λ̂(symbol, regime, side) = scan_dispositions 로부터의 평상 발화율
                           (learn/scan_disposition.py:631-669 — cell 튜플 :442-443)
```
`scan_dispositions` 는 `(symbol, strategy_id, side, frame)` 별 disposition 을 이미 durable 로
쌓는다(P2-D0-a 배치-6, `8c2a16d2`). **분모가 이미 수집되고 있다** — 새 수집 인프라 0.

```
pressure(side) = clamp01(  (observed_count_w − λ̂·w) / max(1, sqrt(λ̂·w))  / z_ref )
```

- 형태 = **Poisson z-score**. 창 w 에서 기대 발화 `λ̂·w`, 표준편차 `sqrt(λ̂·w)`. 관측이 기대를
  몇 표준편차 넘었나를 `z_ref` 로 정규화.
- `z_ref = 2.0` — `flow_facts.py` 의 기존 z 규약과 같은 축(`taker_flip_z = -1.5`, `oi_unwind_z = -2.5`,
  `flow_facts.py:93`·`:97`)에서 중간값을 취함. 08_manage/research.md §155-173 의 문헌 착지가 명시한
  "percentile/z 기반이 유일한 문헌-정합 방법(z−2.5→~0.6%)"의 직접 적용.
- **창 w 는 charter 가 소유한다**: `charter.signal_window = thesis TF × 20봉`. 절대 시계가 아니라
  그 포지션의 지평 단위 — scalp 의 20×3m = 60분, swing 의 20×1h = 20시간.
- **λ̂ 의 표본이 부족할 때**: shrinkage — `λ̂ = (prior·k + raw·n)/(k+n)`, prior = 그 국면 전 심볼 평균.
  `n→0` 이면 이론 prior, `n→∞` 이면 실측(PRINCIPLES §7-8②). 표본이 아예 없으면 **pressure = None →
  abstain**(fail-safe: 흐름 정보 없음이 액션을 만들지 않는다).
- ⚠️ **이 공식은 미검증 prior 다.** `z_ref`·`k`·창 배수 20 은 forward-tuning 대상이고, 실분포는
  `position_signal_arrivals` 표본이 쌓인 뒤에야 확정된다. 슬라이스 S6 은 **계측만**이고 액션 배선은
  S7 이다(§8).

### 5.4 OPPOSITE 신호의 품질 가중 — 판정

**질문:** 발화 무기의 셀 성적(CalibrationStore)으로 가중할 것인가? 미졸업 셀 문제와 어떻게 정합?

**실측 전제:**
- 셀 키 = `CellKey(strategy_id, regime, side, style)` 4축 (`learn/calibration.py:253-255`·`:489`)
- 상태 3개 = `BOOTSTRAP` · `ARMED_TIERED` · `DEMOTED` (`calibration.py:199-202`)
- 조회 = `lookup(cell_key, now, ...) -> EdgeEstimate` (Protocol `:303-312`, 구현 `:1302-1396`);
  졸업 여부 = `EdgeEstimate.graduated`(`scenario/edge.py:49`), 성적 = `calibration_band`(A/B/C `:1369`)·
  `n_eff` `:1371`·`net_r_lcb` `:1388`
- **🔴 오늘 모든 셀이 미졸업이다.** 원문 (`calibration.py:76-81`):
  > LIVE EFFECT OF THESE DIALS TODAY: none. Arming requires a stored monotonicity proof, and
  > `record_monotonicity_verification` has NO caller in the runtime … so every cell is ungraduated
  > and `lookup` returns the bootstrap edge regardless of these numbers.
- 미졸업 셀은 경제 게이트를 **스킵**한다 — 4지점: `risk/edge_policy.py:26-30`(졸업 검사 전 return) ·
  `risk/engine.py:109-113` · `scenario/arbiter.py:127-136` · `risk/management.py:196-200`.
  코드가 이 위험을 자인: `risk/models.py:70-72`.

**판정: 셀 성적으로 가중하지 않는다. 대신 2단 구조.**

1. **오늘 (전 셀 미졸업):** 품질 가중치 = **무기 다양성**뿐(§5.5). 셀 성적 가중을 배선하면
   `graduated=False` 에서 전부 동일 가중이 되어 **코드는 있고 효과는 0인 죽은 배선**이 된다
   (§3-O② 조용한 폴백의 정확한 형태). 대신 `cell_graduated`·`cell_band` 를 **arrival 행에 기록**해
   두어, 졸업이 켜지는 날 재계산 없이 소급 분석이 가능하게 한다.
2. **졸업 이후:** `opposite_pressure` 에 `w_cell = clamp(net_r_lcb 기반 배수, [0.5, 1.5])` 를 곱한다.
   단 이것은 **졸업 슬라이스의 일부**이고 이 설계의 슬라이스가 아니다 — 그리고 그때
   `DESIGN_PROFIT_BREAKTHROUGH.md:843`(이월 3b, feasibility 비용 단위 불일치, 졸업 전 수정 필수)와
   `:845`(3d, 미졸업 무기의 사이징 정책 기제 부재)가 선행조건이다. 이 문서는 그 의존을 **명시하고
   넘기지 않는다**(§8 선행조건 표).

### 5.5 반증 — 신호 흐름의 자기참조 루프 (owner 지적 4)

**위험:** 우리 무기들이 같은 관측(같은 kline·같은 VPVR·같은 flow)에서 발화하므로 SAME 다발이
"독립 증거"가 아니라 **같은 정보의 반복**일 수 있다. 이것은 엔진 상관 ρ̂ 문제의 재판이다.

**실측 — V3 에 상관 추정치가 없다:**
- `engine_corr_map`·`build_engine_corr_map`·`MIXING_RHO` 전수 grep → `00_auto_trade/src` **0건**.
  히트는 역사 문서뿐(`CLAUDE.md:234`(V2 purge 표기)·`ENV_FLAGS_HISTORY.md:460-461`·
  `01_flow_V3/03_strategy/plan.md:244`(미착수 계획 항)).
- `data/**/*corr*` → 파일 없음. V2 산출물 `data/engine_corr_map.json` **부재**.
- V3 의 유일한 ρ 유사 연산 = `learn/effective_n.py:52-57` — **한 셀의 실현 net-R 시계열 lag-1
  자기상관**(`n_eff = count·(1−ρ)/(1+ρ)`). 이것은 *결과의 시간 자기상관*이고 **무기 쌍 상관이 아니다.**
- 2번째 중복제거 축 = `_cluster_concurrent_n` (`effective_n.py:60-81`) — 정적 클러스터 라벨 내
  greedy 비중첩 카운팅. 그 라벨은 전 심볼 단일 상수(`bootstrap.py:123`·`:206-207`).
- 전략층 breadth 할인도 없다: `strategy/confluence.py` 에 `_breadth`·`confluence_score`·
  `confluence_grade` 심볼 부재(전수 grep 0). 유일 export = `combine_detections` `:105`, 한 전략 *내부*
  증거군 max 집계(`_group_scores` `:24-29`).
  ⚠️ `01_flow_V3/03_strategy/plan.md:244` 는 `confluence.py:37,42-54,223-225` 에 `_breadth` 가 있다고
  기술하는데 **워킹 트리와 불일치** — 그 계획 줄은 stale 이다(0-DOC 동기화 필요, §9 제안).

**방어 3단 (상관 추정 없이도 성립하는 것만):**

1. **무기 다양성 가중 (오늘 가능).**
   ```
   diversity(side) = |{strategy_id}| / count      ∈ (0, 1]
   effective_count = count × diversity^α ,  α = 1.0
   ```
   `α = 1.0` 은 **최대 보수**(같은 무기 10회 = 실효 1회). 이것은 상관 1.0 가정이므로 ρ̂ 없이도
   안전 방향이며, ρ̂ 가 생기면 `α` 를 내려 완화한다(반대 방향 갱신은 금지 — 상관을 낙관하는 방향으로
   자유롭게 움직이지 않는다).
2. **`evidence_digest` dedup (오늘 가능).** 같은 `input_digest` = 같은 관측 = 1회. 이것이 "스캐너가
   새 id 를 계속 뱉는" 축을 원천 차단한다(§5.2-4).
3. **비대칭 신뢰 (설계 원칙).** SAME 흐름은 **홀딩·불타기 근거로만**(리스크 증가 방향이므로 보수적으로
   — `effective_count` 를 쓴다), OPPOSITE 흐름은 **축소·조기청산 근거로**(리스크 감소 방향이므로
   `count` 도 허용하되 `diversity` 를 함께 기록해 사후 판정 가능하게). 즉 **자기참조 루프의 피해가
   큰 방향(증량)에만 최대 보수 할인을 적용**한다. 이것은 기존 fail-closed/fail-open 비대칭 규약과
   같은 축이다(`08_manage/research.md:24` "entry-like fail-closed, exit-like fail-open").

**정직 표기:** 이 3단 방어는 자기참조를 *완화*하지만 *측정하지 않는다*. 진짜 해결 = V3 무기쌍 상관
추정기이고, 그것은 별 슬라이스다(§8 후속). `α = 1.0` 은 그 부재를 보수적으로 메우는 것이며 **효과는
미측정**이다.

### 5.6 행동 매핑 — owner 열거 전부 커버 (안전 계약 안에서)

| 신호 흐름 | Outlook 반영 | 액션 | 기존 기계 |
|---|---|---|---|
| SAME 지속 발화 (`same_pressure` 高, diversity 高) | `alignment` ↑ | ① 홀딩 근거 승격 — `time_axis_hold_permitted` 의 3번째 grant 축 ② 불타기 점화 증거(charter add_ladder 게이트 통과 **전제**, 대체 아님) | `service.py:974-996`(hold grant) · `priority.py:175-179`(P5) |
| OPPOSITE 산발 (`opposite_pressure` 低) | `pressure` 기록만 | 없음 — 그림에 기록 | SignalFlow 저널 |
| OPPOSITE 지속/증강 (`opposite_pressure` ≥ `charter.opposite_pressure_threshold`) | `alignment` ↓ → `stage = DIVERGING` | ①**부분청산** ②**조기청산** ③**스위칭** — §5.7 판정 순서 | `ADVERSE_LIQUIDITY_SHIFT`(P2 `PARTIAL_EXIT`) · `REVERSAL_EVIDENCE`(P2 `EXIT_ONLY`) → 기존 `ReverseProposal` |
| CORRELATED | 기록만(`cluster_map_degenerate` 라벨 동반) | 없음 | — |

**🔴 헤지는 불가 — owner 열거 중 "햇징 포지션 구축"에 대한 정직한 답:**
venue 가 one-way 여서 동시 롱숏이 물리적으로 불가하다. 기존 판정 인용
(memory `project_hedge_deferred_oneway_blocker`): binance_virtual 데모 one-way 확정
(`binance_virtual.py:579-580`, probed 2026-06-04) · paper_broker 반대측 non-reduce → 기존 LONG 에 qty
가산 = 포지션 손상(`paper_broker.py:261-263`). 두 파일 모두 V2 purge(`5dbc104`) 대상이지만 **판정은
유효**하다 — V3 `execute/shadow.py` 도 단일 포지션 모델이며, `manage/intent.py:203-206` 의 ADD 는
부모 포지션에 fold 된다(반대측 leg 생성 경로 0).

**→ 따라서 "헤지"의 정확한 등가물은 `PARTIAL_EXIT`(부분청산)다.** 헤지 비율 HR 로 노출을 HR 만큼
줄이는 것과 수량을 HR 만큼 줄이는 것은 one-way venue 에서 **경제적으로 동일**하고, 후자는 수수료가
절반이며 보호주문 회계가 깨지지 않는다. 이 문서는 "헤지 구축"을 **부분청산으로 번역해 구현**하고,
그것이 owner 발화의 축소가 아니라 venue 제약 하의 정확한 실현임을 명시한다(§3-O③ — 대체 산출물은
비교 후).

### 5.7 스위칭의 안전 계약 — 판정

**판정: 반대 진입은 기존 `ReverseProposal` 기계를 그대로 경유한다. 신설 0. 원자성은 요구하지 않는다.**

근거:

1. **기계가 이미 완비다** — `manage/reverse.py`(1,174행) + `infra/reverse_store.py`(611행) +
   진입 게이트 `app/entry_execution.py:499-648`. 상태기계 7개(`reverse.py:111-121`), CAS
   (`reverse_store.py:426`), 전이 로그(`reverse_proposal_transitions` `:86-100`), terminal-proof
   sweep(`manage_execution.py:3029-3207`). **점화원만 없다**(§5.1-b: `REVERSAL_EVIDENCE` 0회).
2. **점화원 추가 방식** — SignalFlow 의 `opposite_pressure` 를 `REVERSAL_EVIDENCE` 의
   **4번째 카테고리**로 넣는다. 현행 게이트 = "이질 카테고리 ≥3 합류"(`flow_facts.py:426-427`;
   문헌 착지 `08_manage/research.md:169-171`). 신호 흐름은 ①상위TF 반전패턴+볼륨 ②모멘텀 붕괴
   ③flow 인자와 **명백히 이질적인** 4번째 축이므로 그 합류 규약에 정합하게 편입된다.
   ⚠️ **≥3 요구를 완화하지 않는다** — 흐름이 3개 중 하나를 대체하는 것이 아니라 후보를 4개로
   늘려 "3 중 어느 3" 의 조합을 넓히는 것. 이 구분이 load-bearing 하다(과차단 완화 ≠ 게이트 제거).
3. **원자성 불요 — 오히려 금지.** 현행은 명시적으로 2~3개 별 트랜잭션·별 tick 이다:
   flatten 과 reverse 부기가 별 durable write (`manage_execution.py:2172-2198`, 실패는
   `_reverse_bookkeeping` 이 삼킴 `:3291-3315`), 재진입은 완전히 다른 레인·후속 tick
   (`app/entry_execution.py`), terminal-proof sweep 자체가 "3 reads, not one transaction"(`:3039-3050`).
   원문 (`reverse.py:40-47`):
   > it never blocks or delays a risk-REDUCING action. … A permitted reverse still re-enters through
   > the ordinary `03 -> 06 -> 07` path with its own fresh scenario, edge, feasibility and risk
   > approval — this module grants *permission*, not sizing;

   그리고 `manage_execution.py:2166-2171`: proposal 을 reduce **전에** 여는 이유는 크래시 창 봉합이며
   "no exit path reads it (구조확정 2 — nothing may delay a risk-reducing action)".
   **원자성을 요구하면 청산이 재진입 성공에 인질이 된다** — 구조확정 2 위반. 판정: 비원자 유지.
4. **PIT 재검증 유지** — `scenario_available_at > exit_terminal_at` **strict** 이중 강제
   (`reverse.py:568-570`·`:884-886`; 시계 불가 → 거부 `:882-883`·`:1079-1084`). 즉 "청산 후 새로 뜬"
   시나리오만 반대 진입 자격이 있다. 흐름 압력이 이 규율을 우회하지 못한다.
5. **판정 순서 (부분청산 → 조기청산 → 스위칭)** — charter 가 선언하고 outlook 이 고른다:
   - `opposite_pressure ≥ θ₁` → `ADVERSE_LIQUIDITY_SHIFT`(P2 `PARTIAL_EXIT`) 축에 흐름 인자 가산
   - `opposite_pressure ≥ θ₂` **AND** `signal_health` 하락 → 조기청산(기존 P2/P3 경로)
   - `opposite_pressure ≥ θ₂` **AND** `REVERSAL_EVIDENCE` 3카테고리 합류 → `EXIT_ONLY` + proposal
   - θ₁ < θ₂; 두 값은 `charter` 가 thesis_kind 별로 소유(MR 은 반대 신호에 관용적이어야 한다 —
     페이드는 정의상 역추세이므로 반대 신호가 상시 존재한다. **이것이 thesis 별 문턱이 필수인 이유다**)


## 6. ③ PositionOutlook — 큰 그림

> owner: "뭐 어디 닿으면 딱 하는게 아니라 포지션을 관찰하면서 시장도 파악하면서 **큰 그림을 계속
> 대충 그리면서 그 그림대로** 포지션 관리를 할 수 있도록."

"대충"이 load-bearing 하다 — 정밀한 예측이 아니라 **거친 서사**이고, 액션은 그 서사와 도면의
**정합/이탈**에서 나온다.

### 6.1 무엇을 담나 — 기존 부품의 합성 (신규 지표 발명 최소화)

```
PositionOutlook (매 tick 산출 · 저널링 · durable 추가 상태 1개뿐)
  stage        : LifecycleState              ← 기존 그대로 재사용 (신규 enum 0)
  conformance  : float ∈ [-1,+1]             ← 신규 합성 (아래 6.2)
  alignment    : Optional[float] ∈ [-1,+1]   ← SignalFlow same_pressure − opposite_pressure (§5.3)
  drift        : Optional[float] ∈ [0,+∞)    ← giveback / charter.giveback_cap_r
  room         : Optional[float]             ← barrier room / charter.min_room_atr
  revision     : int                         ← 저널의 직전 행에서 +1 (monotone)
  observed_at / available_at                 ← frame watermark (PIT)
  reason       : str                         ← "no_evidence" | "composed" (conviction 규약 미러)
```

**모든 입력이 이미 계산된다 — 새 관측 배선 0:**

| 입력 | 출처 | `file:line` |
|---|---|---|
| `LifecycleState` | 기존 reducer, tick 당 1회 분류 후 전 소비자에 주입 | `manage/lifecycle.py:275-326`(호출 `service.py:948-956`) |
| `signal_health` | thesis_kind 별 aliveness ∈[0,1] | `manage/signal_health.py:106-114` |
| `Conviction.delta` · `contributions` · `n_groups` | 6군 present-only 가중 합성 | `manage/conviction.py:186-222` |
| `favorable_r` · `max_favorable_r` | R 좌표 + durable peak | `manage_execution.py:270-317`·`1940-1963` |
| `birth_regime` vs `current_regime` | 기존 `REGIME_TRANSITION` 축 | `soft_facts.py:333-339`·`manage_execution.py:1346`·`:1352` |
| `PyramidStructureReads` | `continuation_break`·`barrier_room_ok`·`forward_barrier`·`forward_barrier_near_edge`·`barrier_room_unjudged`·`continuation_caution` | `manage/barrier_facts.py:193-241` |
| SignalFlow 압력·다양성 | §5 | 신규(§5.2) |
| **접근의 성격** | `classify_approach_character(htf_candles, side)` — **순수 함수, 이미 존재, 08 미소비** | `strategy/pattern_primitives.py:684-730`; 배선 판정 §3.4 |
| `charter` | 기준선 | §4 |

**§3.2 등뼈와의 관계:** Outlook 은 **판단층 그 자체**다. 층 1(벨)이 층 1 후보를 제기하면 Outlook 이
이 표의 8개 입력을 합성해 무엇을 할지 고른다. Outlook 은 어떤 벨도 스스로 울리지 않는다(생산자 아님).

**🔴 입력 품질 경고 2건 (문헌 조사 결과 — 기존 conviction 입력의 결함, 침묵 금지 §3-J):**

이 표의 `Conviction.delta` 는 `momentum_value` 를 최상위 가중으로 쓰고, 그 momentum 은
`trend_quality = mean(clip01(ADX/25), clip01((H−0.5)/0.05))` 로 스케일된다
(`manage/evidence.py:99-143`·`:297-337`; `adx_trend_ref = 25.0` `:116`, `hurst_random 0.5`·
`hurst_trend 0.55` `:119-120`). 두 축 모두 문헌 검증에서 실패했다:

| 축 | 문헌 verdict | 근거 |
|---|---|---|
| **Hurst 임계 0.5/0.55** | 🔴 **단기 윈도에서 사용 불가.** Barunik & Kristoufek (2010) *Physica A* 389(18):3844–3855, 1,000회 몬테카를로: 순수 가우시안 랜덤워크에서 **N=512 일 때 E[Ĥ] = 0.5627, 95% 구간 (0.4088, 0.7179)** — 편향 +0.063, 함축 SE ≈ 0.079. **512관측에서 "랜덤워크 아님"을 95% 로 기각하려면 Ĥ > 0.718 이 필요하다.** 우리 임계 0.55 는 랜덤워크 분포 **한복판**이다. 그리고 논문이 명시: *"the standard deviations of the estimates do not obey the square root law"* → **더 짧은 윈도로 SE 를 외삽할 수 없다.** 유지하려면 R/S 대신 **GHE**(최저 분산·편향) | 3m 512봉 ≈ 25시간 |
| **ADX > 25 = 추세** | 🔴 **Wilder 주장으로서 UNSUPPORTED.** Wilder 의 25/20 경험치는 **ADX 가 아니라 CSI/ADXR** 에 대해, **어느 상품을 거래할지 고르는 시장-선택 필터**로 제시됐고, 1970년대 일봉 차트 육안 검사에서 나왔다(통계 검정 0). 지표·목적·시간축이 모두 다르다. 그리고 ADX 의 추세 지속 예측력에 대한 **peer-reviewed 검정은 조사에서 0건** | 지표 오용 |

**Outlook 설계에 대한 함의 (이 문서가 채택하는 것):**
1. **`c_approach` 를 최상위 가중으로 둔 판정이 이 발견으로 강화된다**(§6.2) — 접근의 성격은 5년
   n=5,009 실측 근거가 있고, Hurst·ADX 는 없다. **증거 강도로 가중한다**는 원칙의 일관 적용이다.
2. **개선 제안(이 설계의 범위 밖, §9 등재):** Hurst 를 **Lo & MacKinlay (1988) *RFS* 1(1):41–66 의
   heteroskedasticity-consistent variance ratio** 로 교체 — `Z(k) = (VR(k)−1)/√φ*(k)` 는 **우리 실제
   표본 크기에서 닫힌 형식 SE** 를 주고 이분산 강건 변형을 갖는다(크립토 ARCH 에 필수). 점추정치가
   아니라 **Z(t-유사량)에 조건**한다. ⚠️ 유한표본 크기 왜곡이 알려져 있어(Cecchetti & Lam 1989)
   임계값은 자체 봉 부트스트랩으로 캘리브레이션.
3. **상태변수 품질 서열(문헌 종합):** 실현변동성 percentile ≫ 이분산 강건 variance ratio > ADX ≫
   단기 Hurst(사용 불가). ⚠️ 단 "vol percentile 로 청산 공격성을 달리한다"는 **특정 주장 자체는
   미입증**이며, 가장 가까운 크립토 검정은 **음성**이다(부록 D-5).

### 6.2 `conformance` — "그림대로 가고 있나"의 정의

conformance 는 **charter 가 예상한 전개와 실제 전개의 차이**다. charter 가 있어야 정의되므로 ②가 ③의
선행조건이다(이 순서가 슬라이스 순서를 정한다 — §8).

```
conformance = Σ(cᵢ · wᵢ) / Σ(wᵢ)          # present-only 재정규화 (conviction.py:186-222 와 동일 규약)

c_thesis    = 2·(signal_health / charter.hold_full_health) − 1        clamp[-1,+1]
c_progress  = 2·clamp01(max_favorable_r / charter.proof_r) − 1
c_giveback  = 1 − 2·clamp01(drift)                                    # drift = giveback / charter.giveback_cap_r
c_regime    = +1 if current_regime == birth_regime else −1            # 기존 REGIME_TRANSITION 과 같은 축
c_structure = +1 if continuation_intact and barrier_room_ok else (0 if barrier_room_unjudged else −1)
c_flow      = alignment                                               # None 이면 결측 → drop
c_approach  = +1 if (approach.predicts == "hold"  and approach.thesis_aligned) else
              −1 if (approach.predicts == "break" and not approach.thesis_aligned) else 0
              # approach is None (htf 21봉 미만) → 결측 → drop.  §3.4 배선

w = (thesis 1.0 · giveback 1.0 · approach 1.0 · progress 0.6 · structure 0.6 · regime 0.4 · flow 0.4)
```

**가중치 근거 (0-A — 직관 아님):**
- `thesis 1.0` · `giveback 1.0` = 이 시스템이 이미 최상위로 취급하는 두 축. `signal_health` 는 P3
  `SIGNAL_DECAY` 의 유일 입력이고(`signal_exit.py:404-429`), giveback 은 `EXHAUSTION_GIVEBACK` 과
  lifecycle `EXHAUSTION` 의 유일 판정자(`lifecycle.py:78-82`)다.
- `approach 1.0` = **이 문서에서 유일하게 5년 실측 근거가 있는 축**(§3.2 표: 69~82% 변별 vs base rate
  60/38). `momentum 1.0`(Kaminski-Lo peer-reviewed 앵커, `conviction.py:83-85`)과 같은 최상위 티어에
  두는 이유가 정확히 같다 — **증거 강도로 가중한다.** ⚠️ 단 그 실측은 *레벨 터치 이벤트* 코호트의
  것이므로, 레벨 터치가 없는 tick 에서는 `approaching` 이 6봉 speed 부호로만 유도되어 정보가 옅다.
  따라서 이 축은 **벨이 울린 tick(레벨 터치 계열 fact 발화)에서만 가중 1.0, 그 외 tick 에서는 0.4**로
  둔다 — 근거 코호트 밖에서 실측 가중을 쓰지 않는다(§3-G 측정 환경 ≠ 실제 로직).
- `progress 0.6` · `structure 0.6` = `DEFAULT_GROUP_WEIGHTS` 의 STRUCTURE 가중(0.6, `conviction.py:98`)과
  동일 티어. 근거 원문 계보: "structure 0.6 — retail-lore leaning, no peer review -> backbone demoted"
  (`conviction.py:87`).
- `regime 0.4` · `flow 0.4` = 같은 표의 VOLUME_FLOW/DERIVATIVES 티어(0.4, `conviction.py:99-100`).
- **전부 forward-reweight prior** (09 IC 대상). `conviction.py:94` 와 동일한 정직 표기 —
  "These are forward-reweight targets (09 IC), not final constants."

**결측 정책 = conviction 과 동일하게 present-only 재정규화** (`conviction.py:32-37`): 결측 축은 drop 되고
가중치가 재정규화된다. 전부 결측 → `conformance = 0.0`, `reason = "no_evidence"`. **결측이 0 으로
희석되어 판단을 오염시키지 않는다.**

### 6.3 갱신 규칙과 durable 여부 — 판정

**판정: Outlook 은 매 tick 파생·저널링된다. 새 durable 상태는 `conformance_trough` 1개뿐이다.**

근거 — 과거 사고에서 나온 명시적 설계 교훈 인용
(`~/aibrain/domains/invest/stocks/auto-trading/05_포지션관리.md:43-46`, STOCKBOT_V3 Risk Reviewer MAJOR
2026-05-29):

> PHASES 초안의 `DANGER` 상태는 **의도적으로 라이프사이클 상태로 영속하지 않는다**. 피드 신뢰성은
> 틱-단위 속성이지 라이프사이클 국면이 아니다. 나쁜 틱 = `HOLD`(상태 무변경) → 다음 좋은 틱에 관리
> 재개. `DANGER` 영속 시 한 번의 stale 틱이 익절을 영구히 죽이는 **흡수 트랩**이 됨.

Outlook 을 authoritative durable 상태로 만들면 정확히 그 트랩이 재현된다 — 한 번의 나쁜 tick 이
`conformance` 를 음수로 박아 그 포지션의 P3~P5 를 영구히 잠근다. 따라서:

| 항목 | 결정 | 기제 |
|---|---|---|
| `stage`·`conformance`·`alignment`·`drift`·`room` | **매 tick 재계산** (권위 아님) | 기존 lifecycle reducer 와 동일 규약(`lifecycle.py:275-326`) |
| 직전 tick 의 outlook (hysteresis 입력) | **저널에서 읽는다 — 새 저장소 0** | `latest_record_for_position`(`decision_journal.py:323`) ← 이미 `LifecyclePendingFacts.prior` 가 쓰는 정확한 경로(`manage_execution.py:2007-2036`). `_SPARSE_KEYS` lossless append 로 `outlook_stage`·`outlook_conformance`·`outlook_revision` 추가(`journal.py:503-516`) |
| `conformance_trough` (최악 정합도) | **durable 1컬럼** — 단조 감소 extremum | `peak_favorable_price` 와 **완전 동형**: `note_position_mark` 의 단조 `CASE … max/min` 패턴(`effect_store.py:2712-2723`), 멱등·크래시 안전(`:2697-2706`). 컬럼 추가는 §4.4 마이그레이션 선례 |
| hysteresis | `stage` 진입/해제 문턱 분리; **P0/P1 은 debounce 0** | 계약 원문 `Goal.md:57` "상태 진입/해제에는 hysteresis/cooldown을 적용하지만 P0/P1 hard event는 debounce하지 않는다" |

`conformance_trough` 가 durable 이어야 하는 이유 하나: **"그림에서 한 번 크게 벗어났다"는 사실은
회복 후에도 관리에 남아야 한다**(회복한 포지션은 처음부터 순항한 포지션과 같지 않다). 이것을 durable
extremum 으로 두면 흡수 트랩이 되지 않는다 — trough 는 *액션을 차단하지 않고* charter 의 add ladder
점화 조건을 한 단계 보수화하는 데만 쓰인다(§8 S7). 부작용이 단조·유계·감사가능.

**PIT / lookahead 규율:**
- Outlook 은 **그 tick 의 관측만** 쓴다. 전 입력이 `frame.observed_at` watermark 아래에서 읽힌 값이며
  (`ports.py:16-19` "No I/O happens here"), SignalFlow 창 집계도 `available_at ≤ frame.observed_at`
  으로 잘린다(§5.2-3).
- 닫힌봉 계약 상속: `_validate_closed_bars`(`service.py:486-500`)가 이미 lookahead 를 막고, Outlook 은
  그 검증을 통과한 시리즈만 소비한다.
- 저널의 `available_at` 규약(`journal.py:113-121`)을 그대로 쓴다 — outlook 파생값이 kill 지식을
  운반하지 않으므로 `available_at = observed_at`.

### 6.4 액션 결정이 어떻게 바뀌나 — **격자는 버리지 않고 재해석한다**

현행 (실측): resolver 는 완전 stateless 다. `resolve_manage_action`(`priority.py:275-513`)은 이 tick 의
`facts` + 불리언 플래그만 받고 직전 결정을 읽지 않으며, `_POLICY` 의 어떤 행도 이력을 참조하지 않는다.
그리고 conviction 의 영향력은 **불리언 1개**로 붕괴된다:

```python
# manage/service.py:961
conviction_permits_alternate = conviction.n_groups > 0 and conviction.is_alive()
```

`is_alive(θ=0.0)` = `delta >= 0`(`conviction.py:144-147`). 즉 delta 0.01 과 0.95 가 동일하게 취급된다.
**여기가 "그림대로 관리"가 들어갈 단 하나의 자리다.**

**변경 = 그 불리언을 outlook-유도 등급으로 교체. 격자·정책표·라우팅은 불변.**

| 계층 | 변경 | 불변 근거 |
|---|---|---|
| **P0 · P1** | **변경 0.** outlook·signalflow·charter 는 입력조차 되지 않는다 | `priority.py:194-221` 이 P0/P1 에 `conviction_action` 존재를 **import 시점에 금지**한다. 타입으로 차단되는 구조 유지 — 트리거 즉응이 옳은 계층(`Goal.md:54` "상위 priority 는 하위 conviction·LLM confidence·예상 수익으로 상쇄되지 않는다") |
| **P2 · P3 degree** | `conviction_permits_alternate` → `degree_permits_alternate` (등급) | 이미 `EXIT_OR_REDUCE` 류가 "보수 base + conviction 이 허용할 때만 완화"로 설계돼 있고(`Goal.md:148-150`), 완화 하한 = 동시 발화한 suppressed fact 가 요구하는 최강 risk-reduction rank. **그 하한 규약을 그대로 유지**하고 완화 *판정자*만 교체 |
| **P3 fraction** | `tp1_scaleout_fraction`·`signal_exit_fraction` 의 conviction 변조를 outlook 변조로 | `payoff.py:911-920`·`signal_exit.py:277-369` 의 기존 seam. 공식 형태 불변, 입력만 `delta` → `conformance` |
| **P4 hold grant** | `time_axis_hold_permitted` 에 3번째 grant 축(SignalFlow alignment) 추가 | `service.py:974-996` 이 이미 2축 OR(macro grant + thesis-alive grant)이고 "deepest floor wins". 3번째 축은 같은 형태의 추가 |
| **P5 add ignition** | `add_favorability` 3인자 블렌드에 `conformance` 를 4번째 인자로 | `adds.py:532-569` 가 이미 present-only 가중 블렌드 + fail-closed(`favorability_floor`). 인자 추가는 그 구조의 자연 확장 |
| **격자 순서·정책표·라우팅** | **변경 0** | `priority.py:42-191` `_POLICY` · `ACTION_RISK_ORDER`(`models.py:237-247`) · `ACTION_ROUTE`(`models.py:254-264`) + totality guard(`models.py:266-284`) 전부 불변 |

**"어디 닿으면 딱" → "그림대로"의 정확한 기계적 의미:**

좌표 도달은 이미 **판단 개시 사실**로 강등되어 있다(MF7, 2026-07-26): `TARGET_ZONE_REACHED` ·
`INVALIDATION_ZONE_APPROACHED` 가 P4 `HOLD` 로 들어오고 실제 축소·홀드·추가는 전 신호 맥락이 고른다
(`manage/zone_facts.py:18-67`; 문헌 근거 = Gârleanu & Pedersen JF 2013 aim-portfolio 부분조정,
`08_manage/research.md:189-193`). **owner 의 "어디 닿으면 딱 하는게 아니라"는 이미 절반 구현됐다.**

> ⚠️ **2026-09-03 정정 (M1-2 — 이 문단의 전제가 라이브에서 반증됨).** "실제 축소·홀드·추가는 전 신호
> 맥락이 고른다"는 전제가 성립하지 않았다: manage 저널 3,582행에서 실제 액션은 13건(0.36%)이고
> `TARGET_ZONE_REACHED` 의 다른 맥락 소비자는 아무것도 고르지 않았다. P4 `HOLD` 는 격자 구조상 어떤
> 액션도 만들 수 없으므로 "판단 개시"에는 **판단할 액션 후보가 최소 2개** 필요하다. 그래서
> `TARGET_ZONE_REACHED` 는 `(base=PARTIAL_EXIT, conviction_action=TIGHTEN_STOP)` 로 승격됐다 —
> 좌표가 판단을 열고 **degree/outlook 이 가지를 고른다**는 이 절의 원칙은 그대로이고(오히려 이제야
> 실제로 집행된다), 바뀐 것은 고를 대상이 생겼다는 점이다. `INVALIDATION_ZONE_APPROACHED` 는 P4
> `HOLD` 유지(기각 근거 = `priority._POLICY` 의 M1-3 판정 주석). 위 "격자 순서·정책표·라우팅 변경 0"
> 행은 **S10 슬라이스 자체의 스코프 선언**이지 정책표의 영구 동결이 아니다.
남은 절반 = 그 판단을 하는 주체가 "이 tick 의 불리언"이 아니라 "지속된 그림"이 되는 것 — 이 절이 그것이다.

**기각한 대안 2개:**
- **신규 action / 신규 Situation 추가** — 기각. 26 Situation × 9 action 으로 owner 열거(물타기·불타기·
  손절·익절·홀딩·조기청산·조기익절)가 전부 표현된다(§부록 B 매핑). 새 action 은 `ACTION_ROUTE`·
  `ACTION_RISK_ORDER`·`_POLICY` 를 동시에 늘려 중복 주문경로가 된다(`research.md:226` 이 같은 이유로
  `ZoneJudgmentPolicy` 를 기각한 선례).
- **Outlook 을 hard gate 로** — 기각. conviction 을 hard gate 로 만들지 않은 이유와 동일
  (`conviction.py:3-8`·`research.md:121` "구조 무효를 높은 conviction 으로 무시" 기각). Outlook 은
  **degree 만** 정하고 어떤 하드 사실도 상쇄하지 못한다. 타입으로 강제: Outlook 은 P0/P1 resolver
  경로에 파라미터로 전달되지 않는다.


## 7. 반증 — 이 설계가 틀릴 수 있는 지점

> 이 캠페인에서 lead 의 가설이 **4회 반증됐다**(포획률 병목 재정의 2회 · R-UNIT-1 · bare 86% 전제 ·
> B1 근본원인). 그 이력을 존중해 이 절을 형식적으로 쓰지 않는다.

### 7.1 이 구조가 과적합 표면을 늘리는가 — 자유도 회계

**공격:** "포지션마다 문턱이 다르면 파라미터가 폭발한다. 120 포지션 × 12 문턱 = 1,440 자유도."

**방어 — 자유도는 *조정 가능한 수*이지 *산출되는 값의 수*가 아니다.** charter 의 각 필드는

```
charter_field = book_constant × f(관측량)
```

형태이며 `book_constant` 는 **여전히 1개**이고 `f` 는 **닫힌 형식의 고정 함수**다. 조정 가능한 것은
`book_constant` 와 `f` 의 앵커(`κ_ref = 2.0` 등) 뿐이다. 즉:

| | 현행 | charter 도입 후 | 증분 |
|---|---|---|---|
| 조정 가능한 수(자유도) | 12 상수 | 12 상수 + 5 앵커(`κ_ref`·`h(kind)` 3값·`z_ref`) | **+5** |
| 산출되는 값의 수 | 12 (전 포지션 동일) | 12 × N 포지션 | 자유도 아님(**결정론적 파생**) |

**"결정론적 파생은 자유도가 아니다"의 검증 기준 3개** (이 설계가 스스로에게 부과하는 것):

1. **재현 검증** — 같은 탄생 지형이면 같은 charter 가 나온다. `charter_digest` 가 그것을 기계로
   증명한다(같은 입력 → 같은 digest). 테스트: 지형 튜플을 고정하고 charter 를 100회 생성해 digest
   1개.
2. **단조 검증** — 각 `f` 는 그 정규화 인자에 대해 단조여야 한다. 비단조면 그것은 정규화가 아니라
   숨은 자유도다. 테스트: `κ` 를 격자 스윕해 `proof_r` 가 단조 감소함을 확인(§4.2 F1 의 `g(κ)`).
3. **degenerate 검증** — 모든 `f ≡ 1` 로 두면 **현행 거동과 byte-identical** 이어야 한다. 이것이
   "값을 바꾼 게 아니라 단위를 바꿨다"의 실효 증명이다. 테스트: charter 를 identity 로 주입한 런이
   기존 회귀 스위트를 전부 통과.

세 검증 중 하나라도 실패하면 그것은 **정규화가 아니라 새 파라미터**이고, 그 필드는 charter 에서
빼야 한다. (검증 3번은 §8 의 모든 슬라이스가 통과해야 하는 게이트로 편입한다.)

**🔴 그런데 문헌 대조 결과 이 방어의 절반이 반증됐다 — 반드시 읽어야 하는 정정 (§7.1-b):**

외부 문헌 조사(다출처 적대 교차)가 위 논증을 두 갈래로 갈랐다.

**(a) "심볼별 자유 파라미터 = 다중검정 인플레이션" — CONFIRMED, 정량적으로. 이것이 가장 강한 근거다.**

Bailey · Borwein · López de Prado · Zhu, "Pseudo-Mathematics and Financial Charlatanism,"
*Notices of the AMS* 61(5), 2014, 458–471 (무료: ams.org/notices/201405/rnoti-p458.pdf).
**N 세는 법이 원문에 명시**되어 있다:

> Consider a one-parameter model that may adopt two possible values… Overfitting will be difficult,
> because N = 2. Let's say that we make the model more complex by adding four more parameters so that
> the total number of parameters becomes 5, i.e., **N = 2⁵ = 32**… A relatively simple strategy with
> just seven binomial independent parameters offers **N = 2⁷ = 128 trials**.

**`N = ∏(파라미터별 탐색 값의 수)`.** 우리 경우: 전역 상수 1개 × 5값 = **N=5** vs 6심볼 × 5값 =
**5⁶ = 15,625**. 그리고 기대 최대 SR `E[max_N] ≈ (1−γ)Z⁻¹[1−1/N] + γZ⁻¹[1−1/(Ne)]`, γ=0.5772…
(Proposition 1) — N=128 이면 무작위 전략의 IS Sharpe 기대값이 **2.6**을 넘는다. 즉 관습해
(심볼별 dict, §7.3)는 **정량적으로 파산**이다.

**(b) "정규화는 자유도를 늘리지 않는다" — 🔴 CONTESTED. 보편 명제로는 성립하지 않는다.**

세 가지 반증을 정직하게 옮긴다:

1. **Ye (1998), *JASA* 93(441):120–131 의 GDF** = `Σᵢ ∂ŷᵢ/∂yᵢ`. **고정 공변량**의 결정론적 전단사
   변환은 GDF 를 정확히 불변으로 둔다 — 여기까지는 (b) 를 지지한다. **그런데 ATR 은 P&L 을 만드는
   바로 그 가격 시계열에서 계산된다.** 변환이 `y ↦ ŷ(y, ATR(y))` 이므로 `∂ŷᵢ/∂yᵢ` 에 ATR 경유
   2차항이 붙고 **GDF 불변이 보장되지 않는다.** 즉 변동성 정규화는 Ye 가 "자유도를 소비한다"고
   분류한 **데이터 의존 변환** 계열이다. (이 추론은 문헌에 문장으로 존재하지 않고 Ye 의 정의에서
   유도한 것 — 그렇게 표기한다.)
2. **"재파라미터화가 실효 자유도를 바꿀 수 없다"는 일반 명제는 거짓이다.** DIC 는 재파라미터화에
   불변이 아니고 실효 파라미터 수가 음수·불안정해질 수 있다(같은 모델을 나타내면서 다른 값).
3. **Pardo(2008, pp.130–131)의 자유도 회계는 (b) 에 정면으로 반한다** — DoF = 관측 수 − 지표·신호·
   규칙이 소비하는 관측 수. 그 기준으로 `k × ATR(14)` 는 **15 DoF** 를 쓰고 고정 퍼센트 스톱은
   ~1 을 쓴다.

**⇒ 정직한 재정식화(이 문서가 채택하는 것):**
**(b) 는 탐색 차원(Bailey 의 N)을 늘리지 않지만 관측을 소비한다(Pardo 의 DF). 둘은 다른 복잡도
개념이고, 이 설계는 전자에 기댄다.** 그리고 **다음 두 조건을 코드로 강제해야만** 그 기댐이 유효하다:

| 조건 | 강제 방법 |
|---|---|
| ATR **추정자·룩백·배수**를 사전 고정하고 절대 스윕하지 않는다 (추정자 6종 × 룩백 5 × 배수 6 = **120 trials** — 심볼별 자유 스톱 6보다 나쁘다) | `charter` 의 정규화 인자(`atr_period=14`·`κ_ref`·`h(kind)`)를 **`NUMERIC_TUNING_KEYS` 에 등록하지 않는다.** 등록하면 그것이 곧 스윕 차원이고 (b) 가 무효화된다. 이는 기존 관행과 정합한다 — `_DEFAULT_PROOF_R`·`_DEFAULT_GIVEBACK_CAP`·`min_stop_atr_mult` 는 이미 **의도적 비노출**이다(`payoff.py:326-329`·`infra/config.py:258-264`) |
| Harvey·Liu·Zhu(2016) *RFS* 29(1) 의 완화 조항을 실제로 충족한다 — 원문: *"a factor developed from **first principles** should have a lower threshold t-statistic than a factor that is discovered as a purely empirical exercise."* | charter 의 모든 `f` 는 **선행 원리에서 유도**되고(Turtle ½N·수수료 왕복·노이즈 바닥) 데이터 스윕에서 나오지 않는다. §4.2 의 각 필드가 계보 주석을 갖는 이유가 이것이다 |

**⭐ 그리고 진짜 방어는 다른 곳에 있다 — 계층적 shrinkage(부분 풀링).**

- **Hodges & Sargent (2001), *Biometrika* 88(2):367–379** — 표제 결과가 문자 그대로 이 설계의 주장이다:
  **"The number of degrees of freedom is often much smaller than the number of parameters."**
  공유 prior 아래 J 개의 개체별 파라미터는 실효 복잡도 `ρ` 가 **1 과 J 사이에 엄격히 놓인다**
  (개체간 분산 → 0 이면 1, → ∞ 이면 J).
- **Gelman · Hill · Yajima (2012), *JREE* 5(2):189–211** — 원문: *"the problem of multiple comparisons
  can disappear entirely when viewed from a hierarchical Bayesian perspective… Multilevel models
  perform partial pooling… multilevel models address the multiple comparisons problem and also yield
  more efficient estimates, especially in settings with low group-level variation."* 보정 계수
  `1/√(1 + σ_ȳ²/σ_θ²)` 는 **항상 1 미만**이다.
- **⭐ 그리고 이것은 이 프로젝트가 이미 쓰는 추정자다.** Gelman 의 shrinkage 가중
  `σ_θ²/(σ_ȳ² + σ_θ²)` 는 `σ_ȳ² = σ²/n` 을 대입하면 **`n/(n+k)`, `k = σ²/σ_θ²` 와 동일**하다
  (Bühlmann–Straub credibility · James–Stein 의 베이즈 쌍). 하네스의 표준 워크플로가 이미
  `prior + (raw − prior)·n/(n+k)` 다(PRINCIPLES §7-8② · memory `feedback_standard_work_workflow`).
  **즉 charter 의 범주별 값(`h(thesis_kind)`·`w(thesis_kind)`)은 "포지션별 자유 파라미터"가 아니라
  "전역 prior 로 shrink 된 그룹 계수"로 두어야 하고, 그러면 다중검정 논증을 그대로 상속한다.**

**⇒ 설계 정정 (이 문서가 채택하는 최종 형태):** §4.2 의 범주별 계수는 **고정 상수가 아니라
shrinkage 추정치**로 선언한다 —

```
h(kind) = 1.0 + (h_raw(kind) − 1.0) · n_kind/(n_kind + k)
```

`n_kind` = 그 thesis_kind 의 종료 포지션 표본 수(09 원장), `k` = 사전 고정 credibility 상수.
표본 0 이면 `h ≡ 1.0` = **전역 값 = 현행 거동**(§7.1-3 degenerate 검증과 자동 일치). 표본이 쌓이며
연속적으로 그룹 값으로 이동한다. **이것이 "자유도 +3"을 "shrink 된 실효 자유도 1~3 사이"로 바꾼다.**

**⭐ 그리고 정규화 자체를 지지하는 최상급 1차 근거 하나 (이것이 charter 의 핵심 주장을 직접 지지한다):**
**Kase, "Setting Stop-Losses Using Price Volatility," *The Technical Analyst*, 2005** (저자 본인 서술;
DevStop 1991). 2004년 **>50,000 데이터포인트**·상품·금융 선물 전반 재검증 결과 원문:

> The average standard deviation for the results by data set is **0.13**, but the average variation by
> commodity is only **0.03**… **no adjustment must be made to the DevStops based on the futures
> contract traded.**

**문턱을 "range 의 σ 단위"로 표현하면 배수가 종목 간에 이전된다 — 종목간 변동이 국면간 변동의
25% 미만.** 이것이 charter 의 "북의 상수는 1개로 두고 단위만 바꾼다"에 대한 실측 지지다.
단 정직 표기: **이것은 range 의 percentile 캘리브레이션을 검증한 것이고 P&L 을 검증한 것이 아니다.**

**정직 표기 — 이 방어가 완전하지 않은 지점 2개:**

- `h(thesis_kind)`(§4.2 F2)와 `w(thesis_kind)`(§4.2 F7)는 관측량의 함수가 아니라 **범주별 계수**다.
  위 정정으로 이들을 **shrinkage 추정치**로 선언하므로 실효 자유도는 1~3 사이이지만, **`k`(credibility
  상수) 자체가 사전 고정되어야 하고 스윕되면 안 된다.** F7 은 배선만 하고 값 1.0 으로 배포한다.
- `conformance` 의 7 가중(§6.2)은 `conviction.py:95-102` 의 기존 가중 티어를 베낀 것이므로 **새
  자유도는 아니지만 검증된 가중도 아니다.** 유일한 예외 = `approach 1.0`(5년 실측 근거, §3.2).

**문헌 대조 완료 — 상세 verdict 는 부록 D.** 요약: (a) 는 CONFIRMED(정량), (b) 는 CONTESTED(위 정정),
정규화 자체는 Kase(2005) 로 지지, 그리고 **상태 조건부 청산의 이론적 근거는 Lipton & López de Prado
(2020) arXiv:2003.10502 에 닫힌 형식으로 존재한다**(부록 D-5). 로컬 확보분(`08_manage/research.md:43-59`·
`:189-197`)은 **"단일 전역 trail 은 근거가 없다"는 방향만 지지하고 "per-position 정규화가 최적"을
증명하지 않는다** — 그 구분을 흐리지 않는다.

### 7.2 노브 왕복(knob ping-pong) 위험 — 이 캠페인의 명시된 금기

`DESIGN_PROFIT_BREAKTHROUGH.md:800-805` 원문:

> ⚠️단 그 확인 게이트는 07-24 "청산 과민"(chop 털림) 캠페인의 **정당한 근본수정**이었다 — 되돌리면
> 반대 결함이 돌아온다. … 확인 강도를 국면·MFE 조건부로 만드는 것은 그 데이터 후에만(과적합 경계 —
> 대표님 "꼬인 알고리즘" 지적의 정확한 사례: 07-24 는 청산이 빠르다고 늦췄고, 지금은 늦다고 당기려
> 한다. **노브를 왕복하는 것은 수술이 아니다**).

**이 설계가 왕복 위험에 걸리는 지점 3개와 회피 규약:**

| 지점 | 왕복 위험 | 회피 규약 |
|---|---|---|
| 노이즈 바닥(§4.2 F3) | 07-22 스톱압착 참사가 만든 바닥을 "라쳇을 막는다"고 낮추려는 유혹 | **값 불변.** `floor_r` 를 *계측*하고, 바닥이 R 보다 넓은 포지션은 트레일 대신 **부분익절 경로로 라우팅**한다. 바닥을 건드리지 않고 문제를 푼다 |
| 무효화 확인 강도(닫힌봉·decisive·held) | 07-24 청산과민 수정을 "너무 늦다"고 되돌리려는 유혹 | **이 설계는 확인 강도를 건드리지 않는다.** §3.3 의 이행 목록에 `STRUCTURAL_INVALIDATION` 이 없다. 접근의 성격은 *추가* 판단 입력이고 확인 요구의 *완화*가 아니다 |
| `REVERSAL_EVIDENCE` ≥3 카테고리 | 흐름 압력으로 3 요구를 2 로 낮추려는 유혹 | **≥3 유지.** 후보를 4개로 늘려 조합을 넓힐 뿐(§5.7-2). 명시적 lock |

**추가 규약 — "되돌림 금지" 방향성:** 이 설계의 모든 변경은 **판단 입력을 늘리는 방향**이고 **하드
확인 요구를 줄이는 방향이 하나도 없다.** 그 비대칭이 왕복이 아님의 증명이다. 반대로, 향후 누군가
"outlook 이 좋으니 닫힌봉 확인을 건너뛰자"를 제안하면 그것은 이 설계의 위반이다.

### 7.3 관습해 명명 — "설정 몇 개를 포지션별 dict 로 바꾸기"

**모두가 할 뻔한 기본 접근:**

> `ManageConfigs` 를 `Dict[position_id, ManageConfigs]` 로 바꾸고, 포지션 탄생 시 그 심볼·스타일에
> 맞는 값들을 채워 넣는다. 혹은 더 흔한 형태로 — 부족한 축마다 새 다이얼을 등록한다.

**왜 비전 미달인가 — 4가지:**

1. **owner 발화의 절반만 구현한다.** "값이 변형되어"는 되지만 "**큰 그림을 계속 대충 그리면서 그
   그림대로**"가 빠진다. dict 는 정적 룩업이고 서사가 아니다. §0.4 의 등뼈("선 닿으면 무조건 발화가
   아니라")는 **아예 손대지 못한다** — dict 를 아무리 잘 채워도 벨이 곧 액션인 6곳(§3.3)은 그대로다.
2. **자유도가 진짜로 폭발한다.** dict 접근은 §7.1 의 3개 검증(재현·단조·degenerate)을 통과할 수
   없다. "이 심볼엔 0.4, 저 심볼엔 0.7"은 정규화가 아니라 튜닝이고, 표본 120건에서 그것은
   과적합이다. 이 설계가 `f(관측량)` 형태를 강제하는 이유가 정확히 이것이다.
3. **이 프로젝트가 이미 그 길을 갔고 그 한계를 코드에 적어놨다.** ADD-1 이 secondary 캡 부재를
   `manage.secondary_max_adds_per_position` 다이얼로 메웠고, 그 주석이 자기 한계를 자인한다
   (`adds.py:149-155`):
   > a second, looser number for the same physical thing would just be **the old defect with a dial
   > on it**.

   그리고 22개 `manage.*` 다이얼이 이미 등록됐는데 **`config/runtime_tuning.json` 은 존재하지 않아
   전부 코드 기본값으로 돌고 있다**(§1.1). 다이얼을 늘리는 것이 문제를 풀지 않았다는 실측 증거다.
4. **감사 불가.** dict 는 durable 이 아니면 사후에 "이 포지션은 어떤 값으로 관리됐나"를 답할 수
   없고, durable 로 만들면 §4.4·§4.5 의 판정(어느 테이블·불변성·digest)을 결국 해야 한다. 즉 dict
   접근은 이 설계의 어려운 부분을 미루는 것이지 피하는 것이 아니다.

**채택한 대안이 더 나은 이유 한 줄:** 관습해는 *값을 늘리고*, 이 설계는 *단위를 바꾸고 판단층을
세운다* — 전자는 자유도를 늘려 표본 120건을 더 얇게 만들고, 후자는 자유도를 +5 로 묶으면서 기존
검증 자산(접근의 성격 organ · conviction 층 · 26 Situation 격자 · PositionMarker 기제)을 재사용한다.

### 7.4 이 설계 자체의 반증 조건 (미리 박아두는 것)

각 구성물이 **틀렸다고 판정될 실측 조건**을 미리 선언한다. 이것이 없으면 배포 후 "효과 있었다"가
사후 서사가 된다(§3-N).

| 구성물 | 반증 조건 (이것이 관측되면 그 구성물은 틀렸다) | 측정 |
|---|---|---|
| ② charter `floor_r` 가설(§4.2 F3) | `floor_r > 1.0` 인 포지션 비율이 낮은데(<20%) `floor_no_improvement` 가 여전히 48% | RUN-1 census 코드 분할 재판독 |
| ② charter `proof_r × g(κ)` | κ 와 실제 포획률 사이 단조 관계 부재(스피어만 ρ ≈ 0) | `capture_audit.py` × κ 분위 |
| ③ outlook `conformance` | `conformance` 가 후속 net-R 에 대해 변별력 0 (AUC ≈ 0.5) — **conviction 이 이미 그렇게 반증된 선례가 있다**(memory `project_conviction_uninformative`: AUC 0.49) | 저널 행 × 종료 net-R |
| ④ SignalFlow `opposite_pressure` | 반대 압력 高 코호트의 후속 수익이 低 코호트와 차이 없음 | `position_signal_arrivals` × net-R |
| ④ 자기참조 방어 `α=1.0` | 다양성 가중 후 `effective_count` 가 항상 ~1 (= 사실상 전 무기가 같은 관측) → 흐름 자체가 정보 아님 | diversity 분포 |
| 🦴 접근의 성격(§3.4) | H1 organ 의 `predicts` 가 우리 레벨 터치 코호트에서 base rate 를 못 이김 | 레벨 터치 tick × 후속 방향 |

**특히 세 번째가 중요하다:** conviction 은 정확히 같은 형태(다인자 present-only 가중 합성)로
만들어졌고 **net-R 변별력이 ≈0 으로 실증 반증됐다**(AUC 0.49; 근본원인 = 상류 증거 품질 + 상관 미제거).
`conformance` 는 그 실패를 반복할 **높은 사전 확률**을 갖는다. 완화 3개: ① charter 기준선 대비
*차이*를 쓴다(절대 스칼라가 아니라 계획 대비 이탈 — conviction 이 안 했던 것) ② 접근의 성격이라는
**독립 실측 근거가 있는 축**을 최상위 가중으로 포함 ③ AUC 를 배포 전 게이트로 두지 않고 **관측 후
판정**한다(설계 먼저·데이터 마지막 — memory `feedback_design_first_data_last`). 그래도 반증되면
`conformance` 를 버리고 charter+signalflow 만 남긴다 — **③은 ②④와 독립적으로 폐기 가능하게
설계한다**(그것이 §8 슬라이스 순서의 제약이다).


## 8. 이행 경로 — 전면 교체 도리로 (관측-병행 금지, 안전 불변식은 제약)

### 8.1 이행 원칙

- **§7-9② 전면 교체:** 구 경로를 살려두고 신 경로를 shadow 관측만 하는 이행은 금지. 각 슬라이스는
  **기존 파일을 수정해 갈아끼운다.** 검증(pytest · 2렌즈 REFUTE · 모델독립)은 **교체 전 오프라인에서
  완료**한다.
- **단 "계측 전용 슬라이스"는 관측-병행이 아니다.** S1·S7·S9 는 *새 값을 생산해 durable 로 남기지만
  소비자를 배선하지 않는* 슬라이스다. 이것은 구 시스템 병행 유지가 아니라 **후속 슬라이스의 입력을
  먼저 만드는 것**이고, 실측 없이 문턱을 정하면 그것이 곧 §7.1 이 금지한 자유도이기 때문이다.
  구분 기준: 계측 슬라이스는 **거동 diff 0**(degenerate 검증 통과)이어야 한다.
- **모든 슬라이스의 공통 완료 게이트 4개:**
  1. `PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` **EXIT=0**
  2. **degenerate 검증**(§7.1-3): 신규 정규화 인자를 identity(`f ≡ 1`)로 주입한 런이 기존 회귀 전부 통과
     = "값이 아니라 단위를 바꿨다"의 실효 증명
  3. review_priority 영역이면 `/deep-review` + 모델독립(grok) **둘 다**, S0 잔존 0
  4. `01_flow_V3/CHECKLIST.md` + `08_manage/plan.md` 체크박스 **같은 턴에 갱신**(0-DOC ·
     memory `feedback_impl_claude_review_grok_no_codex`)

### 8.2 슬라이스 분해

의존 관계가 순서를 강제한다: **charter 없이 outlook 이 정의되지 않고**(conformance 는 charter 대비
차이다 — §6.2), **계측 없이 문턱을 정할 수 없다**(§7.1).

| # | 슬라이스 | 내용 | 선행 | review_priority | 검증 |
|---|---|---|---|---|---|
| **S1** | **charter 산출·영속 (계측 전용)** | 04 `_build_management_charter` 신설(§4.3) · 체결 시점 해소 · `shadow_account_positions.charter_json/charter_digest` 컬럼 + `PositionMarker` kind 추가(§4.4) · `κ`·`ρ`·`φ`·`floor_r` census 저널 | — (배치-14 착륙) | — | digest 재현 100회 1값 · 단조 스윕 · **거동 diff 0** |
| **S2** | **charter 소비 전수 재배선** | `proof_r`(8 소비자 전수 — §4.2 F1) · `giveback_cap_r` · `be_earn_r` · `min_bars` · `noise_floor` 라우팅(F3-1) · `conviction_weights` seam(F7, 값은 1.0) | S1 | `position_sizing`·`stop_loss_logic` | 죽은 소스 참조 0 grep(§3-O①) · degenerate |
| **S3** | **레벨-터치 판단층 (층1 봉합 1차)** | `classify_approach_character(htf_candles, side)` 08 배선(§3.4) → Outlook 입력 · `PROFIT_BARRIER_REJECTION` 을 접근-성격 조건부로 · 레거시 `TP1_REACHED` 를 zone-fact 로 강등 | S1 | `stop_loss_logic` | H1 시리즈만 사용 lock 테스트 · 21봉 미만 abstain |
| **S4** | **실현 액션 판단층 (층1 봉합 2차)** | `ADVERSE_LIQUIDITY_SHIFT`·`REVERSAL_EVIDENCE` 에 `conviction_action` 추가(P2 는 구조상 허용 — `priority.py:210-221`) · `EXHAUSTION_GIVEBACK`·`BREAKEVEN_EARNED` 를 charter 문턱 + tier 조건부로 | S2 | `stop_loss_logic`·`liquidation_logic` | `_validate_policy` import 가드 통과 · 완화 하한(같은 밴드 suppressed rank) 보존 테스트 |
| **S5** | **ADD-2 — add_ladder 통합 예산 + 결합위험 봉합** | 계열 통합 유닛 예산(F5 판정1) · 간격 ATR 화(판정2) · MR 불타기 금지 승격(판정3) · `add_fav_ceiling`(F5-B ⑧-1) · **`scaling_cap` 을 `has_filled_add` 로 승격**(⑧-2, B1 잔여 S2 해소) · `has_filled_add` 를 `exit_policy` 무관하게 채움 · SECONDARY 에 `barrier_room_ok` 전제 추가(P4 갭) | S2 | `position_sizing`·`stop_loss_logic`·`broker_adapter` | **kill add_rate lock 테스트 재검**(§8.3-6) · partial-then-add 회귀 테스트 신설 |
| **S6** | **구조 앵커 생산자 + P3** | 돌파당한 레벨을 트레일 앵커 후보로(F5-B ⑧-3, B1 §3.4 미구현분) · `_ladder_dip_hold_resume` 를 PYRAMID 에 적용(F5-D) | S5 | `stop_loss_logic` | no-retreat 불변 · 앵커 선택 결정론 |
| **S7** | **SignalFlow 계측 (계측 전용)** | `position_signal_arrivals` 테이블 + **동봉 reaper**(§8.3-5) · 전 관계 기록(SAME/OPPOSITE/CORRELATED/None) · `evidence_digest` dedup · λ̂ 분모 쿼리(`scan_dispositions`) · 저널 sparse 키 3종 | S1 | — | PIT 절단 테스트 · **거동 diff 0** · reaper 유계성 테스트 |
| **S8** | **SignalFlow 소비 + 스위칭 점화** | `same_pressure` → P4 hold grant 3번째 축 · `opposite_pressure` → `ADVERSE_LIQUIDITY_SHIFT` 가산 + `REVERSAL_EVIDENCE` **4번째 카테고리**(≥3 요구 불변) · P1 early-add 가산 증거 | S4·S7 | `liquidation_logic`·`gate_policy` | ≥3 카테고리 lock 테스트 · reverse PIT strict 불변 |
| | **S8 배포형 잔여 편의 (2026-07-27 구현·3채널 검수 반영 — 침묵 금지 §3-J)** | ① 판정형 = parameter-free `count > λ̂·w ∧ weapons≥2` (z_ref·k = census-pending §5.3 그대로) — strict `>` 는 분산 바 없음(설계 z_ref=2.0 대비 관대). 저널 4키(`signal_*_excess/_expected`)가 코호트 변수 = §5.7 반증 테스트의 유일 경로 ② **축 잔여**: census 분자 = regime-blind(도착 행에 regime 없음), 기대 = 현 regime 조건부 — regime 전환을 걸치는 창은 편의 존재. 봉합 = 도착 행 regime 스탬프(census 슬라이스, 스키마). 현재는 exposure ≥1.0 게이트가 최악(방금 전환 = abstain)을 유계 ③ **hold grant 축**: 단일 관문(`_time_axis_hold_permitted`) 경유 — 오늘의 실효 = breakeven 이상 widening 뿐. 유의미한 음수 floor 는 미검증 prior → census-pending(z_ref 동일 규율), 측정된 floor 가 같은 seam 으로 활성화 ④ 기대 산출 = **side별 λ̂ 분리**(反측 도착 = 反측 엔진의 프로세스) + **disjoint baseline**(λ̂ 창은 도착 창 시작에서 끝남 — 자기희석 제거) + zero-rate·crumb-exposure abstain(라이브 6/20 셀 λ̂=0 실측) | — | — | lock: hold 관문 우회 불가·present-only alignment·저널 왕복·KEYS≡BOUNDS |
| **S9** | **Outlook 산출·저널링 (계측 전용)** | `conformance`·`alignment`·`drift`·`room` 산출 · `conformance_trough` durable 1컬럼 · 저널 sparse 키 · hysteresis prior 는 **기존 API 재사용**(§8.3-2) | S2·S3 | `learning_loop`(저널 스키마) | replay 결정론 테스트 · **거동 diff 0** |
| **S10** | **Outlook degree 배선** | `conviction_permits_alternate` → `degree_permits_alternate`(등급 — 구현명; outlook 우선·conviction 폴백이라 judge-중립 명명) · P3 fraction 변조 입력 교체 · P5 favorability 4번째 인자 | S9·S4 | `gate_policy`·`position_sizing` | P0/P1 무영향 lock(타입 차단) · AUC 관측 시작 |
| | **S10 배포형 판정·잔여 (2026-07-27 구현·3채널 검수 반영)** | ①리스크-증가 alternate(SECONDARY HOLD→ADD)는 degree ∧ **live conviction 병행**(3채널 합류 — 그림만으로 신규 리스크 금지, 구조 키=ACTION_ROUTE) ②favorability 평가가능성 = 직접 4-read만(conformance는 modifier — fail-closed 커버리지 보존) ③저널 outlook 키 = composed-only(no_evidence 0.0 코호트 오염 방지) ④컷 0.0 = is_alive 컷 재사용이지 등가 아님(다른 분포) — S9 저널로 P(conf≥0)·구 게이트 불일치율 측정 후 확정 ⑤§6.4 P3 두번째 인용(signal_exit_fraction conviction seam)은 **문서 오기** — 그 seam은 존재하지 않음(health·gamma 변조뿐), fraction 교체는 tp1_scaleout 단일 ⑥트레일 ATR 버퍼는 의도적으로 conviction 유지(문서화된 분리) ⑦`conformance_trough` 소비(add 점화 한 단계 보수화) = **S11**(측정된 '한 단계' 정의 census-pending — S10 범위 밖 정직 표기) | — | — | lock: picture-only ADD 불가·평가가능성·P0/P1·소스lock |

**병렬 가능 레인 3개** (§7-9③ 팀 스케일): (i) S1→S2→S4→S6 (charter·문턱) (ii) S7→S8 (신호 흐름)
(iii) S3→S9→S10 (판단층). S5 는 (i) 의 S2 뒤에 독립 삽입(배치-14 선행조건은 이미 충족).

**최소 유용 절단면:** S1+S2+S5 만 완료해도 owner 의 불타기 경고(§0.3)와 P4 커버리지 갭이 해소되고
문턱이 포지션 지형에 정규화된다. S3+S9+S10 은 "그림"의 본체이고 **AUC 반증 위험이 가장 크므로**
(§7.4) 마지막에 둔다 — 그 순서가 §7.4 의 "③은 ②④와 독립적으로 폐기 가능"을 실제로 보장한다.

### 8.3 기존 계약과의 충돌 전수 (§3-J — 현재 무해 ≠ 정합)

| # | 계약 | 충돌 | 판정·처방 |
|---|---|---|---|
| 1 | **decision_journal 콘텐츠 digest** | 새 키(`charter_digest`·`outlook_*`·`signal_*`)를 어디에 넣나 | **콘텐츠 digest 안**(provenance 아님). 근거 = P2-D0-c 가 birth-cell 축에 대해 내린 같은 판정 원문(`manage/journal.py:157-165`): 셀은 "decision-time CONTENT … so it stays inside the content digest — a decision re-recorded under a different owner is a genuine divergence, not benign process drift". `_SPARSE_KEYS` lossless append 규약(`journal.py:503-525`)이 **이미 커밋된 행의 `payload_digest` 유효성을 보존**하므로 09 원장의 `record_digest` 링크가 깨지지 않는다 |
| 2 | **idempotency / `decision_id` 결정론** | Outlook 이 `action` 을 바꿀 수 있고 `decision_id` 는 `situation\|action` 을 포함한다(`priority.py:476-486`) → **같은 프레임 replay 가 다른 action 을 내면 한 프레임에 두 decision** | **해소됨 — 기존 API 가 이미 PIT-스코프다.** `latest_record_for_position(position_id, not_after_observed_at=..., exclude_frame_id=...)`(`decision_journal.py:323-330`)가 프레임 identity 와 watermark 로 prior 를 자른다 — lifecycle restore 가 쓰는 정확히 그 경로(`manage_execution.py:2007-2036`). Outlook 의 hysteresis prior 는 **같은 호출을 재사용**한다 → 같은 프레임 replay 는 같은 prior → 같은 outlook → 같은 action. **신규 API 0.** ⚠️ lock 테스트 의무: "프레임 재실행 시 outlook 불변" |
| 3 | **`proposed_geometry_digest` → `idempotency_key`** | charter 가 fraction·stop 수치를 바꾸므로 geometry digest 가 바뀐다 | **정상 동작이며 의도된 것** — `models.py:190-197` 원문: geometry 가 바뀌면 "yields a distinct idempotency key even though its logical `decision_id` is invariant", 없으면 07 원장이 "two economically different management effects onto one key" 로 dedup 한다. charter 는 불변이므로 한 포지션 안에서 이 digest 가 charter 때문에 흔들리지 않는다(§4.5 불변성의 부수 이득) |
| 4 | **recovery / 재시작** | charter·outlook 이 재시작을 견디나 | charter = 포지션 행 컬럼 → 견딤. outlook = 파생 + 저널 prior → 견딤. `infra/recovery.py:46-117` 은 durable 상태가 없어 영향 0. ⚠️ 단 **레거시 행(`charter_json IS NULL`)** 은 영구히 존재한다 → 전 소비자가 **charter 부재 시 book 기본값 폴백**을 가져야 하고, 그것이 §7.1-3 degenerate 검증과 같은 코드경로다(우연이 아니라 설계) |
| 5 | 🔴 **reaper / 무한누적** | `position_signal_arrivals` 는 **행 생산률이 tick × 시나리오 수**로 가장 높은 신규 테이블이다 | **동일 슬라이스에 reaper 를 동봉한다(S7).** 근거 = memory `project_scenario_store_layer0_reaper` 실사고: no-clock-expiry 로 24,159행·124MB 누적 → 봇 stall(CPU 60~100%, 17분 무진전). 그리고 이 캠페인이 명명한 반복 패턴(`DESIGN_PROFIT_BREAKTHROUGH.md:863-867`): "**차단 게이트를 신설할 때마다 '무엇이 이것을 푸는가'를 같은 슬라이스에서 배선하거나 상한을 두어야 한다**". 처방 = 포지션 종료 시 그 `position_id` 행 일괄 삭제(상태 기반, 시계 아님) + `charter.signal_window` 밖 행 프루닝 + 유계성 테스트 |
| 6 | 🔴 **kill authority add-rate 상한** | `infra/kill.py:292` `_SCENARIO_PLANNED_ADD_LEGS = 1`("exactly one ladder rung per position birth-plan", 시나리오 role 유일성에서 **파생**)과, `pyramid_max_adds` 를 **미러한 리터럴** + lock 테스트(`tests/auto_trade/infra/test_authority_kill.py::test_add_rate_default_tracks_pyramid_unit_cap`) | charter 의 통합 유닛 예산은 이 미러의 전제를 바꾼다. **S5 는 kill lock 테스트를 반드시 재검**하고, `infra` 가 08 에 런타임 의존을 갖지 않는다는 규약(`kill.py:296-298`)을 지키기 위해 **미러 + lock 테스트 형태를 유지**한다(import 로 바꾸지 않는다) |
| 7 | **`_cap_partial_reduce` 에피소드 floor** | charter add ladder 가 유닛을 늘리면 이미 문서화된 비-tight 경계(`manage_execution.py:3742-3751`: 누적 부분축소가 원 목표를 `add_qty` 만큼 초과 가능)가 커진다 | 현행이 "benign, 명명된 테스트로 lock" 이라 명시. S5 는 그 테스트의 경계값을 **charter 유닛 예산으로 매개화**하고, 초과 상한이 예산에 비례해 유계임을 보인다 |
| 8 | **`scenarios` reaper protect-set** | charter 를 포지션 행에 두면 시나리오 행 의존이 **줄어든다**(개선) | 단 `invalidation_price`·`exit_policy` 는 여전히 `scenarios.candidate_json` 전속이므로 protect-set(`manage_execution.py:1083-1089` → `scenario_store.py:672-689`)은 그대로 필요. **이 설계는 그 결합을 없애지 않는다** — 이월 3c(경계 미영속)의 해소는 charter 가 `D_inv`·`ρ` 를 수치로 박음으로써 *부분적으로만* 일어난다(사후 측정은 가능해지지만 런타임 판정은 여전히 시나리오 행을 읽는다). 정직 표기 |
| 9 | **B1 설계문서 드리프트** | `B1_structure_pyramid_design.md` 가 `pyramid_favorable_max_r`(2.0R, PYR-1 이 폐기 — `adds.py:133-141`, lock `test_adds.py:319`)와 `K=1`(현행 3)을 기재 | S5 가 그 문서를 **같은 턴에 정정**(0-DOC). `EXIT_runner_hold_and_reclaim_design.md` 의 §3 line 65 ↔ §6 line 80 **자기모순**(phase-2 캡 "미적용" vs "적용")도 함께 — 워킹 트리 판정 = §6 이 맞고 §3 은 partial-then-add 케이스에서만 맞다 |
| 10 | **`01_flow_V3/03_strategy/plan.md:244` stale** | `confluence.py:37,42-54,223-225` 에 `_breadth` 가 있다고 기술하나 워킹 트리에 그 심볼 부재(전수 grep 0) | S7 이 자기참조 방어(§5.5)를 다루므로 그 턴에 정정(0-DOC) |
| 11 | **A6 접근-성격 TF 불일치** | A6 detector 가 `bars_15m` 으로 organ 을 호출하는데 연구는 15m 변별력을 **~35%(약)** 로 측정 | 이 문서의 범위 밖(진입층). **S3 에서 관측 항목으로 등재**하고 §9 에 올린다 — 침묵하지 않되 이 캠페인에서 고치지 않는다(§3-J) |

### 8.4 선행조건 표 (내 몫 vs 대표님 몫 — §3-M③)

| 항목 | 선행조건 | 누구 몫 | 내가 못 하는 이유 |
|---|---|---|---|
| S1~S10 전부 | ~~ADD-1/ADD-2 커밋·배포~~ → ✅ **충족**(배치-14 `ccea0ece`, 배포 원장 `a7b530f2`) | — | — |
| S5 kill lock 재검 | 없음 | **lead** | — |
| §5.4 셀 성적 가중 | CalibrationStore 졸업 활성화 — `record_monotonicity_verification` **호출자 부재**(`calibration.py:76-81`) + 이월 3b(feasibility 비용 단위, 졸업 전 수정 필수) + 이월 3d(미졸업 셀 사이징 기제 부재) | **lead** (별 캠페인) | — (설계 판정은 §5.4 에서 이미 "오늘은 배선하지 않는다"로 종결) |
| 무기쌍 상관 ρ̂ 추정기 | V3 에 부재(§5.5 전수 확인). V2 산출물도 없음 | **lead** (별 슬라이스) | — |
| 배리어 지평 정합 (M3 심판 ↔ H1 레벨) | `barrier_facts.py:316-323` 이 "별도 슬라이스"로 명시 | **lead** (별 슬라이스) | — |
| **효과 측정** | 페이퍼 표본 축적 | **시간** | 측정은 내가 할 수 있지만 **표본이 쌓이는 것은 시간의 몫**이다. 배포 후 `capture_audit.py` 전후 비교로 내가 판독한다 |
| 사이징 확대(G3) | 포획률 39%→70% 실측 | 🔒 **대표님 승인** | 자금 리스크 정책 = 대표님 소관(`DESIGN_PROFIT_BREAKTHROUGH.md:881`) |
| 이 설계의 PLAN/PHASE 편입 | — | 🔒 **대표님 승인** | SSOT 개편은 승인 대상(§9) |

---

## 9. 제안 (lead 소관 — 이 문서는 판정하지 않는다)

1. **PLAN 편입 제안:** §8.2 의 S1~S10 을 `01_flow_V3/08_manage/plan.md` 의 새 절
   (`P3-CHARTER` 등)로 등재하고, `01_flow_V3/PLAN.md` 중앙 큐에 레인 3개로 삽입.
   `DESIGN_PROFIT_BREAKTHROUGH.md` 의 이월 **3e**(durable add-plan)는 **S5 가 그 종단형**이므로
   그 행을 S5 로 링크. 이월 **3c**(경계 미영속)는 S1 이 부분 해소(§8.3-8).
2. **0-DOC 동기화 4건** (각 슬라이스 같은 턴): `B1_structure_pyramid_design.md`(§8.3-9) ·
   `EXIT_runner_hold_and_reclaim_design.md` 자기모순(§8.3-9) · `03_strategy/plan.md:244`(§8.3-10) ·
   `PLAN.md:79-80`+`08_manage/plan.md:155-157·230-235` 의 M6 secondary 미착수 기재
   (`DESIGN_PROFIT_BREAKTHROUGH.md:848` 이월 3g).
3. **관측 항목 등재 5건** (이 캠페인에서 고치지 않되 침묵하지 않는 것 — §3-J):
   ① A6 detector 의 접근-성격 TF 15m 사용(연구 변별력 ~35%, §8.3-11)
   ② `barrier_facts` 의 M3 심판 ↔ H1 앵커 지평 불일치(`barrier_facts.py:316-323` 자기 문서화, §4.2 F5-A)
   ③ **`ManageEvidenceConfig.hurst_trend = 0.55`(`evidence.py:120`) 가 랜덤워크 분포 한복판** — 대안 =
      Lo & MacKinlay 이분산 강건 variance ratio(닫힌 형식 SE 제공). 상세 §6.1
   ④ **`adx_trend_ref = 25.0`(`evidence.py:116`) 은 Wilder 근거가 아니다**(그의 25/20 은 ADX 아니라
      CSI/ADXR, 시장-선택 필터 용도). 상세 §6.1
   ⑤ **활동(dollar/volume) 봉 전환** — de Prado 의 시간 정규화 답(AFML ch.2.3, dollar bars *"the most
      stable of the 4 types"*). 이 설계의 시간 문턱 봉-단위화(§4.2 F4)의 상위 형태이고 별 캠페인.
4. **`config/runtime_tuning.json` 부재 사실의 표면화:** 22개 `manage.*` 다이얼이 등록됐는데 파일이
   없어 전부 코드 기본값으로 가동 중이다(§1.1 실측). 대표님이 "섀도우 돌리면서 튜닝"을 지시해
   C6 이 배선됐으나(`infra/config.py:101`) **그 표면이 실제로 쓰이지 않고 있다** — 운영 표면 정직화 대상.

---

## 부록 A — 18 무기의 `thesis_kind` / `runner_fraction` (전수, `file:line`)

| 무기 | `file:line` | `thesis_kind` | `runner_fraction` |
|---|---|---|---|
| `BM1_momentum_burst_scalp` | `weapons/BM1_momentum_burst_scalp/blueprint.py:29-30` | MOMENTUM | 0.5 |
| `BM2_vol_contraction_scalp` | `weapons/BM2_vol_contraction_scalp/blueprint.py:62-63` | MOMENTUM | 0.5 |
| `B_breakout_day` | `weapons/B_breakout_day/blueprint.py:31-32` | MOMENTUM | 0.5 |
| `A_pullback_swing` | `weapons/A_pullback_swing/blueprint.py:62-63` | CONTINUATION | 0.6 |
| `A5_htf_day_pullback` | `weapons/A5_htf_day_pullback/blueprint.py:66-67` | CONTINUATION | 0.6 |
| `A6_breakdown_short_swing` | `weapons/A6_breakdown_short_swing/blueprint.py:71-72` | CONTINUATION | 0.6 |
| `C1_topping_reversal_swing` | `weapons/C1_topping_reversal_swing/blueprint.py:23-24` | CONTINUATION | 0.6 |
| `C2_bear_continuation_swing` | `weapons/C2_bear_continuation_swing/blueprint.py:23-24` | CONTINUATION | 0.6 |
| `L1_fvg_reclaim_day` | `weapons/L1_fvg_reclaim_day/blueprint.py:55-56` | CONTINUATION | 0.6 |
| `L3_trendline_bounce_day` | `weapons/L3_trendline_bounce_day/blueprint.py:49-50` | CONTINUATION | 0.6 |
| `BM3_day5m_transition_day` | `weapons/BM3_day5m_transition_day/blueprint.py:60-61` | CONTINUATION | 0.6 |
| `L2_naked_poc_magnet_scalp` | `weapons/L2_naked_poc_magnet_scalp/blueprint.py:21-22` | MEAN_REVERSION | 0.35 |
| `L4_scalp3m_mr_scalp` | `weapons/L4_scalp3m_mr_scalp/blueprint.py:33-34` | MEAN_REVERSION | 0.35 |
| `RF1_band_fade_scalp` | `weapons/RF1_band_fade_scalp/blueprint.py:49-50` | MEAN_REVERSION | 0.35 |
| `RF3_crowd_fade_scalp` | `weapons/RF3_crowd_fade_scalp/blueprint.py:57-58` | MEAN_REVERSION | 0.35 |
| `RF4_funding_fade_scalp` | `weapons/RF4_funding_fade_scalp/blueprint.py:54-55` | MEAN_REVERSION | 0.35 |
| `RF6_lsr_flat_funding_scalp` | `weapons/RF6_lsr_flat_funding_scalp/blueprint.py:54-55` | MEAN_REVERSION | 0.35 |
| `S_sweep_reversal_swing` | `weapons/S_sweep_reversal_swing/blueprint.py:31-32` | MEAN_REVERSION | 0.35 |

분포: **3 MOMENTUM · 8 CONTINUATION · 7 MEAN_REVERSION.**
`thesis_kind` 소비자 전수: `signal_health.py:126` · `signal_exit.py:263-274`·`:403-407`·`:419` ·
`service.py:1076`·`:1084` · `manage_execution.py:3012`(pyramid 허용 분기) ·
`materializer.py:148-171`(생산) · `scenario_store.py:215`·`:231`(직렬화).

## 부록 B — owner 열거 → 기존 26 Situation 매핑 (신규 action 불필요의 증명)

| owner 표현 | 기존 Situation | action | priority | `file:line` |
|---|---|---|---|---|
| 물타기 (계획된) | `PLANNED_LADDER_READY` | `ADD_PARTIAL` | P5 | `priority.py:165-167` |
| 불타기 | `PYRAMID_PROOF_READY` | `ADD_PARTIAL` | P5 | `priority.py:168-170` |
| 불타기(2차 신호) | `SECONDARY_SIGNAL_SUPPORTS` | `HOLD` base / `ADD_PARTIAL` alt | P5 | `priority.py:175-179` |
| 손절 (구조) | `STRUCTURAL_INVALIDATION` | `FULL_EXIT` | P1 | `priority.py:52-55` |
| 손절 (하드 안전) | `LIQUIDATION_IMMINENT`·`KILL_EXIT_REQUIRED` | `FULL_EXIT` | P0·P1 | `priority.py:43`·`:49-51` |
| 익절 (신호 소진) | `SIGNAL_DECAY` | `PARTIAL_EXIT` | P3 | `priority.py:98` |
| 익절 (구조 거절) | `PROFIT_BARRIER_REJECTION` | `PARTIAL_EXIT` | P3 | `priority.py:105-107` |
| 익절 (레거시 가격) | `TP1_REACHED` | ~~`PARTIAL_EXIT` P3~~ → **`HOLD` P4 (S3 강등 완료 2026-07-27)** — 좌표 터치 = 판단 개시 | P4 | `priority.py` `_POLICY` TP1 행 |
| 홀딩 | `TREND_ALIVE`·`HEALTHY_PULLBACK`·`MACRO_FAVORABLE_HOLD`·`NO_MATERIAL_CHANGE` | `TIGHTEN_STOP`/`HOLD` | P4 | `priority.py:132-133`·`:187`·`:190` |
| 조기청산 (논지 사망) | `THESIS_DISQUALIFIER_FIRED` | `FULL_EXIT` | P1 | `priority.py:56-59` |
| 조기청산 (유동성) | `ADVERSE_LIQUIDITY_SHIFT` | `PARTIAL_EXIT` | P2 | `priority.py:77-80` |
| 조기청산 (반전) | `REVERSAL_EVIDENCE` | `EXIT_ONLY` | P2 | `priority.py:89-91` |
| 조기익절 (반납) | `EXHAUSTION_GIVEBACK` | `TIGHTEN_STOP` | P3 | `priority.py:111-114` |
| 손실 고정 | `BREAKEVEN_EARNED` | `TIGHTEN_STOP` | P3 | `priority.py:108-110` |
| 스위칭 | `REVERSAL_EVIDENCE` → `EXIT_ONLY` → `ReverseProposal` → fresh 03-07 | — | P2 | `reverse.py:327-380`·`entry_execution.py:499-648` |
| 헤지 | **불가(venue one-way)** → 등가물 = `PARTIAL_EXIT` | `PARTIAL_EXIT` | P2/P3 | §5.6 |
| 시간 소진 | `TIME_BUDGET_EXHAUSTED`·`SCENARIO_EXPIRED` | `FULL_EXIT`/`TIGHTEN_STOP` alt | P3·P2 | `priority.py:120-124`·`:72-76` |
| 판단 개시 (좌표 도달) | `TARGET_ZONE_REACHED`·`INVALIDATION_ZONE_APPROACHED` | `HOLD` | P4 | `priority.py:188-189` |

**결론: owner 열거 전부가 기존 26 Situation × 9 action 으로 표현된다.** 이 설계가 추가하는 것은
Situation 도 action 도 아니라 **문턱의 단위(②)·판단의 주체(③)·판단 입력 하나(④)**다.
신규 `Situation`/`ManageAction` 0 · 신규 주문경로 0.

## 부록 C — 이 문서의 검수 상태 (정직 표기 · §7-2)

| 채널 | 상태 |
|---|---|
| 자기 검증 | 전 현행 서술을 실코드 `file:line` 대조(5개 조사 레인, 워킹 트리 기준) |
| 실측·문헌 반증 수용 | **4건** — ① owner 의 "평단↑로 바로 손절" 기전은 무장 문턱 상쇄로 **부분 반증**(§4.2 F5-B ③); 실재 위해는 레그1 이익 반납으로 재정의 ② "R 단위면 이미 포지션 정규화"라는 lead 의 초기 전제는 **71% 정책바닥 실측으로 반증**(§1.8) ③ **"정규화는 자유도를 늘리지 않는다"는 lead 의 §7.1 초안 논증이 문헌으로 반증**(Ye GDF 의 데이터 의존 변환 · DIC 비불변 · Pardo DF 회계) → 계층적 shrinkage 로 전면 재작성 ④ **포획률 39%→70% 목표가 벤치마크 부재·상한 존재·EV 와 역행 가능으로 반증** → 북극성에서 강등 |
| 외부 문헌 교차 | ✅ **완료 — 다출처 적대 교차, verdict 전량 = 부록 D.** 이 조사가 설계를 바꾼 지점 **14곳**을 부록 D-7 에 열거. 날조 수치 **5건 사전 차단**(D-0) |
| 서브에이전트 적대 검수 | **미수행** — 이 문서는 설계 제안이고 코드 변경 0이다. 각 슬라이스가 §8.1 의 게이트(2렌즈 + 모델독립)를 개별로 통과해야 한다 |
| 모델-독립 교차 | **미수행** — `self-reviewed, no cross-model`. 설계 판정 5건(§4.3 소유권 · §4.5 불변성 · §5.7 비원자성 · §6.3 파생+저널 · §6.4 격자 재해석)은 **모델-독립 REFUTE 를 받는 것이 권장**된다 |
| 효과 | **전부 미측정** — 이 문서는 코드를 바꾸지 않았고, 배포되지 않았다 |

## 부록 D — 외부 문헌 verdict (다출처 적대 교차 · 2026-07-27)

> 규율: 각 항목에 **CONFIRMED**(다출처 합의) / **CONTESTED**(출처 불일치, 어떻게) /
> **UNSUPPORTED**(근거 없는 마케팅 주장) / **WEAK**(단일 블로그 출처) 를 붙인다. 그리고
> **이 설계가 그 결과로 무엇을 바꿨는지**를 함께 적는다 — 읽고 안 바꿨으면 조사한 의미가 없다.

### D-0. 🔴 먼저 — 문서에 들어가기 전에 죽여야 했던 숫자 5개

| 유통되는 주장 | 실제 | 이 문서 상태 |
|---|---|---|
| "0.4×ATR 구조 버퍼, Bulkowski 중앙값 0.3~0.5" | **날조.** Bulkowski 본인 방법은 `average(High−Low, 22봉) × 2` (최근 저점 기준) — 인용값의 4~10배. 그의 실측: 2×HL(22) 는 peak 후 **평균 6.88% giveback** 후 스톱아웃(~100 실거래, 2003–2005) | ✅ **미사용**(전수 grep 확인). 대신 노이즈 바닥은 우리 코드의 `max(cost, ATR×0.5)` 만 사용 |
| "MinBTL 45 trials / 2년" | **7 trials / 2년, 45 trials / 5년** (Bailey et al. Fig.2 caption; Theorem 2 로 수치 재현: N=7 → 1.92yr, N=45 → 5.00yr) | ✅ 미사용 |
| "Chandelier = 2.5~3.0 × ATR, 22봉" | LeBeau 1999 Bulletin #35 원문: *"in the neighborhood of **2.5 to 4** Average True Ranges"*, *"we normally use about **twenty** bars"*, *"**there is no universal formula that we would recommend**"*. 22봉은 후대 플랫폼 기본값. LeBeau & Lucas(1992) 귀속은 블로그 오류 | 🟡 §1.5 표에 "chandelier ATR×3" 1회 — 그것은 **우리 코드 주석의 인용**(`payoff.py:176-183`)이므로 유지하되 이 정정을 참조 |
| Turtle 4유닛 총리스크 "2%" | **~5%** (문서 자체 표: 0.5+1.0+1.5+2.0 = 5.0N). 2% 는 *Whipsaw* 변형만. 유통되는 "최악 8%" 는 roll-up 무시로 **오류** | ✅ §4.2 F5 판정2 에 정정 반영 + `charter.add_total_risk_r` 명시 요구 |
| "R-multiple = 변동성 정규화" | **단위 변경일 뿐.** R 은 **스톱이 이미 변동성 정규화된 경우에만** 변동성 정규화다 | ✅ §1.8 이 실측으로 같은 결론(71% 정책바닥 → R 은 price-정규화) |

### D-1. 변동성 스케일 청산 문턱

| 주장 | verdict | 근거·수치 |
|---|---|---|
| 변동성은 예측 가능하고 수익률은 아니다 (정규화의 근본 정당화) | **CONFIRMED — 이 보고서에서 가장 강한 결과** | 일간 실현변동성 예측 adj R² ≈ **0.41(HAR-RV)**, 확장형 0.51~0.61 · GARCH(1,1) 지속성 α+β ≈ **0.99** · 일간 *수익률* 예측 R² ≈ 0. Engle(1982) *Econometrica* 50(4) · Bollerslev(1986) *J.Econometrics* 31(3) · Andersen & Bollerslev(1998) *IER* 39(4) · Corsi(2009). ⚠️ R² 수치는 중국 주식 일간 — 크립토 아님 |
| σ-of-range 단위 문턱은 종목 간 이전된다 | **CONFIRMED** | Kase(2005), >50,000 데이터포인트 재검증: 데이터셋별 σ **0.13** vs 상품별 변동 **0.03**; *"no adjustment must be made… based on the futures contract traded"*. **charter 핵심 주장의 직접 지지.** ⚠️ range percentile 검증이지 P&L 검증 아님 |
| 학술 vol-targeting 이 청산 문턱을 지지한다 | 🔴 **CONTESTED — 그리고 보통 인용되는 뜻이 아니다** | Moreira-Muir(2017) *JF* 72(4)·Barroso-Santa-Clara(2015) *JFE* 116(1)·Harvey et al.(2018) *JPM* 45(1) 는 전부 **사전 노출(notional)** 을 스케일하고 **어떤 논문도 stop/trail/giveback 을 검정하지 않는다.** 그리고 Cederburg et al.(2020) *JFE* 138(1): 103 전략 중 managed 가 Sharpe 우위 **53/103**(동전), 유의 개선 **8/103**, 시장요인 OOS Sharpe **0.42(managed) vs 0.46(unmanaged)**. Liu-Tang-Zhou(SSRN 3283395): look-ahead 교정 후 *"maximum drawdown is 68–93% in almost all cases"* |
| ⇒ **이 문서가 채택한 프레이밍** | — | **정규화를 "드로다운·꼬리 통제"로 프레임하면 견고하고(Harvey et al. 전 자산군; Barroso 초과첨도 18.24→2.68), "Sharpe 개선"으로 프레임하면 Cederburg 가 반증한다.** §7.1 이 그렇게 서술한다 |
| Chandelier 유효성 (LeBeau) | **UNSUPPORTED** | Bulletin 에 **성과 통계 0건**. *"We have had good results"* = 일화 |
| Kaufman 적응 파라미터 우위 | **UNSUPPORTED** | ER/KAMA 공식은 CONFIRMED(`SC = [ER×(0.6667−0.0645)+0.0645]²` — 제곱 주의, KAMA(10,2,30))이나 ER→SC 매핑은 **유도 없는 임의 함수 선택**이고 독립 검증 0. Kaufman 의 실제 변동성 스톱 = `2 × average(High−Low)` 약 1개월, **True Range 아님, 3× 아님** |
| Tharp/Basso 랜덤 진입 연구 | **WEAK** | 실재·기계적으로 정밀(동전 진입, 10 선물, 3×ATR(10일 EMA) 종가 트레일, 라쳇만, 1% 리스크, **승률 38%**)이나 **미발표**, Sharpe/MDD/PF 없음, 1980~90년대 추세 이례 국면. **"청산이 진입보다 중요"의 근거로 쓰지 말 것** |
| ⭐ **채용한 기제 2개** | — | ① **이익 마일스톤 라쳇**: 3 ATR → 1.5 → 1.0 → *"as close as half an ATR"* → §4.2 F2 의 `giveback_ladder` ② **max-of-two-ATRs 가드**: *"a short average and a longer average (maybe four bars and twenty bars) and use the average that produces the widest stop"* → §4.2 F2 의 `A_t` 정의 후보 |
| 🔴 **문헌 자신의 경고 = 우리 문제** | **CONFIRMED** | 측정한 모든 출처가 단일 vol-scaled 트레일이 **최상위 트레이드를 절단한다**고 말한다. Bulkowski 원문: *"all of the stop methods tended to take you out of the best performing trades prematurely, so you can't use the method as the ONLY way to exit a trade."* **39% 포획률은 대칭 vol-scaled 트레일의 예상된 실패 모드**이고 문서화된 처방은 정확히 3개 — 이익 마일스톤 라쳇 · 비대칭/semi-variance 스케일 · vol 스톱을 유일 청산으로 쓰지 않기 |
| ⭐ 트레일 폭 | **CONFIRMED — 07-22 스톱압착 사고의 직접 인용처** | **Dai · Marshall · Nguyen & Visaltanachoti (2021), *International Review of Finance* 21(4):1334–1352**: 트레일링 스톱은 총·하방 리스크를 줄이고 **더 넓은 문턱(고점 아래 20% 까지)이 가장 효과적**이며 평균수익엔 비용이 있다. **즉 tight trail 은 wide 보다 나쁘다** — §7.2 의 "바닥 값 불변" 판정을 문헌이 지지 |

### D-2. Triple-barrier 와 시간 배리어 (1차 코드 확인)

- **CONFIRMED verbatim** (AFML ch.3 요약): *"Two horizontal barriers: profit-taking and stop-loss —
  **based of a dynamic function of estimated volatility**. One vertical barrier: expiration limit —
  **defined in terms of number of bars elapsed** since position was taken."*
- σ 추정자 = **`close.pct_change().ewm(span=100).std()`** (snippet 3.1) — **일간 종가 수익률의 EWM std,
  ATR 아님.** 배리어 = `p·(1 ± multiplier·σ)` (snippet 3.2). `minRet` 이 우리 수수료 바닥의 직접 유사물.
- 수직 배리어 = `addVerticalBarrier(..., numDays=1)` (snippet 3.4) — **고정 봉수, 변동성 미스케일.**
- **질문의 직접 답**: 시간 배리어의 vol-스케일은 **문헌의 미해결 공백**이다(관행이 아님). de Prado
  본인의 답은 **시계 시간 → 활동(dollar) 시간 대체**다(ch.2.3; dollar bars *"the most stable of the 4 types"*).
- **자체 유도(시뮬 검증)**: `E[τ] = k² 봉`, σ 무관 → 가격 문턱을 k·σ 로 두면 기대 보유시간이 이미 정규화.
  ⇒ **시간 문턱은 봉 단위, ATR 곱하지 않기** (§4.2 F4 채택).
- **경고 인용**: AFML ch.13 — *"Trying to discover the optimal thresholds by brute force with historical
  data easily leads to overfitting."* → §7.1 의 "스윕 금지" 조건과 같은 축.
- **AFML ch.15**: 대칭 payoff 에서 `θ[p,n] = (2p−1)/(2√(p(1−p)))·√n` — **π 가 소거**되어 Sharpe 는
  precision 과 빈도만의 함수. p=0.55 → θ=2 에 **n≈396 베팅/년** 필요; 주간(n=52)이면 **p≈0.634** 필요.
  비대칭 payoff 에선 소거가 깨진다 = **승자 포획을 깎으면 필요 precision 이 올라간다**의 형식적 진술.

### D-3. 자유도 — §7.1 본문에 반영 완료

(a) CONFIRMED 정량 · (b) CONTESTED · 진짜 근거 = 계층적 shrinkage. 상세는 §7.1.
추가 수치: Harvey & Liu(2015) *JPM* 42(1) `p_M = 1−(1−p_S)^N`, N=10@0.05 → **0.401**; T=240·SR 0.75·
N=200 → haircut ≈**60%**; 규칙 원문 *"the haircut is almost always more than… 50% when the annualized
Sharpe ratio is less than 0.4… when the Sharpe ratio is greater than 1.0, the haircut is at most 25%."*
Harvey·Liu·Zhu(2016) *RFS* 29(1): **t > 3.0**, BHY-함축 임계 post-2010 **3.39**, FWER 5% 면 **3.9**,
*"It reaches **4.00 in 2032**"*; 296 공표 유의 요인 중 **158 false discovery(Bonferroni)**.
PBO/CSCV 기각 규칙 원문: *"reject models for which PBO is estimated to be greater than **0.05**"*
(블로그가 인용하는 0.5 가 아니다). ⚠️ Pardo 의 WFE 임계값(50%/0.6/0.3)은 **블로그·팟캐스트 전용
= WEAK, Pardo 에 귀속 금지**. plateau-vs-peak 는 일관 귀속되나 **정량 규칙은 전부 블로거 창작**.
"파라미터당 30 트레이드" 규칙은 **찾을 수 없었음 = 미확인**(원서 전문 미확보).

### D-4. 사전 계획(playbook) — §0.5 의 포획률 정정 근거

| 주장 | verdict | 근거 |
|---|---|---|
| Disposition effect 존재·크기 | **CONFIRMED, 수치 정확** | Odean(1998) *JF* 53(5) Table I: PLR **0.098** / PGR **0.148**, t=**−35**; 원문 *"more than 50 percent more likely to be sold"*. 계좌 수준(1,893): PGR 0.57/PLR 0.36, diff 0.21, t=19 |
| 조기 익절의 기회비용 | **CONFIRMED** | Table VI: 판 승자 vs 유지한 미실현 손실, 252거래일 초과수익 **+0.0341, p=0.001**. ⭐ Table III: **판 승자 평균 +0.275 vs 유지한 미실현 이익 +0.463** — 이익이 작게 수확된다 |
| 그것이 **비용인가** | 🔴 **CONTESTED — 자기에게 불리하게 표기** | Locke & Mann(2005) *JFE* 76(2), CME 플로어 트레이더: *"hold onto losses significantly longer than gains, but we find **no evidence of costs**"* + 동시에 *"measures of relative trading discipline have predictive power for subsequent trading success"* — **양쪽을 함께 인용하거나 둘 다 빼야 한다.** Dorn & Strobl(2023) *JBF* 153: disposition-정합 매매가 정보 비대칭 변화에 대한 **최적** 반응일 수 있다. Ben-David & Hirshleifer(2012) *RFS* 25(8): 매도 확률이 손익에 **V자**이고 0에서 점프 없음 → 기제 자체 공격 |
| ⇒ **이 문서의 표현 규율** | — | **"disposition effect 가 우리에게 X 를 물린다"고 주장하지 않는다.** 우리 자체 측정된 포획 부족이 비용이라는 주장만 하고, 그 주장엔 문헌이 필요 없다 |
| 크립토 disposition | **CONTESTED / weak** | Schatzmann & Haslhofer(2023) *Digital Finance*: 존재하나 *"not consistently present throughout the observation period"*, 18지표 중 **11**; 2017 TRB 는 유의 **음수**(−29.31 등). Odean 급 per-trader PGR/PLR 크립토 연구 **없음** |
| Implementation intentions | **d=0.65 CONFIRMED / 매매 적용 UNSUPPORTED** | Gollwitzer & Sheeran(2006) *AESP* 38: *"**94 independent tests** showed… **d = .65**"*. 효과 4종 중 3번째가 우리 문제 — *"**disengagement from failing courses of action**"*. ⚠️ "~8,000 참가자" 는 **미확인 — 쓰지 말 것.** 🔴 **매매·포지션 관리·청산 결정에 적용한 엄정 연구는 존재하지 않는다** — 우리는 유추로 채용하고 그렇게 표기한다 |
| 사전 커밋 장치 | **CONFIRMED, 반전 포함** | Ariely & Wertenbroch(2002) *Psych.Sci* 13(3): 자발적 데드라인은 성능을 **개선하지만 최적으로 설정하지 못한다** — 외부 부과(균등 간격) **M=88.76** > 자발 **M=85.67**, t(97)=3.03. ⭐ **최선은 외부 부과였고 자발은 중간이었다. 결핍은 커밋 실패가 아니라 간격 최적화 실패였다** ⇒ **"좋은 계획에 사전 커밋"이 승리 요인이고, 사다리 캘리브레이션이 커밋 행위만큼 일한다.** Ashraf et al.(2006) *QJE* 121(2): +81% 저축이지만 **take-up 28.4%** — 자동 시스템은 take-up 100% 이므로 **playbook 을 하드코딩하는 편이 낫다는 논거** |
| 🔴 **MFE 포획률 벤치마크** | 🔴 **존재하지 않음** | 학술·업계 기준값 조사 **0건**. 유통 수치는 저널링 SaaS 블로그 전용 = **UNSUPPORTED**. 구조적 이유 3개(인과 규칙의 <100% 천장 · 고변동성이 기계적으로 낮춤 · 목적함수 아님) → §0.5 정정 |
| ⭐ Turtle 의 자기 서술 | **CONFIRMED verbatim** | *"watching decent profits of 10% to 30% fade to a small loss… a profit of 80% to 100% drop by 30% to 40%"*, *"Waiting for a 10 or 20 day new low can often mean watching 20%, 40% even 100% of significant profits evaporate."* 그리고 **전 유닛 일괄 청산, scale-out 없음** |
| 스톱 규칙의 조건부 구조 | **CONTESTED — 그리고 그 조건 구조가 유용한 산출** | 랜덤워크·0/1 규칙 → **엄격히 손해**(Kaminski & Lo 2014 *JFM* 18C) · 짧은 샘플링 주기 → 가치 없음(같은 논문) · 모멘텀/직렬의존 존재 → 있음 · **고변동성 → 가치가 커진다**(Han·Zhou·Zhu barrier-option 논리) · 평범한 주식 롱온리 → 수익 개선 없음, 리스크만(Lei & Li 2009 *FSR* 18(1)) |
| ⚠️ Kaminski & Lo 50~100bps 인용 시 필수 단서 3개 | — | ① *"during stop-out periods"* 조건부이고 무조건 알파 아님 ② 스톱 자산이 **미국 장기국채**라 flight-to-quality 수익이 포함 — 크립토 perp 엔 대응 leg 없음 ③ **짧은 샘플링 주기에서 가치 없음** → 인트라데이 크립토 외삽은 이 논문이 지지하지 않음 |
| ⭐ 최상급 on-domain | **CONFIRMED** | **Sadaqat & Butt (2023), "Stop-loss rules and momentum payoffs in cryptocurrencies," *J. Behavioral & Experimental Finance* 39:100833** — **147 크립토, 2015-01~2022-06, ±30%**: 스톱로스 모멘텀이 **모든 시장 국면·모든 문턱 수준에서** raw·위험조정 수익·Sharpe·알파 우위. 저자들이 명시적으로 스톱을 disposition effect 에 대한 행동 가드레일로 프레임. ⚠️ 초록 2개 인덱스 경유(전문 미독), Sharpe 우위는 **2022 제외** 대부분 연도 유지 |
| ⭐ 크립토에서 스톱이 더 가치있는 이유 | **CONFIRMED(모델)** | Han·Zhou·Zhu(SSRN 2407199) 일반균형 모델이 차이를 배리어 옵션으로 가격한다: *"The greater the volatility, the greater the value of the option, and the greater chance for the stop-loss strategy to outperform."* 1926–2013, 10% 스톱: EW 모멘텀 최악월 **−49.79% → −11.36%**, Sharpe **0.165 → 0.369** |
| 체계적 vs 재량 | **CONFIRMED, 단 우리 질문에 답하지 않음** | Harvey et al.(2017) *JPM* 43(4), >9,000 펀드: systematic macro appraisal **0.44** vs discretionary **0.31**. **그러나 이것은 펀드 계열 비교이고 전략 내 계획 준수를 다루지 않는다 — 중도 override 를 전혀 다루지 않는다.** 계획 이탈이 해롭다는 근거로 인용 금지 |
| 🔴 "계획 override 가 해로운가" | 🔴 **UNSUPPORTED (매매 도메인)** | 엄정 연구 없음. Locke & Mann 이 가장 근접하고 모호. 자주 인용되는 "override 90% 는 무작위와 다르지 않다"는 **사법 판단 지원** 세팅 |

### D-5. 국면/상태 조건부 청산

| 주장 | verdict | 근거 |
|---|---|---|
| ⭐ **상태 조건부 청산의 이론적 근거** | **CONFIRMED — 최상급** | **Lipton & López de Prado (2020) arXiv:2003.10502.** §4.1 에 원문 인용. 강한 논지 → 홀드, 약한 논지 → 조기 익절. 배리어가 평균회귀 속도·변동성 단위에서 무차원 |
| 국면 조건부의 부가가치 | **CONFIRMED but modest** | Ang & Bekaert (NBER WP 10080 / *FAJ* 2004): 기대 체류 **9.2개월(calm) / 7.6(bear)**, σ **2.81%/5.04%**; OOS 전주식 Sharpe **1.07(regime) vs 0.90**. **≈ +0.10~0.20 Sharpe, 거래비용 총액 기준(gross)**. 저자 자기 caveat: *"the presence of regimes with different correlations and expected returns is **difficult to exploit**"* |
| ⚠️ Kritzman·Page·Turkington(2012) *FAJ* 68(3) | **UNVERIFIED** | 유료·**정정(erratum) 존재**(FAJ 2016) → **간접 인용 수치를 문서에 넣지 말 것** |
| 🔴 **핵심 실패 모드** | **CONFIRMED — 이 설계의 형태를 정한 결과** | **Daccò & Satchell (1999) *Journal of Forecasting* 18(1):1–16**: 국면 모델은 IS 에서 아름답게 맞고 *"usually outperformed by random walks… out-of-sample"*. 기제가 결정적 — **국면 오분류만으로도, 비선형 모델이 참이고 문턱 외 모든 파라미터를 알아도, 선형 모델보다 나쁘게 예측할 수 있다.** 처방: **통계 손실함수 아니라 경제 손실함수로 평가** ⇒ **상태 변수는 틀려도 싸야 한다 = 연속 소프트 배수, 절대 이진 게이트 금지.** §6.4 가 Outlook 을 degree 로만 두는 이유이자, §3-O④(소프트 다이얼을 이진 게이트로 이식한 실사고)와 같은 교훈 |
| 탐지 지연 | **CONFIRMED, 정량** | Alvarez·Camacho·Ruiz(2019) *JBES* 37(3): 실시간 필터 확률이 **2001:3 / 2008:4** 에야 0.5 교차 = NBER 시작 후 **1분기·3분기**; 실시간 오탐 1967:1·1979:2·1990 이후 1년. ⭐ 그리고 *"the uncertainty… **increases significantly around the turning points**"* — **전환점에서 상태 추정이 가장 못 믿을 만하다.** ⇒ 체류 ~8기 × 지연 1~3기 = **국면 가치의 12~38% 가 탐지에 소실.** ⚠️ Hamilton **filtered**(과거+현재, 거래 가능) vs Kim(1994) **smoothed**(미래 사용) 구분 필수 — smoothed 를 국면 신호로 그리는 것은 look-ahead |
| Hysteresis | **필요성 CONFIRMED / 특정 임계 UNSUPPORTED** | Shu·Yu·Mulvey (arXiv 2402.05272v2) statistical jump model: `Σ l(x_t,θ_{s_t}) + λ·Σ 1{s_t≠s_{t−1}}` — **λ = 상태 전환에 스스로 매기는 값**. *"the jump penalty moderates the frequency of state transitions"*, **λ 는 통계 기준이 아니라 전략 Sharpe 를 최대화하는 시계열 CV 로 선택.** OOS 1990–2023, 거래비용+1일 지연 포함, 연수익 **+1~4%p** 개선. 원리 인용(Nystrup et al.): 목적은 *"**not to predict regime shifts**… but to identify **when a regime shift has occurred**, and then benefit from the persistence."* 🔴 **"0.7 진입 / 0.3 해제"를 처방한 1차 출처는 없다 — 하드코딩 금지** |
| vol percentile 로 청산 공격성 차등 | 🔴 **미입증, 가장 가까운 검정은 음성** | Tanaka(2026, Zenodo 20840128) 크립토 perp 롱숏 ~696일: 8종 익절 트리거 전부에서 **트리거 후 되돌림 ≈50%**, 최선 방향 필터 ~53% 이고 **Bonferroni 에서 사망**(p≈0.53); *"any apparent Sharpe improvement is volatility reduction, not reversion capture."* ⇒ **vol percentile 조건화는 분산 감소로 예산하고 알파로 예산하지 말 것** |
| 상태변수 품질 | **CONFIRMED** | 실현변동성 percentile ≫ 이분산 강건 variance ratio(Lo & MacKinlay 1988 *RFS* 1(1)) > ADX ≫ 단기 Hurst(사용 불가). Hurst·ADX 상세 = §6.1 경고 2건 |
| 국면 전환의 회전 비용 | **미확인** | Kritzman 유료. Ang & Bekaert 의 +0.1~0.2 는 **gross**. **"국면 조건화가 비용을 넘는가" 는 우리가 검정해야 하는 열린 문제** |

### D-6. Anti-martingale 불타기 (2003 1차 문서 직독)

출처: *The Original Turtle Trading Rules*, © 2003 OriginalTurtles.org, 37pp, 서문 서명 "Curtis Faith."

| 항목 | verdict | 원문 |
|---|---|---|
| N 정의 | **CONFIRMED verbatim** | *"**N is simply the 20-day exponential moving average of the True Range**… N represents the average range in price movement that a particular market makes in a single day, accounting for opening gaps."* `TR = Max(H−L, H−PDC, PDC−L)`; `N = (19·PDN + TR)/20`; 초기값은 20일 단순평균 |
| Unit 산정 | **CONFIRMED verbatim** | *"**Units were sized so that 1 N represented 1% of the account equity**."* `Unit = (1% of Account)/(N × $/point)`. 워크드: N=0.0141, $1M, $/pt=42,000 → **16.88 → 16 계약**. $100k 면 1.688 → 1 = *"the granularity of adjustment is too large"*. **N 은 주간 1회 갱신** |
| 사다리 간격 | **CONFIRMED verbatim** | *"added to those positions at **½ N intervals**… based on the **actual fill price of the previous order**"*; *"**it was possible to add the maximum four Units in a single day**"* |
| 스톱·roll-up | **CONFIRMED verbatim** | *"**No trade could incur more than 2% risk**… stops were set at **2 N below the entry**"*; *"**if additional units were added, the stops for earlier units were raised by ½ N**… all the stops for the entire position would be placed at 2 N from the most recently added unit."* 갭 케이스는 예외(자기 체결가 기준 2N) |
| 유닛 상한 4단 | **CONFIRMED verbatim** | 단일시장 **4** · 밀접상관 **6** · 느슨상관 **10** · 단일방향 **12**. 존재 이유: 1987-10 폭락 다음날 금리선물 롱 만재 → *"**20% to 40% of account equity was lost in a single day**"*. 그리고 *"decrease the size of the notional account by **20% each time we went down 10%**"* — **불타기는 공격적 드로다운 디리스킹과 짝**이었다 |
| 🔴 4유닛 총리스크 | **~5%, 문서가 명시하지 않음(내가 계산, 독립 재현됨)** | 0.5N+1.0N+1.5N+2.0N = **5.0N**. Whipsaw 변형만 4×0.5N = **2.0N = 정확히 2%** |
| 청산 | **CONFIRMED verbatim** | System1 10일 저점 / System2 20일 저점, *"**All the Units in the position would be exited**"* — **scale-out 없음** |
| 볼록성 논거 | **CONFIRMED, 정량** | CFM, "The Convexity of Trend Following"(2018): 추세 크기에 **비례**하는 포지션은 P&L 이 누적 이동의 **2차**(α=2). 부호만(±1)로 바꾸면 *"a reduction in convexity"* 이고 그 효과는 *"to **reduce the size of the fat tails**. **If one continues to build up a position as trends get bigger, one assumes more risk infrequently, the definition of Kurtosis, or fat tails**."* 또 *"Diversifying reduces that convexity but improves the Sharpe ratio"*. SG CTA 지수 ~6개월 지평 α=2 적합 **R²=0.18** vs 월수익 산점도 **0.02** ⇒ **4유닛 캡은 리스크 사후생각이 아니라 Sharpe-vs-볼록성 다이얼이다** |
| 전제(추세 자기상관) | **CONFIRMED, 그러나 우리 지평이 아니다** | Moskowitz·Ooi·Pedersen(2012) *JFE* 104(2): *"**all of the most recent 12-month lag returns positive** (and nine statistically significant)"*, t 최대 +6~7; 58 상품 1965–2009 전부 양수. Hurst·Ooi·Pedersen(2017) *JPM* 44(1): 67 시장 **1880–2016**, **1880년 이후 모든 10년**에서 양수, 60/40 최대 드로다운 10개 중 **8개**에서 양수. ⚠️ **이것은 유동 선물의 1~12 개월 lag 이다.** MOP 는 고빈도를 명시적으로 피했다 — *"contaminated by market microstructure effects such as stale prices."* **"lag 1~12 자기상관 양수"를 인트라데이 불타기의 허가로 수입하지 말 것** |
| ⭐ Kelly 가 불타기를 지지하나 | **CONFIRMED, 정식화됨** | Hsieh·Barmish·Gubner(2020) *IEEE L-CSS*. §4.2 F5 판정2-b 에 반영 |
| 🔴 불타기의 직접 실증 | 🔴 **UNSUPPORTED** | **어떤 검색 각도에서도 peer-reviewed 검정 0건.** 전부 블로그·벤더·강의. 간접 근거 3개(CFM 볼록성 · MOP/HOP 자기상관 · Kelly 확장)는 존중할 만하나 **실증 검정이 아니다** |
| 최선의 음성 근거 | — | Rajadhyaksha(2026) 페어트레이딩 11 섹터 2021–2026, 스프레드 크기로 사이즈 스케일: *"**scaling parameters are not statistically significant predictors of returns**"*(adj R² ≈ 0.03) 이나 *"**ARE significantly associated with maximum drawdown**"* ⇒ **"스케일링은 평균이 아니라 드로다운을 움직인다"가 우리 불타기 작업이 이겨야 하는 귀무가설** |
| 우리 자체 반론 확인 | **CONFIRMED, 2경로** | ① 산술: 4유닛에서 평균진입은 돌파 위 0.75N, 공통 스톱은 그 **아래** 0.5N (총 5N vs 2N) ② CFM: *"one assumes more risk infrequently, the definition of Kurtosis"* — **최대 포지션이 최대 추세 확장과 일치한다** |
| Scale-out | **UNSUPPORTED as alpha** | Turtle 은 하지 않았다. Tanaka(2026) ~50% 되돌림, 최선 필터가 Bonferroni 실패. **분산 감소로만 정당** |
| Ryan Jones fixed-ratio · Tharp "anti-martingale" 라벨 | **UNSUPPORTED / 마케팅** | 학술 검정 0, 독립 검증 0. 자기 서술 목적이 *"accelerate the growth of small accounts"*. Tharp 의 "anti-martingale" 은 fixed-fractional sizing 의 **라벨**이고 근거가 아니다. (단 실질적 *비판* 논문도 없음 = "지지 근거 없음"이지 "반대 근거 있음"이 아님) |

### D-7. 이 조사가 이 설계를 바꾼 지점 (읽고 안 바꿨으면 조사한 의미가 없다)

| # | 바꾼 것 | 어디 |
|---|---|---|
| 1 | §7.1 의 자유도 논증을 "(b) 는 자유도 0" → **"(b) 는 CONTESTED, 진짜 근거는 계층적 shrinkage"** 로 전면 재작성 | §7.1 |
| 2 | 범주별 계수 `h(kind)`·`w(kind)` 를 **고정 상수 → shrinkage 추정치 `n/(n+k)`** 로 변경 | §7.1 · §4.2 F2·F7 |
| 3 | **정규화 인자를 `NUMERIC_TUNING_KEYS` 에 등록 금지**를 명시 조건으로 추가(등록하면 논증 무효) | §7.1 |
| 4 | 포획률 39%→70% 를 **북극성에서 제거**하고 진단 보조 지표로 강등 | §0.5 |
| 5 | giveback cap 을 **스칼라 → 이익 마일스톤 사다리**(LeBeau) | §4.2 F2 |
| 6 | `A_t` 정의에 **max-of-two-ATRs 가드**(4봉/20봉) 후보 추가 | §4.2 F2 |
| 7 | Turtle 총리스크 5% 정정 + **`charter.add_total_risk_r` 명시 선언 요구** | §4.2 F5 판정2 |
| 8 | 유닛 크기 감쇠에 **Kelly 시간상관 정식화** 근거 부여 + `ω₁` 측정 항목 추가 | §4.2 F5 판정2-b · §8 S1 |
| 9 | 시간 문턱을 **봉 단위, ATR 곱 금지**로 확정(자체 유도 + de Prado 1차) | §4.2 F4 |
| 10 | **Hurst 0.55 · ADX 25 가 기존 conviction 입력에서 실패**함을 명시하고 `c_approach` 최상위 가중을 그것으로 강화 | §6.1 |
| 11 | Outlook 을 **연속 degree only, 이진 게이트 금지**에 Daccò & Satchell 근거 부여 | §6.4 · D-5 |
| 12 | 상태 조건부 청산에 **Lipton & de Prado 닫힌 형식 근거** 부여 | §4.1 |
| 13 | 정규화 자체에 **Kase >50,000 포인트 이전성 실측** 근거 부여 | §7.1 |
| 14 | 07-22 스톱압착 판정("바닥 낮추지 않는다")에 **Dai et al. 2021 wide>tight 근거** 부여 | §7.2 · D-1 |
