# ZONE SCENARIO OVERHAUL — 즉발 신호 → zone 사전 시나리오 매매 전면 재설계

> **SSOT for the overhaul (2026-06-12, 주인님 /goal 결심).** §16(`CONFLUENCE_ZONE_DESIGN.md`)이 깐
> *측정 instrument*를 드디어 **매매 행동**으로 연결한다. §16 = WHERE/QUALITY/DIRECTION 측정. 본 문서 =
> 그 위에 **진입 시나리오 + 구조 청산 + TF 추세 차등 + 분할 사이징**을 *enforce* 하는 행동층.
> 멀티에이전트 설계(Workflow `zone-scenario-overhaul-design`) + Codex/GPT 검증으로 갈아엎는다.

## 0. 주인님 결심 (불가침 목표)

> "1~4까지 전부 차근차근 codex·gpt pro·전문 서브에이전트 역할분담으로, 기존엔진 겹치면 좋은점 추출해
> 합치고, 싹 구현해 기존 시스템 갈아엎자. 큰 성과엔 큰 결심. 지금 이 시스템은 너무 형편없다."

**5년 매매 비전 (불변):**
1. TF별 지지/저항 **zone(겹침 band)** 을 먼저 그린다.
2. **분할진입**: zone 도달 시 1차, 더 깊은 zone 도달 시 2차(평단 낮추기).
3. regime 방향강제 X — **zone 이 방향 결정**(레인지=왕복, 추세=추종). *(DEMOTE soft 로 100%숏 해제 라이브.)*
4. **구조 청산**: 손절=구조(지지/저항) 너머, 익절=다음 반대 zone. **시간컷·ATR 고정 폐기.**
5. **사전 시나리오**: 엔진이 진입 *전에* "여기 1차·더 내리면 2차·여기 손절·저 zone 익절"을 미리 짠다.
6. 저배율 고비중.

## 1. 현 결함 (주인님 지적, 실코드 확인됨)

| # | 결함 | 실상 |
|---|---|---|
| ① | 지지선 1차/2차 분할진입 미작동 | ladder(IMP-284/324, leg2=구조지지선) *구현은 됨*, but `CRYPTO_LADDER_EXECUTE` OFF + **PaperBroker 라 2차 resting LIMIT 불가** → single-leg 폴백 |
| ② | TF 추세 단타/스윙 차등 약함 | threshold_resolver STYLES(scalp/swing) + persona MTF blend *부분* 있으나, "4h=장기→스윙 / 1h=중기 / 15m=단기" 명시 골격 약함 |
| ③ | 손절/익절 ATR 배수 고정 | base SL/TP = `entry ± k×ATR` 지배. structural_stop = **widen-only**(구조로 *대체* 안 함) |
| ④ | 엔진=즉발 신호(사전 시나리오 X) | 엔진은 "이번 봉 패턴 충족?" 즉발. MarketScenarioAnalyzer(IMP-201)는 *시장 narrative+가중치*지 진입 실행 시나리오 아님 |

**근본 원인(자기진단):** observe-first 도그마 + paper 제약 → "측정장치 풍년, 행동 OFF". 측정만 하고
주인님 핵심(zone 시나리오 매매)을 계속 미룸. → **이번 overhaul = 측정장치를 행동으로 연결하되,
enforce 가능한 건 데이터+codex 후 *실제로 켠다*(미루는 함정 회피).**

## 2. 재사용 토대 (이미 깔린 측정 instrument — 갈아엎되 *이건 살린다*)

| 모듈 | 산출(계약) | overhaul 에서의 역할 |
|---|---|---|
| `confluence_zone_map.py` (B2) | `ZoneMap{nearest_support/resistance: Zone{center,lo,hi,density,families,role}}` | **zone 그리기 SSOT** — 시나리오 진입/청산의 가격 band |
| `entry_quality.py` (B3) | `eqr_room_fav_r`(다음 반대 zone 거리R) | **구조 익절 목표** = 다음 반대 zone |
| `exit_depth.py` | `tp_vs_structure`(TP 가 구조 너머?) | TP 깊이 보정 |
| `approach_character.py` (B5) | orderly/panic → hold/break | **방향 판정**(레인지 왕복 vs 추세 돌파) — 5y study 입증 |
| `position_state.py` | RUNNER/EXHAUSTION | 청산 precedence(추세 트레일 vs 반대 zone 익절) |
| `structural_stop.py` | 구조 SL(widen-only observe) | → **구조-우선 SL 로 승격** |
| `leg2_placement.py` | `Leg2Placement{price,strategy,reason}` + `passes_invariants` | **2차 진입 가격 산출**(구조 지지선) |
| `leg_risk_budget.py` | leg1/leg2 risk 배분 | 분할 사이징 |
| `multi_timeframe.py`·`threshold_resolver.py`(STYLES) | MTF verdict·style cell | TF 추세 차등 토대 |

## 3. 4축 설계 (Workflow 합성 후 확정 — 현재 골격)

- **축1 진입 시나리오**: 상태머신 `WATCH(zone 접근 대기) → APPROACH_CONFIRM(B5 접근성격) → ENTER_1(1차)
  → ENTER_2(더 깊은 zone 도달 시 2차 평단) → MANAGE`. 분할 가격 = zone 거리(ATR 아님).
- **축2 구조 청산**: SL = 반대 zone 너머(structural_stop 구조우선화), 익절 = 다음 반대 zone(B3),
  시간컷 폐기 → 구조 invalidation 청산. RUNNER=트레일 / 레인지=반대 zone.
- **축3 TF 추세 차등**: 4h=장기(스윙 방향·zone 우선순위) / 1h=중기(필터) / 15m=단기(타이밍·접근성격).
- **축4 사이징·분할**: 저배율 고비중 + 1차/2차 risk 배분. conviction = density(B2)×approach(B5)×room(B3).

> ⏳ 엔진 전수 처분(살림/합침/신호흡수/제거) + 의존순 로드맵 = **Workflow 합성 결과로 채움**(§5).

## 4. 안전 불변식 (overhaul 내내 불가침)

1. **실거래 차단** — paper/binance_virtual 데모 전용. mainnet 발주 누수 0.
2. **기존 안전게이트 보존** — kill_switch·**F3 ALL_BLOCK 보호SL**·no-retreat SL·fee_edge·correlation/heat·dup_guard.
3. **롤백 플래그** — 모든 행동 변경은 env 플래그(default 안전) + observe→enforce 사다리. 단 *측정만 하고
   미루는 함정 회피*: 데이터+codex 충족 시 실제로 켠다.
4. **디버그 가능 결합** — 거대 결합계 한번에 X. 한번에 하나, 격리, 단위 검증.
5. **codex_required** — signal/risk/execution/learning 변경은 Codex(/GPT) 적대검증 후 완료.

## 5. 엔진 처분 + 구현 로드맵 (Workflow 합성 확정, 2026-06-12)

### 아키텍처 — 2-pass 비동기 상태머신
즉발 신호 폐기 → **scan-pass(plan 산출/큐잉) ↔ watcher-pass(zone 도달 감지 후 발주)**. 핵심 통찰:
**측정 instrument(B2/B3/B5/structural_stop/position_state/exit_depth)는 이미 라이브 observe 중**.
빠진 것은 (1)plan 큐잉 backbone (2)진입 zone 절대좌표를 Position에 persist (3)watcher fire 배선 —
즉 "새 로직 발명"이 아니라 **"측정된 구조좌표를 진입→관리로 운반 + 상태전이 driver"**.
**`pullback_queue.py`(watcher-pass+4-outcome 큐)·`leg2_placement`·`leg_risk_budget`를 차용**(재발명 0).

```
scan-pass:   engine.evaluate→side(방향만) → build_zone_scenario(snapshot,side)
             → ZoneScenario{enter1=zone경계, enter2=다음깊은zone, sl=structural, tp=반대zone(B3), state=WATCH}
             → scenario_queue.enqueue (observe=journal만, 주문 X)
watcher-pass: WATCH ─mark가 zone 근접─▶ APPROACH_CONFIRM ─B5 approach==thesis ∧ touch enter1─▶ ENTER_1(leg1)
             ENTER_1 ─touch enter2 ∧ SL미돌파─▶ ENTER_2(leg2 평단) ─▶ MANAGE(position_monitor 인계)
             any ─SL돌파|runaway|TTL─▶ ABORT  (pullback_queue 4-outcome 동형)
```
신규 모듈 5: `zone_scenario.py`(순수 planner)·`scenario_queue.py`(영속 driver)·`structural_tp.py`·
`structural_exit.py` + Position/OrderRequest 4-필드(structural_exit_target/invalidation/density/scenario_basis).

### 38엔진 전수 처분
| 처분 | 엔진 | 비고 |
|---|---|---|
| **zone_core**(side-provider) | TrendPullback, Breakdown | RSI divergence edge 유일 보유 + reversal-aware. zone 시나리오 1차 방향공급 |
| **merge**(구조 측정 흡수) | WyckoffSpring/UTAD, HTFSwingFailure, AlBrooksSecondEntry | definitive 구조(swing penetration→zone SL widen) |
| **absorb_signal**(독립진입 박탈→입력) | MomentumBurst·Donchian·Session·FundingFlow / SupportDipLong·FibonacciPullback / FundingContrarian·LSR·CrowdFade·SpotPerpCVD·BasisExtremeFade | zone band/방향/타이밍/conf-weight 입력으로 강등 |
| **keep**(독립 유지) | LiquidationRecover, FearGreedExtreme + 잔여 10(CVD·FVG·NakedPOC·Elliott·Keltner·LiquidityGap·MaxPain·VWAPBand·VWAPReclaim·VolContraction) | diversity 보존(feedback_signal_diversity) — 잔여 10은 후속 감사 |
| **retire** | CrowdedSqueeze | edge 중복(Funding+LSR) |

### 로드맵 (의존순, observe-first, 3-플래그 롤백 byte-identical)
| P | 작업 | 모드 | dep |
|---|---|---|---|
| ~~**P0**~~ ✅ | `scenario_queue` backbone (즉발신호→큐 분리, pullback_queue 일반화) | observe(큐+journal) | — |
| ~~**P1**~~ ✅ | `zone_scenario` planner + scan-pass 배선 (enter1/2/sl/tp=B2 band 경계, ATR아님) | observe(분포 기록) | P0 |
| ~~**P2**~~ ✅ | watcher-pass 상태전이 + cohort analyzer (fire=no-op) | observe | P1 |
| ~~**P3**~~ ✅ | Position 4-필드 구조좌표 운반 배관 | observe(persist만) | P1 |
| **P4** | WATCH→APPROACH approach 방향게이트 enforce | **enforce**(cohort n≥30+codex-quant) | P2 |
| **P5** | ENTER_1/2 실발주 enforce (**분할진입 라이브**) | **enforce**(codex-safety) | P3+P4 |
| **P6** | **구조 SL/TP enforce**(ATR고정·시간컷 폐기) | **enforce**(codex-safety) | P3+P5 |
| **P7** | 엔진 흡수 마이그레이션(38→zone-core, 점진 diversity 보존) | 점진 | P5+P6 |

### ⚠️ 라이브 관측 핵심발견 (2026-06-12, P0-P4-observe 가동 ~2h, n_terminal=118) — **설계 분기**
**reach_rate 0.093 (zone 도달 9%) · aborted_runaway 90% 중 born_pct 0.963.** 즉 runaway 의 96%가 WATCH 에서
<2분(median 20s) 즉시 발화 = **신호 발화가격이 이미 `enter1 + runaway_k·R` 너머라 zone 풀백진입이 도달불가
('born-runaway')**. '풀백이 안 온 시장현상'이 아니라 **planner 가 momentum 신호(LiquidityGap short reach 2%,
FearGreed long reach 9%)에 *먼 구조 zone*(>1.5R 풀백)을 진입좌표로 배정한 결과**. runaway 가드는 정상(먼 진입
거부) — 드러난 건 *zone 풀백-진입 모델이 현 신호 대부분에 부적합*(신호가 zone 에서 이미 떠난 중에 발화).
→ **설계 분기(주인님 결정 필요, directional)**: ⓐ entry-reachability filter(현재가 대비 진입 zone 이 X·R 이내일 때만
enqueue) ⓑ engine-eligibility(zone-entry 는 mean-reversion/지지반등 엔진에만, momentum/breakout 은 즉발 유지) ⓒ
runaway_k 완화. **셋 다 overhaul 적용범위를 재정의** → auto-구현 안 함(통보+결정 대기). 진단=`analyze_scenario_cohort.py`
runaway_breakdown. (born/drift 분류 baked-in, 재현가능.)

### Open questions (Codex/주인님 결정)
- 잔여 10엔진(CVD/FVG/NakedPOC/Elliott/Keltner/LiquidityGap/MaxPain/VWAPBand/VWAPReclaim/VolContraction) zone_absorb 후속 감사.
- WATCH→APPROACH 근접 k·tol_atr_mult = placeholder → 라이브 분포(2차체결률·놓침률)로 결정(하드코딩 금지 0-A).
- enter2(더 깊은 zone) 도달율 충분한가 — 낮으면 분할이 single-leg 퇴화 → m5_ladder cohort 측정 후 조정.
- 비동기 cross-process(main vs bot 큐) 디버그가능성 — decision_id join + scenario_transition journal, observe 실측 전 미확정.
- P5/P6 enforce 전 codex_required = Codex confirmatory 권장(고위험).

### 5b. Codex 독립검증 교정 (2026-06-12, xhigh — Claude 합성 맹점 교정)
**P0(backbone) 착수 가능 — S0/S1 잔존 0**(observe-only·broker 미import·default no-op·pullback lock/atomic/TTL +
scenario_id/decision_id/transition journal). 단 **P5/P6 enforce 전 아래 교정 필수**(채택 S1):
1. **fire_fn = `executor.execute_signal`(full gate path) — `risk_submit` 직행 절대 금지.** duplicate_position_guard·
   fee_edge·SEQ·low_vol·entry_reprice·maker_guard·trade_logger 가 *전부 executor.execute_signal 내부*(risk_submit
   은 RiskEngine.evaluate_order 만). watcher 는 fire 시점에 scenario 좌표(enter/sl/tp)+신선 mark 로 executor 재진입.
   (executor.py:603·1114·1380, risk_submit.py:44)
2. **scenario source cohort 전파** — trade_log open row 에 source='scenario' 신규 필드 + reconstructor·Kelly cohort
   분리. 현재 decision_id join 은 attribution 만 도움(cohort 분리 X). 학습오염 차단 위해 P5 전 배관.
   (trade_logger.py:862·935, position_reconstructor.py:38, kelly_sizing.py:136)
3. **구조 SL = 별도 계약** — structural_stop 은 widen-only *scan 보정*이지 post-entry 구조 SL 승격 엔진 아님(과장).
   ENTER_2 는 structural_sl 을 *발주 전 고정*(no-retreat 정합, base.py:250). structural_exit 신규 모듈이 책임.
4. **watcher ENTER_1/2 = MARKET-only assert** — binance_virtual LIMIT→GTC 경로 존재(binance_virtual.py:1536) →
   fire 는 MARKET 강제(GTC limit 미사용 = 실거래정책·paper 우회 정합).
5. **correlation/heat(RiskEngine) ↔ duplicate(executor-only) 둘 다** fire path 통과(설계의 "risk gate 후 전부보존"은
   부정확 — duplicate 는 executor). → ①(fire=executor) 가 자동 해소.

검증된 재사용(accepted): pullback_queue(4-outcome·fcntl lock·atomic save·decision_id, observe-only)·leg2_placement
(select/passes_invariants too_close_to_sl)·ZoneMap·bot.py:932 watcher 패턴. 실거래 누수=현재 0(주문 paper/virtual
demo allowlist, mainnet=공개 GET 읽기전용). Position 4-필드 추가=구조상 가능(소비계약 P3서 증명).

### 5c. P0 구현 완료 + Codex 검증 (2026-06-12)
✅**P0 `scenario_queue.py`**(commit 대기): ZoneScenario 레코드 + enqueue + evaluate_scenario_pass 상태머신
(WATCH→APPROACH→ENTER_1→ENTER_2→MANAGE/ABORT) + scenario_transition journal. pullback_queue 패턴 차용
(fcntl lock·atomic save·TTL evict·dedup). 3-플래그 default OFF=byte-identical. broker 미import. **Codex
검증: P0 observe S0/S1 잔존 0**(broker 미import·fire_fn None=주문0·execute+fire_fn 둘다일때만 발주·롤백·
큐무결성 accepted). 적발 S2 교정: ENTER_1 leg2 대기창(즉시 MANAGE→대기 후 MANAGE)·corrupt record evict.
회귀 4655+(P0 테스트 13).

**⚠️ P5(EXECUTE on) 전 필수(Codex S1 잠복):**
- **fire_fn 을 `_save()` *후*에 호출**(현재 before — save 실패 시 주문 side-effect만 남고 state 미커밋=
  중복 재시도). 또는 fire idempotency 가드(decision_id/scenario_id).
- **fire exception 시 state advance 금지**(현재 ENTER 로 전진 — 실패면 유지·재시도). 
- fire_fn = **executor.execute_signal**(full gate path, §5b 교정1) — duplicate/fee_edge/SEQ/correlation/heat/
  kill 재검사. MARKET-only assert. scenario source cohort 전파(§5b 교정2).

### 5d. P1 구현 완료 + Codex 검증 (2026-06-12)
✅**P1 `zone_scenario.py`** (commit 대기): `build_zone_scenario(snapshot, side, engine)` 가 B2 ConfluenceZoneMap
band 경계에서 좌표 산출 — long: enter1=nearest_support.hi, enter2=deeper_support.hi, structural_sl=floor_zone.lo−
buf·ATR(structural_stop _ATR_BUFFER 정합), tp=nearest_resistance.lo. short=미러. **불변 검증**(long
structural_sl<enter2<enter1<tp, 위반 시 None=큐 오염 차단). room(B3 compute_expected_net_r)로
room_sufficient·room_fav_r emit. scan-pass hook = `engine_profile.build_entry_decision` 의 `maybe_enqueue_scenario`
(default OFF=no-op, fail-soft, EntryDecision 반환 무영향). **Codex 검증: P1 채택 — S0/S1 잔존 0**
(observe·broker 미import·default no-op byte-identical). 적발 S2 교정: room_fav_r 를 ZoneScenario 에 저장
(cohort 변별 — 기존엔 room_sufficient 만 전달). 테스트 6(long/short geometry·single-leg·no-opposite·bad-side·
OFF no-op·room_fav_r 저장). 회귀 full PASS(exit 0).

### 5e. P2 구현 완료 + Codex 검증 (2026-06-12)
✅**P2 watcher-pass + cohort analyzer** (commit 대기): bot.py `_maybe_scenario_pass(snapshots, settings)` 가
스캔마다 `evaluate_scenario_pass(mark_fn, fire_fn=None)` 1-pass 전이(observe — **fire_fn=None=주문 0**,
ENTER 전이는 would_fire journal 만). `_maybe_pullback_queue_pass` 직후 호출(bot.py 스캔루프). default OFF
(CRYPTO_SCENARIO_ENTRY_ENABLED=0)=no-op byte-identical, fail-soft(예외가 스캔 무영향). transition 은
evaluate_scenario_pass 가 `reports/scenario_transitions.jsonl` 에 self-journal(SSOT 단일 journal — bot.py 는
요약 로그만). enqueue journal 에 density·room_sufficient·room_fav_r 추가(cohort stratify).
**cohort analyzer** = `scripts/analyze_scenario_cohort.py`(read-only): scenario_id 로 enqueue+transition 조인 →
outcome(reached_enter / aborted_{invalidated,runaway,expired} / managed / open) 분류 + room/density/engine|side
stratify + 병행 baseline net-R(즉시진입 decision_id join, reached vs aborted 분리). **정직 한계**: observe 는
zone 터치 현실성(reach_rate)·abort 구성만 측정 — 실현 P&L 아님(fire=no-op). P4 게이트 방아쇠지 P5/P6 근거 아님.

**deep-review(34 에이전트, order-path 6렌즈) 검증 + 백본 S1 경화**: S0 렌즈(mainnet-leak/kill-bypass/
symbol-bypass) **could-not-break**(broker/risk import 0·fire_fn=None 하드코딩·default-OFF byte-identical·
fail-soft 실증). 채택 후 *즉시 수정* — **S1×2(P5 선결, 라이브 무해이나 백본 결함)**:
- **double-fire on save-fail**: fire_fn 이 `_save()` *전* 호출 → save 실패 시 state 미커밋 → 다음 pass 재발주.
  → **fire-after-save 재배치 + `fired_legs` idempotency 마커**(save 커밋 후에만 fire, 실패 시 부작용 0).
- **진입 후 orphan-on-abort**: ENTER_1/2 후 SL 돌파 시 ABORT-evict(무보호 고아) → `_next_state` 의 invalidated
  가드에 `state in (WATCH,APPROACH_CONFIRM)` 추가(runaway/TTL 과 대칭) + ENTER_1 SL 돌파는 **MANAGE 인계**
  (position_monitor SL 소유, deeper-zone 평단추가 금지).
- **S2 reach_rate deflation**: ENTER 후 abort 가 aborted_* 로 집계돼 zone 터치율 과소 → `_outcome` 가
  reached 패밀리(`reached_then_<reason>`)로 분류. corrupt reason 도 `aborted_corrupt` 자체 버킷(≠expired).
S3: dead `field` import 제거(0-C). 테스트 += S1×2(save-fail no-double-fire·post-entry SL→MANAGE long/short)
+ reached_then·corrupt-bucket·real-enqueue-journal-roundtrip + bot-wiring(off/fire_fn=None/fail-soft). 회귀 full PASS.
*defer S3(doc 명시)*: gap-through(봉간 >k·ATR 점프) reach 과소계상=discrete-bar observe 한계 / MANAGE-evict 후
dedup 무력화로 관리중 재적재(P5서 open-position 인지 필요) / `_touched(from_above)` dead param(docstring 정직).

### 5f. P3 구현 완료 (2026-06-12, observe-only)
✅**P3 구조좌표 운반 배관** (commit 대기): OrderRequest·Position 에 4-필드 추가 — `structural_exit_target`
(=ZoneScenario.tp 다음 반대 zone), `structural_invalidation`(=structural_sl 구조 SL), `exit_target_density`
(=B2 density), `scenario_basis`(="zone_scenario:<engine>"). **유일 populate 사이트** = executor.py
`_execute_signal_locked`(request 생성 직후·risk gate 前) — `scenario_coord_observe_enabled()`(env
CRYPTO_SCENARIO_COORD_OBSERVE) ON 일 때만 `build_zone_scenario` 로 산출해 `dataclasses.replace`,
fail-soft(예외/None=좌표 default 유지). broker(paper·binance_virtual) 가 **첫 진입만** OrderRequest→Position
복사(add-on/pyramid 는 current 만 변경=leg1 좌표 보존, clobber 0). persist(positions JSON)+reload 양 broker
3경로(paper deserialize·binance reconcile·binance disk-only) — `.get()` default 로 구버전 JSON 하위호환.
**불가침 안전**: 어떤 SL/TP/주문/리스크/사이징 경로도 이 필드를 읽지 않는다(순수 기록 — 회고 cohort 채점용,
P6 ATR고정→구조청산 enforce 선결). default OFF → build_zone_scenario 미호출 = **행동 byte-identical**
(주문/SL/TP/사이징 불변). 단 직렬화 산출물(positions JSON + order-log asdict)은 inert default 키 4개를
*additive* 추가(backward-compat·기존 max_favorable_r/pre_promotion_tp1 등과 동일 패턴 — 행동 무관). 플랫폼
매핑은 p3-plumbing-map workflow(5 에이전트)가 전 site first-hand 검증. 테스트 7(default-inert·flag-OFF·
open-copy long/short·add-on 보존·persist→reload roundtrip·구버전 하위호환). 회귀 full PASS(exit 0).
**codex_required 충족**: Codex(MCP, xhigh, **교차모델**) 적대검증 — A(행동 byte-identical)·B(어떤 risk/SL/TP/
사이징도 신규필드 미독)·C(frozen replace fail-soft, SL/TP 불변)·D(add-on clobber 0·reduce_only 미populate)·
E(하위호환·mainnet 경로 0) 전부 accepted. **S0=rejected·S1=rejected(잔존 none)**, S2=위 'literal byte-
identical' 표현 정정(=본 문단). deep-review 교차는 rate-limit 로 무효(재시도 보류 — 교차모델 Codex 가 상위).

### 5g. P4-observe 계측 배선 (2026-06-12) — enforce 선결
✅**P4 approach 방향성 observe** (commit 대기): `evaluate_scenario_pass(snapshot_fn=...)` 가 WATCH→
APPROACH_CONFIRM(zone 근접) 전이 시 `classify_approach_character`(B5) 로 접근 성격(orderly/panic·hold/
break·thesis_aligned)을 계측해 transition 에 기록. bot._maybe_scenario_pass 가 {symbol:snapshot} 맵으로
snapshot_fn 공급. analyzer += `by_approach`(aligned/misaligned/unknown × reach_rate). **observe-only —
게이트 안 함**(approach 는 _next_state 결정 *후* ev 키만 추가, 주문 0, fail-soft). 지금 누적되는 scenario 에
approach 데이터를 *처음부터* 실어 P4 enforce cohort 준비. Codex(MCP 교차모델) S0/S1/S2=none, apply-now.
테스트 += approach-recorded·failsoft-no-snapshot·by_approach-stratify. 회귀 full PASS.

> **다음(enforce, 라이브 cohort 게이트)**: P4 enforce(APPROACH_CONFIRM→ENTER 를 thesis_aligned 로 게이트 —
> by_approach cohort n≥30 + /codex-quant) → P5(분할진입 실발주 — fire_fn=executor.execute_signal, §5c 잔여
> 교정) → P6(구조 SL/TP enforce — ATR고정·시간컷 폐기) → P7(엔진 흡수). P4~ 는 라이브 cohort 축적 필요(현재 n=0).

### 오케스트레이션 역할분담
- **Claude 서브에이전트(Explore/general)**: 엔진 전수 감사·다관점 설계·병렬 구현(넓이·속도).
- **Codex(gpt-5.5)**: 설계·구현 적대검증(독립 맹점)·안전감사(codex_required).
- **GPT Pro 구조감사(xhigh)**: 아키텍처 오염·SSOT 침식·계약 드리프트.
- **메인 Claude**: 구현 책임 + 합성 + 오케스트레이션.
