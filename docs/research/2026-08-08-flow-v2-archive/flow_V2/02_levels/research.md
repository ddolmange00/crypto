---
type: research
status: done
updated: 2026-07-11
component: 02_levels
campaign: trade-rebuild Wave 1
tracks: [internal-terrain(opus researcher), external-gaps(opus investigate)]
---

# 02_levels 리서치 — trade/levels 재구축 (Wave 1)

> 이중트랙(내부 지형 + 외부 갭 보강, opus 병렬) 산출 + lead(Fable) 교차검증. 기준서 = `whitepaper/02_levels.md`.
> 외부 트랙은 백서 §2-2 기조사분(Osler·Park-Irwin·DBSCAN·VP·청산 vendor한계·ICT·Fib·ATR스톱)을 전제로 갭 4개만 신규 조사.

## 0. Lead 교차검증 — load-bearing 판정 (실코드 probe 확정)

| # | 주장 | 판정 | 근거 |
|---|---|---|---|
| H-1 | **tp_policy의 라이브 소비자 없음** — grade×style TP1 차등·Donchian 트레일은 **백테에만 존재**. position_monitor는 `settings.scalp/swing_tp1_qty_pct` 직접 사용 | **CONFIRMED** (백서 02 §1.7 "position_monitor(라이브 관리)" 소비 서술은 **반증**) | `resolve_tp_policy` 호출 = `simulator.py:1099` 유일(import `:47-52`, trail `:1518-1519`). `position_monitor.py:1187-1294` 주석이 "TP1 partial SSOT(scalp/swing_tp1_qty_pct) 재사용" 명시 |
| H-5 | zone_score `_RECENCY_TAU_BARS["2h"]` = dead entry | CONFIRMED | `zone_score.py:67`에 "2h":70.0 존재, `sr_levels._TF_ATTR`에 2h TF 부재 |
| H-7 | TP2 좌표(`tp+0.5×(tp−mark)`)가 좌표 SSOT(zone_scenario) 밖 `scenario_fire.py`에 분산 | CONFIRMED | `scenario_fire.py:26,97,101` `_TP2_EXTENSION=0.5` |

**함의:** H-1은 P-3(SL 이원성)의 **TP측 대응물** — 백테-라이브 발산의 실재 증거. Wave 3(manage)에서 라이브 배선 판정 필요. H-7은 Wave 2(scenario) 이관. 백서 02 §1.7의 해당 문장은 plan.md에서 정정 기록.

| H-9 | **(S4 구현 중 반증, 2026-07-11)** A-5·H-8의 "zone_score 라이브 소비자 0" 판정은 **부분 오류** — `zstr_sup_strength`/`zstr_res_strength` 2필드는 `apply_evidence_tilt`(entry_evidence.py:97, env 기본 ON)가 소비해 `analysis_score` ±5 tilt = **order-path load-bearing**(fire/grade 반영). 백서 02 P-2("observe-only")도 백서 03 §1.3 ④-D′(tilt 입력에 zstr 명시)와 모순 | **CONFIRMED** (S4 coder STOP 발견, lead 채택) | engine_profile.py:718-719 emit → :1398 tilt 호출 → entry_evidence.py:97 read → :1421 analysis_score. pin = tests/test_entry_evidence.py. 나머지 42필드(zf_* 전부+비-strength zstr_*)는 진짜 record-only(codec 직렬화만) |

---

## Track A — 내부 지형 전수 지도 (opus researcher, file:line 실측)

### 스코프 노트
- `wilder_atr`는 `indicators.py`가 아니라 **`engine/observe/analysis/technical.py:151`**에 있다. `indicators.py`에는 `find_swing_highs/lows`(`:418`,`:437`)만. 이주 시 `technical.py`도 primitive 소스에 포함(백서 02 Part 1 표의 "indicators.py … wilder_atr" 묶음은 부정확).
- 백서 02 Part 1 file:line 시드는 대부분 실코드 일치(검증됨). 불일치는 §H에.

### A-1. sr_levels.py (SSOT 심장, 484줄)
- **입력**: `build_tf_levels(candles, tf, mark)`(`:271`, 가드 len<15·mark≤0·atr≤0→None) · `build_sr_map(snapshot, tfs=None)`(`:325`) · selector 3종(`:339/:381/:445`) · `mtf_confluence_mult`(`:413`). fee는 `resolve_taker_fee_rate()` 런타임 import(`:86`).
- **알고리즘**: raw = `_raw_swing_levels`(프랙탈 scale{2,3,5}, prominence=(극값−base)/atr, base=±10봉 반대극값 `:151-173`) + `_raw_aux_levels`(vpvr POC/VAH/VAL·fib 골든포켓·1d/1w key+round `:176-220`) → `_cluster` **이중조건 병합**(gap≤merge_tol ∧ 누적폭≤max_width `:259`; merge_tol=min(0.5×ATR, 0.004×mark), max_width=1.0×ATR) → `_measure_touch`(band±0.25×ATR `:223`) → role(`:298`) → **center 단일 라우팅**(`:315`) → squeeze-reject(gap≤`_squeeze_tol`=2.0×2×taker_fee×mark≈0.16% `:73-87,:374-377`). mtf 승수=min(1.6, 1+0.15×n)(`:436`).
- **소비처**: zone_scenario`:23`(최대) · engine_profile`:645,651,682,710,843` · zone_score`:31` · btc_multitf_state`:175` · scripts 3종.
- **상수**: `CRYPTO_SR_SQUEEZE_FEE_K`(2.0) · `_SWING_SCALES`(2,3,5) · `_TOL_ATR_MULT`(0.5) · `_TOL_PCT`(0.004) · `_MAX_BAND_WIDTH_ATR`(1.0) · `_AUX_DIST_CAP_PCT`(0.15) · `_PROM_WINDOW`(10) · `_TOUCH_TOL_ATR_MULT`(0.25) · `_ATR_PERIOD`(14) · `_MTF_TOL_ATR`(0.5) · `_MTF_MULT_PER_TF`(0.15) · `_MTF_MULT_CAP`(1.6) · `_SIG_REACH_ATR_MULT`(8.0).
- **⭐보존 불변식**: ①center 단일 라우팅(`:315` — straddle 이중계상 폐기 P0b, 유실=진입좌표 마비) ②`_cluster` 이중조건(`:259` — chain-merge megaband 차단) ③squeeze fee_floor(`:73-87` — 구 0.4% 고정이 scalp 100% 사멸; atr_floor는 의도적 제거 `:80`) ④`select_style_sr` 비교차 선택(sup `hi<mark`·res `lo>mark` `:368` — 유실=gap<0 교차 squeeze 오폭) ⑤`GradedZone.density` property(`:107` duck-type 별칭, 제거=silent 0 degrade) ⑥fib golden_pocket **property 접근**(`:200` — 구판 함수호출 TypeError→except:pass 삼킴 결함의 1-e 봉합) ⑦aux `except:pass` 3곳(`:189,:203,:218` — 한 소스 실패가 map 전체 안 깨는 fail-open) ⑧전 구조 frozen dataclass.
- **테스트**: `tests/test_sr_levels.py`(dedicated).

### A-2. key_levels.py (194줄)
- **입력**: `analyze_key_levels(current_price, candles_1d, candles_1h=None, proximity_pct=0.005)`(`:57`).
- **알고리즘**: PDH/PDL(str 4)·PWH/PWL(어제 종료 7봉 `[-8:-1]`, str 5)·1h 스윙(`_detect_swings` 2,2,**strict=False**, str 2)·라운드(step=자릿수 기반 clamp≥100, ±3, str 2)·±10% 필터. `confluence_bonus`(지지+8/저항−8/라운드+3).
- **소비처**: sr_levels`:208`(1d/1w, strength 무시) · **support_resistance_gate`:29,:200`(strength≥4 게이트 — load-bearing!)** · support_dip_long_signal`:27,:222` · render_trade_charts.
- **⭐보존**: strict=False(관대 tie — sr/fib와 다름) · PWH/PWL 슬라이스 off-by-one · **strength가 소비처마다 갈림**(sr_levels 무시 vs gate load-bearing — latent).
- **테스트**: swing SSOT·gate·dip 테스트 존재하나 **`analyze_key_levels` 전체 산출 dedicated 테스트 부재**(갭).

### A-3. fibonacci.py (153줄)
- `detect_fib_levels(candles, 60, 3, 3, 0.5)`(`:77`, len<60→None). direction=최근 스윙 종류. `_build_levels`(up=HH−범위×r / down=LL+범위×r). `golden_pocket_low/high`=**property**(`:47-52`). 상수: RETRACEMENT(0.236~0.786)·EXTENSION(1.272~2.618)·GOLDEN_POCKET(0.5,0.618).
- **소비처**: fibonacci_pullback_signal`:24,:63` · sr_levels`:193`(골든포켓만) · leg2_placement`:151-152`.
- **⭐보존**: property 접근 · levels dict key가 float(0.618) · `swing_high<=swing_low→None` 가드 · frozen.
- **테스트**: `tests/test_fibonacci.py`(8케이스).

### A-4. primitives — indicators.py + technical.py
- `find_swing_highs/lows(values, left=2, right=2, strict=True)`(`indicators.py:418/:437`) — strict `>` vs non-strict `>=`(평평한 극점 tie).
- `wilder_atr(candles, period=14)`(`technical.py:151`) — 첫 period SMA init → Wilder EMA; len<period 부분평균 fallback(`:171`, lookahead-free).
- **소비처**: find_swing = sr_levels(2,3,5-scale)·key_levels(2,2,F)·fibonacci(3,3) + 다이버전스/FVG 등 다수 엔진. wilder_atr = sr_levels`:276`·executor`:1903,:1940` + 다수 엔진.
- **⭐보존**: strict 파라미터가 소비처 3곳에서 다름 — 스윙 이원화 방지의 수렴점(1-a/1-b). 쪼개면 재이원화.
- **테스트 갭**: find_swing·wilder_atr를 이름으로 직접 검증하는 dedicated 테스트 미발견(최하위 SSOT인데 회귀 검출력 약함).

### A-5. zone_score.py (observe-only, 518줄)
- 6 feature 정규화(prominence 임계앵커·retest 역U peak3·family/5·recency exp(−age/τ)·width·volume log-ratio) → `strength = q_base×(1+s_conf)×mtf×(1+approach)`(`:461`; q_base=honest-cap 가중평균 `_BASE_PRIOR_WEIGHTS` 0.35/0.25/0.20/0.20; s_vol=touch⊕VP noisy-OR `:368`) → `grade_zones` 분위+절대floor(S/A/B/C, **offline validator 전용** `:479`).
- **라이브 소비자 = engine_profile`:511,:683-716` record-only emit(zf_*/zstr_* 44필드)뿐**. grade_zones/strength 실호출 = 스크립트만.
- **⭐보존**: None=결측(0 위장 금지, honest-cap full Σw `:429`) · `_norm_width` NaN→0.0(Codex S2 봉합 `:167`) · `_wt` 비음수(`:427`) · noisy-OR 이중카운트 차단 · floor-fail→C 우선(`:491`).
- **테스트**: `tests/test_zone_score.py`(~40케이스).

### A-6. exit_depth.py (observe-only, 84줄)
- `compute_tp_structure_fit(entry, sl, tp1, side, zone_map, tol=0.20)`(`:25`) — tp1_r vs room_fav_r 분류(beyond/at/short_of_structure). 광범위 None 가드(`:41-63`). enforce 금지 명시(`:16`).
- **라이브 소비자 = engine_profile`:926-927`뿐**. 테스트: `tests/test_exit_depth.py`.

### A-7. stop_floor.py (P1, 167줄)
- `apply_stop_floor(signal, atr=None)`(`:82`): floor_dist=pct×width_mult×entry(+ATR항 옵션), factor 재배율, SCALE_TP 시 RR 보존, `sl_basis`→"floor" 재스탬프.
- env: `CRYPTO_STOP_FLOOR_ENABLED`(1)·`_PCT`(0.0035)·`_ATR_MULT`(0.0)·`_SCALE_TP`(1).
- **소비처 = executor`:28,:793,:1906`뿐.**
- **⭐보존(전부 유실=회귀)**: ①**zone carve-out**(`:104-105` `sl_basis=="zone_scenario"→no-op` — 구조 SL을 노이즈 floor가 덮은 ADA 사례 봉합) ②widen-only(`:129`) ③style-aware(미상→scalp ×1.0 byte-identical) ④frozen replace fail-safe(`:161`) ⑤재스탬프 실패 except:pass(`:158`). ⚠️주석 `executor.py:1763` 참조 스테일(실제 `:1930`).
- **테스트**: `tests/test_stop_floor.py`(carve-out `:175,:248`) · `test_sl_basis_registry.py:200-221` · `test_path_gate_coverage_pin.py:32`.

### A-8. tp_policy.py (162줄)
- `resolve_tp_policy(grade, style)`(`:121`) 테이블 조회 — `_SCALP_POLICY`(A+ 50%+Donchian5+BE / A 50%+BE / B 100%) · `_SWING_POLICY`(A+ 30%+Donchian20 / A 50%+Donchian10 / B 100%). **day→swing 테이블**(`:130`, 조기절단 방지). Donchian ratchet(long=max(cur, min(lows[-n:]))).
- **소비처 = simulator(백테)만** — §0 H-1 확정. env 없음(테이블 하드코딩).
- **테스트**: `tests/test_tp_policy.py`.

### A-9. structural_stop.py (IMP-284, 189줄)
- `apply_structural_stop(signal, candles, atr)`(`:82`): `_swing_extreme`(n봉 극값 `:64`) ∓ atr×0.25×width_mult, widen-only 양방향(`:116-119,:131-134`), cap entry×0.03×width_mult(스케일≥0.5→0.49 `:125`). `compute_structural_trail_candidate`(`:160`) — 보유 중 구조 트레일, **동일 `_swing_extreme` SSOT**.
- env: `CRYPTO_STRUCTURAL_STOP_ENABLED`(1)·`_LOOKBACK`(10)·`_ATR_BUFFER`(0.25)·`_MAX_PCT`(0.03)·`_SCALE_TP`(1).
- **소비처**: executor`:1927-1943`(zone-entry skip — **carve-out은 호출측에 있음**, 모듈 내부 아님!) · pre_tp_profit_trail`:27,:93`.
- **⭐보존**: 호출측 carve-out(`executor.py:1930-1931`) · widen-only · `_swing_extreme` 진입/트레일 공용 SSOT(쪼개면 이원화) · scalp ×1.0 byte-identical · cap 0.5 폭주가드 · **executor 순서: structural(`:744`) → floor(`:793`) — 뒤집으면 회귀**.
- **테스트**: `tests/test_structural_stop.py` · `test_pre_tp_profit_trail.py` · `test_path_gate_coverage_pin.py:31`.

### A-10. sl_basis_registry.py (136줄)
- 순수 dict 라벨: `SL_BASIS_BY_ENGINE`(40+ 엔진 `:36-94`) · `resolve_sl_basis`(`:103`) · `executed_sl_basis`(persona→`persona_atr` `:113`) · `override_basis`(llm/floor `:127`). 비활성/미등록→`""`. env: `CRYPTO_SL_BASIS_ENABLED`(1).
- **소비처**: stop_floor`:154` · scan_helpers`:180,:209,:267` · engine_profile`:1357-1358`.
- **⭐보존**: last-writer 체인(native→persona→llm→floor→structural→zone_scenario) · **`"zone_scenario"` 문자열 = 전 carve-out 트리거 키**(stop_floor/structural_stop/regime_side_gate/support_resistance_gate 분기 — 변경 시 동시 회귀) · 엔진 SL 수식 변경 시 표 동시 갱신 규율.
- **테스트**: `tests/test_sl_basis_registry.py` · **`test_engine_roster.py:18,:46`(모든 live 엔진 basis 보유 강제 pin)**.

### A-11. zone_scenario.py (경로 B 최대 소비자, 506줄 — Wave 2 소속, 좌표 계약만 기록)
- `build_zone_scenario(...)`(`:58`): srmap(style TF)→ssr→ long: enter1=target.hi(**born_pct `enter1<mark`** `:238`)·enter2=cross-TF 깊은 지지.hi·`structural_sl=floor_zone.lo−0.25×ATR`(`:252`)·tp=enter1 위 최근접 overhead(`:259`). 게이트 순서: straddle(`:227`)→min_sl(`:308`, stop_floor pct 재사용)→room(`:339`)→−EV(`:369`, 2-leg blended).
- **⭐보존**: no-retreat(SL은 enter2 산출 **전** 고정) · born_pct(`:238,:265`) · min_sl carve-out 정합(zone은 stop_floor 우회하므로 여기서 sub-floor 거부) · tp=enter1 기준(mark 아님 — tp_room_blocked 진입0 치료) · `refresh_fire_coords`(`:407`) stale TP만 재앵커(frozen SL/R_unit 불변) · `_route_scenario_type` allowlist(미지→MR byte-identical).
- **소비처**: pipeline`:13,:162,:744` · simulator`:67,:1137` · executor`:998`(observe만) · engine_profile`:888,:1094`. ⚠️`config/strategies.py:109-118`는 엔진셋 **수동 사본**(drift 주의, `test_strategy_registry.py:23,30` pin).

### A-12. (g) 역방향 import 지도 — 이주 전환 대상
`main.py`·`bot.py`·`backtest.py` 직접 import 0(위임 구조). 라이브 파일 집계: **engine_profile.py(5모듈 소비 = 최대 허브)** · executor.py(3) · sr_levels.py(2) · simulator.py(2) · pipeline.py · scan_helpers.py · support_resistance_gate.py · support_dip_long_signal.py · fibonacci_pullback_signal.py · leg2_placement.py · btc_multitf_state.py · zone_score.py · pre_tp_profit_trail.py · stop_floor.py. 스크립트 4종(analyze_sr_quality·analyze_zone_strength_forward·diagnose_zone_supply·render_trade_charts).

### A-13. (h) 백서 진단 외 추가 발견
- **H-1** tp_policy 라이브 미배선(§0 확정 — grade×style TP 차등·Donchian 트레일이 백테 전용, 백테-라이브 발산).
- **H-2** 스테일 주석 참조: `stop_floor.py:101`→executor.py:1763(실제 :1930), `zone_scenario.py:304`→executor.py:528.
- **H-3** `fibonacci.py:5` docstring "4.236" — 실상수에 없음(코드가 진실).
- **H-4** `config/strategies.py:109-118` 엔진셋 수동 사본(SSOT 이원화, 이주 시 사본·pin 동시 갱신).
- **H-5** zone_score τ "2h" dead entry(§0 확정).
- **H-6** 테스트 갭: analyze_key_levels 전체·find_swing·wilder_atr dedicated 테스트 부재 + zone_score 라이브 소비자 0이라 회귀 미검출.
- **H-7** TP2 좌표가 scenario_fire에 분산(§0 확정 — 좌표 소유권, Wave 2 이관).
- **H-8** engine_profile `_zone_score_ctx` 매 진입결정 zf_*/zstr_* 44필드 emit = record-only CPU 부채 실재(P-2 보강; AUC 게이트 미실행 확인).

---

## Track B — 외부 자료조사 갭 4종 (opus investigate, 적대 교차검증)

### Cross-cutting 선행 경고 (Park-Irwin gate 강화)
- **Zapranis & Tsinaslanidis (2012)** *Applied Financial Economics* 22(19) — 규칙기반 수평 S/R, 20년 미국 주식 검정: **buy-and-hold 초과 실패**. peer-reviewed.
- **Yıldırım et al. (2019)** IEEE UBMYK — 진화최적화 S/R **선(사선)** 검출, 5 ETF 중 4개 buy-hold 미초과. peer-reviewed(conference, 약).
- 반대축: Osler(2000)·**Garzarelli et al. (2014)** *Scientific Reports* 4:4487 — S/R **memory 효과 자체는 실재**.
- **정직한 종합: 현상은 실재하나 비용 후 매매 edge로는 생존 못함** → 레벨=soft 품질점수(방향 veto 금지)·Park-Irwin 3관문(비용·OOS·랜덤레벨 대조) 정당성 강화.

### 주제 1 — 추세선(빗각) 자동 검출 → **T3 권고 (observe-only 신설)**
- **검출 방법론(코드화 명확, practitioner)**: ①exhaustive 피벗쌍 연결(pytrendline — min_points 3, 터치 tol, breakout 관통 폐기, score=(range/err)×2.5^touches, (slope,last_price) 2D dedup) ②**제약 하 slope 최적화**(neurotrader888 — polyfit seed → gradient descent, support는 전 가격 아래/resistance는 위 하드제약, loss=Σdiff²) ③RANSAC(윅 outlier 강건 — crypto 적합) ④진화연산/Hough(드묾). 공통: 스윙 피벗(기보유 `find_swing_highs/lows` 재사용 가능) → 후보선 → 필터 → forward projection. **log-scale fit이 practitioner 표준**(crypto 지수 구간).
- **증거**: 검출 알고리즘 = practitioner 성숙 / 유효성 임계("3터치") = **folklore(문헌 표준 부재)** / **예측력 = peer-reviewed 부재 + Yıldırım 부정**.
- **⚠️구조 주의**: 사선·동적 레벨이라 `GradedZone`(수평 밴드)에 직접 안 들어감 — fire 시점마다 y=slope·t+b 변동. **동적 오버레이 feature**(진입 시점 추세선 proximity를 ctx 주입)로 배선해야지 수평 family 억지 편입은 latent coupling(§3-J). 권고 = **관측 feature 신설 → Park-Irwin 통과 후에만 강도 가산**.
- 파라미터 prior: 전부 미검증 구현상수(load-bearing 금지, 랜덤레벨 대조로 자체 확정).

### 주제 2 — Anchored VWAP anchor 선정 → **T1 유지, 단 anchor 규칙 deterministic화 조건부**
- anchor 후보(실무 합의): 주요 스윙 극점 / 고거래량 이벤트 봉 / 이벤트(CPI·FOMC) / 세션·주·월 경계. 선정 원칙 "significant 사건에 anchor" = discretionary.
- **증거**: VWAP 자체 = 기관 실행 벤치마크(강한 first-principles, peer-reviewed execution 문헌). **anchor 선정·예측력 = practitioner 전용(peer-reviewed 부재)** — discretionary anchor는 사후선택 overfit 함정(ICT와 동형).
- **권고 근거 1줄**: "anchor 이후 보유자 평단"은 실재 메커니즘(T1)이나, anchor가 discretionary면 T3로 전락 — **규칙 고정**(룩백 내 최대 스윙극점 + 세션/주/월 경계 + 거래량 top-k 봉만 자동 anchor)해야 T1 자격 성립. 임계 prior 없음 → 내부 스윙 SSOT 재사용 + 자체 검증.

### 주제 3 — 청산 클러스터 공개데이터 근사 → **T2 권고 (score만, 단독 anchor 금지)**
- **계열 A(전방 투영, vendor 계보)**: `liq = P×(1∓1/L)`, L∈{5,10,25,50,100,125} 버킷 + OI 가중 + funding 방향편향 → price bucket binning. 한계: MMR·fee 무시(프로젝트 `CRYPTO_LIQ_GATE_MMR` 실측표가 이 갭의 정본), 실 leverage/마진모드 비공개 = 근본 추정, vendor 간 불일치.
- **계열 B(후방 실측)**: Binance 공개 WS `<symbol>@forceOrder`/`!forceOrder@arr` 실청산 프린트 binning(공개구현 존재). **⚠️핵심 한계: 심볼당 1000ms 최신 1건만 push(공식 문서) → 캐스케이드 시 체계적 undercount** — 정작 중요한 대량청산 구간을 못 잡음.
- 권고 근거 1줄: 기계적 강제주문이라 존재는 실재하나 공개 근사는 추정(A)이거나 undercount(B)+reflexive → 강도 가산만. **T1 round-number와 co-locate 시 보너스가 가장 방어가능**(Osler 메커니즘이 부분 재유도). 레버리지 버킷 가중 = 미지(균등 가정도 임의, load-bearing 금지).

### 주제 4 — 강도 스코어링 신규 동향 → **백서 결정 2(연속강도) 유지·강화, 단 과잉정교화 경고**
- eps 자동화(k-distance knee·Kneedle) = ML 표준이나, **현행 `merge_tol=min(0.5×ATR, 0.4%)`는 도메인 스케일 tol이라 DBSCAN 전역-eps 문제를 이미 회피** — 이식 불필요 판정.
- **DeepSupp(2025, arXiv:2507.01971, 비-peer-reviewed 단일출처)**: attention embedding+DBSCAN+median 레벨. **적대 발견: Overall 0.554±0.039 vs HMM 0.550±0.044(오차 중첩) — 단순 Local Minima가 Support Accuracy 0.603으로 딥러닝(0.483) 압도.** Fib 0.449 하위권(백서 Fib 부정 재확인).
- 실무(TradingView/MQL5) = touch×recency decay×volume 연속 스코어 표준화 — 이진 회귀 증거 부재.
- **처방**: 연속강도 유지하되 **최소 feature + Park-Irwin 대조군에 단순 baseline(Local-Minima급)과 랜덤레벨 둘 다 포함**(복잡 모델 우위 입증 책임). DeepSupp 파라미터(eps=0.1 등)는 embedding 공간 값 — raw 가격 이식 금지.

### 인용 (등급)
peer-reviewed: Zapranis&Tsinaslanidis 2012(tandfonline 10.1080/09603107.2012.663469) · Yıldırım 2019(ResearchGate #337423371) · Garzarelli 2014(SciRep 4:4487) · Tsinaslanidis 2023(Springer ICOAE crypto S/R) · Eugster 2023(EFM) · Osler 2000(FRBNY).
preprint(미검증): DeepSupp arXiv:2507.01971.
practitioner: neurotrader888/TrendLineAutomation · ednunezg/pytrendline · dysonance/Trendy · StockCharts/TrendSpider AVWAP · kneed/Kneedle · MQL5 density heatmap.
vendor: Binance forceOrder WS 문서(1000ms throttle) · vsching/liquidation-heatmap · aoki-h-jp/py-liquidation-map.

### 외부 트랙 종합 한 줄
갭 4종 중 **peer-reviewed 뒷받침은 0** — 추세선 T3(observe-only)·AVWAP T1(규칙 고정 조건부)·청산 T2(score-only)·연속스코어링 유지(단순 baseline 대조 의무). 파라미터 prior 전부 미검증 = Park-Irwin 3관문 전 load-bearing 금지. 신규 peer-reviewed 부정 결과 2건이 게이트 정당성을 오히려 강화.
