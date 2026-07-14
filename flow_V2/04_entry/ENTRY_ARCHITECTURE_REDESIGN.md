---
type: design
status: active
updated: 2026-07-14
component: 04_entry (+ 03_strategy_scenario funnel 제거, 06_manage §2-D 연계)
campaign: entry-architecture-redesign (funnel 제거·개별 전략 자기주문·확증 게이트)
approved_by: 대표님 2026-07-14 ("전략 판단 버리고 zone 귀속 걷어내기가 핵심 — 개별 전략 각자 주문, 다중신호는 관리")
basis: [EV 하니스 4-측정 연쇄(breakout_archetype_ev_backtest.py), 3-layer researcher 근본진단, 외부 archetype SOTA, POSITION_MGMT_REDESIGN §2-D]
supersedes_note: 현행 "엔진 신호→zone_scenario 강제귀속(방향만 소비, entry/SL/TP 폐기)→단일 MR-retest 기하" 를 "각 전략 자기 레벨 직접주문 + 확증 게이트" 로 교체.
---

# 진입 아키텍처 전면 재설계 — funnel 제거·개별 전략 자기주문 (설계문서 v1)

> **대표님 진의(2026-07-14):** "전략 판단 버리고 가격구조 zone으로 귀속하는 걸 걷어내는 게 핵심. 개별 전략들이 각각 주문내는 게 좋다. 이미 포지션 진입 중일 때 같은방향 전략신호 나오면 홀딩 더/불타기/물타기 → 뒤에 포지션 관리쪽에서." + "BTC·메이저 알트 소수 고정, 심볼마다 전략 주입하며 심볼별 특별 감시하며 주문."

## 0. 근본 문제 (3-researcher 실코드 확정)
현행 라이브 진입 = **zone_scenario 단일경로 하드와이어**(queue.py:27). 엔진(전략)이 넘기는 건 **방향(side) 하나뿐** — 엔진이 감지한 entry/SL/TP·레벨·근거는 폐기(zone_scenario.py 서두 명시: "즉발 신호 entry/SL/TP 폐기, 구조 zone 이 좌표 결정"). zone = **가격구조 S/R**(swing·vpvr·fib·round·vwap·trendline·liq·key, `trade/levels/sources/`)에서 nearest_support(long) 되돌림 진입. ⇒ 56엔진이 방향만 던지는 신호기로 전락, **실질 라이브 전략은 zone_scenario 하나**. breakout/momentum 은 support-되돌림 기하에 안 맞아 no_target_zone(69%) 차단.

## 1. EV 근거 (하니스 4-측정 연쇄 — scripts/analysis/breakout_archetype_ev_backtest.py)
1. breakout raw 기하 = **−EV**(WR 14-20% ≪ breakeven 32%).
2. HTF 필터(추세정렬) = **collinear 실패**(트리거와 같은 정보, WR 불변).
3. **retest-reclaim 확증(직교, strict close≥level)** = **+EV 관문 해소**(거짓돌파·runaway 배제, WR 46-64%).
4. **엔진 own-level + 확증 vs funnel+확증**(Donchian PoC, 큰 표본):

| arm | day (n/WR/net-R) | swing (n/WR/net-R) |
|---|---|---|
| funnel(zone res.hi)+확증 | 46 / 47.8% / +0.21R | 66 / 63.6% / +0.75R |
| **engine-own-level+확증** | **857 / 28.7% / +0.13R** | **258 / 27.1% / +0.28R** |
| engine-own-level 확증無 | 1203 / −0.24R | 428 / −0.16R |

- **총 edge(빈도×EV)**: day own 857×0.13≈**111R** vs funnel 46×0.21≈**10R**(11×) · swing own **72R** vs funnel **50R**(1.4×). **own-level 우월**(per-trade 품질은 funnel↑지만 빈도가 압도).
- **확증 없으면 어느 방식이든 −EV** → **retest-reclaim 확증 = 협상 불가 공통계약**.

## 2. 목표 아키텍처 (대표님 결정 — 대표님 아이디어 통합)
```
[진입]  각 전략 = 자기 감지 레벨(own entry/SL/TP)로 직접 주문 (zone_scenario 강제귀속 제거)
          → [필수] retest-reclaim 확증 게이트(strict: 돌파 후 그 레벨로 되돌아왔다 완전 재복귀한 것만)
          → [선택] 레벨-강도 필터(trade/levels raw feature: touch·prominence·multi-TF confluence = funnel 품질원)
          → submit_order_with_risk_gate (단일 발주경로·리스크게이트 불변)
[다중신호] 포지션 보유 중 같은방향 신호 → 관리층 §2-D resolve_secondary_signal
          (관계×상태×conviction → PYRAMID/LADDER_ADD/PARTIAL_REDUCE/HOLD) — 이미 설계됨
[조직]   BTC + 메이저 알트 소수 고정 · 시장데이터 공유 · **전략 로직 전 심볼 공유(universal)**
          + 심볼별 수치 보정(변동성 차): 신호 임계=**ATR-상대/상대값 정규화 우선(자동 흡수)**,
          정규화 불가분(레버상한·min_notional·tick)만 심볼별 명시(config/universe.py 기존)
```
- **불변식(협상 불가)**: retest-reclaim 확증 게이트 없으면 −EV → 모든 own-level 진입은 확증 통과분만.
- **⚠️ SL = 전략별 동적 구조/지표 기반(대표님 2026-07-14 정정 — k×ATR 고정 금지)**: 각 전략이 자기 thesis 의 **무효화 지점**을 차트 구조·지표에서 산출(돌파=돌파레벨 아래 직전 구조/채널하단, 역추세=밴드 극단 너머, 스윕=스윕꼬리 너머). ATR 은 그 구조레벨 주변 **노이즈 버퍼로만**(예 swing−0.2×ATR), **SL 거리 자체 아님**. entry·SL·TP·무효화가 한 세트로 전략서 나옴(SL 도 thesis 의 일부). **일반화 하드코딩 공식(k×ATR·고정임계)을 SL/TP/사이징 어디에도 금지 — 전부 구조·지표·변동성 동적산출(0-A 도리).**
- **⚠️ 심볼별 전략 특화 금지(대표님 2026-07-14 정정)**: "솔라나 전용·비트코인 전용 전략" = 과적합 → 예측불가 미래 변동성에 무너짐. **전략 로직=공유, 심볼차=수치(변동성-상대 우선)로만 흡수.** 공유 모델+인스턴스 보정.
- **관심사 분리**: 진입=전략 자기판단+확증(신호 품질) · 다중신호=관리(§2-D) · 조직=공유전략+심볼별 수치보정. 세 층 직교.

## 3. 무엇을 걷어내고 무엇을 남기나
- **걷어냄**: scan.py/loops.py 의 signal→maybe_enqueue_scenario 강제귀속(엔진 좌표 폐기·방향만 소비). zone_scenario 단일경로 하드와이어(queue.py:27).
- **남김·재사용**: `trade/levels`(레벨-강도 feature — 품질필터로 승격) · retest-reclaim 확증(하니스서 검증된 primitive → setup_primitives 배선) · submit_order_with_risk_gate(단일 발주·리스크게이트) · 관리 §2-D(다중신호) · 결정4 time-stop(라이브). zone_scenario 는 즉시 삭제 아니라 **레거시 경로로 강등**(전 엔진 own-level+확증 검증 완료까지 fallback, §9② 교체는 검증 후).

## 4. 검증 게이트 (교체 전 offline 필수 — §9②)
- **per-engine 일반화**: PoC=Donchian 1종. 각 BREAKOUT/MOMENTUM 엔진 own-level+확증 EV 를 하니스로 개별 검증 → +EV 엔진만 own-level 경로 배선(−EV 엔진은 보류·개선). MR/range/sweep archetype 은 각 archetype 맞는 확증(retest 아닌 것) 별도.
- **독립 교차검증**: retest-reclaim +EV 결과 = load-bearing·단일 Claude 렌즈 → `/deep-review signal-side` + `/indie-review`(모델독립) 교차(백테 lookahead·SL-first·reclaim strict·표본).
- **하니스 caveat 봉합**: 확증봉 intrabar SL 미검사(소폭 낙관) → 확증봉 자체 SL 검사 추가하거나 소액 라이브로 확정.
- **⚠️ SL 프록시 → 실 구조SL 재검증(대표님 2026-07-14)**: EV 백테는 SL=k×ATR 프록시(`--own-sl-k`) 사용 → +EV 숫자는 프록시 기준. 실 배선은 전략별 **구조/지표 SL** 이므로, 각 전략 실 구조SL 로 EV 재측정 필수(프록시가 실제보다 좋/나쁠 수 있음 — 아키텍처 방향은 서나 정확 EV 는 실 SL 로).
- 각 슬라이스: offline EV + 2-lens(order-path=최고 review_priority) + pytest + 소액 라이브.

## 5. 슬라이스 계획 (skeleton-first)
0. **확증 primitive 배선**: setup_primitives 에 `retest_reclaim_confirmed(candles, level, window, strict)` (하니스 로직 이식) + pytest. 
1. **엔진 own-level 노출**: 각 엔진 signal 이 자기 감지 레벨(entry/SL/TP)을 이미 냄 — scan 경로가 그걸 쓰도록. own-level+확증 게이트 경로(신규 진입 경로, flag=OFF 시 현행 funnel).
2. **레벨-강도 필터(선택 품질)**: trade/levels feature 로 own-level 강도 스코어 → 약한 레벨 컷(funnel 품질 회수).
3. **funnel 강등**: 확증-own-level 경로 default ON, zone_scenario 레거시 fallback(per-engine 검증 완료분만 own 경로).
4. **다중신호→관리 §2-D 배선**(POSITION_MGMT_REDESIGN, 결정4 패턴).
5. **심볼별 조직**: BTC+메이저 고정 + **공유 전략(전 심볼 동일 로직)** + 심볼 변동성차는 **ATR-상대 정규화(자동)** 로 흡수, 정규화 불가분(레버상한·notional)만 config/universe 심볼별. **심볼별 전용전략 신설 금지(과적합)**. 전담 감시=심볼별 상태/이벤트 관측(전략 특화 아님).

## 6. 안전 불변식 (교체 대상 아님)
실거래 차단 · kill_switch/청산버퍼/MAX_LOSS_R · **단일 발주경로 submit_order_with_risk_gate**(own-level 주문도 리스크게이트 전부 통과) · no-retreat SL · 마틴게일 차단(물타기=관리 §2-D thesis_intact∧pre_planned 만, loser rescue 금지) · reduce_only 출구 · lookahead 0. **확증 게이트는 신규 불변식**(없으면 −EV).

## 8. 항목별 실행 로그 (대표님 2026-07-14: 계획→조사→완료→설계 flow 기록)

> 대표님 매매 파이프라인: 시장데이터→각 심볼 발화→**공유 진입 전략층**→각 심볼 관찰→진입 시 **단일 동적 포지션관리 공유**→매매 복기. 4항목 루프: ①심볼확정 ②관찰 파이프라인 ③주문경로(=본 설계) ④관리 21계층. 빌드순서=①→③(edge 우선)→②(관찰 얹기)→④(관리).

### 항목1 — BTC+메이저 알트 확정 ✅(2026-07-14 조사완료·확정대기)
- **계획**: 관찰·매매 심볼을 데이터 근거로 소수(4~6) 고정 — edge 를 유동성·데이터품질 좋은 곳 집중(과적합 아닌 조직).
- **자료조사(실측 공개GET)**: 24h 거래량 — BTC $10.6B·ETH $7.7B·SOL $1.2B·XRP $366M·DOGE $204M·BNB $175M·ADA $110M·AVAX $90M·LINK $74M. 펀딩/OI/mark 전 심볼 가용. 유동성 계층: BTC·ETH≫SOL≫XRP·DOGE·BNB≫나머지.
- **결과(추천)**: **BTC·ETH·SOL·XRP·BNB (+DOGE) = 5~6개.** 근거=상위유동성+전데이터+**성격 다양성**(트렌드리더 BTC/ETH·고베타 SOL·이벤트 XRP·거래소 BNB·밈 DOGE) → 공유전략 로버스트 검증(과적합 반대). EV 백테 기준선(BTC/ETH/SOL/BNB/XRP) 일치.
- **설계 배선**: config/universe.py 소수 고정(tier custom). 전략 로직 불변(공유), 심볼별=레버상한·min_notional 만(기존 심볼 메타). 신호 임계=ATR-상대(심볼 불변).
- ✅**확정·배선 완료(2026-07-14, 대표님 확정 6심볼)**: **BTC·ETH·SOL·XRP·BNB·DOGE.** config/settings.py `Settings.symbols` 기본 + `load_settings` `_env_symbols("SYMBOLS", ...)` 폴백 둘 다 6심볼로 갱신(검증: 기본=6심볼·env override 정상). 심볼 메타(universe.py SYMBOL_META)에 6종 전부 존재(레버상한/min_notional/tick/step). 전략 로직 공유·심볼별 수치만 상이 = 대표님 지침 정합(과적합 반대).

### 항목3 — 주문경로 개선(본 설계 §1~7) : 슬라이스0✅ · 슬라이스1 조사·설계완료
**슬라이스1 자료조사(실코드, 2026-07-14):**
- ✅ **엔진은 이미 자기 좌표 산출**: `TradeSignal`(trend_pullback.py:42) = symbol·side·**entry_price·stop_loss·take_profit_1/2**·reason. scan.py 에 `signal.entry_price/stop_loss` 손에 있음(839). 단 trend_pullback SL=`close−sl_mult×atr`(k×ATR) → **구조SL 개선은 엔진별 작업**(대표님 정정).
- ✅ **funnel 진입점 = `build_entry_decision(signal,candidates,snapshot)`**(engine_profile) 내부 `maybe_enqueue_scenario`→zone_scenario(scan.py:807-815). 신호 자기좌표 폐기·방향만 zone 소비.
- ⭐ **own-level 경로 = 확증 상태기계 필요**(즉시주문 아님): 확증(retest-reclaim)은 신호 후 되돌림-재복귀 대기 → 신호→own-level pending 무장→후속봉 확증체크→확증시 주문. = **scenario queue(arm→wait→fire→order) 동일 기계** → 재사용.

**슬라이스1 설계:**
- **own-level scenario 빌더 신설** `build_ownlevel_scenario(signal)` — zone 대신 **엔진 자기좌표**(enter=signal.entry_price 근처 own-level·SL=signal.stop_loss[구조SL 개선 대상]·TP=signal.take_profit) + **fire 트리거=retest_reclaim_confirmed**(zone-touch 대신). queue/fire/executor/submit_order_with_risk_gate 기계 **재사용**(주문 machinery 중복 0).
- **dispatch**: `build_entry_decision`/`maybe_enqueue_scenario` 에서 `CRYPTO_OWNLEVEL_ENTRY_ENABLED`(default OFF=현행 funnel 무변경) ON 시 own-level 빌더 경로. per-engine 검증분만 점진 ON.
- **SL**: 신호 stop_loss 그대로(엔진 구조SL 개선은 병행 per-engine). k×ATR 엔진은 구조SL 로 교체 후 own-level 편입.
- **확증 fire**: queue watcher 가 매틱 `retest_reclaim_confirmed(candles_since_signal, level=own-level, is_long, window)` — 확증 index 후 fire. 미확증·window 만료 → drop(거짓돌파 배제).
- 검증: per-engine own-level+확증 EV(실 구조SL)·2-lens(order-path)·독립교차검증 → +EV 엔진만 ON.

**슬라이스1 구현 subtlety(queue/fire 조사 2026-07-14 — 정교화):** fire 상태기계 = WATCH→APPROACH_CONFIRM→ENTER_1(mark 가 enter1 *터치*)→ENTER_2→MANAGE(queue.py:18-21). own-level fire 는 이 mark-touch 대신 확증이라 3 subtlety:
1. **candles 필요**: 확증(retest_reclaim)은 봉 low+close 판정 → queue 는 매틱 mark 만 봄. own-level scenario 는 queue watcher 에 candles 전달 필요(신규 배선).
2. **확증 LEVEL ≠ signal.entry_price**: entry_price=신호봉 close(돌파 위)라 broken level 과 다름. 확증할 레벨 = 엔진이 감지한 broken level → **TradeSignal 에 own_level 필드 추가(per-engine)** 또는 휴리스틱(entry 아래 직전 구조). v1 은 entry_price 근처 구조 프록시, per-engine 정식화.
3. **`_assemble_scenario` zone 결합**: target.lo/hi·ssr(room) 필요 → own-level 엔 zone target 없음 → **ZoneScenario 직접 빌드**(own coords·target_lo/hi=own_level±·density=0·room off·EV 게이트만) or 경량 variant.

**슬라이스1 세분(1a→1c):** 1a)`build_ownlevel_scenario(signal)` = ZoneScenario 직접(own enter/sl/tp·sl_basis="own_level"·scenario_type="own_level"·EV 게이트) + pytest 1b)queue 확증-fire transition(`_next_state_ownlevel`: candles 전달 + retest_reclaim_confirmed→ENTER_1, window 만료→ABORT) 1c)dispatch(build_entry_decision/maybe_enqueue_scenario flag OFF 분기). 각 거동무변경(flag OFF) 확인. own_level 필드·구조SL=per-engine 병행.
- ✅**1a 완료(2026-07-14)**: `zone_scenario.build_ownlevel_scenario(signal, snapshot, p_win=)` — 엔진 자기좌표(entry_price/stop_loss/take_profit_1)→ZoneScenario(scenario_type=ST_OWN_LEVEL, single-leg, EV 게이트 is_negative_ev, room off, coord 불변식 long/short). `ST_OWN_LEVEL="own_level"`(types.py). 순수 빌더=라이브 무변경. 6 pytest(long/short coord·EV reject·bad signal·tp2) + 57 zone_scenario 회귀 PASS. queue STATE 에 RETESTING/RECLAIMED/BROKEN/RUNAWAY 이미 존재(1b 재사용 후보).
- 🔜**1b 조사완료(2026-07-14)**: 상태기계=`_next_state`(디스패처)→`_next_state_meanreversion(rec,mark,elapsed,state_elapsed)`(mark 전이: target근접→enter1터치→ENTER_1·SL돌파→INVALIDATED·runaway/TTL→ABORT). fire=`evaluate_scenario_pass(...,fire_fn)`, `fire_fn(r,leg,mk)`. **RETESTING/RECLAIMED=dormant 상수**(미배선, zone_scenario:124 "7-상태기계 불요") → 재사용 불가, own_level 전이 신설.
  - **설계(1b)**: `evaluate_scenario_pass` 에 `candles_fn(symbol)` 추가 → `_next_state` 가 scenario_type==ST_OWN_LEVEL 이면 `_next_state_ownlevel(rec,mark,candles,...)`(else MR byte-identical). own_level 전이: SL 돌파(mark≤sl 진입전)→INVALIDATED(안전 동일)·window 만료→EXPIRED·WATCH서 **retest_reclaim_confirmed(candles_since_enqueue, confirm_level, is_long, window)** 확증→ENTER_1 fire.
  - **⚠️⚠️ correctness gap(라이브 ON 선결)**: 확증 레벨 = 엔진 **실제 broken level**(백테=채널 high, close 아래 retest)이어야 검증 +EV 일치. enter1=signal.entry_price=신호봉 close(돌파 *위*)라 enter1 확증 = **다른(미검증) 확증**. → own_level 경로는 **엔진이 broken level 노출 필수**(TradeSignal own_level 필드 per-engine). 1b 는 confirm_level 필드(default enter1 프록시=미검증 표기)로 기계 구현, 실 broken level per-engine 배선 후 라이브 ON. flag OFF 라 무해.
- ✅**1b 완료(2026-07-14)**: queue.py `_next_state` 디스패처(scenario_type==ST_OWN_LEVEL→`_next_state_ownlevel`, else MR **byte-identical**) + `_next_state_ownlevel`(SL돌파→INVALIDATED·TTL→EXPIRED·ENTER후 single-leg→MANAGE·WATCH서 retest_reclaim_confirmed(candles, confirm_level=rec['confirm_level'] or enter1 프록시, window=_ownlevel_confirm_window default 16)→ENTER_1) + `evaluate_scenario_pass(candles_fn=None)`(own_level 만 candles 조회). 7 pytest + **~314 scenario/queue 회귀 PASS(MR byte-identical 확인)**. candles_fn 미주입=own_level 안전폴백(전진없음). own_level scenario 는 1c flag ON 시만 생성=현재 dead=라이브 무변경.
- ✅**1c 완료(2026-07-14)**: `maybe_enqueue_scenario(signal=None)` + `_ownlevel_entry_enabled()`(CRYPTO_OWNLEVEL_ENTRY_ENABLED default OFF) → signal ∧ flag ON 시 `build_ownlevel_scenario`, else `build_zone_scenario`(byte-identical). `build_entry_decision` 가 signal=chosen_signal 전달. 스모크: **flag OFF→zone(funnel)·flag ON→ownlevel** 분기 확인 + pipeline/bot_scenario_pass 52 pytest PASS. flag OFF=현행 무변경.
- ⭐**own-level 메커니즘 완성(0·1a·1b·1c 전부 flag OFF·byte-identical·dormant)** — funnel 우회 진입경로 골격 완성.
- ✅**pre-live ① candles_fn 배선(2026-07-14)**: pipeline.py run_scenario_queue_pass 의 evaluate_pass_fn 호출에 `candles_fn=_candles_for`(snapshot candles_15m 재사용, own_level 만·MR 무영향·flag OFF inert). + `_next_state_ownlevel` **since-enqueue 필터**(enqueue_ts 이후 봉만 확증 판정, pre-signal retest 오확증 차단 — correctness). 필터 test(pre-enqueue 무시·post 확증) + 66 pytest PASS. 엔진 TF 정식화(15m 고정 → 엔진 signal TF)는 per-engine.
- ✅**pre-live ② per-engine broken level(Donchian PoC, 2026-07-14)**: TradeSignal `own_level`(엔진 broken level)·ZoneScenario `confirm_level` 필드 추가(둘 다 Optional=None backward-compat). build_ownlevel_scenario 가 own_level→confirm_level 스레드. **DonchianVolumeBreakout: own_level=channel_break**(돌파된 채널 레벨=백테 확증 레벨과 일치 → **correctness gap Donchian 봉합**). 72 pytest(confirm_level flow·backward-compat). 타 BREAKOUT 엔진(SessionRangeBreakout·차트패턴)은 각 own_level per-engine(순차).
- 🔧**pre-live ③④ 착수(2026-07-14) — 라이브 실 기하 확정**: queue.py:667 fire=`float(mark)` 실측 → 라이브 own-level 진입 = **확증(retest-reclaim of L=channel_break) 시점 시장가(≈L)**, SL=엔진 실 SL `max(channel_low, C−1.2ATR)`, TP=엔진 TP1(절대가). C=돌파봉 close.
  - **정정(요약 오류 봉합)**: "confirm_level=channel_break 라 백테와 일치 → 재검 불요"는 **확증 레벨만** 맞고 **진입가·SL/TP 기하는 불일치**. 하니스 (b) own_conf=entry L·SL `L−1.0ATR`·TP `L+H`; 라이브=시장가≈L·SL `max(cl,C−1.2ATR)`·TP `C+1.6·risk_C`. → **실 엔진 기하로 재측정 필수**.
  - **EV 재검증 진행중(서브에이전트)**: 하니스에 `own_live` arm 추가(엔진 `_build_signal` long 정확 재현: SL/TP 절대가, 진입=확증봉 close, retest-reclaim of ch) → day(60d)/swing(500d) 6심볼 재측정. +EV(mean>0) 유지 + (b) 대비 판정 대기.
  - **③구조SL**: Donchian SL=`max(channel_bound, atr_stop)` = ATR·구조 혼합(순수 k×ATR 아님, 대표님 구조SL 지침 부분충족). 순수 k×ATR 엔진(trend_pullback 등)만 편입 전 구조SL 교체.
  - **⚠️ 잔여 sub-gap(S2 bookkeeping)**: build_ownlevel_scenario 가 enter1=signal.entry_price=**C**(돌파 close) 기록하나 fire=시장가≈L → **기록 enter1 ≠ 실 체결가** → Kelly/RR/sizing 계획-실측 불일치. 라이브 무해(SL 절대가 유효)나 미래 sizing 정합 위해 enter1=confirm_level 재앵커 검토(§3-J latent, ON 전 결정).
  - **남음**: own_live +EV 확인 → 2-lens(order-path 최고위험) + 독립교차검증(deep/indie) → **Donchian 먼저 ON**(per-engine 순차, 전면 아님). -EV/모호면 진입기하 재설계(sub-gap 재앵커 포함).
- ❌**pre-live ④ EV 재측정 결과(2026-07-14, 서브에이전트 own_live arm, n≥30 충분)**: **라이브 실 기하 = −EV** (day −0.3968R·swing −0.1468R, WR 33~34%). **(b) own_conf(레벨 L 지정가) = +EV**(+0.31/+0.34R). delta −0.49~−0.70R. **판정: 현행 라이브 own-level 기하로 Donchian ON 불가.**
  - **원인**: 라이브(d)=reclaim 종가(≈C, 레벨 위)에서 **시장가 추격** + SL 돌파봉 C 기준 고정 → 진입가↑·SL 광폭 → −EV. (b)=레벨 L 지정가 + SL `L−1.0ATR` → +EV.
  - ⚠️⚠️**(b) +EV = lookahead 낙관 의심(2026-07-14 재분석)**: retest_reclaim_confirmed(long)=`low≤L ∧ close≥L`. (b)는 "L 지정가 체결 중 **reclaim(close≥L)한 봉만** 집계" = **close 로 체결을 사후 필터** = 미세 lookahead. 실제 resting 지정가는 dip(low≤L) 시 reclaim 무관 **전부 체결**(breakdown 포함). → **(b)의 +EV 는 실현 불가일 수 있음.**
  - 🔬**Option C 정직 측정 착수(서브에이전트)**: 돌파 시 **L resting 지정가 무장 → 첫 dip(low≤L, window 내) 체결(reclaim 필터 없음)** → entry=L·SL=`L−k×ATR`·TP=`L+H`(measured move), first-hit=체결봉부터(breakdown 포함, SL-first). **이게 +EV → 레벨-지정가 fix 검증(레시피=enter1 재앵커 L·limit fire·level-anchored 구조SL). −EV → breakout own-level 진입 근본 −EV, 대표님께 정직 보고 + 진입전략 재설계.**
  - **설계 함의(Option C +EV 가정 시 fix)**: build_ownlevel_scenario 에서 confirm_level 존재 시 **enter1=L(지정가)·structural_sl=L−k×ATR·tp=L+measured_move** 로 재앵커(엔진 C-기준 좌표 폐기) + queue own-level fire=**시장가 아닌 enter1=L 지정가**(MR touch-at-L 방식, paper resting 지원). = sub-gap(enter1=C≠fill) 동시 해소.
- ⛔**pre-live ④ 최종 판정(2026-07-14, Option C own_limit_C arm 정직 측정, n≥30 충분)**: **breakout own-level long 진입은 실현가능 기하 전부 −EV.**
  | arm | day mean(n) | swing mean(n) | 실현가능? |
  |---|---|---|---|
  | (b) own+확증 | +0.31R(556) | +0.34R(316) | ❌ **lookahead 착시** |
  | (c) own 즉시 | −0.21R(907) | −0.14R(515) | ✅정직 −EV |
  | (d) 라이브 시장가(엔진 실SL/TP) | −0.40R(524) | −0.15R(295) | ✅정직 −EV |
  | (e) L 지정가 정직(reclaim필터無) | −0.19R(710) | −0.17R(408) | ✅정직 −EV |
  - **(b) lookahead 확정**: (b)−(e) Δ=**+0.50R/+0.51R**(day/swing). WR (b)31.5%/28.2% → (e)21.4%/17.9% 급락 = (b)가 배제하던 **reclaim 실패봉(dip 후 close<L=breakdown)** 이 대량 손실표본. retest_confirmed(close≥L) 사후필터 = **종가로 체결 선별 = 미세 lookahead**. 실 resting 지정가는 종가 모른 채 dip 시점 체결 → (b)의 +EV 실현 불가.
  - **정직 사용 = −EV 재확인**: reclaim 신호를 정직하게 쓰면(확증 종가 *후* 진입=(d) 추격) −EV. L 지정가로 fill 선별하면(=(b)) lookahead. 양쪽 분석 일치 → **breakout own-level long 진입 realizable +EV 부재.**
  - ⚠️**파급**: 유일 +EV arm(STOP∧확증·funnel (a))도 **동일 close≥L reclaim 사후필터 의존** → **현행 라이브 funnel 진입도 lookahead −EV 의심**(봇 실 진입 엣지 검증 필요, 별개 착수).
  - 🔬**검증 착수**: ①제 −EV 결론 자체 적대 REFUTE(quant-reviewer — 하니스 정직성·기하·결론 건전성) ②현행 라이브 funnel(zone_scenario) 진입이 reclaim-lookahead 인지 honest zone-touch 인지 실코드 조사(봇 현 진입 −EV 여부). **flag OFF 유지 = 라이브 무변경. Donchian ON 보류(−EV).**
  - **함의(대표님 결정 대기)**: own-level 진입 아키텍처(item 3)의 전제(+EV)가 lookahead 착시였음 → own-level fire ON 근거 없음. 진입 엣지를 근본 재검토(다른 setup·엣지, 또는 관리층 무게이동) 필요. 정직 보고 후 방향 결정.
- ✅**검증② 라이브 funnel 정직성(researcher, 2026-07-14) — 봇 현행 진입은 lookahead 무관(좋은 소식)**: 현행 라이브 진입 = `build_zone_scenario`(MR-family, `CRYPTO_OWNLEVEL_ENTRY_ENABLED` **default OFF** 라 own_level 경로 미생성). 트리거=`_next_state_meanreversion`→`_touched`(queue.py:387, **순수 mark 비교**, candle close 미참조)·enter1=**support.hi<mark**(long 되돌림 dip, zone_scenario.py:378 + born_pct 불변식 강제)·fill=mark≈enter1 dip(realizable 지정가 등가). **`retest_reclaim_confirmed`(close≥L)는 own_level 경로에서만 호출→라이브 미실행.** → **봇 실 진입 = 정직 눌림목(support-dip) zone-touch, EV 하니스 reclaim-lookahead 착시와 무관.**
  - ⭐**재프레임(중대)**: −EV finding 은 **breakout own-level continuation 진입**(item 3 메커니즘, OFF)에만 국한. **라이브 funnel = 눌림목-dip 진입**(성격 다른 별개 엣지, 정직·realizable). 대표님 원래 불만(swing SL 타이트·2차진입 없음)은 **눌림목 funnel 좌표(SL 폭·zone) + 관리층(2차=피라미딩)** 문제지 breakout 진입 신설이 답 아닐 소지. → 방향: (ⅰ) breakout own-level 접고 (ⅱ) 눌림목 funnel 진입의 정직 EV 측정 + SL폭/2차진입을 근본 손봄(관리층 §8과 합류). **단 quant-reviewer 의 −EV 결론 검증(CONFIRMED?) 후 확정.**
  - **미확인 1건(별개 latent)**: `_build_breakout`(zone_scenario.py:539, CRYPTO_ARCHETYPE_BREAKOUT_ENABLED default OFF)은 enter1=res.hi>mark(stop-entry)인데 scenario_type 이 ST_OWN_LEVEL 아니라 `_next_state_meanreversion`→`_touched`(long mark≤enter1)로 흘러 enqueue 즉시 트리거 소지 — default OFF 라 무해하나 ON 시 latent 결함(별도 추적).
- ✅**검증① 적대 REFUTE(quant-reviewer, 2026-07-14) — 결론 견고·방향 안전, 단 3건 overreach 교정**:
  - **CONFIRMED**: (b) +EV = **실현불가 체결(phantom-fill of runners at L + reclaim survivorship)** artifact — "lookahead"보다 정확 표현. (d) 라이브 정확 모사(확증 byte-일치·엔진 SL/TP 정확)·−EV 확정, SL 앵커 변경으로도 미회복. **S0 없음·실거래 누수 없음·결정 방향 안전**(라이브 flip 회피). → Donchian ON 보류 옳음.
  - **교정1(scope)**: "**모든** 실현가능 기하 −EV"는 과잉. **증명된 것 = (d)라이브·(e)즉시-정직-지정가 −EV.** **미측정 = reclaim-gated limit-at-L hybrid**(확증 *후* L 무장→이후 dip 체결=정직 (b))·short·param sweep(k_sl·donchian·window)·타 breakout 엔진·horizon 민감도. → hybrid arm 추가 측정으로 gap 봉합(착수).
  - **교정2(load-bearing 규명)**: `setup_primitives.py:38` docstring "strict reclaim=+EV(net-R +0.54~0.75R·WR 18-20%→46-64%)"가 확증게이트 불가침의 **근거** — WR 급등은 realizable(확증 종가 후 진입 정당)이나 net-R 수치가 (b)-phantom-inflated면 **게이트 정당성 흔들림**. **어느 arm 산출인지 규명 필요**(착수).
  - ⚠️⚠️**규명 결과(2026-07-14)**: docstring "+0.54~0.75R·WR 46-64%" 출처 = **session_20260714 line 98·105 의 funnel+확증 + own-level+확증 arm** = quant-reviewer 가 phantom-fill/survivorship 로 지목한 **바로 그 reclaim-overlay 클래스**. **파급 = 이 세션 초반 load-bearing 결론("확증 스테이지가 +EV 열쇠"·"확증 붙이면 funnel 기하도 +EV", line 99)이 phantom artifact 위에 섰을 소지** — 그 결론이 설계 전반 "**확증게이트 불가침**" 불변식 근거. WR 급등은 realizable(확증 종가 후 진입 정당)이나 net-R 절대치는 하니스가 레벨(res.hi/L)에서 체결 가정 → phantom-inflated. 정직 (d)=−EV. → **hybrid (f) 결정적**: (f)−EV → 확증-breakout realizable +EV 부재 확정 → **docstring 교정 + "확증 불가침" 불변식 재검토 + 대표님께 "확증 pivot phantom-inflated" 정직 보고** 필요. (f)+EV → 확증 gate 정당성 잔존(정직 경로 발견).
  - **교정3(funnel)**: "라이브 funnel −EV" 추론 철회 — (a) reclaim overlay 는 진단용이지 라이브 경로 아님(라이브=zone-touch, 검증② 정직 확인). funnel EV 는 off.retest/on.retest 직접 read 로 별도 판정.
  - **S2 uncertain(비차단)**: horizon-truncation bias((e)/(c) 먼 measured-move TP 타임아웃 → 절대 −EV 과장, (b)−(e) 비교엔 무영향)·표본(own arm n≥295 충분, 일부 sub-arm n<30 경고).
- ⛔⛔**최종 판정(2026-07-14, hybrid (f) — 적대검증 gap 봉합, 전 arm 완료)**: **breakout own-level long 진입은 realizable 기하 전부 −EV 확정.**
  | arm | day mean(n) | swing mean(n) | realizable |
  |---|---|---|---|
  | (b) phantom(확증봉 즉시체결 가정) | +0.31R(556) | +0.34R(316) | ✅ 착시 |
  | (d) 라이브 시장가 | −0.40R(524) | −0.15R(295) | ❌ |
  | (e) 즉시 정직 지정가 | −0.19R(710) | −0.17R(408) | ❌ |
  | (f) reclaim-gated hybrid(정직 b) | −0.10R(471) | −0.27R(268) | ❌ |
  - **(f)=(b)의 가장 정직한 버전임에도 −EV** → (b) 우위는 순전히 phantom 체결 착시. 확증 후 재-dip 체결율 85%(winner 놓침 15% 부차), 체결분조차 −EV(planned RR 4.17 → realized 붕괴, winner TP 못 미침).
  - **확증게이트 EV 정정**: setup_primitives.py:38 docstring 교정 완료(net-R +0.54~0.75R=phantom artifact·realizable −EV 명시, WR 급등만 realizable 조건화). 게이트 가치=거짓돌파 배제(WR)이지 +EV 보증 아님.
  - **⭐ 캠페인 함의(대표님 결정 노트 — session 20260714 말미)**: ①item3 own-level breakout 진입 = realizable 엣지 없음 → **접기**(flag OFF 영구·dormant 코드는 §7-6 via-negativa 로 정리 판단). ②이 세션 초반 "확증=+EV 열쇠" pivot 은 phantom-inflated 였음(정직 정정). ③**봇 현행 진입(눌림목 funnel)은 정직**(lookahead 무관, 검증② 확인) — 별개 엣지. ④대표님 원래 불만(swing SL 타이트·2차진입 없음)의 진짜 자리 = **눌림목 funnel 좌표(SL폭·zone) + 관리층 피라미딩(2차)**, breakout 신설 아님. → **방향 제안: own-level breakout 접고, 원래 증상(라이브 눌림목 SL폭·2차진입)을 근본 진단·수정(항목4 관리 §8 과 합류).**

### 항목2 — 관찰 파이프라인 : 항목3에 얹음(관찰=확증·품질 입력) · 대시보드 시각화는 뒤
### 항목4 — 관리 21계층 : POSITION_MGMT_REDESIGN §8(4/21 동적) · own-level breakout −EV 확정 → 원래 증상(눌림목 SL폭·2차진입)이 여기로 합류

## 9. 대표님 원래 증상 근본진단 — "스윙 SL 타이트 + 2차진입 없음"(2026-07-14, 실코드 확정)
> own-level breakout −EV 종결 후 복귀. 대표님 실제 불만의 실코드 근원 = **tight-라우팅**(추측 아님, zone_scenario.py 실코드 대조).

**확정 진단(실코드):**
- **tight vs MR 기하 분기**(zone_scenario.py:381-419, `_build_meanreversion` sl_mode): **tight** = SL `target.lo−0.25×ATR`(진입zone 바로 아래=타이트) + `enter2=None`(single-leg=2차 없음). **MR** = SL `deeper_zone.lo−0.25×ATR`(더 깊은 지지 zone=광폭) + `enter2=deeper_zone.hi`(2차진입 有).
- **라우팅**(`_route_scenario_type`:172): `_BREAKOUT_RETEST_ENGINES`(long: Donchian·SessionRange·삼각·**BullFlag·CupAndHandle·DoubleBottom·InverseH&S**)·`_SWEEP_RECLAIM_ENGINES`(**WyckoffSpring·UTAD·HTFSwingFailure**·Liquidation)·`_BREAKDOWN_SHORT_ENGINES`(short) → **tight**. 나머지 → MR(광폭+2차).
- **⭐대표님 불만 실재 확정**: 스윙 차트패턴/Wyckoff 신호가 tight 화이트리스트 → **tight SL(진입zone 바로 아래) + single-leg(2차 없음)** 강제. = "스윙인데 SL 너무 가깝다 + 2차매수 안 함"의 정확한 기전.
- **부수**: `STYLE_SL_GEOMETRY`(trade_style_policy.py:76 정의·export)는 zone_scenario 등 **어디서도 미사용=dead 확인**(grep 전수). leg2 창=`CRYPTO_SCENARIO_LEG2_WINDOW_MIN` default 30분 style-blind(queue.py:158).

**⭐근본 tension(band-aid 정체)**: tight-라우팅은 step4 **공급 복원용** — MR 광폭 SL 이 이들 엔진서 RR<1 → 게이트 reject → 진입 squeeze. tight SL 로 RR>1 만들어 공급 복원(주석 zone_scenario.py:125). **∴ "스윙 SL 타이트" = RR 게이트가 광폭-SL 스윙 진입을 reject 하는 것을 우회한 band-aid.** 단순 SL 확대 = RR<1 reject 재발(band-aid 되돌리기 불충분).

**정직한 fix 조건(다음)**: 스윙 엔진이 **광폭 구조 SL + 2차(MR 기하)로도 realizable +EV 인가** 측정(tight-single vs deep-multi arm 비교, 눌림목 geometry, lookahead 0) → +EV 면 스윙 라우팅을 MR(광폭+2차)로 되돌리고 RR 게이트를 style-aware 로(스윙=넓은SL·먼TP 허용) 재설계. −EV 면 이 스윙 엔진들 자체가 약함(메모리 line18 struct_trail net-neg 정합) → 진입 엣지 재검토. **[[feedback_per_component_design_doc]] 설계문서 먼저 · EV 검증 후 배선 · band-aid 금지.**

### ⭐⭐ 대표님 지시 + 배포(2026-07-14): style-aware tight/MR 라우팅 (전권 위임·"이론 타당하면 배포")
**대표님 결정적 질문**: "스윙이 왜 tight 라우팅? 스윙이 2차진입 없으면 대체 어느 진입이 2차진입 있는거야?" → 뒤집힌 라우팅의 정곡.
**실코드 확정**: tight/MR 결정이 **engine-only(style-blind)**. `HTFSwingFailure`·`WyckoffSpring` = **`trade_style="swing"` emit**(htf_swing_failure_signal.py:167·wyckoff_spring_signal.py:220) **하지만** tight 화이트리스트(_SWEEP_RECLAIM_ENGINES) → **single-leg+타이트 SL 강제**. 2차진입(개념상 스윙의 것)은 정작 MR(나머지 엔진)에만 → **뒤집힘 = 대표님 불만 정확한 근원.**
**해법(대표님 논리 그대로) 배포**: tight/MR 을 **style 로** 결정. `zone_scenario.py` build_zone_scenario 디스패치에 `_is_swing = normalize_style(trade_style)=="swing" and _swing_mr_routing_enabled()` → **swing 은 tight 스킵 → MR(광폭 구조 SL + enter2 2-leg 2차진입 + blended-avg RR 자동)**. scalp/day = tight 불변. **flag `CRYPTO_SWING_MR_ROUTING_ENABLED` default ON(배포), =0 rollback.**
**RR게이트 동시해소(대표님 옵션 B)**: 2-leg 시나리오는 이미 blended 평단 RR 로 판정(zone_scenario.py:249-252) — swing→MR 되면서 **자동 적용**. tight(single-leg)만 enter1 단독이었음 → swing 이 blended 못 받던 병목 해소. RR게이트 제거 불필요(안전장치 유지, blended 로 정합화).
**검증**: 320 pytest PASS(신규 3: swing→MR 2-leg·flag OFF rollback→tight·scalp tight 불변). 스모크: swing sl_mode=deep(enter2=95·SL=92.5 광폭)·scalp/flag-off sl_mode=tight(enter2=None·SL=97.5). 안전불변식(no-retreat=SL enter2 前 고정·마틴게일 아님=계획 ladder·단일발주경로·실거래차단) 불가침 유지 — 기존 MR 경로 재사용(신규 위험 0). 봇 재시작 시 적용(현재 봇 OFF).
**남은 슬라이스**: ~~①leg2 창 style-aware~~✅ ②관리 §2-D 다중신호(홀딩/불타기/물타기)·winner 극대화(항목4 §8) = 약한 진입도 동적관리로 살리기(대표님 "백테보다 관리로"). ③swing MR EV 측정(선택 — 대표님 배포우선). own-level breakout(−EV)만 접음.

**🔧슬라이스2b 설계(2026-07-14): 3경로 수렴 배선 — 입력가용성 발견·신중 설계.**
- **현 3경로 배선지점(실코드)**: ①reverse_exit=scan.py:986-995(신규 신호 vs `broker.positions.get(symbol)` 역방향→이진 전량청산 submit_order_with_risk_gate) ②pyramiding=position_monitor.py:1699(모니터 틱 rebound add, **신호 아닌 틱 구동**) ③duplicate_guard=executor.py:1648(신규 동방향 신호→차단).
- **수렴점 = "신규 신호 × 기존 포지션"**(scan.py:994) — reverse(역)+same-dir(동, 현 차단) 둘 다. pyramiding(틱 rebound)은 별 트리거라 §2-D resolver 와 병존(resolver=신호구동, pyramiding=틱구동; 둘 다 conviction 소비=정합).
- **⚠️ 입력가용성 이슈**: resolver 4축 중 state(classify_state)·conviction(manage_conviction)은 **position_monitor 틱에서 산출**(favorable_r·peak·trend·giveback·factor 팔레트). scan 시점엔 미준비 → **scan 에서 position + 현 snapshot 으로 gather 필요**(favorable_r=미실현R·trend=snapshot·conviction factors=snapshot momentum/structure). 가능하나 배선 필요(band-aid 회피=제대로 gather).
- **배선 설계**: scan.py:994 블록을 flag-gated 분기 — `CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED`(default OFF·기존 reverse_exit byte-id 유지). ON 시: relationship=classify_relationship(pos.side,signal.side,same_symbol=True)·state=classify_state(gathered)·conviction=manage_conviction(gathered factors)·structure_intact → resolve_secondary_signal → 7액션을 submit_order_with_risk_gate 로 집행(PYRAMID/LADDER_ADD=add·PARTIAL_REDUCE=reduce·CUT/REVERSE=close(+REVERSE 역진입)·HOLD/BLOCK_NEW=skip). 전 add=risk_engine 재통과·no-retreat·마틴게일 차단(resolver 가 이미 BLOCK_NEW).
- **검증**: manage_replay.py 로 baseline(reverse_exit only) vs resolver Δ 오프라인 측정 → +EV·2-lens(safety+quant REFUTE, 최고 review_priority)·마틴게일/no-retreat/lookahead 회귀가드 → 배포. **입력 gather 정확성이 핵심**(state 오분류=오액션) → gather helper 단위테스트 필수.
- ✅**gather helper(state축, 2026-07-14)**: `gather_position_state(position, mark, trend_bias, within_grace)`(secondary_signal.py) — favorable_r=`compute_r_multiple`(breakeven_r SSOT)·max_favorable_r=`position.max_favorable_r`·state=`classify_state`(lifecycle SSOT). **monitor:777 과 동일 입력·함수=divergence 0**. 순수·dormant·6 pytest(TREND_ALIVE/EXHAUSTION/PROOF/SEED·long/short·trend None). conviction축(팩터 정규화)은 다음.
- ✅**conviction gather + 단일 진입(2026-07-14)**: `gather_conviction(candles, atr, is_long)` = **conviction_from_candles SSOT 재사용**(momentum EMA-slope + 구조 factor, monitor 관리틱 동형) → conviction_delta + structure_intact(구조 factor≥θ, `CRYPTO_SECONDARY_STRUCTURE_BROKEN_THETA` default -0.2). **`resolve_for_new_signal(position, mark, new_signal, candles, atr, trend_bias, same_symbol, heat)` = scan 배선이 호출할 단일 순수 진입**(gather state+conviction+relationship→resolve_secondary_signal, ctx 반환 for 로깅/replay). secondary_signal.py 17 pytest(gather_conviction·orchestration PYRAMID/PARTIAL). **resolver 스택 완성·전부 dormant·monitor SSOT 재사용=divergence0.**
- ✅**입력가용성 확인(2026-07-14)**: scan.py:994(=`for snapshot in snapshots` 루프 내)에서 `snapshot`(candles_15m·mark·trend_phase)+`signal` 접근 가능 → candles·atr(wilder_atr)·trend_bias(trend_phase) gather 가능.
- ✅**execute_manage_action(7액션→주문 매핑, 2026-07-14)**: ManageAction→submit_order_with_risk_gate 단일경로. CUT/REVERSE=전량 reduce_only(REVERSE=proceed_to_open True=청산후 역진입)·PARTIAL_REDUCE=50% reduce_only(env)·PYRAMID/LADDER_ADD=add(add_frac_max×clamp(conviction,0,1)×기존=**anti-martingale add≤기존**·risk 재통과)·HOLD/BLOCK_NEW=무주문. long/short 미러. secondary_signal.py 19 pytest(mock broker·side/qty/reduce_only·proceed 검증). **dormant(scan 미호출).**
- ✅**execute_manage_action fill-safe(2026-07-14)**: REVERSE=청산 `order_has_fill` 체결 후에만 proceed_to_open(pending/blocked 시 역진입 금지=reverse_exit 안전 동형). secondary_signal.py **20 pytest**(pending-close REVERSE 금지 포함). dormant.
- ✅**thin scan.py 배선 완료(2026-07-14)**: scan.py reverse_exit 블록 앞에 resolver 브랜치 — `_secondary_resolver_enabled()`(flag CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED **default OFF**) ON 시 `broker.positions.get(symbol)` 존재→gather(candles_15m·wilder_atr·`_trend_bias_from_snapshot`=trend_phase.direction)→resolve_for_new_signal→execute_manage_action→`if not proceed_to_open: continue`. **레거시 reverse_exit 는 `_rev_decision = None if _resolver_on else evaluate(...)` 한 줄로 no-op**(OFF=byte-identical·ON=resolver 전담). try/except fail-soft(resolver 에러→기존 경로 폴백). 회귀: scan/entry/reverse/secondary/manage/scenario/pyramid/risk 전 PASS. **테스트 2건 정당 갱신**: imp363 outside-universe 심볼 DOGEUSDT→PEPEUSDT(DOGE 이제 유니버스 내)·engine_profile mock `signal=None`(own-level 배선). **resolver 완전 배선·flag OFF=라이브 무변경.**
- ✅**전체 스위트 PASS(exit 0)** — 라이브 scan.py 편집 무결.
- ⚠️**replay 방법론 한계 발견**: manage_replay.py = price-path 하니스(policy(pos,bars)→R), resolver 는 **신규-신호 트리거**(reverse/pyramid on new signal)라 **직접 재현 불가**(신호 스트림 부재). resolver 컴포넌트 정책(struct_pyramid·conviction)은 이미 replay 검증됨(메모리), 통합(단일 결정)은 §2-D 적대검증 설계+안전불변식 강제. → **이 배선의 게이트 = 2-lens 안전 검증**(신호 스트림 불요·배선 안전성 직접).
- 🔬**2-lens 착수**: safety-auditor(실거래누수·reduce_only·마틴게일·no-retreat·REVERSE fill·fail-soft·flag OFF byte-id·idempotency REFUTE) + quant-reviewer(매트릭스 정합·state/conviction gather divergence·add 수량·REVERSE 임계·lookahead REFUTE). S0 발견 시 즉시 차단·수정.
- ✅**2-lens 완료 — S0=0·치명 S1 봉합**: safety-auditor(S0=0·S1 record_trade_result 갭·S2 로깅/예외/heat) + quant-reviewer(S0=0·**S1 CONFIRMED conviction-frame 반전**). **게이트 결정적 가치**: 무지성 ON 이면 backwards REVERSE(승자 뒤집기)+불완전 kill_switch 피드 배포할 뻔 — 정확히 차단.
  - ✅**봉합①(치명, 완료)**: conviction-frame 반전 — REVERSE_DIR 역신호 강도=`−c`(포지션 thesis 사멸), REVERSE 승격=`−c≥θ`. 회귀가드 추가 21 pytest.
  - ✅**봉합②~⑤ 전부 완료(2026-07-14, 대표님 "봉합 마치고 배포까지" 지시)**: ②execute_manage_action 청산 fill 후 `risk_engine.record_trade_result(realized_pnl)`(kill_switch 일손실/연속손실 피드, legacy 동형) ③scan resolver 브랜치서 청산 fill → legacy `_log_reverse_exit_fill` 재사용(trade_logger/position_store 정합, learning-loop attribution 복구) ④`_sec_submitted` 플래그 — submit 후 예외 시 legacy 스킵(중복청산 차단)·submit 전 예외만 폴백 ⑤`max_pyramid_legs`(default 3) add cap(무한 stacking 방지)+within_grace/trend_bias docstring 정직화(action-equivalent). secondary_signal.py **23 pytest**(conviction-frame 회귀가드·record_trade_result·pyramid cap 신규)+scan 회귀 98 PASS. scan.py py_compile+import OK.
- ✅**재검증 2회차(safety-auditor) + 봉합②완료**: S0=0·5봉합 중 ④⑤ PARTIAL 2건 추가 봉합 — pyramid cap 실작동(add 체결 시 `pyramid_legs += 1` → cross-cycle 차단, 회귀가드)·예외창(`_sec_submitted` 호출 전 이동). secondary_signal 24 pytest·전체 스위트 exit0.
- ✅✅**배포(2026-07-14, 대표님 "봉합 마치고 배포까지"):** `_secondary_resolver_enabled()` default **"0"→"1"**(bot_app/scan.py) — **§2-D 2차신호 resolver 라이브 활성**(봇 재시작 시 적용). 7 findings(2회 2-lens) 봉합·S0=0·전체 스위트 PASS 후 flip. rollback=CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED=0. 소액 라이브(paper/binance_virtual) 관측으로 통합 EV 확정(대표님 "백테보다 관리로 살린다"). **§2-D 완료.**
- **✅winner-timing §8.1 (2026-07-14, 실코드 확정)**: 결정4 time-stop conviction·trail-defer·BE-defer conviction = **배선·라이브**(adaptive_time_stop·pre_tp_trail_defer, working tree·스위트 PASS). slice2b conviction-cut=재검증 net-neg 제거.
  - 🔧**partial(결정3/17) conviction — 헬퍼 구현(dormant)**: `apply_conviction_to_partial_pct(base, conviction)`(partial_exit.py) — conviction↑→pct↓(러너 hold)·↓→pct↑(scale out), `base×(1−k×c)` k=0.4, clamp [0.10,0.99], NaN-safe. flag `CRYPTO_EXIT_CONVICTION_PARTIAL_ENABLED` **default OFF**. 12 pytest. **substitutable 레버**(time-stop/trail-defer 와 같은 tail winner 각자 살림=marginal 제한).
  - ✅**replay 공식 정합 + 배선 완료(2026-07-14)**: apply_conviction_to_partial_pct 를 replay policy_winner_timing partial 공식과 **정합**(k=0.4→**0.5**=wt_partial_conv_gain·ceil 0.99→**0.90**=replay clamp → partial 레버 +0.100R 측정값 적용). position_monitor live partial 경로(:1524~)에 배선(vol_state 뒤 conviction 적응, conviction_from_candles SSOT 재사용=time-stop 동형·n_factors>0에서만·flag OFF byte-id). 12+154 pytest. 안전=reduce_only 부분청산·SL 미변경·clamp[0.10,0.90]·실거래 무관.
  - **다음**: 전체 스위트 확인 → flag ON 배포(sibling 레버 time-stop/trail-defer 와 동급·replay-검증·rollback=0). → **winner-timing §8.1 검증가능 4레버(BE·time-stop·trail·partial) 완성 → 캠페인 대단원.**

**✅슬라이스2a(2026-07-14): 2차신호 결정함수 `resolve_secondary_signal`(§2-D, dormant).** 포지션 보유 중 동/역방향 신호 재발화 처리를 **단일 순수 dispatch**로 — 4축(관계 SAME/REVERSE/CORR × 상태 SEED/PROOF/TREND_ALIVE/EXHAUSTION × conviction 연속 × thesis) → 7액션(PYRAMID/LADDER_ADD/PARTIAL_REDUCE/CUT/REVERSE/HOLD/BLOCK_NEW). 설계 §2-D 매트릭스 그대로. **마틴게일 차단**(thesis 붕괴+동방향=BLOCK_NEW, conviction 무관)·**REVERSE 승격**(역신호 conviction≥θ)·heat 예산(상관 add). `trade/manage/secondary_signal.py`(lifecycle_state SSOT consume, 재발명0)+14 pytest(전 셀+엣지). **순수 함수·미배선=라이브 무영향.** 다음 2b=3경로(reverse_exit·pyramiding·guard) 수렴 배선(replay+2-lens, review_priority 최고).

**✅슬라이스1 배포(2026-07-14): leg2 대기창 style-aware.** 근원: `_leg2_window_min`=30분 고정 style-blind(queue.py) → swing 은 되돌림이 enter2(더 깊은 지지)까지 오는 데 수 시간~일인데 30분에 만료 → **swing 2차진입 거의 미체결**(대표님 '2차매수 왜 안 해' 근원). 해법: `_LEG2_WINDOW_BY_STYLE={scalp:30, day:120, swing:720}`(TTL 사다리 60/240/1440 동일 철학=절대 분만 style-aware) + 호출부 `rec.get("trade_style")` 전달. global override(CRYPTO_SCENARIO_LEG2_WINDOW_MIN) 하위호환 유지. 97 pytest(신규 leg2 style-aware 1 + 회귀). **swing→MR(슬라이스0)로 enter2 생기고 + 긴 창으로 실제 체결 시간 확보 = 대표님 2차진입 불만 완결.** 정상 승리(즉시반등) 시 미체결은 정상(평단=deeper dip 시만, 불타기=trend-add 는 §2-D 별개).

## 7. 조사·근거 (SSOT)
- EV 하니스 = scripts/analysis/breakout_archetype_ev_backtest.py(4-arm) · 근본진단 = 3-researcher(session_20260714) · 관리 다중신호 = [[project_position_mgmt_redesign]] §2-D · 캠페인 메모리 = [[project_entry_orderpath_redesign]] · 세션 = pipeline/results/session_20260714_manage_winner_timing.md.

## 8. 진입 과차단 잔여 봉합 — "신호는 열고 사이즈로 차별" (2026-07-15)

**근원(대표님 지적 item#3):** fee_edge 는 단일 soft 경로로 정리됐으나(`_apply_fee_edge_gate`, 2026-07-14: garbage/invalid 만 hard·marginal 은 size 축소), **EV 3점(`is_negative_ev` enqueue/fire/seq)·SEQ SKIP 은 아직 hard block** → marginal 신호 전량 차단 → 빈도·데이터 굶음. 목표 = fee_edge 패턴 복제.

**철학(대표님 판정 graded soft):** EV<0 을 이진 차단하지 않는다. **deep -EV(구조적 garbage)만 hard, 얕은 -EV 는 열되 작게(floor size)**. fee_edge 의 "garbage=hard, marginal=soft" 와 완전 대칭.

**EV tier SSOT(`entry_quality_score.py`, 신규 3함수):**
- `ev_deep_floor_r()` — env `CRYPTO_EV_DEEP_FLOOR_R` default **0.20**(R). deep = `EV < −0.20R`. 근거: baseline p_win 0.505·cost0 에서 seq drop_rr=0.5(rr<0.5→EV≈−0.24R)·fee drop_floor be_wr0.62(rr<0.61→EV≈−0.19R) 등 **기존 garbage 마커 대역**(−0.19~−0.24R)에 정렬 — 새 임계 0(정책 선택, 실측 전 잠정, gate_policy 도리 동일).
- `is_deep_negative_ev(rr,p_win,cost_r)` — `EV < −deep_floor` (rr None → True=reject 보존). **3점(enqueue/fire/seq) hard floor SSOT**.
- `ev_soft_size_mult()` — env `CRYPTO_EV_SOFT_SIZE_MULT` default **0.5**(fee_edge_soft_size_mult·_seq_exec_size_mult 형제 정렬). 얕은 -EV 개방 사이즈.

**3점 배선(이원화 회피 — 3점 동일 SSOT):**
- enqueue `zone_scenario.py:307/633` : `is_negative_ev` → `is_deep_negative_ev`. 얕은 -EV 시나리오 통과(deep 만 `_blk("rr_poor")`).
- fire `thesis_builder.py:246` : `is_negative_ev` → `is_deep_negative_ev`. 얕은 -EV thesis 유효(deep 만 `disq eqs_poor`). **사이징은 seq 단일 지점** → fire 는 grade 강등 없이 통과(이중감점 회피).
- seq `seq_quality.py:502` graded: deep → SKIP(0.0, hard) / 얕은 -EV → `ENTER_LIMIT_CONSERVATIVE(ev_soft_size_mult())` 개방. **단 timing 열화(Expired+not-Intact)는 SKIP 유지**(타이밍 garbage 는 사이즈로 못 고침). EV≥0 → 기존 age 매트릭스.

**SEQ SKIP soft(`executor.py:1798~`, fee_edge 단일경로 복제):** SKIP/QUEUE 소비부를 CRYPTO_GATE_MODE-legacy 게이트(=전량 hard)에서 **단일 soft 경로**로:
- **QUEUE_PULLBACK**(positive-EV·timing-late) → **열되 작게**(`ev_soft_size_mult`). thin_chase(추격)만 shadow(추격 금지).
- **SKIP**(momentum-broken=역방향 / deep-EV / Expired+not-Intact) → **hard 유지**(자리 틀림·garbage·타이밍 death). shadow-worthy 는 shadow 기록.
- pullback_queue 는 observe-only(진입 무변경) → 즉시 소액개방과 이중진입 없음.

**안전 불변식(불가침):** kill_switch·leverage cap·duplicate·역방향(momentum broken)·deep -EV floor·실거래 차단. size_mult 는 executor:2265 `reduce_min` min-슬롯 합류(기존 완비).

**검증:** test_seq_ev_parity(graded 계약으로 갱신)·test_entry_quality_score(deep floor)·test_seq_quality·test_executor_entry_pipeline·test_gate_policy + 2-lens(safety-auditor+quant-reviewer, review_priority=gate_policy+position_sizing).

### 8.1 Kelly-governance 판정 + 2-lens 반영 (2026-07-15)

**§7-8④ 실측 probe 로 자가 포착 (두 검수자도 놓침):** 라이브 사이징은 default Kelly-ON 이고
`executor.py:2353 _kelly_pct = min(max(base×kelly_fraction_from_rr(rr,p̂), 0.0), cap)`. Kelly f=EV/rr
이라 **얕은 −EV(RR<1→EV<0)는 kelly_fraction 음수 → max(·,0)=0 → kelly_bounded=0 → size_mult=0 →
_position_size 0 qty → 실개방 안 됨.** 즉 "얕은 −EV 를 seq 서 ENTER 로 개방"은 default 에서 no-op
(실측: kelly_fraction_from_rr(0.8,0.505)=−0.114·(0.9,0.505)=−0.045·(1.1,0.40)=−0.145 전부 음수).

**대표님 판정(2026-07-15) = Kelly-governed 수용:** Kelly 가 −EV 를 0 으로 거부하는 게 "사이즈로 차별"의
정답. → **최종 설계:**
- **seq step-3b(얕은 −EV → 가짜 ENTER) 제거** — Kelly 가 죽일 ENTER 를 라벨하지 않는다. 얕은 −EV 는
  age 매트릭스로 흘러 QUEUE/ENTER 라벨 + **Kelly 가 최종 사이즈 지배**(−EV→0 자연 미개방).
- **deep-floor 유지**(enqueue/fire/seq step-3a·is_deep_negative_ev) = 중복 하드게이트 제거·Kelly=−EV SSOT.
- **SEQ QUEUE positive-EV(RR≥1,EV≥0) soft-open 유지** = Kelly>0 라 실제 소액 개방(진짜 빈도 개선).
- 순효과: **positive-EV marginal(QUEUE)만 실개방 확대**, −EV 는 Kelly 가 계속 0(deep 은 게이트 hard).

**2-lens findings 처분 (S0=0·S1=0):**
- **A1(백테 이원화) = 해소.** 라이브도 얕은 −EV 실개방 안 함(Kelly=0) → backtest is_negative_ev 제외와
  순 진입 population 동치(게이트 vs Kelly, 위치만 다름). simulator.py 주석 2곳 정직화(거짓 "SSOT" 문구 제거).
- **A2(QUEUE 전면개방 Stale-RVOL 우회) = 문서 lock.** positive-EV Stale/Expired+Intact QUEUE 가
  momentum 요건 없이 Kelly-size 개방 — 의도(빈도↑·데이터, 소액·Kelly-사이즈·risk-gate 하류). forward
  paper reconstruct net-R 로 측정. (−EV Stale 은 Kelly 가 0.)
- **A3(학습 k 정상화 시 오염) = 등재.** 현 k=5000 감쇠로 무해하나 문헌값(70/150) 복귀 작업 시 QUEUE
  soft-open 코호트 net-R 재검 필요(win_prior count-based, size-미가중). [[project_alpha_factory_cycle1]] 체크리스트.
- **U1(임시 prior 0.505 서 shallow=RR<1) = Kelly 로 무해화.** RR<1 은 Kelly 0 사이징이라 실개방 없음.
- **S3(classify_seq 고아) = superseded 문서화**(gate_policy docstring, test_gate_policy 만 참조).

**검증:** targeted 8-suite PASS + 전체 6764 pass(1 fail=기존 add-on 표시, 무관). 실측 = kelly_fraction_from_rr
음수 확정·decide_entry_mode 라우팅(deep→SKIP·shallow→QUEUE)·backtest population 동치.
