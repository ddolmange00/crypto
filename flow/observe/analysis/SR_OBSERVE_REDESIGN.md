# ③ 지지저항(S/R) A→A' 재설계 — 설계 SSOT

> 컴포넌트 ③(지지저항) A→A' 캠페인 설계문서. 계층 = Observe(engine/observe/analysis). 엔진계획 = flow/observe/analysis.md.
> 척추 수학 = `effective_breadth.py`(①②와 공유). 방향=setup 불변(DIRECTION_LOGIC_REDESIGN 잠금 — S/R는 *방향 driver*지만 본 컴포넌트는 zone *강도/품질*만 점수화, veto 금지).
> 착수 2026-06-20 (① 시장분석 / ② 차트패턴 C-1~C-6 완료 후 ③ 선택).

## 0. ⚠️ 핵심 발견 — ③는 ~80-85% 이미 빌드됨 (①②와 동일 패턴, 더 강함)

박사 진단(2026-06-20): "③ A→A' = zone-strength 가중합·family-confluence 미구현"이라는 설계메모
(MARKET_ANALYSIS_OBSERVE_REDESIGN §4)는 **stale**. 슬라이스 B(2026-06-19, 커밋 808138c)가
`zone_score.py:277-454`에 **이미 구현**:
- **D1(가법상수) 해소**: `compute_zone_strength`(:353) = 승법 magnet `Q_base·(1+s_conf)·mtf·(1+approach_mod)`,
  IC-reweightable `_BASE_PRIOR_WEIGHTS`(:290) — 임의 가법상수 아님.
- **D2(상관 이중카운트) 해소**: `_noisy_or`(:319)로 volume-at-level ⊕ VP-proximity = 단일 volume family,
  `family_confluence = s_conf·√br_eff_from_groups`(:401) — POC+pivot+fib 동가격을 3독립으로 안 셈.
- **D4/등급 해소**: `grade_zones`(:422) = 분위+절대floor 하이브리드(S=top10%∧≥0.50, floor-fail→C) +
  population 가드 — 고정임계 아님(①② 등급 도리와 동형).

**수학은 완성.** → ③ A→A'는 *재구현이 아니라* **배선 + 검증 + 독립 family 추가**.

## 1. 진짜 갭 (3개, 전부 "수학 재작성" 아님)

| # | 갭 | 성격 |
|---|---|---|
| **G1** | ~~**ZoneStrength UNWIRED — 소비자 0.**~~ **→ R-1 로 해소됨(zstr emit+consume wired).** `engine/decide/signal/engine_profile.py:693-711` 가 `compute_zone_strength` 호출하고 `zstr_sup_*/zstr_res_*` emit. `engine/decide/signal/entry_evidence.py:87` 가 `zstr_sup_strength` 소비. | ~~배선 갭~~ → **해소** (수학 갭 아님). |
| **G2** | **forward 검증 데이터 0.** 봇 OFF → `analyze_zone_score.py` joined=0. ZoneStrength→forward hold/bounce AUC·IC-reweight 데이터 없음. | 데이터 갭(봇 ON unblock). |
| **G3** | **독립 family 부족.** 현 family = swing/vpvr/fib/key/round 중 swing/fib/key/round가 전부 price-structure(상관↑→N_eff~1-2), vpvr+vwap+ema만 2번째 family. **진짜 직교 family(파생포지셔닝=청산클러스터/max-pain, 미시구조=오더북 wall)** 부재 → √N_eff가 안 큼. | 소스 갭(observe-safe 추가). |

## 2. 불변식 (S/R 원시블록 재사용 — 재계산 금지)

- **detection 불변**(SR_ALGORITHM_REDESIGN §2.1): `sr_levels.py`의 레벨 검출·클러스터·zone build(.lo/.hi/.center/
  .density/.families/.role/.tf)는 **검증된 원시블록 = 재사용**(재구현 금지). A→A'는 그 위의 *결합/등급/배선*만.
- **방향=setup 불변**: ZoneStrength는 연속 *품질* 점수(지지/저항 강도). 방향(지지→long/저항→short)은 setup이
  소유 — strength는 방향 veto/하드게이트 절대 아님. 사이징/게이팅 연결은 AUC>0.55 후(G2).
- **R-6(사이징 연결)=Stage-2 데이터 규약**(AUC<0.55 반증 존재) — observe-first 라벨 폐기(2026-06-13). R-1~R-5는 기록 계층(라이브 .score/grade/sizing byte-identical).
- **lookahead 금지**: validator(R-3)는 `candles[:i+1]`+right-confirmation(analyze_sr_quality 규율). IC-reweight(R-6)=learning_loop §6.

## 3. A→A' 결합 공식 (이미 구현 — 재사용, effective_breadth 척추)

```
strength = Q_base · (1 + s_conf) · mtf_zone_mult · (1 + approach_mod)        (zone_score.py:408)
  Q_base          = Σ w_i · feature_i   (honest-capped, _BASE_PRIOR_WEIGHTS: s_vol .35/retest .25/prom .20/recency .20)
  s_conf          = family confluence multiplier [0,1]  (직교 family 다양성)
  family_confluence = s_conf · √br_eff_from_groups(n_fam, n_fam)             (D2 — 상관 family 할인)
  grade           = 분위(top10%→S) ∧ 절대floor(≥0.50) ∧ population 가드        (grade_zones)
```
직교 family(목표): ①structure(swing/fib/key/round) ②volume/value(POC/VAH/VAL+touch-vol) ③dynamic(VWAP/EMA)
**④NEW 파생/유동성(liq-cluster/max-pain)** ⑤approach(orderly/panic). ④ 추가 = √N_eff 실질 증가(G3).

## 4. 빌드 슬라이스 (R-1 … R-6, ②의 C-slice 카덴스 동형)

| 슬라이스 | 내용 | 안전등급 |
|---|---|---|
| **R-1** | **ZoneStrength observe 배선** — engine_profile에서 기존 `compute_zone_features`와 동일 ZoneFeatures 재사용해 `compute_zone_strength`(per-decision 연속 강도) 호출, `zstr_sup_*`/`zstr_res_*` emit. ⚠️`grade_zones`는 population 분위라 단일 zone 불가 → offline validator(R-3). 0 소비자, byte-identical. | observe-safe |
| **R-2** | **approach_mod 주입** — `classify_approach_character`(orderly/panic, 5Y study 74%/69%) → `compute_zone_strength(approach_mod=...)`. observe. | observe-safe |
| **R-3** | **ZoneStrength forward-AUC validator**(`analyze_zone_strength_forward.py`, offline 공개klines, lookahead-block) → ⚠️**결과: AUC≈0.49(변별無)** Codex 확정 신뢰. | observe-safe(script) |
| **R-4** | **신규 직교 family: liq-magnet proximity**(I-1) → ⚠️**ctx-proximity 경로**(VWAP/EMA 동형, ZoneScoreContext→`_norm_liq_proximity`→fam_q 4번째). ❌`_raw_aux_levels` ingest 금지(=GradedZone 경계변경→squeeze 기하→좌표=codex_required 함정, 심층조사 2026-06-20). R-4b=orderbook-wall+HVN/LVN. | observe-safe(detection/좌표 불변) |
| **R-5** | **mtf_zone_mult** — cross-TF 동가격 matcher(현 placeholder 1.0). | observe-safe |
| **R-6** | **(데이터 게이트, FUTURE) IC-reweight + enforce** — joined≥30 후 `_BASE_PRIOR_WEIGHTS`→shrunk-IC, strength→사이징 연결 시 order-path. | **behavioral/codex_required**(gate_policy+§6, AUC>0.55 게이트) |

R-1~R-5 = observe-safe(②와 동일 카덴스). R-6 = 유일 behavioral·데이터 게이트(봇 ON 선행).

## 4.5 ⚠️ R-3 핵심 발견 (2026-06-20) — ZoneStrength 현 가중치 forward 변별 無 (AUC≈0.49)

offline 검증(BTC/ETH/SOL × 1h/4h, n=4154 generic nearest-touch, lookahead-block): **AUC_base≈0.49**(동전던지기),
strength std 0.053(p10-p90 0.968-1.103, ~1.0에 뭉침). Codex high 확정=validator artifact 아님(lookahead 차단·
offline=live strength 동형·polarity 정확). = conviction AUC0.49([[project_conviction_uninformative]])와 **동류 발견**.

**원인**: 대부분 zone = 1 family(swing) → s_conf 낮음 → strength 변동 협소 → 변별 불가. **함의**:
- ✅ **observe-first 도리가 옳았다** — ZoneStrength 사이징 연결 금지(AUC<0.55) 유지가 정당.
- 🎯 **R-4(직교 family 추가)는 선택 아닌 *필수*** — I-1 liq-magnet·I-2 orderbook-wall 가 family 다양성(√N_eff)
  변동을 실제로 만들어야 변별 생김. R-6(IC-reweight)도 필수(prior 가중치가 forward-무정보).
- ⚠️ **caveat**: generic touch 모집단(라이브는 setup-entry=engine-selected 좁은 모집단) → 라이브 AUC 는
  다를 수 있음(보수적 하한). 봇 ON 후 setup-entry cohort 로 재검정(R-6 데이터 게이트).

## 5. 안전 게이트
- S0(real-money/lookahead): S/R 전부 read-only 공개 GET. R-3/R-6 validator lookahead 규율 검증.
- S1(방향 veto): ZoneStrength 연속 품질 유지, 방향 하드게이트 금지(R-6 사이징 연결은 AUC>0.55 후).
- S1(squeeze 기하): R-4가 nearest_support.hi/nearest_resistance.lo 이동 시 squeeze fee-floor 재검(좌표=codex_required).
- 각 슬라이스: 회귀0 + Codex xhigh 적대검증(일몰 전) + 문헌 prior(0-A).

## 7. 추가 아이디어 backlog (생성적 idea-research 2026-06-20 — 계획 R-3~R-6 너머)

> 핵심 통찰: 대부분 "새 탐지"가 아니라 **orphan primitive 를 zone-family 로 ingest + 결합/검증 방법 업그레이드**가 진짜 갭. 출처·hype판정 = README ③ idea log + 자료 출처 인용.

**A. 직교 family 확장(G3 직격 — √N_eff 실증 증가):**
- **I-1** liq-cluster를 *weighted magnet field*로 ingest + **cascade-fragility flip**(고밀도 cluster=자석→hold→break 반전 기대). R-4 "level ingest"보다 깊음. orphan=`liquidation_map.py:130/195`. ingest=observe-safe, flip이 squeeze/RR좌표 건드리면 codex_required.
- **I-2** **orderbook resting-wall + absorption = 진짜 직교 micro-S/R family**(OHLC파생과 유일 독립 → √N_eff 실제 성장). orphan=`orderbook.py:46/96/136`(imbalance/iceberg/gap), WS 필요(REST 무용·spoof 주의). observe-safe 기록.
- **I-5**(tier2) GEX/gamma-wall(Deribit, call=저항/put=지지/zero-gamma=vol flip) + **expiry-decay max-pain**(만기 임박 강화, 현 flat). 크립토 pinning은 SPX보다 약함(만기 24-48h만). observe-safe.
- **I-6**(tier2) **HVN/LVN 거동 tag**(LVN=빠른 traversal 가속 / HVN=반전 선반) — 자석강도와 별개 hold/break prior. observe-safe.

**B. 결합 척추 업그레이드(①②③ 공통):**
- **I-4** **Ledoit-Wolf shrunk 상관행렬 → `n_eff_from_corr`**(현 scalar ρ̄=0.8/0.1 prior 대체, *측정*된 family 상관). conviction AUC0.49 근본("상관 미제거") 직격. 행렬경로 `effective_breadth.py:69` 이미 존재(dormant). `build_engine_corr_map.py` 재사용([[project_engine_corr_map_b6]]). **learning_loop codex_required §6**.
- **I-3** **Bayesian per-level hold-prob**(Beta-Binomial posterior: touch hold→α+1/break→β+1, `hold_prob=(α+holds)/(α+β+touches)`) = 정적 inverted-U `_TOUCH_CURVE`(zone_score.py:56) 대체. R-3 forward label 소비. observe-safe→사이징 연결 시 §6.
- **I-7**(tier2) **isotonic regression grade→hold-rate**(quantile bins `grade_zones` 대체, 단조 보장). 저표본 과적합 주의(population 가드 유지). R-3 label 소비.

**C. 검증·안티과적합(R-6 enforce 게이트 — 필수):**
- **I-8** **PBO(backtest overfit 확률, CSCV)+Deflated Sharpe+purged/embargoed CV**. R-6 현 게이트(AUC>0.55+joined≥30) **단독 불충분** → IC-reweight 가 curve-fit 노이즈인지 차단. López de Prado 표준. **codex_required**(learning_loop enforce 게이트, S0-adjacent lookahead/overfit).

**기각(hype/이미커버)**: BTCC"82% 반전"(벤더마케팅 미검증)·HRP(signal-blind min-variance=신호결합 오용)·naked-POC/FVG/OBI 재탐지(이미 standalone 엔진)·Flowsurface 설치(시각화 터미널=형태 부적합·vetting 게이트).

**시퀀싱(기존 R-cadence + 데이터게이트 도리 존중):** 1) I-2 orderbook-wall + I-1 liq-magnet(직교 family, orphan 존재, R-4 확장) → 2) I-8 PBO/DSR 게이트(R-6 enforce 前 필수) → 3) I-4 shrunk 상관 + I-3 Bayesian posterior(R-3 label 후, §6) → 4) I-5/I-6/I-7(2차 wave).

## 6. 자료조사·아이디어 누적 = flow/observe/analysis.md `## 자료조사·아이디어`(③ 섹션). 새 파일 금지.
