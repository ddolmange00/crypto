# CRYPTO_PROJECT — 시스템 운영 맵 (팩트 기반, 2026-06-29)

> **이 파일 = "봇이 실제로 어떻게 작동하나"를 한눈에 보는 라이브 운영맵.** 각 단계: 입력→사고과정(결정로직)→
> 출력→`file:line`→⚠️현재 미흡/부족 알고리즘. 대표님이 보며 어디 보완할지 찾는 용도.
> 작성=실코드 직접 검증(0-A, 추측 금지). 코드 바뀌면 이 파일 갱신.
> ⚠️ **stale 문서 대체**: `docs/architecture/SYSTEM_ARCHITECTURE.md`(옛 engine/scanner·signal 경로·scenario 0언급)·
> `ARCHITECTURE_MAP_2026-06-17.md`(폴더 reorg 완료분)는 superseded → 이 파일이 운영맵 SSOT.
> 컴포넌트 spine = `pipeline/board/PHASE_STATUS.md` · 엔진별 계획 = `flow/<layer>/<pkg>/plan.md`.

---

## 0. 런타임 골격 (bot.py — 스레드 6개 병렬)

`bot.py:322 main()` 이 데몬 스레드를 띄운다(`bot_app/loops.py`):

| 스레드 | 주기 | 역할 | 핵심 함수 |
|---|---|---|---|
| **scan** | `scan_interval`(기본 30s) | 진입 탐색 1사이클 | `_scan_loop`(loops:843) → `_run_scan_once_impl`(scan.py:73) |
| **monitor** | 30s | 보유 포지션 관리 | `_monitor_loop`(loops:1001) → `PositionMonitor.check_and_act`(position_monitor:241) |
| **safety** | exchange 60s/stable 300s | 거래소 사고·depeg → kill_switch | `_safety_monitor_loop`(loops:1472) |
| **rollup** | 일 1회(KST gate) | 학습 데이터 집계+prune | `run_daily_rollup`(loops:837) |
| dashboard | 주기 | crypto_dashboard.json export | `_maybe_export_crypto_dashboard` |
| prune | 60s | freq-kill prune | — |

> **실거래 차단 불변**: broker=testnet(demo-fapi)/paper 만. mainnet 주문 경로 `RuntimeError`. 잔액 0.

---

## 1. 단일경로 한눈 (주문은 이 경로로만)

```
[Observe]  market data → MarketSnapshot → analysis(bias·regime·SR zone·MTF)
   │  (snapshot + context dict)
[Decide-signal]  18+ 엔진 → 후보(analysis_score) ─(엔진내부 directional veto)
   │
[Decide-enqueue]  build_entry_decision(conviction·evidence tilt) → maybe_enqueue_scenario
   │              → build_zone_scenario(enter1/enter2/SL/tp 좌표·born_pct·room·RR 게이트) → 큐
   │
[Watcher]  scenario_queue: 가격이 enter1 좌표 도달 감시 → fire
   │
[Decide-fire]  pipeline precheck → thesis_builder(D2 RR·D3 regime soft·무효화) → classify_grade(단일 score관문)
   │
[RiskGate]  risk_engine.evaluate_order (kill·심볼·daily_loss·corr·heat·concurrent·cap·청산버퍼·leverage)
   │
[Execution]  executor → 사이징(combined_mult 8-factor) → broker(testnet/paper) 발주
   │
[Manage]  position_monitor: TP/SL·thesis 무효화 청산(S4)·구조SL(S5)·trail·partial   ← monitor loop(30s)
   │
[Learn]  trade_logger → reconstruct → attribution·weapon_weights·data_rollup
```
**우회/병렬 주문경로 없음** — main(REST scan)·fastpath(WS scalp) 둘 다 `maybe_enqueue_scenario→watcher→fire→
executor→risk_engine.evaluate_order` 단일 수렴(검증됨). 전략=의견생산자(StrategyOpinion)지 주문엔진 아님.

---

## 2. 단계별 상세 (입력→사고과정→출력→file:line→⚠️갭)

### ① Observe — 시장관측
- **입력**: Binance 공개 GET(candles 15m/1h/4h/1d·mark·funding·OI·LSR)·yfinance(NDX/SPX/VIX/DXY/10Y)·뉴스.
- **사고과정**: `market_data.LiveMarketDataClient` 가 `MarketSnapshot` 조립 → `engine/observe/analysis`(daily_bias=
  LONG/SHORT/NEUTRAL/STAND_DOWN verdict·session_risk·market_state_score·**SR zone**(sr_levels/zone_score = 진입좌표
  의 구조 원천)·MTF 정렬) + `engine/observe/regime`(regime_classifier = trend×vol×funding×OI→레짐 verdict, 재계산
  아닌 합성).
- **출력**: MarketSnapshot + context(175+ 피처 = entry_decisions 에 기록되는 그 context).
- **⚠️ 갭**: (a) 방향은 **setup 주도**(지지=롱/저항=숏)로 확정됐으나 regime 은 soft prior(방향 veto 아님). (b)
  market_state_score conviction AUC≈0.49(무변별, [[project_conviction_uninformative]]) — 증거 *품질*이 근본
  과제. (c) SR zone IC/AUC 가중·등급 단조성 = Stage-2(봇 ON 데이터). (d) orderbook-wall·Deribit GEX 등 직교
  family = WS/외부소스 인프라 미착수.

### ② Decide-signal — 후보 생성
- **입력**: MarketSnapshot.
- **사고과정**: `engine/decide/signal` 18+ 엔진 각자 발화 조건 → 후보(`analysis_score` 부여). `scan.py:698-700`
  에서 **weapon_weights 학습가중 적용**(apply_learned_weights_to_candidates). 엔진 내부에 directional veto 잔존
  (`direction_block`·`trend_pullback`의 conjunctive return None).
- **출력**: 후보 리스트(chosen + bases).
- **✅ 갭 해소(2026-06-29 P1a, 2026-07-02 실증)**: (구) analysis_score 0~35 vs cutoff 64 스케일 미스매치로
  "수학적 100% 차단" 진단 → P1a(grade.py 전 등급 allow_entry + C=scout 0.25×)로 차단 해제. 실측: 6일간 42 fill,
  7/2 하루 24건 체결(냉정진단 세션). 잔여 과제 = 스케일 정합 자체(엔진 score 정규화)는 P2 상수 근거화에서.

### ③ Decide-enqueue — 진입결정→시나리오 좌표
- **입력**: chosen 후보 + snapshot.
- **사고과정**: `engine_profile.build_entry_decision`(:1316) — conviction(bases 종합)·evidence tilt(±5, ④-D′)·
  `analysis_score` carry → `maybe_enqueue_scenario`(pipeline:631) → `zone_scenario.build_zone_scenario`(:58→
  `_build_meanreversion`:151): SR zone 에서 **enter1(첫 접점)·enter2(더 깊은 평단)·structural_sl(zone 너머)·
  tp(반대 zone)** 좌표 산출. 불변식 `enter1>enter2>SL`. 게이트: born_pct(되돌아옴 진입 강제=끝물 FOMO 차단)·
  room_sufficient(:323)·RR≥1(:330). 통과 시 `scenario_queue.enqueue_scenario`.
- **출력**: ZoneScenario(좌표+carry) → 큐. **이 좌표가 fire 권위**(signal SL 은 carry 에 키조차 없음).
- **⚠️ 갭**: (a) born_pct/room/RR 통과해야만 enqueue(funnel: 18 pass/36 block) — 좌표 무공간 셋업 다수 차단.
  (b) blended-avg RR 게이트(분할진입 평단 RR) = 설계만, 미구현. (c) 분할진입(enter2) 실발주 dormant(LADDER_EXECUTE=0).

### ④ Watcher → Fire — 큐→점화
- **입력**: 큐의 ZoneScenario + 라이브 mark.
- **사고과정**: `scenario_queue` watcher 가 가격이 enter1 좌표 도달 감시(끝물 추격 X, 되돌아옴 대기) →
  `pipeline` fire precheck → `thesis_builder`(D2 order-RR·D3 regime soft enforce·G2 reversal 면제·무효화 체크) →
  `grade.classify_grade`(:37, **score-ensemble 단일관문**: directional/quality veto 가 score_penalty 로 합류,
  곱붕괴 해소) — `gate_score` vs `q_cutoff`(=tier_policy.entry_score_min) 비교.
- **출력**: fire signal(좌표 frozen) → executor. 또는 blocked(reason).
- **✅ 갭 해소(2026-06-29 P1a, 2026-07-02 실증)**: (구) gate_score↔q_cutoff 스케일 미스매치 100% 차단 →
  P1a 등급차단 폐기로 해제(fill 실증 동일). 현 fire 차단 상위(실측 저널): SEQ live RR 83·duplicate 54·
  setup_quality 49 — "0-fill"이 아니라 selectivity 단계. 스케일 정합은 P2 상수 근거화 과제.

### ⑤ RiskGate — 파산방지 게이트
- **입력**: OrderRequest + RiskContext(equity·open_positions·mark·daily_pnl).
- **사고과정**: `risk_engine.evaluate_order`(:211) reasons *누적*(early-return 아님) → kill_switch(:217)·심볼제한·
  daily_loss −3%·correlation(ρ≥0.8 동방향)·portfolio_heat(:366 Σrisk/equity)·concurrent cap·per-trade risk cap·
  liquidation_buffer·leverage cap. `allowed=not reasons`(:451). **#3 funnel 계측 부착**(어느 게이트가 fill-block).
- **출력**: RiskDecision(allowed·reasons). 통과만 발주.
- **⚠️ 갭**: 현재 risk_gate 도달 0건(상류서 다 막힘 — funnel 실증). heat 가 add(물타기) 시 projected-total 아닌
  current 기준(숨은레버리지 후보). corr-adjusted heat·SEQ 축 미배선.

### ⑥ Execution — 사이징·발주
- **입력**: 허용된 fire signal.
- **사고과정**: `executor._execute_signal_locked` → 게이트 트리오(over_ext·fee_edge·low_vol)·setup_quality
  (`_apply_setup_quality_gate`:1304, cond_sat×100)·`classify_grade`(:366) → **사이징** `_compute_combined_mult`
  (:1982, **8-factor 곱**: ev·seq·**kelly**(Half Kelly)·damper·**grade**(A+1.2/A1.0/B0.75/**C0=차단**)·lves·
  confluence·vol_target) → qty → duplicate_guard(:1474) → broker(binance_virtual/paper, mainnet raise).
- **출력**: 체결 → Position. trade_logger 기록.
- **⚠️ 갭 (★)**: grade_sizing **이진(C=0 차단)·3-tier 이산** — 연속 차등 아님. conviction sizing 미포함(AUC0.49).
  maker 진입(fee drag↓) dormant(MAKER_ENTRY=0). = 대표님 "등급 차등 진입" 비전 미구현(graded-entry §a).

### ⑦ Manage — 포지션 생애주기 (monitor loop 30s)
- **입력**: 보유 Position + 라이브 mark/snapshot.
- **사고과정**: `PositionMonitor.check_and_act`(:241) — TP/SL 관리·dynamic_tp 재앵커·trail·partial_exit·**thesis
  무효화 청산(S4**:507, `invalidated_by_scenario`=구조 종가이탈/MSS flip→reduce_only 전량, 종가확인 필수)·
  **구조 SL backstop(S5**:537, no-retreat). LLM 관리=`action_executor`(TIGHTEN/TRAIL/PARTIAL/FULL).
- **출력**: 관리 액션(청산·SL조정·부분익절) → broker(reduce_only).
- **⚠️ 갭 (★ 대표님 비전 핵심)**: **scale-in(물타기)·pyramiding dormant**(ADDON=0, "paper 검증후켜기"로 떠돎)·
  **HEDGE_SMALL** LLM-gated·dormant. exit_vol 적응 3종 dormant(데이터반증). = "관리로 수익전환" 알파엔진 미가동.
  설계는 완료(graded-entry §b/§c/§6.5 결정트리), 구현 대기.

### ⑧ Learn — 학습 폐회로
- **입력**: trade_log/journal·entry_decisions·response_log.
- **사고과정**: `trade_logger`→`reconstruct_positions`(net-R SSOT)→`attribution`(엔진귀속)·`weapon_weights`
  (candidate 가중, ②서 실적용)·`data_rollup`(일일 집계+prune, 14d). entry_decisions=IC 분석 먹이(슬림 코덱).
- **출력**: weapon weights(라이브 적용)·rollup·attribution.
- **⚠️ 갭**: 폐회로 대부분 **사실상 Kelly sizing + weapon_weights 만 작동**. engine_params·conviction sizing·
  self_evolution 가중 = no-op/observe. 성능 데이터(IC/AUC/net-R cohort) 축적=봇 ON 후 Stage-2.

---

## 3. ⭐ 현재 시스템 핵심 미흡/부족 (대표님 review용 종합)

| # | 영역 | 미흡/부족 (팩트) | 해결 트랙 |
|---|---|---|---|
| **G1** | ②④⑥ score↔cutoff | ✅ **P1a 구현완료(`bafed42`, 2026-06-29)**: grade-C 하드차단→scout 진입(allow_entry=True·size 0.25), loops WS/fastpath 정합, safety REFUTE S0/S1=0. ⚠️봇 재시작 적용. 후속 P1b=게이트 입력 side-neutral 전환. ─ (근본 해부)： 진입 채점 base=`confluence.analyze_snapshot`(:216 `50+MTF×12+bias×0.35`, :279 롱기준)=**방향-편향**. 강세정렬~80/역추세 셋업~3붕괴 → 6~34. **절대 cutoff 64를 방향점수에 걸면=de-facto directional veto(도리#1 위반 매립)** + 엔진별 스케일 불일치(confluence 50+/tier1 65~70/역추세 3~34). | §a 정밀화: **side-neutral 셋업품질로 게이트**(cond_sat 이미 존재)·**분위수 등급(절대 cutoff 폐기)**·confluence 방향점수=soft tilt 강등. P1 |
| **G2** | ⑥ 사이징 | (2026-06-29 해부) grade_sizing 3-tier 이산(A+1.2/A1.0/B0.75); **C는 sizing 도달 전 classify_grade 게이트(allow_entry=False)서 차단**(C=0=게이트차단). 사이징이 **방향-편향 grade(G1)에 종속**→역추세 좋은자리=C=사이즈0. conviction=combined_mult 8-factor에 **부재**(무변별 G5). | §a: side-neutral 품질등급 **연속**+scout(C 소액진입)+confidence_frac+shrinkage. **conviction sizing은 G5 해소 전 OFF 유지**(노이즈 사이징 금지). |
| **G3** | ⑦ 관리 알파 | (2026-06-29 해부) **pyramiding(불타기=수익측 anti-martingale, R트리거)은 live-path 완전배선**(scan:1069+monitor:1263), `is_addon_enabled` 플래그만 OFF=켜기준비됨(저위험). **물타기(손실측 scale-in)는 미구현**=evaluate_addon에 손실측 분기 없음(동방향 재발화+수익시만). HEDGE_SMALL=action_executor LLM 배선, 결정적 트리거 없음. | §b 손실측 scale-in **신규 분기**(테제생존+enter2+Σrisk캡)·§c hedge 결정트리거. 불타기는 P3서 플래그+규율확인. |
| **G4** | ③ enqueue | (2026-06-29 해부) ladder 실발주=executor:744 배선됨·LADDER_EXECUTE=0 off. blended-RR=entry/__init__.py:17 **계산되나 라이브 미소비**(fire 자체 plan 재부착)=반쯤 떠돎. 현 enqueue RR=**단일 enter1 RR≥1.0**, 주석 "큐 RR 0.17~0.96 전부 컷=진입0 지속". | §b: **2-leg 평단 디폴트+blended-RR로 좋은기하 셋업 구제**(enter1 RR<1이 enter2 평단으로 RR≥1 회복) — *빡센 게이트 아님*. ladder 플래그 통합. P2 |
| **G5** | ① 증거품질 | (2026-06-29 해부) **인프라 구축됨**(conviction 측정/게이팅 디커플 `_MEASUREMENT_PROFILES`+real key_conditions, `analyze_zone_score` component IC+다중공선성 도구) **but 데이터 차단**: conviction AUC 재측정·SR IC 둘 다 닫힌-거래 cohort 필요→fill 필요→**G1 종속**. | **G5 = G1 하류**: G1(fill)→cohort 축적→AUC/IC 측정→재가중. 그 전 conviction sizing OFF(G2)·SR 등가중 prior. Stage-2 |
| **G6** | ⑧ 학습 | (2026-06-29 해부) **라이브 폐회로**: self_evolution(evolve_weight_floor/ceil/shrinkage)→weapon_weights→candidate(scan:698)+Kelly(net-R)+data_rollup. **죽은 no-op**: `engine_params`(load_engine_params 소비처 grep 0=로드만, 미사용 store)·conviction sizing(off, G2/G5). 라이브 폐회로도 **데이터 기아(0-fill=G1 종속)**. | engine_params=삭제 or 배선 결정(no dormant limbo 도리). 나머지=G1 후 cohort 로 efficacy 측정(Stage-2). |
| **G7** | ① 공급원 | (2026-06-29 해부 — **맵 초안보다 많이 구축됨, 정직 교정**) WS fast-path=`fast_path_runner` **default ON 라이브**(scenario 라우팅). `orderbook.py`·`deribit_skew_client`·`taker_flow_client` 존재. zone_score deriv-liq(R-4)+vnode-hvn(R-4b) family 배선됨. **실제 잔여**: orderbook-wall→zone family 편입·Deribit GEX(skew는 있음)·이들 IC가중(G5 종속). | 큰 인프라 갭 아님. orderbook-wall family·GEX=소규모 추가, IC가중=Stage-2(G5 후). |

### ⭐ G1~G7 루프 종합 (2026-06-29 심층해부 후 — 의존성 구조·임계경로)
```
G1(0-fill: 방향편향 점수+절대cutoff=directional veto)  ← ★루트 블로커
 ├─ G2(사이징): G1의 grade에 종속(역추세=C=사이즈0). G1 고치면 동반.
 ├─ G4(enqueue RR): blended-평단으로 좋은기하 구제 = G1 보완(독립 구현가능).
 ├─ G3(관리알파): 불타기=배선완료·플래그off / 물타기=§b 신규(독립).
 └─ G5(증거품질)·G6(학습 efficacy): **G1 하류** — fill 없으면 cohort 없어 측정불가.
G7(공급원): 대부분 이미 구축(WS라이브·clients·family). 잔여 소규모+G5 종속.
```
- **임계경로 = G1 먼저**(fill 복원) → cohort 생김 → G5/G6 측정·재가중 가능. G1 없이는 G5/G6/Stage-2 전부 무의미.
- G1 의 *진짜* 근본 = **점수가 방향-편향**(setup-quality 아님) + **절대 cutoff = directional veto**(도리#1 위반 매립).
  단순 "스케일 64 낮추기"가 아니라 **side-neutral 셋업품질 + 분위수 등급 + 방향점수 soft 강등**이 정답.
- 떠돌이 dormant 정직: 불타기(pyramiding)·ladder·WS=배선완료·플래그/규율만, 물타기·hedge 결정트리거·orderbook
  family·GEX=실제 신규. engine_params=죽은 store(삭제/배선 결정).

> G1~G4 = Stage-1 이론완성(설계 완료, 구현 대기). G5~G7 = Stage-2(봇 ON 데이터) 또는 인프라.
> 떠돌이 dormant(ADDON·LADDER·MAKER 등)는 그냥 켜기 아닌 §규율과 통합 시 졸업(각 엔진 plan.md `⬆️ 업그레이드 계획`).

## 4. 안전 불변식 (코드 가드 — 이것만 불가침)
mainnet 주문 영구차단(raise) · kill_switch should_block 우회금지 · 심볼제한 · 주문 단일경로 · 진입 SL필수+
방향검증 · per-trade/daily/leverage/청산버퍼 cap · duplicate_guard. (상세 PHASE_STATUS §불변제약.)

## 5. 갱신 규칙
코드 변경 시 해당 단계 file:line·사고과정·갭 갱신. 새 갭 발견 시 §3 표에 추가. 엔진별 상세는 `flow/<layer>/<pkg>/plan.md`.
