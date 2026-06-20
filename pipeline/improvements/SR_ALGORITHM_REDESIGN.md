# S/R 산출 알고리즘 재설계 (SSOT)

> 발단: 대표님(2026-06-15) — "대시보드 S/R 이 차트(15m/1h/4h/주봉 육안)와 안 맞는다. 경제/퀀트/차트 박사
> 소환해 제대로 된 알고리즘 설계하라." 진입좌표 SSOT = `engine/observe/analysis/sr_levels.py`. codex_required.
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
- **5단 선택**: ~~`select_directional_sr` 을 표시·room·진입 **단일 SSOT** 승격. `select_style_sr` 제거.~~ **→ [§5 superseded] select_style_sr 보존 결정(③ 캠페인 검증).** 실측: `select_style_sr` 이 `zone_scenario.py`·`sr_levels.py` 진입경로에서 소비 중. ③ 캠페인이 "검증된 원시블록=재사용" 원칙으로 의도 보존 확정. 표시=`select_directional_sr`, 진입=`select_style_sr` 역할분리 유지. 불변식 assert `S.center<mark<R.center`.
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
- **P2.5 ✅(2026-06-15, 95139cb)** refresh_fire_coords free-fall 게이트를 selector(list 멤버십)→전 zone pool
  lo/hi 로 center-routing-agnostic 재정의(long=NOT any(z.lo<=m) / short=NOT any(z.hi>=m)). center-routing 시
  가격이 지지밴드 하반부면 false "no_support" skip 나던 것 해소. tp_room 은 all_zones 필터(lo>m⟺저항·hi<m⟺지지
  동치). 회귀핀+1, 회귀 5100. Codex S0/S1=0(thread 019ec763, S2 1=far-below 구조 통과=free-fall 정의 부합·blow-out X).

**═══ 구조 결함 전부 해소(2026-06-15) — 핵심 경로 완료 ═══**
P0/P2/P0b/P2.5 로 대표님 지적(겹침·비상식·차트괴리) + 패널 발견(진입 SUP==RES 퇴화·fire false skip) 전부 교정.
부수효과: **touch_count 포화 95%→median 8%** 자동 해소(P0 small band). 라이브: 밴드폭 0.2~1.7%·역전 0·차트
라운드넘버 정합·진입 SUP==RES 0/12. 전 단계 Codex xhigh S0/S1=0 + 회귀 5100.

**═══ 표시(display) 결함 — nearest 미세스윙 뭉침 (2026-06-15 대표님 재지적, 패널 wkfkd6dvt) ═══**
대표님: "1h/4h 가 현재가에 너무 뭉쳐 보인다, lookback 너무 짧은 거 아니냐." 실측+패널 진단:
- **lookback 짧은 건 사실**(1h 100봉=4일·4h=17일·1d 60봉=2개월, market_data.py:332-335)이나 **늘려도 표시
  nearest 거의 불변**(BTC 1d nearest 60/180/365봉 전부 +0.57%). nearest=argmin|center−mark|=최근 가격대.
- **진짜 원인 = 표시가 select_directional_sr 의 nearest(종종 prominence 0~25%ile 가장 약한 minor swing)만
  그림** → 전 TF 현재가 ±1% 뭉침. 같은 풀에 강한 구조(BTC 4h −3.91%/12.89ATR) 숨음. prominence_atr 산출되나 소비자 0.
- **✅ 표시 fix 커밋(crypto a967e92, V3 4d842ba, 2026-06-15)**: select_significant_sr 신설(reach=8×ATR_TF 내
  prominence 상위, select_directional_sr 무변경) → sr_{15m,1h,4h}_sig_{sup,res} additive export → V3 가 1h/4h 를
  sig(구조) 우선 렌더(15m=nearest 즉시zone, 진입좌표 별도=거울). **진입(zone_scenario) 무변경=display-only(codex 불요).**
  라이브: BTC 4h지지 nearest −0.88%(prom0)→구조 −4.00%(prom14); DOGE 4h저항 +0.80%→+7.05%. 회귀핀+2·5102.
- **⚠️ Phase2(별도·codex-ADJACENT): lookback 확대** — 봉수는 EMA50·시그널 엔진도 먹음(패널 경고) → display-only
  아님. 권장 봉수 15m150/1h300/4h300/1d250/1w150(prominence 분위 n≳25-30). EMA50/엔진 회귀 + codex 후 별도.

- **P3 (refinement, 비시급)** HTF(1d/1w) 병합 OFF + top-N prominence. ⚠️ P0 %-merge-tol 이 이미 HTF megaband 차단
  (1w 밴드 0.27~0.69%price) → 더는 *결함*이 아닌 *정밀화*. P6 forward 후 판단. (sig 표시가 일부 흡수.)
- **P4 (refinement, 비시급)** wick_rejection_count·cross_tf_confluence raw emit. ⚠️ touch_count 포화가 P0 로 해소
  (median 8%=변별 복원) → 시급성 소멸. 강도 가중은 어차피 P6 cohort 후.
- **P6 ✅ 검증 스크립트(04d2875, 2026-06-15)** scripts/analyze_sr_quality.py — sig vs nearest react_rate
  (lookahead 차단, 공개 klines). **결과(BTC/ETH/SOL×1h/4h ~177샘플): 지지 측 sig>nearest 명확**(BTC 4h
  0.59→0.82·BTC/ETH 1h 0.53/0.55→0.72, rand 대비 +lift) = 구조레벨 표시 정당. **저항 혼재·SOL 4h 반례**
  → 파라미터(reach/top_n/측·심볼별) forward 튜닝 필요(enforce-prep). 보편 슬램덩크 아님(정직).
- **Phase2 lookback 분석(2026-06-15)**: EMA20/50 추세라벨이 100/200/300/500봉서 18개 중 0개 변동
  = lookback 이 추세 시그널 안 바꿈. 단 봉수는 volume-profile/fib 전역 소비자도 먹고, sig 표시는 이미
  현 100봉으로 작동(검증) → Phase2 **한계효용 작음+전역회귀 필요 → 보류**(원하면 EMA50/엔진 회귀+codex 후).
- **W/TOL_PCT/DIST_CAP/reach 파라미터 확정** = 위 P6 + forward cohort 후(현재 잠정값, width-cap 등 구조가드는 잠정이어도 안전).
- **봇 재시작(대표님 결정)** = B1~B5 + P0/P2/P0b/P2.5 활성. 대시보드 S/R 즉시 차트 정합. 진입 좌표도 정상화.

## 5. 대표님 결정 갈림길

- 봇 재시작 타이밍: 현 봇은 옛 코드(00:28 기동, sr_levels 미탑재). 재시작하면 B1~B5 + P0/P2 활성(표시 정합).
  단 진입 selector(P0b/P1) 미완 → 진입 경로는 여전히 select_style_sr(작은 밴드라 퇴화 완화되나 잔존).
  권고: **P0b/P1 까지 codex 게이트 통과 후 한 번에 재시작**(churn 최소). 급하면 표시만 위해 선재시작도 가능.
- HTF 처리(P3): 병합 OFF+top-N vs %-cap merge — 권고 직접노출, N 은 forward 검증.
- 파라미터 enforce: 잠정값+observe 병기 측정 후 확정 권장(width-cap 자체는 잠정이어도 안전).
