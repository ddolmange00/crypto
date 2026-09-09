---
type: session-result
slice: S10 — 패밀리 ③ RS vs lead-lag 분리 실험
date: 2026-09-09
branch: feature/v2-rebuild
base: 0a4938ac (S10 사전 지도 커밋)
role: coder (opus) · 계약 = DESIGN_V2_REBUILD §6 패밀리 ③ 행 · §11 S10 행 · §15.4 · 사전 지도 = `01_flow_V3/01_observe/research.md` "2026-09-09 — S10 사전 지도"
status: 구현·측정 완료 · 커밋 없음(지시대로) · **계수 등재 없음(0.0 유지 · INCONCLUSIVE)**
---

# S10 — 두 가설을 따로 채점하고, 계수는 측정이 허락하지 않아 0.0 으로 남겼다

> **동시 작업자 주의**: 같은 워킹트리에서 S12(`P/entry/**`·`P/execution_costs.py`·
> `P/app/{fees,entry_execution,bootstrap}.py`·`P/risk/models.py`·`P/weapons/**`)와
> S06(`P/replay/**`·`P/levels/**`·`P/observe/builder.py`)이 진행 중이다. 이 세션은 그 경로를
> **무접촉**이고, git stash/checkout/revert 를 한 번도 쓰지 않았다. 아래 전체 회귀에서 그
> 경로의 실패는 이 슬라이스의 것이 아니다.

**한 줄 결론.** 두 가설은 **서로 다른 답**을 냈다 — H_RS(횡단면 상대강도)는 라이브 지평에서
**유의하게 음(평균회귀)**, H_LL(BTC 선행)은 공통 beta 를 제거하고 다중시험을 보정하면
**살아남는 칸 0**. 그리고 `allocation.conditional_tilt_r` 는 **0.0 그대로**다: 방향은 측정됐지만
**스케일(R 단위)은 측정되지 않았고**, 지시된 등재 규칙("CI 하한 > 0")도 충족되지 않는다.

---

## ① 착수 전 미확인 3건 — 실측

| # | 사전 지도의 미확인 | 실측 결과 |
|---|---|---|
| 1 | 아카이브 4심볼의 **결측 파티션 수** | **0 건.** 4 매니페스트 전수: BTC 23,785 파일 · ETH/SOL/XRP 각 22,195 파일이 **전부 `status="present"`**, `missing` 0. klines 일 파티션도 완전하다(1h: BTC 1,825 · 알트 각 1,703 = 창의 달력일 수와 일치). `excluded_series = ["bookTicker"]`(의도적 미요청). |
| 2 | 5년 창 `synchronized_samples` **표본 수·RAM** | 표본 — H1 공통 좌표 **40,859**(랭크 가능 좌표 전부, 제외 사유 0건) · 스텝 수익 공통 패널 **1h 40,871 · 15m 163,487 · 5m 490,463 · 1m(180일) 259,200**. RAM — 전체 런 **피크 RSS 703.8MB**, 소요 **5,464초**. 사전 지도가 우려한 5.7GB 급 폭발은 **발생하지 않았다**: 러너가 `provider` 캐시를 쓰지 않고 빌더 결과를 좌표·종가로 즉시 축약해 원행을 버리기 때문(단독 실측: XRP 1m 원행 2,452,320행을 만들어 좌표·종가로 뽑는 동안 피크 148MB). |
| 3 | S06 이 `replay/loader.py` 내부 계약을 바꾸는가 | 착수 시점 계약 실측 = `load_dataset(dir) -> LoadedDataset`(전 파티션 sha256 재대조, 데이터셋당 **48~53초**) · `LoadedDataset.provider(SeriesKey(series, symbol, interval)) -> Sequence[row]`(만든 행을 **캐시**) · `LoadedDataset.builders[key]()`(같은 행, 캐시 없음). 러너는 **`builders[key]()` 만** 부른다 — `bar_close_times` 가 쓰는 것과 같은 방식이고, 5년 1분봉을 캐시에 심지 않기 위한 선택이다. `replay/experiment.py` 는 **손대지 않았다**(S06 소유). |

**착수 시점의 추가 제약(실측)**: 가용 RAM 이 **1.2GB**뿐이었다(`psutil.virtual_memory().available`,
동시 작업자 2명). 그래서 1m 격자만 창을 **최근 180일**(2026-02-01~2026-07-30)로 줄였다 —
5m·15m·1h 는 전부 **공통 창 전 구간**(2021-12-01~2026-07-30)이다. 축소는 결과 JSON 의
`window: "most_recent_180d(RAM)"` 로 그 칸에 함께 실린다.

---

## ② 모듈 API — `P/learn/cross_symbol_predictive.py` (순수 함수, 시계·I/O·전역 난수 0)

| 심볼 | 계약 |
|---|---|
| `family_alpha(alpha, tests)` | Bonferroni 꼬리당 α = `alpha/tests`. 격자 크기가 곧 분모다. |
| `BootstrapInterval` | `point/lower/upper/n/n_eff/block_length/block_length_rule/resamples/resamples_used/seed/alpha/degenerate` + `positive_lower_bound`·`excludes_zero`·`as_document()`. **α 는 꼬리당**이라 `lower` = 단측 1−α 하한(§15.4 예산 그대로). |
| `circular_block_ci(units, statistic, *, scalars, alpha, resamples, seed, block_length=None)` | 임의 통계량용 **일반 엔진**. 블록 길이 = `paired_block.default_block_length`(같은 규칙 한 벌), 난수 = `random.Random(seed)`, n_eff = `joint_allocation.effective_sample_size`. |
| `MomentUnit` · `moment_unit(xs, ys)` · `moment_block_ci(units, *, statistic, …)` | 같은 재표본의 **정확한 빠른 경로**(상관/기울기/평균 = 여섯 합의 함수). 추첨 순서·개수·잘림이 일반 엔진과 동일해 **같은 수**를 낸다(테스트가 등가를 잠금). 없으면 n≈5×10⁵ 패널의 격자 전량 보고가 실행 불가다. |
| `pearson` · `spearman`(동점=평균순위) · `ols_slope` | 스칼라 통계량. 분산 0·표본 2 미만은 `None`(값을 지어내지 않는다). |
| `residualize_common_beta(anchor, target) -> ResidualFit(beta, intercept, residuals)` | **창 내 OLS**. Σ̂ 원소비를 쓰지 않은 근거 = Ledoit-Wolf 수축이 β 를 0 쪽으로 축소해 잔차에 공통 성분을 남기고, 그 잔여가 앵커 자기상관을 타고 **이 실험이 제거하려는 오염**으로 되돌아온다. |
| `lagged_correlation_grid(anchor, target, *, lags, alpha, resamples, seed, minimum_samples)` | `corr(target[t], anchor[t-k])` 를 **격자 전량**으로. 최대치 선택 없음(`macro_relation._estimate` 의 `max|corr|` 복제 0). 칸마다 `seed+lag`. |
| `CrossSectionReading` · `CrossSection` · `build_cross_sections(signals, closes_by_symbol, *, anchor_symbol, horizon)` | 신호(t 이하 마감봉)와 **이후** 수익의 짝짓기. 앵커는 기준이라 횡단면에서 제외. |
| `section_rank_correlation` · `section_moment_unit` · `cross_sectional_ic` · `pooled_signal_slope` | 시점별 순위상관의 평균(IC)과 풀링 기울기 + 각각의 블록 CI. 재표본 단위는 **시점**(같은 시각의 심볼을 쪼개지 않는다). |
| `excess_forward_return(closes, anchor_closes, coordinate, *, horizon)` | **lookahead 경계**. 읽는 좌표는 정확히 `t` 와 `t+horizon` 두 개(둘 다 마감봉 close_time). 없으면 `None` — 가까운 봉으로 대체 0. |
| `step_returns(series, *, step)` · `synchronized_step_returns(closes_by_symbol, *, symbols, step)` | 건너뛴 스텝(`>= 2×step`) 폐기 = `app/bootstrap.LedgerCovarianceSource._estimate` 와 **같은 계약**. 공통 패널은 `joint_allocation.synchronized_samples` **재사용**(중복 신설 0). |

부수 변경 1건: `learn/paired_block._default_block_length` → **`default_block_length`(공개)**. 규칙
문자열(`BLOCK_LENGTH_RULE`)과 그 구현이 한 자리에 있어야 두 모듈이 같은 블록 길이를 쓴다
(사본을 만들면 같은 데이터에서 두 개의 다른 하한이 나온다). 호출부 1곳·`__all__` 갱신.

---

## ③ 격자 전량 결과

창 = **2021-12-01 ~ 2026-07-30**(4심볼 공통, 1m 만 최근 180일) · 앵커 = BTCUSDT ·
심볼 = BTC/ETH/SOL/XRP(**BNB 데이터셋 부재** → peers=3, 라이브는 4) · seed 20260909 ·
산출 = `%TEMP%\s10_rs_leadlag\rs_leadlag_study.json`.

### ③-1 H_RS — 랭크 → 이후 초과수익 (지평 격자 전량, 6칸)

α = **0.0125/6 = 0.0020833** 꼬리당(격자 6칸 Bonferroni), 재표본 10,000, 블록 규칙
`circular:b=max(1, round(n**(1/3)))`.

| h (H1봉) | 횡단면 수 | IC(순위) | CI | n_eff | 풀링 기울기(가격분수/방향점수) | CI | 라이브 지평 |
|---|---|---|---|---|---|---|---|
| 1h | 40,858 | **-0.03473** | **[-0.04443, -0.02524]** | 40,857 | -2.92e-05 | [-8.03e-05, +2.39e-05] | ✅ |
| 2h | 40,857 | **-0.03093** | **[-0.04176, -0.01992]** | 33,123 | -3.07e-05 | [-1.134e-04, +5.13e-05] | |
| 4h | 40,855 | **-0.01689** | **[-0.02873, -0.00363]** | 29,378 | -4.93e-05 | [-1.829e-04, +8.27e-05] | ✅ |
| 8h | 40,851 | -0.00595 | [-0.01980, +0.00808] | 27,454 | -4.33e-05 | [-2.556e-04, +1.776e-04] | |
| 12h | 40,847 | -0.00623 | [-0.02047, +0.00810] | 26,799 | +3.48e-05 | [-2.514e-04, +3.211e-04] | |
| 24h | 40,835 | +0.01183 | [-0.00494, +0.02804] | 25,302 | +2.896e-04 | [-1.173e-04, +7.184e-04] | |

**읽는 법**: h=1·2·4 에서 구간이 **전부 0 아래**다 = 이 창에서 RS 상위 심볼은 이후 1~4시간
앵커 대비 **언더퍼폼**했다(평균회귀). 8h 이상은 0 을 품는다. 순위(IC)는 유의한데
**수준(기울기)은 6칸 모두 0 을 품는다** — 방향은 잡히지만 크기는 못 잰다는 뜻이고, 이것이
계수를 채우지 못한 직접 사유다.

#### H_RS 심볼별 상관 (지평 6 × 심볼 3 = 18칸, 전량)

| h | ETHUSDT | SOLUSDT | XRPUSDT |
|---|---|---|---|
| 1h | -0.00645 [-0.02051, +0.00712] (n_eff 40,425) | -0.00114 [-0.01548, +0.01284] (40,858) | -0.00427 [-0.01882, +0.01033] (40,502) |
| 2h | -0.00086 [-0.01638, +0.01461] (13,612) | -0.00264 [-0.01869, +0.01346] (14,402) | -0.00236 [-0.01911, +0.01398] (13,251) |
| 4h | +0.00125 [-0.01655, +0.01837] (5,796) | -0.00495 [-0.02242, +0.01337] (6,261) | -0.00131 [-0.01925, +0.01810] (5,608) |
| 8h | +0.00666 [-0.01218, +0.02556] (2,686) | -0.00720 [-0.02711, +0.01273] (2,918) | +0.00242 [-0.01652, +0.02337] (2,584) |
| 12h | +0.01165 [-0.00840, +0.03151] (1,729) | -0.00387 [-0.02508, +0.01673] (1,950) | +0.00622 [-0.01333, +0.02804] (1,679) |
| 24h | +0.00271 [-0.01928, +0.02360] (838) | +0.00348 [-0.01767, +0.02396] (943) | +0.02264 [-0.00117, +0.04426] (817) |

전 18칸이 0 을 품는다. 집계 IC 만 유의한 것은 모순이 아니다 — IC 는 **시점 안의 순서**를 재는
척도가 없는(scale-free) 통계량이고, 심볼별 Pearson 은 두꺼운 꼬리의 수준을 그대로 먹는다.
같은 표본에서 "순서는 뒤집혀 있으나 크기는 잡히지 않는다"는 두 사실이 함께 성립한다.

### ③-2 H_LL — 공통 beta 제거 후 지연 상관 (interval 4 × lag 5 × 심볼 3 = 60칸, 전량)

k=0 은 OLS 사영의 성질상 **구성상 0** 이라 **진단 칸**이고 시험 수에 넣지 않는다 →
**시험 칸 48**, family α = **0.0125/48 = 2.604e-04**. stage 1 은 칸별 α=0.0125 로 전량 보고하고,
거기서 0 을 품은 칸은 (구간이 중첩이므로) family α 에서도 반드시 0 을 품는다 = 다시 잴 이유가
없다. stage 1 을 통과한 칸만 family α(재표본 76,800 = 20/α)로 다시 쟀다.

각 칸 = `잔차 r [CI]` / *괄호* = 같은 칸의 **원계열**(beta 제거 전) 진단값.

**1h — 패널 40,871행(2021-12-01~2026-07-30), 재표본 10,000**

| k | ETHUSDT (β=1.1241) | SOLUSDT (β=1.4023) | XRPUSDT (β=1.0322) |
|---|---|---|---|
| 0 | 0.00000 [-0.03596, +0.03585] *(원계열 +0.84656)* | 0.00000 [-0.04039, +0.04172] *(+0.72488)* | 0.00000 [-0.03988, +0.03922] *(+0.64349)* |
| 1 | +0.01242 [-0.00721, +0.03192] | **-0.02047 [-0.04093, -0.00003]** | -0.01536 [-0.03473, +0.00218] |
| 2 | +0.00276 [-0.01341, +0.01811] | -0.01338 [-0.02956, +0.00338] | -0.01070 [-0.02488, +0.00346] |
| 4 | -0.00137 [-0.01637, +0.01373] | +0.00191 [-0.01065, +0.01538] | -0.00020 [-0.01352, +0.01292] |
| 8 | +0.01504 [-0.00059, +0.03095] | +0.00868 [-0.00869, +0.02519] | +0.01764 [-0.00040, +0.04106] |

**15m — 패널 163,487행(전 구간), 재표본 4,000**

| k | ETHUSDT (β=1.1162) | SOLUSDT (β=1.4165) | XRPUSDT (β=1.0657) |
|---|---|---|---|
| 0 | 0.00000 [-0.02995, +0.02930] *(+0.84459)* | -0.00000 [-0.03281, +0.03411] *(+0.71736)* | 0.00000 [-0.03966, +0.04271] *(+0.64925)* |
| 1 | +0.01009 [-0.00272, +0.02327] | **-0.01501 [-0.02615, -0.00337]** | -0.01238 [-0.02854, +0.00192] |
| 2 | -0.00000 [-0.00922, +0.00938] | -0.01019 [-0.02305, +0.00223] | **-0.00999 [-0.01932, -0.00110]** |
| 4 | +0.00512 [-0.00453, +0.01544] | -0.00469 [-0.01491, +0.00473] | -0.00254 [-0.01136, +0.00582] |
| 8 | +0.00446 [-0.00377, +0.01277] | -0.00141 [-0.01005, +0.00765] | +0.00322 [-0.00465, +0.01134] |

**5m — 패널 490,463행(전 구간), 재표본 2,000**

| k | ETHUSDT (β=1.1050) | SOLUSDT (β=1.4246) | XRPUSDT (β=1.0674) |
|---|---|---|---|
| 0 | 0.00000 [-0.02278, +0.02110] *(+0.84382)* | 0.00000 [-0.03351, +0.03356] *(+0.70840)* | 0.00000 [-0.04048, +0.05309] *(+0.64612)* |
| 1 | **+0.01692 [+0.00887, +0.02504]** *(원계열 -0.01321)* | -0.01183 [-0.02586, +0.00003] | +0.00062 [-0.01671, +0.01481] |
| 3 | +0.00339 [-0.00338, +0.01012] | -0.00170 [-0.01099, +0.00768] | **-0.01171 [-0.02028, -0.00377]** |
| 6 | +0.00450 [-0.00143, +0.01093] | -0.00255 [-0.00985, +0.00420] | -0.00309 [-0.01196, +0.00426] |
| 12 | -0.00148 [-0.00698, +0.00394] | +0.00082 [-0.00485, +0.00680] | -0.00097 [-0.00638, +0.00467] |

**1m — 패널 259,200행(최근 180일, RAM 사유), 재표본 3,000**

| k | ETHUSDT (β=1.1441) | SOLUSDT (β=1.2092) | XRPUSDT (β=1.0259) |
|---|---|---|---|
| 0 | 0.00000 [-0.01895, +0.01854] *(+0.87438)* | 0.00000 [-0.02071, +0.02433] *(+0.83467)* | -0.00000 [-0.02232, +0.02209] *(+0.79474)* |
| 1 | +0.01051 [-0.00039, +0.02050] | **+0.01332 [+0.00018, +0.02851]** | +0.00584 [-0.00470, +0.01596] |
| 2 | **+0.01358 [+0.00528, +0.02192]** | +0.00435 [-0.00787, +0.01559] | +0.00194 [-0.00776, +0.01150] |
| 5 | +0.00198 [-0.00608, +0.01022] | +0.00336 [-0.00743, +0.01874] | +0.00134 [-0.00714, +0.00971] |
| 10 | +0.00641 [-0.00180, +0.01454] | +0.00606 [-0.00249, +0.01540] | -0.00010 [-0.00737, +0.00684] |

**stage 2 (family α = 2.604e-04, 재표본 76,800) — stage 1 생존 7칸의 최종 판정**

| 칸 | stage 1 | stage 2 | 판정 |
|---|---|---|---|
| 1h SOL k=1 | -0.02047 [-0.04093, -0.00003] | [-0.05209, +0.00978] | **not_significant_after_family_correction** |
| 15m SOL k=1 | -0.01501 [-0.02615, -0.00337] | [-0.03201, +0.00215] | **not_significant_after_family_correction** |
| 15m XRP k=2 | -0.00999 [-0.01932, -0.00110] | [-0.02433, +0.00366] | **not_significant_after_family_correction** |
| 5m ETH k=1 | +0.01692 [+0.00887, +0.02504] | — | **family_resolution_unavailable_within_budget** (필요 재표본 76,800 × 블록 6,209 = 4.77e8 추첨 > 남은 예산) |
| 5m XRP k=3 | -0.01171 [-0.02028, -0.00377] | — | 동일(4.77e8) |
| 1m ETH k=2 | +0.01358 [+0.00528, +0.02192] | — | 동일(3.11e8) |
| 1m SOL k=1 | +0.01332 [+0.00018, +0.02851] | — | 동일(3.11e8) |

**읽는 법**: ① beta 제거는 **실데이터에서 실증됐다** — k=0 원계열 상관 0.64~0.87 이 잔차에서
정확히 0.00000 이 된다(12칸 전부). ② family 보정까지 간 3칸은 전부 **기각**됐다. ③ 남은 4칸은
"유의"가 아니라 **예산 안에서 해상 불가**다(정직 표기). ④ 부호가 interval 마다 뒤집힌다
(5m ETH k=1 +0.017 vs 1h SOL k=1 -0.020) — 일관된 lead-lag 구조가 아니라는 방증이고, 5m·1m
의 양(+)값은 원계열 k=1 이 오히려 **음**(-0.013 ~ -0.027, 호가 반동 계열)인 칸에서 나온다.

---

## ④ 합성 검정 3건 (A+ 기준 2·3) — `T/learn/test_cross_symbol_predictive.py`

| # | 테스트 | 무엇을 잠그나 | 결과 |
|---|---|---|---|
| (a) | `test_common_beta_removal_kills_inherited_lag_correlation` | 알트 = 1.0·BTC + 독립잡음이고 BTC 는 AR(1)(φ=0.6) — **진짜 lead-lag 0**. 제거 **전** k=1 상관은 하한 > 0(유의), 제거 **후** 구간이 `lower < 0 < upper`. 추정 β = 1.0 ±0.1. | PASS |
| (a′) | `test_contemporaneous_cell_of_a_residual_is_zero_by_construction` | 잔차와 동시점 앵커의 상관 = 0(±1e-12) — "제거가 실제로 일어났다"의 확인. | PASS |
| (b) | `test_planted_lag_is_recovered_and_the_whole_grid_is_reported` | alt(t) = 0.9·BTC(t−3) + 잡음. 격자 7칸 전량이 반환되고, family 보정(0.0125/7) 아래에서 **0 을 배제하는 칸이 정확히 k=3 하나**. 최대치 선택 없이 회수. | PASS |
| (c) | `test_shifting_the_price_clock_by_one_day_destroys_the_measured_ic` | 심어둔 패널에서 IC 하한 > 0 → **가격 좌표를 하루 뒤로 민 사본**에서 같은 신호의 IC 가 달라지고 하한 > 0 이 사라진다. 좌표를 실제로 소비한다는 뮤테이션 증거(테스트 훅 아닌 **데이터 뮤테이션**). | PASS |

추가로 빠른 경로의 **등가**를 잠갔다: `moment_block_ci` 가 `circular_block_ci` 와 같은 seed·같은
블록·같은 잘림에서 `point/lower/upper/n_eff` 를 1e-9 이내로 재현한다(상관·기울기·평균 3종).
근사가 아니라 등가라는 주장이 테스트로 서 있어야 격자 전량을 빠른 경로로 낸 수치를 신뢰할 수 있다.

---

## ⑤ 계수 판정 — `allocation.conditional_tilt_r` = **0.0 유지 · INCONCLUSIVE**

등재 관문 셋(러너 `_coefficient_verdict` 가 그대로 집행):

1. IC 의 **family-보정 하한 > 0** 인 지평이 있는가 → **없음**(위 표: 양수 IC 는 24h 하나뿐이고 그 구간은 0 을 품는다).
2. 그 지평이 라이브 RS 지평(1·4 H1봉)과 정합하는가 → 해당 없음.
3. 그 지평의 풀링 기울기도 하한 > 0 인가 → **6칸 전부 0 을 품는다**.

→ `{"conditional_tilt_r": 0.0, "disposition": "INCONCLUSIVE", "family_alpha": 0.00208,
"reason": "no live-RS horizon carries an IC lower bound above zero at the family-corrected alpha;
an unmeasured effect stays 0.0 (0-A)", "qualifying_horizons": []}`.
`learn/acceptance.evaluate_partial_acceptance` 로도 같은 자리에 남겼다 — 산출된 축은
`calendar_days=1702`·`n_eff=40,857` 둘뿐이고 나머지 16축은 `metric_not_produced:<field>`
(DSR/PBO/BH-q 산출기 부재) → disposition **inconclusive**.

**다만 침묵하면 안 되는 사실**: 방향은 **음(-)으로 유의하게 측정됐다**(1h·2h·4h 구간이 전부 0
아래). 즉 이 창에서 **양의 tilt 는 μ 를 반대로 밀었을 것**이다. 그럼에도 다이얼을 음수로
뒤집지 않은 이유는 두 가지이며 둘 다 "지어내지 않는다"에 걸린다:

- **지시된 규칙**이 "CI 하한 > 0 인 측정값일 때만 등재, 아니면 0.0 유지 + INCONCLUSIVE" 다.
- **단위가 안 맞는다**: 다이얼은 **R/방향점수**이고 측정된 기울기는 **가격분수/방향점수**다.
  변환식은 `tilt_r = slope / risk_unit_fraction`(R 분모 = `|진입−스톱|/진입`,
  `app/opportunity_gate._intent_risk_unit_fraction`)인데 그 분모는 아카이브 표본에 없다.
  게다가 그 기울기 자체의 구간이 0 을 품으므로, 분모를 구해와도 지금 표본으로는 크기를 못 낸다.
- **peers 보정**: 아카이브는 4심볼(peers=3, 점수 {+1,0,−1})이고 라이브는 5심볼(peers=4, 점수
  {+1,+1/3,−1/3,−1})이다. 두 표본의 기울기를 같다고 보려면 "관계가 **분수 순위에 선형**"이라는
  가정이 필요하다 — 계수를 실제로 옮기는 날 그 가정을 먼저 검정해야 한다(지금은 옮기지 않으므로
  가정이 걸리는 곳도 없다).

따라서 `config/runtime_tuning.example.json` 의 값은 **0.0 그대로**이고, 바뀐 것은 그 옆의
**근거 문장**뿐이다(아래 ⑧).

---

## ⑥ 정책 A/B — **생략**

측정된 계수가 없으므로 비교할 arm 이 없다("tilt 0 vs 측정값" 의 두 번째 arm 이 존재하지 않는다).
지시문 그대로 **측정값이 없으면 A/B 생략**이고, 임의값으로 A/B 를 돌리면 그 순간 직관
하드코딩을 리플레이로 세탁하는 일이 된다. 경로 자체는 확인해 뒀다 —
`replay/driver.run_replay(dataset_dirs, *, config=…, allocation_policy=…)`(현재 `driver.py:664`,
S06 이 편집 중이라 행번호는 유동) 로 러너 스크립트에서 직접 호출 가능하고,
`replay/experiment.py` 는 건드리지 않았다.

---

## ⑦ trial 원장

- 캠페인 1건: `s10_family3_rs_vs_leadlag`(acceptance spec digest = stage-one 기본).
- **trial 행 2건**(둘 다 `mode=research_replay`) — 가설을 **따로** 남긴다:
  - `s10_family3_rs_vs_leadlag:h_rs:e06a7b0ddf82` — hypothesis 에 **격자 6칸**과 family α 0.00208 기재.
  - `s10_family3_rs_vs_leadlag:h_ll:e06a7b0ddf82` — hypothesis 에 **시험 칸 48**과 family α 2.604e-04 기재.
- digests: code `0dc6810d37bb7b94…`(러너+채점 모듈 내용 해시) · data `24c0c65c67c60cbb…`(4 데이터셋 id/digest/창/파일수) · config `e06a7b0ddf8204d7…`.
- 원장 파일 = `%TEMP%\s10_rs_leadlag\s10_trials.sqlite3`(운영 store 무접촉 — `data/auto_trade_runtime/**` 에 쓰지 않았다). 최종 홀드아웃은 **열지 않았다**.

---

## ⑧ 변경 파일 (이 세션 소유 전량)

| 파일 | 성격 |
|---|---|
| `00_auto_trade/src/auto_trade/learn/cross_symbol_predictive.py` | **신규** — 순수 채점기(②). |
| `scripts/analysis/rs_leadlag_study.py` | **신규** — 오프라인 러너(아카이브 직독·격자 전량·trial 원장). |
| `tests/auto_trade/learn/test_cross_symbol_predictive.py` | **신규** — 29 테스트(합성 3종·등가·계약). |
| `00_auto_trade/src/auto_trade/learn/paired_block.py` | `_default_block_length` → 공개 `default_block_length`(+ 사유 docstring), 호출부 1곳·`__all__`. 블록 규칙 SSOT 유지. |
| `00_auto_trade/src/auto_trade/risk/joint_allocation.py` | `conditional_mu_adjustment` docstring: "S10 이 측정할 것" → **측정 결과와 그럼에도 0.0 인 이유**로 교체. |
| `00_auto_trade/src/auto_trade/infra/config.py` | 다이얼 주석 동일 갱신(값 불변, 범위 불변). |
| `config/runtime_tuning.example.json` | `_allocation.conditional_tilt_r` 설명 갱신(**값은 0.0 그대로**). |
| `01_flow_V3/01_observe/Goal.md` | §2.E 에 무기 0·계수 측정 경로·1회차 결과·측정 범위(RS 갈래만) 명시. |
| `01_flow_V3/03_strategy/Goal.md` | 패밀리 ③ 행: 무기 0 유지를 **측정으로 확정**했음과 증거 링크. |

**무접촉 확인**: `P/execute/**` · `P/infra/kill.py` · `P/observe/sources/**` · `P/observe/builder.py` ·
`P/entry/**` · `P/weapons/**` · `P/execution_costs.py` · `P/app/{fees,entry_execution,bootstrap}.py` ·
`P/risk/models.py` · `P/replay/**` · `P/levels/**` · `data/auto_trade_runtime/**` ·
`config/runtime_tuning.json` · `.env` · 봇/`./ctl`. 신규 무기 0 · 신규 주문 경로 0 · 커밋 0.

---

## ⑨ 검증 (출력 인용)

지정 스코프:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
    tests/auto_trade/learn tests/auto_trade/observe/test_market_view.py tests/auto_trade/risk/test_joint_allocation.py
530 passed in 15.41s
```

안전 불변식:

```
& .\.venv-win\Scripts\python.exe scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS
```

전체 회귀:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6894 passed, 1 skipped in 657.79s (0:10:57)
```

(위 지정 스코프 530건은 최종 트리 재실행값이고, 전체 회귀는 문서·주석 편집을 모두 포함한
상태에서 돌렸다. `config/runtime_tuning.example.json` 은 JSON 파싱·값 불변을 따로 확인했다 —
`tilt = 0.0`.)

---

## ⑩ A+ 5 자기채점

| # | 기준 | 판정 | 근거 |
|---|---|---|---|
| 1 | 두 가설이 **별개 산출**로 채점되고 **격자 전량**이 남는다 | **충족** | H_RS 6칸 + 심볼별 18칸, H_LL 60칸(진단 12 + 시험 48) 전량이 JSON·본 문서에 점추정·CI·n_eff·창과 함께. `max|corr|` 복제 0(테스트가 격자 전량 반환을 잠금). trial 행 2건이 격자 크기를 분모로 싣는다. |
| 2 | 공통 beta 제거가 **실증**된다 | **충족** | 합성 (a)(제거 전 유의 → 후 0 포함) + (b)(심은 k=3 회수) + 실데이터 k=0 12칸 전부 0.64~0.87 → 0.00000. |
| 3 | **lookahead 0** + 뮤테이션이 잡는다 | **충족** | 특징은 `t` 이하 마감봉만(창 불연속이면 기권), 표적은 `excess_forward_return` 이 `t`·`t+h` 두 좌표만. 하루 민 가격 시계에서 IC 가 무너지는 테스트 PASS. |
| 4 | 계수는 **측정값 아니면 0 유지** | **충족** | 0.0 유지 + INCONCLUSIVE(+ `evaluate_partial_acceptance` 로 부재 축 16개 명시). 음의 방향은 보고하되 다이얼은 건드리지 않았다. |
| 5 | 정책 효과는 **계좌 단위로만** 주장 | **해당 없음(충족)** | 측정값 부재로 A/B 미실시 — 성과 주장 0건. 이 문서 어디에도 수익·개선 주장이 없다. |

---

## ⑪ 미해결·잔여 위험

1. **H_LL 4칸이 family α 에서 해상되지 않았다**(5m ETH k=1 · 5m XRP k=3 · 1m ETH k=2 · 1m SOL k=1).
   필요 재표본 76,800 × 블록 6,209/4,047 = 3.1~4.8e8 추첨/칸이라 이번 예산(8e8, 앞선 3칸이 5.5e8
   소진)을 넘었다. **"유의"가 아니라 "미해상"** 이며, 재확인하려면 그 4칸만 예산을 키워 다시 돌리면
   된다(러너 인자 `--stage2-block-draw-budget`).
2. **1m 격자는 최근 180일**만 본다(가용 RAM 1.2GB 제약). 5년 창의 분 단위 lead-lag 는 미측정이다.
3. **BNB 부재**로 peers=3 이다. 계수를 언젠가 옮길 때는 "분수 순위 선형" 가정을 검정하거나
   BNBUSDT 데이터셋을 받아 peers=4 로 재측정해야 한다.
4. **tilt 의 `btc_bias` 갈래는 미측정**이다(O5 레짐·H4 구조·taker 기관을 아카이브 위에서 재구성해야
   한다). 이번 산출은 RS 순위 갈래에 대해서만 말한다.
5. **음의 방향을 다이얼에 옮길지는 대표님 판정 사항**이다. 다이얼 범위는 이미 `[-1, 1]`(음수 허용)
   이고 주석도 평균회귀 결과를 예상해 두었지만, 옮기려면 **R 스케일**이 필요하고 그것은 이 표본에
   없다. 다음 단계 후보 = 리플레이에서 `risk_unit_fraction` 분포를 실측해 분모를 만든 뒤,
   음의 tilt on/off 를 `run_replay(config=…)` A/B(Δℓ_d · α 0.0125 · 최소 7일)로 판정.
6. **stale 주석 1건**: `P/app/bootstrap.py:1580` 의 "S10 is the slice that measures it" 은 이제
   낡았다. 그 파일은 **S12 소유**라 손대지 않았다 — S12 종료 후 한 줄 갱신 필요.
7. **검수 채널**: 이 세션은 자체 검증(0-A/0-D + 지정·전체 회귀 + safety)만 수행했다.
   `learn/**` 는 review_priority(learning_loop) 영역이므로 `/deep-review learning-loop` +
   모델-독립 채널(codex/grok) 교차가 **미실시**로 남는다.


## (13) Codex 인수 검수와 통계 계약 교정 (2026-09-09)

**이전 실측은 교정 전 연구 기록으로 보존한다.** 아래 보완 뒤 대형 아카이브를 재실행하지 않았다.
이전 tail/coverage/시간 간격을 근거로 계수를 승격하지 않는다. `conditional_tilt_r=0.0`,
INCONCLUSIVE 유지이며 새 패밀리 ③ 무기·실행 계수를 도입하지 않았다.

역할: Popper(researcher)가 dirty/실행 연결을 지도화, Boole(test-auditor)이 실제 코드와 assertion을
REFUTE, Dewey(worker)가 지정 계산 모듈·러너·테스트 4파일을 보완, lead가 소비 경로·검증 결과를
재대조했다. 탐색과 테스트는 로컬 소스·합성 입력·임시 출력 경로만 사용했다.

| 항목 | 판정 및 반영 |
|---|---|
| 결측 뒤 positional lag 압축 | 채택. 0h/1h/3h/4h 입력의 3시간 차이를 1스텝으로 취급하지 않는다. 실제 좌표 간격을 검증하고, 해당 interval/지평/심볼만 이유·available/used coverage와 함께 INCONCLUSIVE. 나머지 구간은 계속 계산하고 전체 격자/alpha 분모는 유지. |
| 양측 오류예산 | 채택. 각 꼬리에 alpha/tests를 배정하던 값은 양측 합 0.025였다. `tails=2`로 나눠 명목 총예산 0.0125. 개별 bootstrap의 보정 정확도까지 보장한다는 뜻은 아니다. |
| n=2의 양의 구간 | 채택. 두 횡단면 IC·slope가 [0.5,1]이어도 관측 두 개는 재표집 횟수로 늘지 않는다. S05 최소 해상도 + 보수적 유효 표본/완전 블록 수를 만족해야 부호 판정 가능. |
| 선언 기간 과대 계상 | 채택. 실제 짧은 사용 창에 manifest 선언 1,827일을 주지 않는다. 실사용 좌표 coverage와 예상 DatasetSpec 계획 대비 미등재/명시 결측 파티션을 따로 기록. |
| 평평한 봉의 0 나눗셈 | 채택. 라이브 생산자와 같은 기준으로 변동성 0을 `None`으로 정규화. |
| 긴 명시 블록 | 채택. n=3/block=5가 빠른 엔진에서 범위를 벗어나던 반례. 일반·충분통계 엔진 모두 block=3으로 제한. |
| 실험 정체성/결과 덮어쓰기 | 실행 예산·의존 소스 누락 및 고정 JSON 덮어쓰기 채택. stage2 budget·양측 수를 config digest에, 러너/재사용 runtime 소스를 code digest에 반영. 결과 이름은 내용 정체성에 결속, 기존 파일 overwrite 거절. **원장 자체가 덮어써진다는 초기 후보는 기각**: 원장은 기존에도 충돌을 거절했다. |

추가 잠금: 미래 봉 append/mutation에도 과거 feature 불변, 동일 소수 횡단면의 퇴화 판정,
소규모 stage2 예산 경로, 실행 중 소스 변경 거절. 대형 draw나 데이터 다운로드 없이 검증했다.

**실행 결과:** worker의 계산/러너 스위트 **80 passed in 3.41s**(원 29개 포함).
lead 독립 재실행 = `.venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts='' -q
-p no:cacheprovider --basetemp %TEMP%/crypto-v2-s10-integration
 tests/auto_trade/learn/test_cross_symbol_predictive.py
 tests/auto_trade/learn/test_rs_leadlag_study.py tests/auto_trade/learn/test_paired_block.py`
→ **97 passed in 4.31s**. 소스 4파일 compile 및 safety 검사 PASS(worker).

새 runner 테스트 파일은 `tests/auto_trade/learn/test_rs_leadlag_study.py`다. 신규 계획 파일은 없다.
남은 작업은 교정된 실측·BNB/1m coverage와 미해상 셀, BTC bias·R 단위 변환, 정책 A/B다.
bootstrap의 과거 'S10이 앞으로 측정한다' 주석은 '오프라인 연구는 INCONCLUSIVE이고 R 단위 미측정'
으로 정정했다. 통계 구현 보완이 수익성 입증이나 S10 전체 완료를 뜻하지 않는다.

**최종 통합 회귀:** S06·S10·S12 통합 `tests/auto_trade` + Desk + 일일 복기는
**7194 passed, 1 skipped in 629.60s**. 실행 전후 소스·테스트 645파일 변경 0.
명령·공통 증거는 [S12 세션 (12)](session_20260909_s12_total_cost_execution.md)에 기록했다.
