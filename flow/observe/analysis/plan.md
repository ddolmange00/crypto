# flow/observe/analysis — 시장분석(①) + 지지/저항(③) 엔진 계획

> 코드 = `engine/observe/analysis/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> 컴포넌트: ①시장분석(✅ A→A' 완료) · ③지지저항(🔵 활성 R-1~R-3) · 계층: Observe · 전역 phase: [[PHASE_STATUS]]
> 설계 SSOT: ① [[MARKET_ANALYSIS_OBSERVE_REDESIGN]] · ③ [[SR_OBSERVE_REDESIGN]](pipeline/improvements/).
> 2-파일 규칙(2026-06-21): engine 폴더 미러(`flow/<layer>/<pkg>/{plan,research}.md`). plan=대표 소개+완료보고서, research=자료조사 누적.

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

## 6. 감사 루프 완료보고서 (2026-06-21 — flow↔engine 미러 스윕 #1)

> **목적**: flow↔engine 1:1 미러 스윕의 첫 엔진. observe/analysis 51파일(~470KB, 최대·최성숙 엔진)을 "이미 완료됐으니
> 패스"가 아니라 **알고리즘·보완점·버그를 정밀 감사 후 보완**(대표님 작업방식). A→A' 캠페인이 손대지 않은 ~45개
> feature 엔진의 버그/계약드리프트/dead/lookahead 적발이 초점.

**방법**: researcher 5개 병렬(read-only) — ①결합코어 6 ②S/R zone 9 ③지표/feature 16 ④flow/regime/misc 19 ⑤웹 SOTA
생성리서치(exa/ollama/web). 코어 척추(`effective_breadth`)·결합부(`market_state_score`)는 lead 직접 정독. 검수=Codex xhigh
(A1 수식). **모든 finding 실코드 대조 후 채택(0-A — Codex/서브 맹신 금지)**.

**결과: 51파일 전체 S0/S1 = 0** — 실거래누수·lookahead·킬스위치우회·SL부호·계약파손 없음. 성숙·안전 확인. forming-bar
시스템 드롭(`market_data.py:257` 기본 ON)으로 `candles[-1]`=확정봉, baseline z→record 순서규약 준수, zone 좌표 fire前
thesis D1/D2 재검증 — lookahead 차단 구조 확인.

**보완 구현(2건 — observe-safe·정확성, 투기 가드 아님):**
| # | 보완 | file:line | 성격 |
|---|---|---|---|
| A1 | **breadth N/ρ̄ 척도 정합** — `market_state_score` 의 이진 rho_bar(0.1/0.8)를 블록구조 `rho_bar_from_groups(n_active, groups_firing)` 로 교체. 개별신호 N 과 그룹수 G 를 동일 블록모델로 묶어 **그룹내 중복신호를 ρ̄ 가 정당히 할인**(예: 4신호 2그룹 br_eff 3.08→2.0). `effective_breadth` 에 공용 helper 추출(`br_eff_from_groups` byte-identical 유지) + export. | effective_breadth.py:91 / market_state_score.py:226 | observe-only(.score·enforce 불변, conviction sizing OFF). Buckle 2004 블록상관 — 0-A 문헌근거 |
| A3 | **social TTL fail-open→fail-closed** — `daily_bias_report` 의 timestamp 파싱 실패 시 `except: pass`(stale 통과) → `continue`(제외). 신선도 검증 불가 이벤트 누설 차단. | daily_bias_report.py:206 | observe(daily briefing), ±10 캡 |

**검증**: 전체 회귀 **5578 PASS**(0 fail), import OK. `rho_bar_from_groups` 단위테스트 6종 추가(블록블렌딩·br_eff_from_groups 항등·A1 중복할인 속성). Codex xhigh 적대 퀀트검증 = §research 기록.

**기각·defer (실코드 대조 결과 — 투기 보완 거부):**
- **기각(오탐)**: vwap 밴드라벨 "불일치"(C) → 실코드 above/below 완전대칭, `_1σ`=시그마선 돌파 정확(vwap.py:80-91). `event_is_active` 미래=active "버그"(D) → `macro_bias`(macro_bias.py:99→106)의 `minutes_to_release` 사전-이벤트 stand_down 윈도우에 **load-bearing**, naive 가드는 임박 FOMC 경고 죽임 → 뉴스/이벤트 재설계 트랙으로 이관.
- **defer(투기 가드 — 0-C "fallback 자동삽입 금지")**: `n_eff_from_corr` 음수 off-diag 클램프(출력 [1,N] 클램프가 이미 안전)·`btc_dominance` NaN 가드(보수 fallthrough+데이터 float 보장)·`sr_levels` ATR=0 reach(표시전용 degenerate). 현재 무해라 미적용.
- **defer(정합/cosmetic)**: `elliott.wave3_target_1618` 명칭(주석 "명칭은 레거시" 명시+소비자 0.618 정확사용, 8곳 리플 회피)·`entry_quality.py↔entry_quality_score.py`(중복 아님 — room vs RR 별개, 합성관계 확정)·vol_state↔volatility 통합·observe 임계 env노출.

**다음 backlog(자료조사 → 슬라이스화, 상세 [research.md](research.md)):**
1. **C2 percentile 규약 통일**(volatility.py `<=` self-inclusive ↔ vol_state midrank prior-only) — Codex /codex-quant.
2. **measurement foundation 강화(SOTA #2)**: purged/embargo-CV + sample-uniqueness 를 `feature_ic`·`confidence_calibration`·`analyze_zone_strength_forward` 에 — 봇ON 전 측정신뢰도 직격(offline·결정적, learning_loop=Codex).
3. **Corwin-Schultz spread proxy(SOTA #3, OHLC-only)** + **HAR-RV 변동성축(#4)** — G3/변동성 직교보강.
4. **meta-labeling label-pipeline(SOTA #1)** 토대(triple-barrier 라벨 spine) — 봇ON enforce는 Stage 2.
> ⚠️ 성능검증(AUC/IC)은 전 컴포넌트 완성+봇 ON 후 *제일 마지막*([[feedback_design_first_data_last]]). 위는 설계·토대 빌드.
