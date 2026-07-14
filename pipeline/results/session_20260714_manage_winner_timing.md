# session 2026-07-14 — 관리 slice 1: winner-timing conviction-조건화 (측정 + 근거)

> SSOT 설계 = `flow_V2/06_manage/POSITION_MGMT_REDESIGN.md §8·§8.1`. 루프 목표 = 관리 21결정을 단일 conviction 엔진으로 전부 동적화. 이 세션 = slice 1(결정 3·4·9·17 winner-timing) 측정·근거 확보.

## [원인/목표]
§8 표 21결정 중 3/21만 동적(7·8·11). winner-timing 5종(조기/부분익절·time-stop·BE·TP재설정)이 정적 상수 = 시장 무관 하드코딩(§3-K 문제 클래스). replay-first(§3)로 conviction-조건화 순가치 측정 후 라이브 배선.

## [수정 내용]
- `scripts/analysis/manage_replay.py`: `policy_winner_timing(mode=static|conviction)` 신설 — 같은 진입/트레일 백본에서 winner-timing 레버(BE 이동·time-stop 컷·partial 비중)만 조건화해 순가치 격리. report 에 wt_static/wt_conviction 2줄 + Δ 조건화 순가치 + 레버별 ablation(CLI 중립화). 7개 winner-timing CLI 인자 추가. lookahead 0(종가확정 conv·동일봉 SL 우선).
- `flow_V2/06_manage/POSITION_MGMT_REDESIGN.md §8.1`: 측정 결과 + 외부 SOTA 검증 편입.

## [검증 결과]
replay(실 포지션 n=80, paper, fee 0.0008 왕복):
- wt_static −0.1732R / **wt_conviction −0.0868R** (win 33.8→37.5%). **Δ 조건화 순가치 +0.0864R/건**(개선 13건 +9.6R / 악화 46건 −2.7R).
- median −0.011(tail-driven — 소수 큰 winner 견인 = payoff 비대칭 정합).
- 레버 ablation(각 단독): BE-defer +0.096 · time-stop +0.093 · partial +0.100. **substitute(같은 tail winner 각자 살림)·additive 아님** → +EV robust(단일 fragile 레버 비의존).
- wt_conviction 이 actual(−0.1615)·barrier(−0.1745)·기존 conviction(−0.1095) 전부 상회 = 현 최우수.

외부 SOTA(researcher, peer-review 대조):
- 이론 spine = drift-uncertainty optimal-stopping(SIAM 2016 peer-reviewed): 연속 상태 함수 exit 가 최적, 고정상수 dominated = 설계 아키텍처 근거.
- BE-defer 부호·time-stop 상태조건화 SUPPORTED. scale-out "EV↑" = lore(실제 variance 교환) → conviction-sized fraction 으로만 정당.
- caveat: peer-review 근거 monthly → 크립토 1m 부호반전 가능 → 임계 데이터유도·soft 연속(준수).
- 신규 레버: vol-scaling(가장 crypto-portable) → 후속 슬라이스 conviction vol 축.

## [영향 범위]
측정·설계 문서만(라이브 코드 무변경). manage_replay.py = 검증 엔진(untracked). 라이브 관리 경로 무영향.

## 위험 큐 (대표님 2026-07-14: 즉시처리 or 다음루프 배정 — 방치 금지)
- ✅[즉시처리] SIAM 2016 저자명 1차 미검증인데 SSOT 에 사실처럼 인용 → 저자 attribution 을 "2차출처·미검증"으로 완화(§8.1). venue/peer-review 지위는 무영향.
- ✅[완료] 결정 4(time-stop) 라이브 배선 — adaptive_time_stop.evaluate_time_stop_extension conviction param(runner 상위, proof/giveback 유지), manage_conviction theta 접근자, position_monitor 콜사이트. pytest 64 PASS(신규 8+회귀 56). env CRYPTO_MANAGE_TIME_STOP_THETA(0.0).
- **safety-auditor REFUTE 결과: S0=0, apply-now.** 하드 불변식 전부 CONFIRMED(SL 안 넓힘=time_stop_due boolean 단일 sink·proof/giveback 유지·finite cap·fail-soft·lookahead 0). accepted findings(비차단):
  - 🔁[후속검수] S2 claim4: theta=0.0 이 lagging conviction 으로 classify_state=EXHAUSTION override 해 fading 포지션 몇 틱 더 연장. **giveback≤0.5R gate(MFE 0.5R 이내=죽지않음)+SL bound+per-tick self-correct 로 bounded**. → /deep-review liquidation-logic + paper cohort 로 exhaustion cohort net-R 확인 후 theta>0 tightening 판정(현재 aggressive default 유지=replay 검증값).
  - 🔁[forward] S3: theta=0.0 은 δ==0(중립 conviction)도 연장 — forward IC 성숙 후 theta 소폭>0(양의 근거 요구) 검토. 지금은 replay 0.093 검증값이라 유지.
  - 📌[§3-J latent] conviction structure=부호-SSOT(level 아님); giveback hard-gate 가 dominate 해 무해, 향후 giveback 제거 슬라이스서 재점검.
- **quant-reviewer REFUTE 결과: S0=0, apply-now.** 5개 refute 벡터 전부 FAILED(임계방향 `>=` 정확·lookahead 0·경계 sibling 일치·NaN 안전·is_long 정확). ✅[즉시처리] S3 docstring "동형" 오기(NaN sub-case) 수정 완료(adaptive_time_stop.py). → **결정4 = 4/21 동적 확정**.

## ⚠️ 대표님 라이브 관찰(2026-07-14) — 진단중
- 대표님: "스윙인데 손절가 너무 가깝다 + 2차 매수 왜 아직도 안 나가냐". 봇=paper mode·현재 열린 포지션 0(ETH short 23:42 개장→~40분만에 00:23 청산, rev=bullish_flip). filled_resting 에 leg2(ladder 2차진입) 5건=ladder 는 배선됨.
- **가설(linked): 타이트한 swing SL → 빠른 stop-out → 2차진입 도달 전 청산.** 로그 증거: SWING_TREND persona SL 근접 + entry_parameter_policy(LLM) 가 SL 을 entry 쪽으로 조임(573.02→572.13). researcher(a3aa2247d8ea921a8)가 ①swing SL 체인(persona/LLM tighten/floor, widen-only 가드 유무) ②2차매수 0 진짜원인(진입빈도 vs pyramid 게이트 vs ladder 미배선) file:line 추적중.
- 🔁[다음루프] researcher 결과 → swing SL widen-only 불변식 점검·2차진입 근본원인 확정 → 수정(관리 재설계 결정 5/6/12 연계).

### ⭐ 대표님 확대 지시(2026-07-14): 전 flow 근본원인 — 관리 vs 시나리오생성 vs 진입전략 어디가 결함인가
> "이게 flow 포지션관리서 처리할 문제인지 시나리오 생성이나 진입전략 어디가 문제인지 제대로 파악해 근본해결. 그 엔진들도 결함이면 전부 재설계."
- **아키텍처 프레이밍(single-path Observe→Scenario→Thesis→진입→관리)**: SL(무효화)은 **시나리오/thesis 에서 최초 설정**(관리는 상속·트레일만) · 2차레그(ladder)도 **시나리오/진입서 계획**. ⇒ 근본이 상류(03/04)일 가능성. flow 문서 증거: 03 scenario 는 momentum 즉시진입 STOP-gate(−EV 실측)·zone_scenario 단일 pullback 아키타입(메모리 [[project_entry_orderpath_redesign]]).
- **3-layer 병렬 조사 fan-out**: ①06_manage(a3aa2247d8ea921a8 — persona SL·LLM tighten·stops floor·pyramid/ladder 발화) ②03_scenario/thesis(a43d013739c22cc6d — SL 무효화 origin·swing 넓은SL 설계여부·multi-leg 생성) ③04_entry(aa0e7b029288c7813 — trade_style swing→scalp 강등·ladder 집행배선·paper resting 지원). 각 "결함이면 재설계 필요" 판정.
- 🔁[다음루프] 3 researcher 종합 → 근본 layer 확정 → 결함 엔진 재설계 범위 판정(대표님 승인 필요 시 확인). 가설: 근본=상류(시나리오 SL/archetype + 진입 style 강등), 관리는 증상 상속.

#### researcher#1(06_manage 전경로추적) 확정 결과 — 근본=시나리오층, 관리 아님
- **⭐근본원인 확정: zone-scenario 단일 진입경로.** 대표님이 본 persona/LLM SL 로그(BNB 573.80→572.00)는 **dead telemetry** — 라이브 진입은 build_zone_scenario 큐→fire 경로라 signal.stop_loss 버리고 zone 좌표서 SL 재계산(scan.py:1345-1362 "B5 architecturally dead" 명시). 그 BNB 신호는 로그 전구간 미체결.
- **A) swing SL 타이트 근원**: zone_scenario.py:279/305 `structural_sl=zone.lo−0.25×ATR`(숏=hi+), 최소거리 게이트 :335 `_min_sl_pct=CRYPTO_STOP_FLOOR_PCT=0.35%` — **style-blind**. swing 전용 확장 StyleSLGeometry(width_mult=2.0, trade_style_policy.py:76) 의 **유일 소비처(stops.py structural_stop:281·stop_floor:144)가 sl_basis=="zone_scenario"면 carve-out(no-op)** → **swing 넓은SL 메커니즘이 zone 경로서 통째로 죽음**. swing zone 진입=scalp과 동일 0.35%+0.25ATR. (부차 latent: entry_parameter_policy.py:369 LLM tighten 은 widen-only 가드 없음, persona:304 는 있음 — dead 경로라 현재 무해 S2.)
- **B) 2차매수 0 근원 = 진입빈도≈0**(11h 실체결 1건 ETH). pyramid 게이트(R 1.0/conviction 0.30/rebound)가 막는 게 아니라 **base 포지션 부재로 게이트 도달조차 안 함**(IMP-088 eval 0건·block-reason 0건). ladder(enter2/leg2)는 MARKET fire 배선돼 ETH서 EXECUTE(미배선 아님, "paper resting 미지원" 무관) — 단 leg2 notional cap skip 사례. 빈도병목=[[project_entry_orderpath_redesign]] 단일 pullback 아키타입 정합.
- **미확인(타 researcher 커버)**: executor.py zone_scenario 분기(aa0e)·실 열린포지션 SL% 표본(코드사실은 확정, 실측%는 미확보).
- **판정**: 근본=**시나리오 생성층 결함**(style-blind SL + swing 확장 carve-out) + **진입 아키타입 단일화**(빈도). 관리는 증상 상속(무결). → 대표님 "결함이면 재설계" = zone_scenario SL style-aware 재설계 + 진입 아키타입 확장(6-archetype). 나머지 2 researcher 로 수정위치·범위 확정 후 대표님 보고.

#### researcher#2(04_entry) 확정 — 진입층 무결, 근본=03 확증
- **진입층 SL 무결(조이지 않음)**: resolve_trade_style(executor.py:781, trade_style_policy.py:100)=signal.trade_style 신뢰·grade→scalp collapse 폐기(강등 없음). 진입 SL 가공=widen-only 2종(structural_stop·stop_floor)뿐, 둘 다 zone_scenario carve-out → swing width×2 dead. stops.py:142 주석 명시("zone SL tight는 build_zone_scenario 거리가드서 해결").
- **⭐신규 핵심**: `zone_scenario.py:92,192 default trade_style="scalp"` + fire.py:174 폴백 "scalp". → 시나리오가 scalp 라벨이면 (a)is_ladder_eligible(ladder_plan.py:30,109)이 {day,swing}만 허용→**scalp=ladder 영구 부적격=2차매수 불가** (b)swing SL widen 미적용. **두 증상 다 이 scalp default 로 수렴.**
- **ladder 완전 배선 확증**: leg2 라이브(executor.py:822-877·1027·1274-1428, post-only LIMIT), 이중 기전(ladder + queue ENTER_2). 부차 (c): leg2 minNotional/notional cap skip(executor.py:1349,1366) — 저-equity.
- ✅[즉시처리·메모리정정] **"paper resting 미지원"은 outdated** — is_paper_resting_sim_enabled default ON(paper_broker.py:111), post-only resting 적재+simulate_resting_fills cross 체결. [[project_ladder_entry_imp284]] 메모리 note 갱신 필요.
- 판정: 진입층 재설계 불요(무결). 근본=03 build_zone_scenario structural_sl 거리 + trade_style default scalp. **2/3 researcher(manage+entry) 가 03 로 수렴** → 대기중 scenario(a43d)가 정확한 수정위치·재설계 vs 타겟수정 확정.

#### researcher#3(03 scenario/thesis) 확정 — 정밀 근본원인 (3 researcher 수렴 완료)
- **런타임: zone-scenario 단일경로 하드와이어**(queue.py:27). 엔진 raw signal.stop_loss 는 폐기, 주문 SL = ZoneScenario.structural_sl(fire.py:158). **SL/leg 권위 = 시나리오층.**
- **A) 스윙 SL tight 3중 결함**(zone_scenario.py): ①SL=`zone.lo−0.25×ATR` 고정 buffer(:67·279·305), style 은 sr_tfs(어느 TF zone)만 바꿀뿐 **폭 무관** ②`STYLE_SL_GEOMETRY` swing width×2 가 zone_scenario 서 **import조차 안됨**(완전 dead) ③**⭐결정타: tight-라우팅이 swing 에 tight 강제** — `_route_scenario_type`(:162)가 엔진명으로 tight 화이트리스트 판정→tight면 `deeper_zone=None`→SL=진입zone 근접−0.25ATR=tight+single-leg. **tight 화이트리스트 엔진 다수가 trade_style="swing"**(차트패턴 삼각/플래그/웨지/컵/더블/H&S, WyckoffSpring/UTAD, HTFSwingFailure). = **스윙 차트패턴/wyckoff/HTF 진입 전부 tight-SL+single-leg 강제** = "스윙인데 SL 타이트" 직접근원 ④born_pct retest-only(:265/292)→momentum/breakout 기하 부재(단일 MR-retest 아키타입).
- **B) 2차매수 0 = 시나리오+큐 결함**: ①tight 모드=`enter2=None`(:268/295) → tight-swing 엔진은 **설계상 leg2 미계획** ②deep 도 조건부 single-leg ③**큐 leg2 창=style-blind 고정 30분**(queue.py:156, TTL/cooldown 은 style-aware인데 leg2창만 아님) + leg2 트리거=leg1 **역방향 더깊이** 도달 → **정상 승리(즉시반등)=leg2 영영 미체결**, swing(수일보유)인데 30분내 역방향급락 교집합만 체결.
- **판정: 두 증상 다 근본=시나리오 생성(zone_scenario)+큐. 관리·진입실행 무결.** thesis(thesis_builder)는 SL 생성 안함(D2 EV 재검만)이나 tight-SL 좌표 그대로 받아 RR 증폭.
- **재설계 지점(a43d 제안)**: ①`_build_meanreversion` 에 style-aware SL 폭(기존 STYLE_SL_GEOMETRY width_mult 재사용, 신규임계 발명 회피) ②tight/deep 이분법→style×archetype 확장(swing breakout single-leg tight 강제 해제) ③`_leg2_window_min` style-aware(TTL/cooldown 처럼) ④leg2 트리거 아키타입별 분기(불타기=순방향 vs 평단=역방향, [[project_position_mgmt_redesign]] Turtle 정합).

### ⭐⭐ 3-researcher 종합 판정 (대표님 보고용)
**질문: 관리 vs 시나리오생성 vs 진입전략 어디 결함? → 답: 근본=시나리오 생성층(03 zone_scenario)+큐층. 관리(06)·진입실행(04)은 무결(증상 상속).**
- 스윙 SL tight = zone_scenario style-blind SL + tight-라우팅이 swing 엔진에 tight 강제 + swing widen(×2) 전부 dead.
- 2차매수 0 = tight-swing 은 leg2 설계상 미계획 + 큐 leg2창 style-blind 30분·역방향트리거(승리시 미체결) + 진입빈도 squeeze(단일 MR-retest 아키타입).
- **대표님 "결함이면 재설계" 발동조건 충족 = zone_scenario 생성엔진 + scenario 큐 재설계 필요**(review_priority order-path). 기존 [[project_entry_orderpath_redesign]] 캠페인과 동일 뿌리(6-아키타입). 관리 §8 winner-timing 은 유효하나 부분적으로 증상치료(근본=상류).

### ✅ 재설계 설계문서 작성 완료(2026-07-14) — flow_V2/03_strategy_scenario/SCENARIO_ARCHETYPE_REDESIGN.md
- **대표님 승인**: 시나리오층 전면 재설계 · 관리 §8 대기(결정4 time-stop 라이브 유지).
- **외부 archetype SOTA(a1d44e26) 완료·수렴**: 현행 "retest+tight SL" 은 TREND_PULLBACK·RANGE_REVERSAL 만 옳음. BREAKOUT·MOMENTUM 은 **stop-entry/immediate + pyramid + measured-move/trailing** 이 정석 — retest 강제=승자 버리는 selection filter(Moskowitz TSM peer-rev·Zarattini ORB WP). SL=archetype×style ATR(swing≫scalp). 크립토 caveat: 파라미터 실측유도·momentum/breakout 느린TF·sweep/range 크립토 강화(Wen JIMF peer-rev).
- **설계 골격**: ThesisType(재사용)별 archetype builder dispatcher + style-aware SL(StyleSLGeometry 부활) + archetype 다중레그(pyramid/scale-in) + 큐 leg2 style-aware. 슬라이스 0(골격)→1(style SL=증상#1)→2(BREAKOUT)→3(MOMENTUM)→4(다중레그+큐=증상#2)→5(SWEEP/RANGE).
- ⚠️[치명 caveat] 각 archetype "진입+우리관리 EV" 게이트 offline 재검증 후 +EV만 라이브(과거 momentum -EV STOP 반복금지). 안전불변식·born_pct(retest archetype 만) 불가침.
- 🔁[다음루프] 슬라이스 0(dispatcher 골격, 거동 무변경 — thesis_type_for_engine 배선 + builder 분기 스텁, 기존 fire 불변식 전수 확인)부터 착수.

### ⚠️ slice1 시도→revert→핵심 교훈(2026-07-14): style-aware SL 고립 불가
- **시도**: zone_scenario `_build_meanreversion` SL 버퍼에 `× get_style_sl_geometry(style).width_mult`(scalp1.0 byte-id·day1.5·swing2.0) 주입 — StyleSLGeometry(dead) 부활.
- **pytest 실측 반증**: day/swing 시나리오가 **RR/room 게이트서 reject(None)** — 넓은 SL→RR↓→room 탈락→**진입 제거(빈도↓=증상#2 악화)**. test_long_tp_anchors 등 None, room_fav_r 1.2→1.161. = **고립 SL 확대의 역효과**(thinking-second-order — 증상#1 고치려다 증상#2 악화).
- **판정·조치**: **revert**(3 edit 원복, zone_scenario 54 pytest green 복구). **교훈=SL·TP·RR 분리불가**→archetype builder 가 SL+TP+RR+진입방식 *함께* 산출하는 holistic geometry 가 유일 정합단위. **추가 발견: style-blind RR/room 게이트가 빈도 억제 숨은 주범**([[project_entry_zero_scalp_squeeze]] rr_poor 정합) → 게이트 archetype/style-aware 화가 증상#2 핵심레버.
- **설계 재편**(SCENARIO_ARCHETYPE_REDESIGN §2-B·§4): 고립 SL 슬라이스 폐기. 슬라이스=0)dispatcher seam → 1)block_reason 빈도억제 측정(born_pct vs RR게이트) → 2)BREAKOUT holistic builder(stop-entry+broken-level SL+measured-move TP+RR 정합) EV게이트 → 3)MOMENTUM → 4)다중레그+큐 → 5)SWEEP/RANGE+PULLBACK style-SL(RR coherent). = **negative result 가 설계를 redirect**(§7-8, 라이브 오염 전 pytest 가 적발).
- ✅[완료] 슬라이스1 측정: funnel_events 291K(최근30k) enqueue-block 분포 = **no_target_zone 8,215(68.6%)** ≫ min_sl 1,794(15%) > rr_poor 1,314(11%) > room 649(5.4%). born_pct≈0. **판정: 압도적 병목=no_target_zone(archetype) — momentum/breakout 이 born_pct 아니라 "S/R zone 부재"로 차단**(MR-retest 는 zone 필수). ⇒ BREAKOUT/MOMENTUM builder(retest zone 불필요=stop-entry)가 69% 직접해소=최고가치. min_sl+rr+room(31%)=품질게이트 holistic 흡수.
- ✅[설계완료] 슬라이스2 BREAKOUT builder blueprint(SCENARIO_ARCHETYPE_REDESIGN §2-A) — levels API 정독 완료(select_style_sr: nearest_support hi<mark·nearest_resistance lo>mark, GradedZone .lo/.hi/.tf). **핵심반전**: breakout=nearest_resistance 앵커(support 불필요→no_target_zone 69% 병목 회피). 좌표=enter1 res.hi(stop-entry)·SL res.lo−buf×width_mult(holistic style-SL, RR 정합)·TP enter1+range height(measured move)·single-leg. 공통 assembly(room+EV 게이트+ZoneScenario) 리팩터 추출(MR byte-identical). env 플래그 default OFF→backtest EV+frequency 게이트→+EV 확인 후 ON.
- ⚠️[구현 subtlety 발견] room 게이트(compute_expected_net_r)는 **MR-geometry 전용**(enter1<mark 전제) → breakout(enter1>mark stop-entry)엔 부적합(room 오산). ⇒ `_assemble_scenario` 에 `apply_room_gate: bool=True`(MR=True byte-id·breakout=False, EV+min_sl+coord 만). = 이원화 아님(단일함수 archetype 플래그). 좌표불변식 315-328·min_sl 330-339 는 builder 잔류(archetype별 상이), 추출=341-436만.
- ✅[코드 착지 완료 2026-07-14] 슬라이스2 BREAKOUT builder 구현(zone_scenario.py): ①`_assemble_scenario` 추출(room+EV 게이트+ZoneScenario, apply_room_gate 플래그) — **MR byte-identical 검증(82 pytest)** ②`_build_breakout`(long): res=nearest_resistance 앵커·enter1=res.hi(stop-entry)·SL=res.lo−buf×width_mult×atr·TP=enter1+height(measured move)·single-leg·room 게이트 skip·res None/height≤0/short→MR 폴백 ③dispatcher(scenario_type None ∧ flag ∧ long ∧ thesis==BREAKOUT→_build_breakout, `CRYPTO_ARCHETYPE_BREAKOUT_ENABLED` default OFF=라이브 무변경) ④단위테스트 3(flag ON geometry·flag OFF=현행 enter1=100·res None 폴백) **57 pytest PASS**.
- 🔶[⑤검증 부분완료 — directional frequency] 실 build_zone_scenario probe(현재 snapshot 18표본, long, DonchianVolumeBreakout) flag OFF vs ON: **produced 1→4(4×)·median RR 1.67→2.01·min_sl block 9→3(넓은 style-SL 이 0.35% floor 통과=증상#1 기전)·rr_poor 6→10(EV 게이트 여전히 저RR 필터=품질 유지)**. = **방향 긍정**(breakout 이 MR 안 되는 데서 발화·더 높은 RR). 한계: point-in-time·long-only·현재 no_target_zone 희소(1)라 69% 감소 직접 미확인(historical snapshot 필요)·**RR≠실현EV**(승률 미측정).
- 🛑[⑤검증 완결 — STOP, flag OFF 유지] **historical EV backtest**(scripts/analysis/breakout_archetype_ev_backtest.py, build_zone_scenario 직접호출·first-hit·quant-reviewer 검수완료 S0=0·4 findings fixed) 판정: **breakout stop-entry 기하 전 셀 −EV, 라이브 flip 비권장.** day: ON −0.70R vs 현행 −0.21R(빈도 5.5×↑지만 −EV 진입만↑) · swing: ON −0.56R vs **현행 +0.04R(strictly dominated)**. **근인: RR~2.1인데 실현 WR 14-20% ≪ breakeven 32%** — 기하가 빈도 병목(no_target_zone)은 실제 해소하나 그 진입이 −EV(breakout **신호**의 continuation 확률 낮음). = 과거 momentum 즉시진입 STOP 재현.
- **⭐⭐전략적 발견(campaign 방향 재고): +EV 관문 = 기하 아니라 신호측.** no_target_zone 69% 병목을 geometry 로 풀어도 −EV 진입만 늘 뿐. 실 레버 = **signal continuation 품질**(HTF 정렬·retest 확인·vol-of-vol 게이트로 WR>32%). [[project_entry_orderpath_redesign]] "근본=엔진 나쁜신호·전략 개선 pivot"과 정합. breakout 코드=dormant 보존(flag OFF, 신호 보강 후 이 하니스로 재측정).
- ✅[대표님 결정 2026-07-14] **신호 품질로 pivot** — continuation 필터로 breakout/momentum WR>breakeven 32% 올리는 게 +EV 실 레버. 시나리오 archetype 코드=dormant 보존(flag OFF). **EV 하니스(breakout_archetype_ev_backtest.py)가 신호필터 검증 도구로 재사용** — 확증 필터가 WR 올리면 재측정.
- ✅[신호품질 WIP 파악] continuation 필터 이미 존재·배선: `_common.py` htf_trend_bias(1h EMA20/50 정렬)·htf_chop(EMA 분리<0.5ATR=chop 억제), scalp_1m/alma/day_5m 배선 default ON. 별개 WIP: 전략팩토리 7→32(session_20260713_strategy_factory_to50.md, S2 미해결)·gex_reversal 엔진. 내 EV 백테는 이 필터 미적용이었음.
- 🛑[HTF 필터 측정 = 실패] EV 하니스에 HTF-filtered breakout arm(htf_trend_bias=="long" ∧ htf_chop==False): **WR 18-21% 여전히 ≪ breakeven 32-34%, net-R −0.5~−0.6R**(uncond n=100/166 담보). **근인: HTF 필터가 breakout 트리거와 collinear**(swing 93% 통과=no-op·day 9% 통과지만 그 subset 도 WR 19%) — 추세정렬 축이 continuation 성공을 변별 못함(진입신호와 같은 정보 반복). 현행 MR-retest+필터도 +0.02R(불개선).
- **⭐누적 전략 신호**: breakout 기하 −EV(1차) + HTF 필터 −EV(2차·collinear). +EV 관문=트리거와 **직교하는** 확증. 데이터+SOTA 수렴: **크립토 edge 는 breakout 아니라 MR/range/sweep**(swing MR +0.04R=현 최선, Wen JIMF=크립토 단기 reversal/overreaction 지지). breakout 은 구조적 low-edge 가능성.
- ✅⭐⭐[돌파구 — +EV 레시피 확정 2026-07-14] **retest-reclaim 확증(strict, close≥res.hi)이 breakout 을 +EV 로 전환.** WR 18-20%→**46-64%**(breakeven 32-35% 상회), net-R **swing +0.54~0.75R·day +0.21~0.29R**(day marginal, window 16 필요). 확증율 day 16-26%/swing 49-62%(HTF collinear 93% 대조=**직교 선별**). **근인**: raw 돌파 대신 "돌파 후 그 레벨로 되돌아왔다가 **완전 재복귀(reclaim close≥res.hi)**한 것만" 태움 → 거짓돌파·runaway 둘 다 배제 → SL-hit↓ → WR 급등. 진입가는 stop-entry(res.hi) 불변, **선별만** 다름, lookahead 0. ⚠️**reclaim strict 필수**(loose close≥res.lo 면 −EV, load-bearing 임계). 하니스 3-arm(unfiltered/HTF/retest-확증)+knobs, quant 검수교정 유지.
- **⭐campaign 함의**: signal 품질 pivot 정답 확정 — 잃던 게 "기하"가 아니라 **확증 스테이지 부재**(raw 돌파 태움=거짓돌파). confirmation stage(entry_orderpath #1)가 열쇠. funnel(zone_scenario) 기하가 −EV였던 게 아니라 확증 없어서 → **확증 붙이면 funnel 기하도 +EV**. → 다음: 확증-게이트 breakout 을 실 배선(setup_primitives 확증 primitive + _build_breakout 확증게이트 flag) → EV 하니스·2-lens·소액라이브. swing MR(+0.04R) 유지 + 확증-breakout(+0.75R) 추가진입원 = 크립토 지지 조합.
### ⭐⭐⭐ 대표님 아키텍처 결정(2026-07-14) — funnel 제거·개별 전략 주문·다중신호는 관리
> "전략 판단 버리고 가격구조 zone으로 귀속하는 걸 걷어냅니다 이게 핵심. 개별 전략들이 각각 주문내는 게 좋을 것. 이미 포지션 진입중일 때 같은방향 전략신호 나오면 홀딩 더/불타기/물타기 → 뒤에 포지션 관리쪽에서."
- **확정 아키텍처**: ①**진입=각 전략 자기 판단(자기 entry/SL/TP)으로 직접 주문** — zone_scenario 강제귀속(방향만 쓰고 나머지 폐기) 제거. ②**다중신호(포지션 보유중 같은방향 신호)=관리층 처리**(홀딩/불타기/물타기) = **POSITION_MGMT_REDESIGN §2-D `resolve_secondary_signal`(관계×상태×conviction→PYRAMID/LADDER/REDUCE/HOLD) 그대로** — 이미 설계됨. ③confluence(전략 진입가 합류 zone)=대표님 던진 아이디어, 후순위(테스트만).
- **retest-reclaim 확증(+EV)은 새 구조서 각 전략 진입 품질 필터로 재사용**(버려지지 않음).
- **계획(대표님 "다 테스트해봐"=검증 먼저)**: ①결정적 테스트=각 전략 **자기진입+확증+우리관리** end-to-end EV vs funnel(funnel 범인 확정) — 과거 W2-S8: 엔진 native −0.52R > funnel −0.68R(funnel drag 0.165R)지만 native 도 −EV였음, 단 **확증 미적용**. 확증 붙인 native 재측정 필요. ②+EV 전략만 자기 주문경로 배선(funnel 제거). ③다중신호→관리 §2-D 배선. 각 EV+2-lens(order-path)+pytest→소액라이브. 안전불변식 불가침.
- ✅⭐⭐⭐[결정적 테스트 완료 — 아키텍처 EV 검증] 3-arm(Donchian PoC 큰표본): funnel+확증 day+0.21R(n46)/swing+0.75R(n66) · **engine-own-level+확증 day+0.13R(n857)/swing+0.28R(n258)** · own-level 확증無 −0.24/−0.16R. **판정: (1)own-level+확증=+EV (2)총 edge(빈도×EV)=own 우월**(day 111R vs funnel 10R=11×·swing 72R vs 50R, own 빈도 4-18× 압도) **(3)확증없으면 어느방식이든 −EV=확증 보편 열쇠.** → **개별-전략 자기주문 아키텍처 EV-정당, funnel 제거 근거 확정.** funnel per-trade 품질=레벨강도(trade/levels feature)→하이브리드(own 빈도+레벨강도 필터) 최적화 여지.
- ✅[설계문서 SSOT] `flow_V2/04_entry/ENTRY_ARCHITECTURE_REDESIGN.md` 작성 — funnel 제거·개별 전략 own-level+확증(불가침)·다중신호 관리 §2-D·조직층. 슬라이스 0(확증 primitive)~5(심볼조직).
- ✅[대표님 정정] **심볼별 전략 특화 금지(과적합)** — 전략 로직=전 심볼 공유(universal), 심볼 변동성차=**ATR-상대 정규화(자동)** 흡수, 정규화 불가분(레버·notional)만 심볼별 명시. "공유 모델+인스턴스 보정". 시장데이터 공유. (내 앞선 "심볼별 특화 edge" 발언 정정.)
- ✅[슬라이스0 완료 2026-07-14] `setup_primitives.retest_reclaim_confirmed(candles, level, is_long, window)` — 하니스 retest_confirmed 이식(long+short strict, 거짓돌파·runaway 배제, lookahead 0, 순수). 7 pytest PASS(확증/runaway None/false-break None/short 미러/window/empty/boundary). 순수 primitive=라이브 무변경.
- ✅[대표님 정정×2 설계반영] ①심볼: 전략 로직 공유(전용전략=과적합 금지)·변동성 ATR-상대 정규화·레버/notional만 심볼별 ②**SL=전략별 동적 구조/지표 기반(k×ATR 고정 금지)**·ATR은 노이즈 버퍼로만·EV 백테 SL은 프록시라 실 구조SL로 재검증 필수. 설계문서 ENTRY_ARCHITECTURE_REDESIGN 반영.
- 🔁[다음] ①슬라이스1: 엔진 own-level 노출(각 엔진 signal 이 자기 돌파레벨·구조 SL·TP 냄) + 확증게이트 진입경로 스텁(flag OFF=현행 funnel). SL은 전략 구조 기반(대표님). ②load-bearing +EV 독립교차검증(indie-review 모델독립 + strict-reclaim/window 민감도 robust 확인 — live ON 전). ③per-engine 일반화. 각 EV(실 구조SL)+2-lens(order-path)+pytest→소액라이브. 안전불변식+확증게이트 불가침.
- 🔁[다음루프] wt_conviction median 음(−0.011)=hit-rate 하락 감내 = 설계 property(payoff 비대칭, §0)이지 버그 아님 → 라이브 후 실측으로 재확인(트레이드 분포가 정말 tail-driven 인지 소액 라이브 검증).
- 🔁[후속슬라이스] vol-scaling 축(가장 crypto-portable) manage_conviction 팔레트 편입 — drift-조건화보다 신뢰.
- 📌[상시] replay 절대 EV 불신(방향·상대순위만) — 각 라이브 배선은 소액 라이브로 절대 EV 확정.

## [남은 위험/다음]
- **다음(라이브 배선, 별도 슬라이스):** 결정 4(time-stop) 우선 — adaptive_time_stop.evaluate_time_stop_extension 에 conviction param(pre_tp_trail_defer 패턴 동형), position_monitor 배선. review_priority(stop_loss) → 2-lens(safety-auditor+quant REFUTE)+pytest 필수. 이후 9(BE-defer)·3/17(partial).
- median 음 = 대부분 트레이드 소폭 비용, 소수 winner 로 만회 → hit-rate 하락 감내 필요(설계 §0 정직한 천장 정합).
- replay 한계(§3): 관리 상호작용 완전모사 못함 → 방향·상대순위만 신뢰. 절대 EV 는 소액 라이브 확정.

---

## [2026-07-14 결정적 EV 판정 — own-level 진입 아키텍처 전제 반증]

**항목①✅**: 대표님 확정 6심볼(BTC·ETH·SOL·XRP·BNB·DOGE) settings 배선·검증.

**pre-live ④ EV 재측정(서브에이전트, breakout_archetype_ev_backtest own_live+own_limit_C arm, n≥30):**

| arm | day mean(n) | swing mean(n) | 실현가능 |
|---|---|---|---|
| (b) own-level+확증 | +0.31R(556) | +0.34R(316) | ❌ lookahead 착시 |
| (c) own 즉시(확증無) | −0.21R(907) | −0.14R(515) | ✅정직 −EV |
| (d) 라이브 시장가(엔진 실SL/TP) | −0.40R(524) | −0.15R(295) | ✅정직 −EV |
| (e) L 지정가 정직(reclaim필터無·breakdown포함) | −0.19R(710) | −0.17R(408) | ✅정직 −EV |

- **(b) lookahead 확정**: (b)−(e) Δ +0.50/+0.51R. `retest_reclaim_confirmed`(low≤L∧**close≥L**)가 종가로 체결 선별 = 미세 lookahead. 실 resting 지정가는 종가 모른 채 dip 체결 → (b) +EV 실현불가. WR (b)31.5% → (e)21.4% 급락(배제되던 breakdown 봉이 손실표본).
- **결론**: **breakout own-level long 진입 realizable +EV 부재** — 시장가·정직 지정가 모두 −EV. own-level fire ON 근거 소멸.
- **파급 의심**: 유일 +EV arm(STOP∧확증·funnel a)도 동일 reclaim 사후필터 의존 → 현행 라이브 funnel 진입 −EV 의심(별도 조사 착수).
- **검증 착수(병렬)**: ①quant-reviewer REFUTE(−EV 결론·lookahead 논증 건전성) ②researcher(라이브 funnel = 정직 zone-touch vs reclaim-lookahead 판정).
- **라이브 무변경**: own-level flag OFF 유지, Donchian ON 보류. 진입 엣지 근본 재검토 필요(대표님 결정 대기).

---

## [2026-07-14 ⛔ 최종 판정 + 대표님 결정 노트 — own-level breakout 진입 realizable 엣지 부재]

**전 arm 완료(적대검증 gap 봉합, breakout own-level long):**

| arm | day mean(n) | swing mean(n) | realizable |
|---|---|---|---|
| (b) phantom(확증봉 즉시체결 가정) | +0.31R(556) | +0.34R(316) | ✅착시 |
| (d) 라이브 시장가(엔진 실SL/TP) | −0.40R(524) | −0.15R(295) | ❌ |
| (e) 즉시 정직 지정가 | −0.19R(710) | −0.17R(408) | ❌ |
| (f) reclaim-gated hybrid(정직 (b)) | −0.10R(471) | −0.27R(268) | ❌ |

**검증 스택**: quant-reviewer(적대 REFUTE)=−EV 결론 CONFIRMED·방향 안전(라이브 flip 회피 정당) · researcher=라이브 funnel 정직(봇 실진입 lookahead 무관) · (f) hybrid=(b) 정직버전도 −EV(phantom 착시 확정).

### ⭐ 대표님 결정 필요 (방향전환 — 자율 진행 안 하고 보고)
1. **item3 own-level breakout 진입 = realizable +EV 없음** → 접기 제안(flag OFF 영구, dormant 코드 정리 판단). 무엇도 삭제 안 함(가역).
2. **"확증=+EV 열쇠" pivot(이 세션 초반 결론)은 phantom-inflated 였음** — 정직 정정. 확증게이트 가치=거짓돌파 배제(WR 조건화)이지 +EV 보증 아님. setup_primitives docstring 교정 완료.
3. **봇 현행 진입(눌림목 funnel)은 정직**(lookahead 무관) — 별개 엣지, 이 −EV 와 무관.
4. **원래 불만(swing SL 타이트·2차진입 없음)의 진짜 자리 = 눌림목 funnel 좌표(SL폭·zone) + 관리층 피라미딩(2차)**, breakout 신설 아님.

**방향 제안(대표님 확인 요)**: own-level breakout 접고 → 원래 증상(라이브 눌림목 SL폭·2차진입)을 근본 진단·수정, 항목4(관리 §8 21계층)와 합류. **진행 전 대표님 nod 대기**(product-direction). 그 전까지 = 라이브 무변경(flag OFF)·다음 반복은 원래 증상 진단(대표님 불만의 실코드 근원 = 가역 조사, nod 불요)으로 능동 전진.

---

## [2026-07-14 눌림목 funnel 진단 확정 + 수렴 종합]

**대표님 원래 불만("스윙 SL 타이트+2차진입 없음") 실코드 근원 확정:**
- tight-라우팅(zone_scenario.py:172 `_route_scenario_type`): 스윙 차트패턴(BullFlag·CupAndHandle·DoubleBottom·InverseH&S)·Wyckoff(Spring·UTAD·HTFSwingFailure)·Liquidation 엔진 → tight scenario → **SL=진입zone 바로 아래(타이트)+single-leg(2차 없음)**. 나머지 엔진=MR(광폭 SL+2차).
- STYLE_SL_GEOMETRY=dead(정의·export만, 미사용) 확인. leg2 창=30분 style-blind.
- **근본 tension**: tight-라우팅=step4 공급복원 band-aid — MR 광폭 SL이 이들서 RR<1→게이트 reject→진입 squeeze→tight SL로 RR>1 복원. **∴ 스윙 SL 타이트 = RR게이트 우회 band-aid.** 단순 SL확대=RR<1 재발.

**⭐수렴 종합(이 세션 발견들이 한 방향):**
1. own-level breakout 진입 −EV(검증) 2. 확증-pivot phantom(정정) 3. 스윙 tight-SL=band-aid 4. (메모리 line18/24) 스윙 엔진 우리관리로도 net-neg·fee조정 구조적 -EV.
→ **근본 = 진입 신호 자체의 realizable 엣지 약함.** 여러 기하 트릭(own-level·tight-SL)은 약한 엣지서 진입 짜내려다 −EV/품질훼손.

**대표님 결정 필요 방향(session 말미 결정노트 확장):**
- own-level breakout 접기(−EV 확정) + 스윙 tight-SL band-aid 인지.
- **정직한 다음 = 엔진별 realizable +EV 스크린**(honest 기하·lookahead 0·우리관리 후 net-R): 어느 진입이 실제로 되는지 판정→+EV 만 유지, −EV 정리. = 대표님 "진입을 완벽하게" 의 정직한 토대. (가역 측정, nod 불요 — 다음 반복 착수.)
- 진입 엣지가 전반 약하면 → 수익엔진을 **관리(winner 극대화, 항목4 §8)** 로 무게이동(대표님 프레임 정합). = 대표님 방향 확인 요.

---

## [2026-07-14 §2-D resolver 2-lens 검증 — safety-auditor 결과]

**S0=0**(실거래누수·kill_switch우회·마틴게일·no-retreat 위반 없음 — 방향 안전·라이브 flip 정당성 있음). **단 ON 전 필수 봉합:**
- **S1(필수)**: execute_manage_action 청산(CUT/PARTIAL/REVERSE)이 `risk_engine.record_trade_result(realized_pnl)` 미호출 — 레거시 reverse_exit 는 호출(scan.py:1074). resolver 청산 손실이 일손실/연속손실 kill_switch 카운터 미반영 = 게이트 손실-피드 불완전.
- **S2**: 청산이 trade_logger/position_store 미갱신(학습루프 attribution 누락·재시작 disk 괴리, legacy=_log_reverse_exit_fill) · 예외-after-submit 폴백 중복청산 창(reduce_only 라 S0 아님) · heat_pct=0.0·same_symbol=True 하드코딩(CORR 미도달 현재 무해).
- **봉합 계획**: ①execute_manage_action 청산 fill 후 record_trade_result 배선(risk_engine 이미 보유) ②returned fills → scan 에서 trade_logger/position_store 정합(legacy 헬퍼 재사용) ③예외창: submit 후 legacy 재진입 금지 플래그 ④heat 실주입 or CORR 미배선 명시.
- **flag OFF 유지**(라이브 무변경). quant-reviewer + (권고)deep-review/indie-review learning-loop 교차 후 봉합→재검증→ON.
- ⭐**게이트 정확 작동**: 2-lens 가 execute_manage_action 의 회계/로깅 누락을 잡음(주문 매핑은 정확했으나 체결 후 부수효과 미완). 무지성 ON 방지.

## [2026-07-14 §2-D quant-reviewer 결과 + 치명 버그 봉합]

**S0=0**(lookahead·실거래누수·kill_switch우회 없음). **치명 S1 CONFIRMED(봉합 완료):**
- **conviction-frame 반전**: resolve_for_new_signal 이 conviction 을 position-thesis-relative(포지션 생존=양)로 gather 하는데, REVERSE 게이트 `rev_hi=c≥θ` 가 이걸 역신호 강도로 취급 = 정반대 프레임. → position=LONG+진짜 하락(역신호 강함=c 음수)이면 REVERSE 안 됨(CUT); c≥0.6(롱 강세)일 때만 REVERSE=승자를 역추세로 뒤집는 해로운 동작. **봉합**: REVERSE_DIR 에서 역신호 강도=`−c`(포지션 thesis 사멸 정도), REVERSE 승격=`−c≥θ`. 정정+회귀가드(test_reverse_conviction_frame_corrected) 21 pytest.
- **S2**: new-signal conviction term drop(설계 §2-D C=새신호+포지션, 구현은 포지션만 — S1 과 동근), pyramid stack heat/leg cap 부재(per-leg anti-martingale 은 성립·재발 stacking 은 risk_engine heat 의존), within_grace 미전달(SEED→PROOF 동열 무해)·trend_bias 소스 monitor 와 상이(latent).
- **2-lens 총평**: S0=0·방향 안전. **ON 전 필수 봉합** = ①conviction-frame(✅완료) ②record_trade_result(kill_switch 손실피드) ③trade_logger/position_store ④예외창 ⑤pyramid stack cap. ①만 완료, ②~⑤ 남음.
- ⭐**게이트 결정적 가치**: 무지성 ON 이면 **backwards REVERSE(승자 뒤집기)+불완전 kill_switch 피드**를 배포할 뻔. 2-lens 가 정확히 차단.

## [2026-07-14 §2-D 재검증(2회차) + 봉합 완료]

safety-auditor 재검증: **S0=0**·5봉합 중 ①②③=RESOLVED·④⑤=PARTIAL(2건 추가 봉합):
- **재검증 S1(pyramid cap inert)**: execute_manage_action 이 pyramid_legs 를 cap 판정에 읽지만 add 후 **미증가** → 매 사이클 0 재판정=무한 stacking(대표님 도리 "무한 stacking 방지" 위반). **봉합**: add 체결 시 `position.pyramid_legs += 1`(legacy IMP-088 동형) → cross-cycle cap 작동. 회귀가드 test_pyramid_cross_cycle_cap(legs 0→1→2→3 차단).
- **재검증 S2(_sec_submitted 창)**: 플래그가 execute_manage_action 반환 후 세팅 → 함수 내부 발주-후-예외 창. **봉합**: 플래그를 호출 **전**으로 이동(발주 후 예외도 legacy 스킵). resolve_for_new_signal 은 순수라 그 전 예외는 폴백 유지.
- secondary_signal **24 pytest**+scan 컴파일 OK. S0=0·전 findings(7건: 초기5+재검증2) 봉합·테스트 완료. **defer 조건 해소 → 배포 게이트 통과.**
- 배포: CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED default ON flip(봇 재시작 시 적용) — 대표님 "배포까지"·"이론 타당하면 배포". 소액 라이브(paper/binance_virtual) 관측으로 통합 EV 확정.
