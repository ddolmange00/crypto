# flow/observe/analysis — 시장분석(①) + 지지/저항(③) 엔진 계획

> 코드 = `engine/observe/analysis/` · 계획 = 본 파일(2026-06-20 engine/→flow/ 중앙화). 인덱스 [flow/README](../README.md).
> 컴포넌트: ①시장분석(✅ A→A' 완료) · ③지지저항(🔵 활성 R-1~R-3) · 계층: Observe · 전역 phase: [[PHASE_STATUS]]
> 설계 SSOT: ① [[MARKET_ANALYSIS_OBSERVE_REDESIGN]] · ③ [[SR_OBSERVE_REDESIGN]](pipeline/improvements/).

## 1. 목적
시장 상태를 **여러 직교 정보원(추세·모멘텀·flow·포지셔닝·옵션·거시)에서 관측**해, 하류(Scenario/Thesis)가
소비할 **단일 시장상태 벡터(방향·강도·conviction) + 지지/저항 zone(강도·기하)**를 산출한다. 결함은 "무엇을
계산하나"가 아니라 "**어떻게 합치나**"였다(수동 가산상수·argmax·strength합 conviction → AUC≈0.49 무변별).

## 2. 구조 (모듈 맵)
| 모듈 | 역할 | 상태 |
|---|---|---|
| `confluence.py`(507줄) | 라이브 결합 점수 (수동 가산상수 — **A' 슬라이스 C 에서 6그룹 Score 로 교체 예정**) | 🔴 라이브(교체 대상) |
| `effective_breadth.py` | 상관-aware 결합 수학 (BR_eff·N_eff·shrunk_ic·conviction) — A' 척추 | 🟢 라이브(슬라이스 A) |
| `cross_engine_confluence.py` | 직교그룹 합의 등급 + √N_eff strength | 🟢 observe(슬라이스 A) |
| `zone_score.py` | S/R zone raw feature 정규화 + **ZoneStrength 가중합**(§4.1) | 🟢 observe(슬라이스 B) |
| `sr_levels.py` | TF-aware graded S/R zone (GradedZone 6 raw feature) | 🟢 라이브 |
| `zone_scenario.py` | zone → 진입 좌표(entry/SL/TP) | 🟢 라이브 |
| `approach_character.py` | 접근 성격(orderly/panic → hold/break) | 🟢 observe |
| `entry_quality.py` | expected_net_R(first-passage) | 🟢 observe |
| `btc_multitf_state.py`·`btc_dominance.py` | BTC 다중TF anchor (G6) | 🟢 G6 배선(슬라이스 E, 알트만·BTC 자기제외) |
| `regime입력`(→ engine/observe/regime) | 레짐 verdict (소프트 prior) | 🟡 observe |
| `cvd_imbalance·order_flow·orderbook·vwap·volume_profile·positioning` | G3 flow / G4 포지셔닝 신호 | 🟢 라이브(일부) |
| `indicators·technical·ma_alignment·multi_timeframe·vol_state·divergence·fibonacci·ichimoku·elliott·hurst` | 지표·G1/G2 | 🟢 라이브 |

## 3. 설계·업그레이드 계획 (A→A', 상세 = [[MARKET_ANALYSIS_OBSERVE_REDESIGN]])
raw 신호 계산은 유지, **결합 아키텍처 교체**: 정규화(winsor±3σ→z/rank) → 6 직교 소스 그룹 → 그룹내 denoise /
그룹간 등가중 → `|Score|·√BR_eff·shrunk_IC` conviction. WHERE = zone-strength(승법 anchor×가법 modifier) +
family-confluence `√N_eff`. 방향은 setup 소유(지지롱/저항숏), regime/MTF/BTC = 소프트 prior(veto 금지).
척추수학 = `BR_eff = N/(1+(N−1)ρ̄)`(Buckle 2004) — 4-패널 전부 수렴.

**빌드 순서**: A(✅)→B(✅)→C(✅)→D(✅ compute_conviction √BR_eff, learning_loop)→**E(다음): BTC anchor 배선·
ADX-Hurst trend-range·basis+funding%ile·liq forward map·WS spot-perp CVD/OFI/microprice + slice-C2(market_bias
component 분해)·slice-E IC(per-engine 측정 IC)**.

## 4. 목표
- conviction net-R 변별 AUC **>0.55**(현재 0.49) — D 완료 + forward cohort 후 검정.
- 결합이 상관 신호 이중카운트 제거(effective breadth) + 교차소스 합의 보상.
- zone-strength 단일 등급(S/A/B/C) = 절대floor + 분위 하이브리드.
- 각 슬라이스: 회귀0 + (codex_required 영역) Codex/deep-review S0/S1=0 + 문헌 prior 수치(0-A, IC-reweightable).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 토대 `effective_breadth.py`(BR_eff/N_eff/shrunk_ic/conviction) | 06-19 | 22 PASS, codex_optional(순수) | 2df1295 |
| 슬라이스 A: `cross_engine_confluence` 카운트→√N_eff | 06-19 | 회귀 PASS, observe | 2df1295 |
| 슬라이스 C: `market_state_score.py` 6직교그룹 Score(observe, 라이브 .score 불변) | 06-20 | 5397 PASS, Claude+Codex(S2×3 적발→보완) | a072804 |
| 슬라이스 D: `engine_profile.compute_conviction` strength합→\|Score\|·√BR_eff(learning_loop, D4 AUC0.49 치료) | 06-20 | 5400 PASS, 박사+Codex(S2×2 IC₀제거·safe-strength) | (커밋중) |
| 슬라이스 B: `zone_score` ZoneStrength 가중합(§4.1) | 06-19 | 108 PASS, Claude+**Codex 독립검수**(S2 적발→보완) | 808138c |
| **③ R-1**: ZoneStrength observe 배선(슬라이스 B 미배선 G1 해소) — engine_profile zf_ 블록서 동일 features 재사용→`zstr_sup_*`/`zstr_res_*` emit | 06-20 | 전체 PASS, 라이브검증(ETH zstr_=12 sane), Codex high S0/S1/S2=0(S3 doc) | 93eef32 |
| **③ R-2**: approach_mod 주입 — `approach_strength_mod`(study hold-ratio) → 다가가는 zone strength 가감. approach_character 1회 조기산출 재사용(이중계산 회피) | 06-20 | 전체 PASS+1, 라이브검증, Codex high S0/S1/S2=0(byte-identical·single-compute·correct-zone, S3 doc) | 6a49e29 |
| **③ R-3**: ZoneStrength forward-AUC validator(`analyze_zone_strength_forward.py`, offline) → ⚠️**AUC≈0.49 변별無**(Codex 확정 신뢰) | 06-20 | py_compile, Codex high S0/S1=0(lookahead차단·offline=live동형·polarity, S2 approach근사/aggregate라벨·S3 forming) | abcf261 |
| **③ R-4a**: liq-magnet 직교 family(deriv) — ctx-proximity 경로(SSOT _raw_aux_levels 함정 회피), n_fam 변동 생성 | 06-20 | 전체 PASS+2, Codex high S0/S1=0(detection/좌표 untouched·_lqm reuse·lookahead) | 76bd229 |
| **③ R-4b**: HVN/LVN volume-node family(vnode) — `build_volume_histogram`+`_norm_hvn_score`(HVN=강한S/R→1·LVN→0), ctx-proximity 패턴(좌표불변) | 06-20 | 전체 PASS+2신규, Codex high S0/S1=0(observe-safe·histogram정합·lookahead, S3 finite가드). ⚠️성능검증은 *제일 마지막*(미완성, 대표님 정정) | da3c00a |
| **③ R-5**: mtf_zone_mult — `mtf_confluence_mult`(cross-TF 동가격 zone 합류 → strength 승수, placeholder 1.0 치료). srmap read-only, cap 1.6 | 06-20 | 전체 PASS+1신규, Codex high S0/S1=0(observe-safe·좌표불변·srmap read-only·no-op/cap·reuse·lookahead, S3 straddle주석). **③ R-1~R-5 observe slice 완료**(R-6=IC-reweight enforce=봇ON 데이터 *제일 마지막*) | (커밋중) |

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)

### 📋 R-4b 구현계획 (심층조사 2026-06-20 후 — ⭐모집단 의심 pivot)
> R-4a(liq family) AUC 플랫의 깊은 의미: "family 부족"(설계 SSOT 진단)이 아니라 **static zone quality가
> generic-touch hold/break를 예측 못 함**일 개연성 — IR=IC·√BR 에서 **IC≈0이면 √BR 키워도 0**
> ([[project_alpha_combination_framework]] "IC≤0이면 √N 먼저 아니고 음IC 제거 먼저"). family 무한증식 = 함정.
>
> **그래서 R-4b 진짜 deliverable = validator 모집단 분할**(family 추가 아님). R-3 generic nearest-touch
> (n=4154) ≠ 라이브 setup-entry(engine-selected 좁은 고품질 모집단). **generic AUC 0.49가 selected 모집단서도
> 0.49란 보장 0.** validator에 subset 필터 추가(floor_ok·orderly approach·n_fam≥3·family별 conditional AUC) →
> subset AUC가 generic 0.49와 유의差면 = static quality는 *선택* 모집단서 정보적 = R-6 정당화. 안 다르면 =
> static quality 약함 확정 → family 추가 중단, R-5/R-6 pivot + zone-strength observe building-block 동결.
>
> **빌드(2개)**: ①**validator 모집단 분할**(`analyze_zone_strength_forward.py`, offline·script — 결정적·저비용)
> ②HVN/LVN volume-node family(`compute_volume_node_score` 신규 순수함수 — `compute_volume_profile` bucketing
> 재사용·히스토그램은 지역변수라 재계산, `_zone_score_ctx` cs 재사용·fam_q "vnode" 5번째). **단 기대 낮게**
> (또 플랫 가능). 순서=validator 분할 먼저(결정) → 결과로 HVN/LVN vs pivot 확정.
> **빼는 것**: orderbook-wall(20-lvl REST가 HTF zone 미도달+spoof=무용, defer). family 무한증식.
> 안전: HVN/LVN도 R-4a observe-safe ctx-proximity 패턴(detection/좌표 불변, _raw_aux_levels 금지). lookahead clean.

### 📋 R-4 구현계획 (심층조사 2026-06-20 후 — observe-safe 직교 family)
> R-3 발견(AUC≈0.49, 원인=대부분 1 family→s_conf 협소) → R-4 = 직교 family 추가로 n_fam 변동 생성.
> ⚠️ **설계 SSOT §4 R-4 "_raw_aux_levels ingest"는 함정**(GradedZone 경계 변경 → squeeze 기하 → 진입좌표
> = codex_required S0/S1). **검증된 observe-safe 경로 = ctx-proximity**(VWAP/EMA가 s_conf 기여하는 방식 동일,
> detection/select_style_sr/좌표 절대 불변).

**현 s_conf 메커니즘**(zone_score.py:388-402): `fam_q={struct:family_diversity[detection-baked], value:vwap_proximity[ctx],
dyn:ema_proximity[ctx]}` → `s_conf=Σ(cw·v)/Σcw`, `family_confluence=s_conf·√br_eff_from_groups(n_fam,n_fam)`.
현재 n_fam∈{1,2,3} → √br_eff 거의 안 변함 = R-3 변별無 원인. **value/dyn은 ctx-proximity라 detection 미접촉**.

**구현 (I-1 liq-magnet proximity = 4번째 family, 이번 R-4a):**
1. `ZoneScoreContext`(zone_score.py:190): `+ liq_magnet_levels: Tuple[Tuple[float,float],...] = ()` (price, weight∈[0,1]).
2. `_norm_liq_proximity(center, liq_levels, atr)` 신설(`_norm_vwap_proximity`:223 미러, `_prox`:202 재사용 — 레벨공식 신설 0):
   `max(_prox(center,lvl,atr)·weight)` over magnet levels → [0,1].
3. `ZoneFeatures`(:87): `+ liq_proximity: Optional[float]=None` + as_observe_dict(None-guard).
4. `compute_zone_features`(:242): ctx 있으면 `liq=_norm_liq_proximity(...)` → ZoneFeatures.
5. `compute_zone_strength` fam_q(:389): `+ "deriv": features.liq_proximity` + `_CONF_FAMILY_WEIGHTS`(:297) 재정규화.
   → n_fam 4 도달 → √br_eff 실질 증가 = G3 직격.
6. `_zone_score_ctx`(engine_profile.py:497) or 호출부: **이미 계산된 `_lqm`(build_liquidation_density_map, :608)
   재사용**(재계산 0) → long_zones/short_zones price+weight → ctx.liq_magnet_levels. 함수스코프 var(R-2 _appr_char 패턴).

**안전**: zstr_* 소비자 0(byte-identical), Optional 필드 fail-soft, liquidation_map=candle-derived·lookahead-safe·무네트워크.
**잔여(R-4b)**: I-2 orderbook-wall proximity(REST depth 20-lvl, snapshot 가용=설계 "WS-blocked"는 과장, spoof 저-weight) +
**HVN/LVN 거동 tag**(생성적 #2, compute_volume_profile 이미계산·HVN↔liq-cluster 이중확인=직교성↑). 검증=R-3 validator 재실행(AUC 개선?).

#### ⚠️ R-4b validator 모집단 분할 (2026-06-20) — 도구는 완성, 단 결론은 시기상조(대표님 정정)
validator에 모집단 분할 기능 추가(all/floor_ok/orderly/n_fam≥3/floor_ok&orderly subset pooled AUC). 산출값은
전부 ≈0.48이었으나 — **⚠️ 대표님 정정: 미완성 설계 상태의 AUC로 설계 결정 금지([[feedback_design_first_data_last]]).
설계·구체화부터 끝까지 먼저, 데이터 비교는 *제일 마지막*(전 컴포넌트 완성+봇ON 후).** 따라서:
- ❌ "static quality dead-end·HVN/LVN 취소·동결" 결론은 **철회**(미완성이라 무의미).
- ✅ **계획대로 계속 빌드**: R-4b HVN/LVN family → R-5 등. validator는 *최종검증 도구*로 보관(매 슬라이스 게이트 아님).
- 각 슬라이스 = 연구→설계/구체화→구현→*안전*검수(observe-safe/좌표불변=Codex, 성능 아님)→다음.
- orderbook-wall은 defer 유지(20-lvl REST가 HTF zone 미도달 — *설계/feasibility* 이유지 데이터 이유 아님).

#### ✅ R-4a 구현·검수 결과 (2026-06-20)
구현 완료(observe-safe ctx-proximity 경로 — Codex S0/S1=0: detection/select_style_sr/좌표 untouched, _lqm reuse,
lookahead-clean). **⚠️정직한 검수: validator 재실행 AUC_base 0.4892→0.4896 = 거의 플랫**(liq family가 n_fam
변동은 만들었으나 generic-touch hold/break 예측 못 함). 해석: liq-magnet(OHLCV *추정*, 모듈 자체 "가정기반"
경고)은 직교 머신은 맞으나 신호 약함. **R-4a는 building block(IC-reweight R-6가 약하면 자동 down-weight)+validator
영구개선으로 커밋.** **보완 경로(R-4b)**: ①orderbook-wall(실 resting liquidity, REST 가용) ②HVN/LVN tag(문헌:
HVN↔liq-cluster co-confirm=진짜 직교 신호) ③또는 generic-touch≠라이브 setup-entry → 봇 ON cohort 가 진짜 검정.
교훈: 직교 family "추가"만으론 부족, *예측력 있는* 직교 신호 필요(R-3·R-4 둘 다 ground-truth 부정결과로 방향 교정).

### 2026-06-20 (③ 지지저항 A→A' 착수 — 설계 SSOT [[SR_OBSERVE_REDESIGN]])
- 박사 진단: **③ ~80-85% 이미 빌드**(①②보다 강한 과장). 슬라이스 B(808138c)가 zone-strength 결합 수학
  (noisy-OR de-correlation·family-confluence √N_eff·분위+floor grade) **이미 구현** = 수학 완성. 설계메모
  (MARKET_ANALYSIS §4)는 stale. 진짜 갭 3개: **G1 ZoneStrength UNWIRED(소비자 0)**·G2 forward 데이터 0(봇OFF)·
  G3 독립 family 부족(swing/fib/key/round=상관 price-structure, 진짜 직교=liq/max-pain/book-wall 부재).
- 빌드: R-1(strength 배선)→R-2(approach_mod)→R-3(forward-AUC validator)→R-4(liq/max-pain family)→R-5(mtf_mult)
  →R-6(IC-reweight+enforce, 데이터 게이트·codex_required). R-1~R-5 observe-safe, R-6만 behavioral.
- **R-1 구현**: engine_profile zf_ 블록(slice-B features)서 동일 ZoneFeatures 재사용해 compute_zone_strength
  호출, zstr_sup_*/zstr_res_* emit(zone-scenario zs_ overload 회피 prefix). 라이브검증=ETH zstr_=12 sane
  (q_base 0.863·family_confluence 0.348), BTC squeeze 순간=0(정당, select_style_sr 무공간 reject). grade_zones는
  population 분위라 단일 zone 불가→offline R-3. Codex high S0/S1/S2=0(reuse-not-recompute·collision-free·
  observe byte-identical 확인). 발견: zf_/zstr_ 빈 결과는 버그 아닌 squeeze 상태(라이브 가격이 squeeze 경계 진동).
- **R-2 구현**: `approach_strength_mod(appr, zone_role)` = approach study(orderly→hold 0.74 / panic→break, uncond
  0.60) hold-ratio → (1+approach_mod) 승수 delta(+0.233/−0.483/0), **다가가는 zone(appr.approaching 일치)에만**
  적용. compute_zone_strength(approach_mod=) 주입. ⚠️approach_character가 zf 블록(646)보다 뒤(985) 산출이라,
  **1회 조기산출**(_appr_char, zone try *밖*=결합 회귀 차단) 후 zf approach_mod + appr_* emit 양쪽 재사용(이중계산
  회피, 함수스코프 init=NameError 방지). 라이브검증=appr_char 동일 emit·mod 적용(현 neutral=0). Codex high
  S0/S1/S2=0(appr_* byte-identical·single-compute·correct-zone·observe-only·approach_mod ±0.5 clamp 확인).
- **R-3 구현+⚠️핵심발견**: `analyze_zone_strength_forward.py`(offline, 공개klines, lookahead-block) = ZoneStrength가
  forward hold/break 예측하나 AUC 검정. 재사용(재구현0)=build_tf_levels·compute_zone_features·compute_zone_strength·
  _react·compute_auc. **결과 AUC_base≈0.49(BTC/ETH/SOL×1h/4h, n=4154)=변별無**, strength std 0.053(~1.0 뭉침).
  Codex high 확정=artifact 아님(lookahead차단·offline=live strength 동형[atr/vol_ref/poc/vwap/emas 일치]·polarity 정확).
  = conviction AUC0.49 동류. **원인=대부분 1 family(swing)→s_conf 협소**. **함의: observe-first 옳음(사이징 금지 유지)
  + R-4(직교 family) *필수화*(I-1/I-2가 변별 만듬) + R-6 IC-reweight 필수**. caveat=generic touch≠라이브 setup-entry(보수 하한).
  보완: S2 auc_approach 근사표기(15m임계를 1h/4h)·per-slice평균(pooled아님)·S3 forming candle drop.
- **💡 ③ 아이디어 리서치(2026-06-20, 생성적 — 계획 R-3~R-6 *너머* 문헌·미시구조·타시스템 스캔, 대표님 지시)**:
  핵심 통찰=대부분 "새 탐지"가 아니라 **orphan primitive 를 zone-family 로 ingest + 결합/검증 방법**이 진짜 갭.
  **TOP(genuinely-new)**: ①liq-cluster *weighted magnet field*+cascade-fragility flip(고밀도=hold→break 반전,
  R-4 "ingest"보다 깊음, `liquidation_map.py:130/195` orphan 존재) ②**orderbook resting-wall+absorption=진짜
  직교 family**(G3가 원한 √N_eff 실증가 소스, `orderbook.py:46/96/136` orphan, WS 필요) ③**Bayesian per-level
  hold-prob**(Beta-Binomial posterior가 정적 inverted-U `_TOUCH_CURVE:56` 대체=data-updated) ④**Ledoit-Wolf
  shrunk 상관행렬→`n_eff_from_corr`**(현 scalar ρ̄ prior 대체, conviction AUC0.49 근본"상관 미제거"직격, 행렬경로
  `effective_breadth.py:69` dormant). **TIER2**: ⑤GEX/gamma-wall+expiry-decay max-pain ⑥HVN/LVN 거동 tag
  (LVN=가속/HVN=반전선반) ⑦isotonic grade→hold-rate(quantile bins 대체, 단조보장) ⑧**PBO+Deflated-Sharpe+
  purged-CV anti-overfit 게이트**(R-6 enforce 前 필수 — 현 AUC>0.55 단독 불충분, López de Prado). **기각(hype/
  중복)**: BTCC"82%"(벤더마케팅)·HRP(signal-blind 오용)·naked-POC/FVG/OBI 재탐지(이미 엔진)·Flowsurface 설치(시각화터미널).
  설계문서 §7에 backlog+시퀀싱 반영. 출처=Glassnode·López de Prado PBO·Ledoit-Wolf·Adams-MacKay BOCD·SpotGamma GEX.
### 2026-06-19
- **4-패널 이론 종합**(퀀트/시장구조/차트MTF/내부) → 결합 = normalize→6직교그룹→denoise/등가중→√BR_eff·shrunk_IC.
  문헌: Grinold-Kahn IR=IC√BR · Buckle 2004 BR_eff · DeMiguel 1/N>최적화 OOS · Cont OFI · Stoikov microprice ·
  Peters 프랙탈 · ScienceDirect fib 무-edge. → [[MARKET_ANALYSIS_OBSERVE_REDESIGN]] §10 인용.
- **MI-013 GEX(딜러 감마)** — G5 옵션 차원 업그레이드(max-pain→GEX, 크립토=Deribit OI). routing=Phase defer 슬라이스 E(G5).
- **MI-014 overfit 검증법**(PBO/walk-forward/deflated-Sharpe) — forward-IC/OOS 도리 형식화. routing=⑦ 학습 defer.
- zone-strength 박사패널 교정: noisy-OR 볼륨족·s_approach 분리 주입·width 강도서 제외·honest-cap·절대floor+분위 grade.

### 2026-06-20
- **슬라이스 C 박사패널(퀀트+contract)**: confluence `.score` 가산상수(D1) → 6그룹 Score `market_state_score.py`.
  핵심 결정: ①라이브 `.score` 는 20+ 엔진이 grade→leverage 로 소비 → **observe 신규필드로 emit, .score 불변**
  (AUC>0.55 전까지 enforce 금지) ②6그룹 매핑: G1=mtf/ichi · G3=orderbook/vwap/micro · G4=funding/LSR/basis(OI
  부호미정 제외) · G6=market_bias(macro 합성) · G2 약함(intraday)·G5 부재 → honest-cap(coverage ~4-5/6)
  ③per-snapshot라 threshold-anchor 정규화(rolling-z 후행 = signal_normalize 버퍼).
- **Codex 독립검수 S2×3 보완**: ①safe-default singleton→fresh(mutable hazard) ②to_dict 직렬화 추가(forward-IC
  수집 필수) ③G4↔G6 funding 부분중복→breadth 인플레 명시(score 무해, slice-C2 component 분해).
- 후행: market_bias.component_reports 분해(slice-C2)·rolling-z 버퍼(signal_normalize)·G5 옵션(GEX, MI-013).

### 2026-06-20 (슬라이스 D — conviction)
- **`engine.decide.signal.engine_profile.compute_conviction` 교체**(learning_loop): 구식 strength합+same-TF
  decay(AUC 0.49, 상관 이중카운트) → **직교 엔진그룹(`_group_of`) denoise + |Score|=mean(group_means) + √BR_eff**.
  교차-소스 합의 보상, 같은-소스 중복 무보상(D4 fix). 박사패널: mean-of-group-means(sum 아님 — breadth 이중계산
  차단)·profile_verified 위생(generic 0.5 제외, verified 0 fallback)·fresh-data 무오염(봇 OFF).
- **Codex S2 보완**: ①IC₀ 상수 제거(conviction [0,2.45] 보존 → attribution tier 0.6/1.0/1.5·thesis confidence
  degenerate 방지) ②malformed strength safe-float(진입경로 crash 방지). per-engine 측정 IC = slice E.
- 소비자(`confidence_calibration`)는 rank-based(AUC/spearman/quantile) → 스케일 무관, 안전.

### 2026-06-20 (슬라이스 E-1 — BTC anchor)
- **BTC 다중TF anchor를 market_state_score G6(cross-asset) 배선**(설계 §6 "가장 싸고 high-value"). `BtcMultiTFState.
  trend_confidence ∈ [-1,1]`(이미 signed → clamp만, ref 스케일 불요). G6 = [market_bias_z, btc_anchor_z]. **BTCUSDT
  자기제외**(자신 trend=G1 중복 → 알트만 cross-asset). 이미 snapshot 주입됨(bot_scan) — 빠진 건 G6 배선뿐(설계 stale 정정).
- Codex S0/S1=0(S3: G6는 market_bias 항상-present라 coverage 포함 — slice-C nuance). symbol guard `.strip().upper()` 방어.

### 2026-06-20 (슬라이스 E-2 — ADX-Hurst trend-range)
- **형식적 trend-vs-range 축**(`regime_classifier.classify_trend_range`, observe): ADX(추세강도)+Hurst(지속성)
  두 직교척도 합의 → trend/range/transition. 설계 §6 "현재 trend-vs-range 분리 부재(heuristic up_chop만)" 보강 —
  진단 up_chop −0.49R chop 출혈을 더 robust 식별. 기존 `adx()`·`hurst_exponent()` 재사용. 임계=문헌표준
  (ADX 20/25, Hurst 0.45/0.55, 0-A). `_build_decision_context` ctx 기록(observe, cohort 가 up_chop 대비 변별력 비교).
- **Codex S2×2 보완**: ①Hurst max_lag 적응(min(50,n//2)) — 기본 100은 200봉 요구라 live 100봉서 항상 None →
  ADX 단일축 fallback이던 것 실가동(2축 복원) ②NaN 캔들→adx nan finite 가드(JSONL NaN 오염 차단).
- 슬라이스 E 잔여: basis+funding self-relative %ile·liq forward map·WS spot-perp CVD/OFI/microprice.

### 2026-06-20 (슬라이스 E-3 — funding self-relative %ile)
- **funding percentile**(설계 §6 "funding 절대임계 baseline-blind → LSR %ile 교훈 이식"). `binance_live_client.
  get_funding_rate_percentile`(LSR %ile 동형, /fapi/v1/fundingRate 공개GET, funding 음수가능→v>0필터 없음)+
  snapshot `funding_pct`(default ON 무토글)+market_state_score G4 `_funding_z`(percentile 우선: pct100=crowded
  long→약세 -1 / pct0→강세 +1 / pct50=0, 없으면 절대 funding_rate 폴백). basis_pct 는 이미 G4 배선(슬라이스 C).
- Codex S0/S1=0. S2(history 캐시=공유 scan TTL — LSR 선례와 동일, 운영 universe 요청량 한도내; per-key
  long-TTL=LSR+funding 공통 후속) accept. S3 보완: malformed fundingRate 누락 row skip(0 분포오염 차단).
- 슬라이스 E 잔여: liq forward map(OI×leverage)·WS spot-perp CVD/OFI/microprice.

### 2026-06-20 (슬라이스 E-4 — liq forward density map)
- **forward 청산 density heatmap**(설계 §3.3a/§6 D3). `liquidation_map.build_liquidation_density_map`:
  실시간 per-price OI 부재 → **volume-by-price 밴드=entry 분포 proxy** × leverage tier 투영 → 가격 그리드
  density 누적·정규화(notional_weight∈[0,1]). 단일 avg-entry(estimate_liquidation_zones)보다 *어디 청산이
  몰리나*(자석강도) 표현. `strongest_liq_magnet` 요약 → engine_profile ctx liq_magnet_up/dn(observe).
  기존 estimate_*·소비자(liquidity_trap_risk) 계약 불변(notional_weight default 0, additive).
- Codex S0/S1=0. S2 보완: NaN 캔들 finite 필터([0,1] invariant 유지)·buckets/lookback 인자 가드. S3(max-정규화가
  절대질량 지움 — observe OK, enforce 전 concentration 지표 필요) note. tier share 등가중(직관 박지않음 0-A).
- 잔여=WS 의존(spot-perp CVD/OFI/microprice — 별도 인프라 트랙, 대표님 확인 권장)·slice-E IC(forward 데이터 필요).

### 2026-06-20 (slice-C2 — market_bias macro/liquidity 분해)
- **funding G4↔G6 이중계산 근본해결**(Codex 슬라이스C S2). `market_bias.macro_only_score`(us_indices/
  macro_events/earnings/speech만, liquidity[funding/OI=G4 raw]·volatility[gate] 제외, COMPONENT_WEIGHTS SSOT)
  → market_state_score G6 입력. funding 이 이제 G4 raw 에만 → br_eff/coverage 인플레 제거. component_reports
  부재 시 full score 폴백(byte-identical). Codex S0/S1/S2=0(PASS). 5427 PASS.
- ✅ **시장분석 A' 비-WS·비-데이터 항목 전부 완료** (토대+A·B·C·D·E1~E4·C2 = 10 슬라이스). 잔여 전부 대표님 결정 필요:
  WS 인프라(spot-perp CVD/OFI/microprice)·slice-E IC(봇 ON forward 데이터)·컴포넌트 전환(②④⑤).
