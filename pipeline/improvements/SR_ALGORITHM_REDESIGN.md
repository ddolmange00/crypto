# S/R 산출 알고리즘 재설계 (SSOT)

> 발단: 대표님(2026-06-15) — "대시보드 S/R 이 차트(15m/1h/4h/주봉 육안)와 안 맞는다. 경제/퀀트/차트 박사
> 소환해 제대로 된 알고리즘 설계하라." 진입좌표 SSOT = `engine/analysis/sr_levels.py`. codex_required.
> 설계 근거 = 박사 3렌즈 패널(workflow waa969y9s) + chartist ground-truth + Codex 교차검증.

## 0. 진단 (라이브 100% 재현 — 공개 GET fapi.binance.com, 4심볼×5TF)

근본 인과사슬:
1. **`_cluster` single-linkage chain-merge** (`price-hi<=tol` 직전 max 와만 비교) → 인접레벨 무한 사슬병합.
   라이브: BTC 15m 166레벨→1밴드(폭 10.9×ATR), 1w 폭=가격의 **59.7%**(ETH 120%, DOGE 107%).
2. 근원 = `tol=0.5×ATR_TF`. 1w ATR=가격 11~23% → 병합창 6~11%.
3. 거대밴드 → 거의 전부 현재가 관통(straddle).
4. **`build_tf_levels` straddle 이중계상** (:257-260 `z.lo<mark→supports` + `z.hi>mark→resistances` = 한 zone 양쪽).
5. **진입경로 `select_style_sr`**(zone_scenario 소비)가 12 style×symbol 중 **10건 지지==저항 퇴화**.
   현재는 zone_scenario straddle 가드에 걸려 진입 *조용히 대량 드롭*(blow-out 아님, 기능 마비).
6. touch_count 95% 포화(강도피처 무력), key_levels 무거리캡(저가코인 major 8~10배).

**"거울 깨짐" 코드근원:** 표시(engine_profile/btc_multitf)는 `select_directional_sr`(정상) / 진입(zone_scenario)은
`select_style_sr`(깨짐). select_directional_sr 은 center-route+id dedup 로 이미 역전 0·차트 ±0.5% 정합.

## 1. 결정된 알고리즘 (박사 3인 합의 + 데이터 판정)

`sr_levels.py` **내부 교체**(계약 GradedZone/TFLevels/SRLevelMap/StyleSR 보존, 신모듈 불요):
- **2단 클러스터링**: chain-merge 폐기 → `gap≤MERGE_TOL ∧ 누적폭≤MAX_BAND_WIDTH` 둘 다 만족 시 병합.
  `MERGE_TOL=min(0.5×ATR, _TOL_PCT×price)`(HTF %캡 지배), `MAX_BAND_WIDTH=W×ATR`(사슬 물리차단).
- **3단 role**: straddle 이중계상 폐기 → **center 단일분류**(center<mark=지지만 / center>mark=저항만). 한 zone 한 리스트.
- **4단 강도**: raw feature 만 emit(가중치 하드코딩 금지 0-A — cohort forward-validation 결정). touch_count(포화)→
  wick_rejection_count 교체, cross_tf_confluence 추가.
- **5단 선택**: `select_directional_sr` 을 표시·room·진입 **단일 SSOT** 승격. `select_style_sr` 제거. 불변식 assert
  `S.center<mark<R.center`.
- **aux 거리캡**: key_levels/round `|p-mark|/mark≤DIST_CAP_PCT`(저가코인 major 비상식 차단).
- **HTF(1d/1w)**: 병합 OFF + prominence 상위 N pivot 직접노출(%-merge 과분할/megaband 양극단 회피).

## 2. 파라미터 (전부 잠정 — P6 forward 검증으로 확정, 직관 박기 금지 0-A)

| 상수 | 잠정값 | 근거 | 확정방법 |
|---|---|---|---|
| `_MAX_BAND_WIDTH_ATR` | 1.0 | 정상밴드 0.16~0.86ATR vs megaband 1.5~3.5+ATR | forward bounce-rate 1.0 vs 1.5 |
| `_TOL_PCT` | 0.004 | LTF 1ATR=0.2~0.4%, 1w ATR=11~23% | HTF 밴드수 분포 + react-rate |
| `_AUX_DIST_CAP_PCT` | 0.15 | 무캡 major 8~10배 | 캡별 잔존 비상식률 0 |
| HTF top-N | 5~12 | HTF 강레벨=소수 고-prominence | touch-then-react 단조 최소 N |
| wick_rejection_tol | 0.15×ATR | BTC1h 하단꼬리11/상단13 분리검출 | family별 강도소스 분리 후 |

## 3. 검증 metric (S/R "품질" 객관측정 — read-only, 봇 무변경)

- #3 width 분포: median≤0.5·p90≤1.0 ATR (1차 게이트, 즉시검증). 
- #4 역전 정합: per-TF 전출력 S.center<mark<R.center 위반=0.
- #1 forward touch-then-react rate vs random baseline (target≫touch_tol·target>stop 비대칭 race 必).
- #2 forward bounce rate: support_bounce_study 5y 60%유지율 baseline.
- #5 strength↔forward 단조성 AUC (conviction AUC0.49 전철 방지).
- 데이터=공개 GET klines leave-future-out 백테(미래누설 0). 합격=#3·#4 필수 + #1/#2 lift>0 유의 + #5 단조.

## 4. 단계 진척

- **P0 ✅(2026-06-15, ac3da68)** `_cluster` chain-merge 차단(gap+width 이중조건) + build_tf_levels merge_tol/max_width.
  라이브: 밴드폭 59~120%→0.2~1.7%, width median 0.00/p90 0.51/max 1.00(합격), 방향성 역전 0. 회귀핀+1.
- **P2 ✅(2026-06-15, ac3da68)** `_raw_aux_levels` key/round 거리캡 15%. (analyze_key_levels 자체 10%필터와 중복이나 round 백스톱.)
- **P0+P2 Codex xhigh S0/S1=0**(thread 019ec763). S2 1=넓은 consolidation 분할 가능(blow-out 아님, SL floor 가드)=P6 검증대상.
- **P0b ✅(2026-06-15)** build_tf_levels straddle 이중계상 폐기 → **center 단일라우팅**(center<mark=지지/이상=저항,
  select_directional_sr 와 동일 규칙). 라이브: select_style_sr SUP==RES 퇴화 **10/12→0/12**, directional 표시 역전 0/12.
  잔존 5/12 "역전"(현재가 감싼 두 작은 straddle 경계겹침)은 born_pct·불변식이 reject(나쁜 진입 X). 회귀핀 재작성
  (test_straddle_band_routed_one_side: disjoint+center 라우팅). 회귀 5099. **Codex xhigh S0/S1=0**(thread 019ec763:
  SUP==RES 구조적 불가·role↔list 커플링 없음 확인).
- **P1 — 선택적化(P0b 가 근본 해결)**: select_style_sr 의 SUP==RES 는 build_tf_levels 이중계상이 뿌리였고 P0b 가 제거.
  P0b 후 select_style_sr 의 max(hi)/min(lo)는 정상 + 진입 enter1=target.hi 에 *적합*(directional 의 center 기준보다
  진입 경계에 맞음). → select_style_sr 제거 불요(유지가 옳음). 표시=directional / 진입=style 로 역할분리 확정.
- **P2.5 ⏳(codex_required, S2 follow-up)** refresh_fire_coords(zone_scenario.py:231/263) 가 fire-시점 entry-side
  straddle 을 nearest_support 로 가정 → center-routing 시 가격이 support band 하반부면 straddle 이 resistance 로
  라우팅돼 nearest_support=None → "no_support" false skip(fail-safe revert·미체결, 빈도 손실). B3a 로직과 center-routing
  정합 재검토 필요(블로아웃 아님=S2).
- **P3 ⏳** HTF(1d/1w) 병합 OFF + top-N prominence 직접노출.
- **P4 ⏳** wick_rejection_count(touch_count 교체)·cross_tf_confluence raw emit(가중치 미적용).
- **P6 ⏳** forward-validation 스크립트 → 파라미터(W/TOL_PCT/DIST_CAP/N) cohort 도출(in-sample 금지).

## 5. 대표님 결정 갈림길

- 봇 재시작 타이밍: 현 봇은 옛 코드(00:28 기동, sr_levels 미탑재). 재시작하면 B1~B5 + P0/P2 활성(표시 정합).
  단 진입 selector(P0b/P1) 미완 → 진입 경로는 여전히 select_style_sr(작은 밴드라 퇴화 완화되나 잔존).
  권고: **P0b/P1 까지 codex 게이트 통과 후 한 번에 재시작**(churn 최소). 급하면 표시만 위해 선재시작도 가능.
- HTF 처리(P3): 병합 OFF+top-N vs %-cap merge — 권고 직접노출, N 은 forward 검증.
- 파라미터 enforce: 잠정값+observe 병기 측정 후 확정 권장(width-cap 자체는 잠정이어도 안전).
