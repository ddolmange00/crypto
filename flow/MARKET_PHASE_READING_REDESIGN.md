# 시장 국면 읽기 재설계 — "반창고 수술" (2026-06-30)

> 대표님 지시(2026-06-30): 새 전략 추가가 아니라 **기존 잘못된 설계·기계적 하드게이트(반창고)를 떼어내고
> 매끄럽게 재설계**하는 *수술*. "반창고에 반창고 덧대기 끝, 더러운 반창고 떼고 완벽한 수술." 하드게이트·
> 하드코딩·기계적 매매 잔재가 남지 않도록 철저히. 자료조사→기존 문제 파악→뗄 건 떼고→매끄럽게.

## 0. 문제 정의 (포렌식 확정, session_20260630 거래분석)
봇이 **시장 국면(phase)을 못 읽어 *틀린 국면에 진입***:
- **하락 초입**(추세시작·모멘텀↓) → 숏쳐야 하는데 → "지지선 닿음 → 롱"(칼날 잡음). 실증: NEAR 1.901 롱→
  -4.5% 추락(계속 하락=숏자리), XRP 동일.
- **하락 끝물**(capitulation·바닥) → 롱쳐야 하는데 → 초입에 이미 롱쳐 손절나고 끝물엔 못 들어감.
- 봇은 **"지지 닿음=롱" 한 가지만 안다.** "이 지지 접근이 초입 붕괴(숏)냐 끝물 바닥(롱)이냐"를 못 읽음 = trend-phase 盲目.
- 부수: scale-in 미작동(11건 전부 leg1-only, leg2 미체결) → 회복가능 눌림(SOL -2.9%→회복)도 단발 손절.

**근본 3대 (대표님):** ①시장을 제대로 못 읽음 ②추세 시작 감지 못함 ③문제 생기면 하드코딩 차단만(반창고),
근본 안 고치고 기계적·딱딱.

## 1. 수술 원칙
- **새 하드게이트 추가 금지.** 흩어진 시장읽기 조각을 *하나의 일관 엔진*으로 결합(국면→방향→시나리오).
- **반창고 제거:** 증상 막으려 사후 추가된 기계적 하드블록/직관 임계를 식별해 떼고, 근본 설계로 대체.
- **방향=국면 주도:** 초입=추세추종(붕괴면 숏), 끝물/소진=counter(바닥이면 롱). 같은 하락도 국면 따라 방향 반대.
- **진입=구조 앵커 계획:** "큰 HTF 지지 닿으면 롱" / "1차 적당 + 큰지지까지 기다렸다 2차 비중추가" — 단발 반응 X.
- 수치=0-A(문헌/구조 근거), 직관 박기 금지. order-path → 2-lens 검수. 안전 불변(실거래차단·kill).

## 2. 자료조사 (3-에이전트 병렬, 채워질 예정)
### 2-A. 반창고/하드게이트 전수 inventory (af8b2a4 완료)
⭐ **구조 발견: 진입 2경로, fill은 한쪽만.** (A) scan candidate-loop(scan.py:535~1312)는 `continue`로 끝나
**신규 발주 안 함** — enqueue는 그 위 build_entry_decision(:727)에서. (B) scenario-watcher fire-path
(`_maybe_scenario_pass`→pipeline→scenario_fire→executor.execute_signal)가 **실제 fill 경로.**
→ **scan-loop 게이트 대부분이 이미 dead/observe 반창고 잔해** (alt/micro/adx/news/skew/score_delta/
entry_distance_floor = 전부 enqueue 하류라 신규 fill 영향 0; P1b서 이미 observe 전환).

**뗄 후보 우선순위:**
- **P1 (즉시 제거, behavior 무변경 — dead/observe 잔해):** scan-loop enqueue-하류 게이트 전부
  (alt_gate·micro_gate·adx_gate·news_gate·IMP-054 skew·score_delta) + entry_distance_floor(fire-path dead) +
  setup_quality_gate(fire engine="ZoneScenario"→verified_profile False 추정 dead, ⚠️실확인 필요). 기록 필요시 shadow.
- **P2 (binary→score 합류 — score-ensemble 일관성):** vol_of_vol_freeze(executor:450 유일 잔존 binary 품질veto)·
  reversal_entry_gate·sr_entry_gate(binary block + carve-out 누적=binary 틀렸다는 신호).
- **P3 (churn 억제 반창고 — 근본 해소 후):** scenario_queue cooldown/dedup margin/fire_block_abort_N·
  _filter_macro_override(패치 위의 패치 — FearGreed=의견생산자면 confluence.score 가중으로 흡수가 도리정합).
- **제거 금지(근본·안전):** born_pct·straddle·coord·RR<1(enqueue+D2)·fee_edge·classify_grade(P1a)·duplicate/
  maker guard·kill/risk·entry_reprice(학습오염 치료).
- 0-A 의심 하드코딩: `_TP2_EXTENSION=0.5`(scenario_fire.py:26, 근거 미기재).

### 2-B. 시장읽기 조각 매핑 (a348338 완료)
⭐ **국면→방향 director는 *의도적으로* 부재(도리#1).** 방향(side)=100% setup 주도(각 엔진 evaluate emit).
regime·MSS·approach·divergence 전부 *뒤*에서 점수가중(soft)·사이즈·observe·일부 음(veto)로만 개입.
- **추세전환 *감지*는 풍부히 존재**(`trend_reversal.py`: BOS/CHoCH·early/confirmed·bullish/bearish flip·TF별·
  short/long horizon). **그러나 낭비됨** — 출력이 ① 반대진입 차단(reversal_entry_gate) ② 보유 무효화(mss_4h)로만.
  **bearish_flip 감지해도 숏을 *생성* 안 함.** = 감지 O, 액션 X.
- HTF 다단계: zone_scenario enter2(더깊은 지지 2차평단) 존재하나 *동일방향 평단*이지 국면전환 plan 아님.
- ⚠️ **도리#1 정합 필요(정책 갈림길):** 현 부재는 버그 아닌 명시 설계("방향=setup, regime soft, hard-veto 금지").
  과거 regime 하드-veto가 진입 다 죽이던 것 교정 → **과교정**(이제 phase 감지가 veto만, 생성 못함).

**매끄러운 해법 (도리#1 충돌 회피, 양의 형태):**
1. **trend_reversal confirmed flip → *양의 시나리오 승격*** (차단전용→생성): bearish_flip+저항접근→숏 시나리오
   enqueue. "초입 숏"의 핵심.
2. **phase→setup 엔진군 활성 routing** (regime_preset_selector 확장): 하락초입→breakdown/숏 setup 우대,
   끝물→반전/바운스 setup 활성. 방향은 여전히 setup이 생성, phase는 "어느 setup 켤지"만.

### 2-C. trend-phase 감지 SOTA (add1b42 완료)
⭐ **부품은 전부 repo에 있다 — 빠진 건 "합성층 + 방향매핑" 하나.** SOTA가 기존 자산과 1:1 대응:
- **국면 분류**: Wyckoff 4국면(accum→markup→distrib→markdown). repo=regime_cell stage 근사·wyckoff_spring/utad·volume climax.
- **하락 초입 감지**: CHoCH(반전, HL 하향 2연속 종가)→BOS(확정, LL 종가) 상태기계. repo=`trend_reversal.py`(swing break+EMA cross+RSI shift, early_warning/confirmed) = CHoCH/BOS 등가물.
- **끝물 감지**: RSI<30 + climax vol + 강세 다이버전스(price LL·RSI HL) + panic wick → 상향 CHoCH 확인. repo=`detect_capitulation_breakdown`+`divergence`+`volume_analysis`. (on-chain MVRV/NUPL=BTC 멀티위크 전용, intraday 부적합→daily_bias 매크로만.)
- ⭐⭐ **국면→방향 핵심 = Hurst.** H>0.55=추세(추세추종) / H<0.45=레인지(역추세) / 0.45~0.55=관망. **"High ADX + Low Hurst" = 추세소진 정량시그니처** = *초입(ADX↑Hurst↑)*과 *끝물(ADX↑Hurst↓)*의 구분. repo `classify_trend_range`(regime_classifier.py:127)가 **이미 ADX·Hurst·VR·ER 4축 동일임계 산출** — 단 trend/range만 내고 *exhaustion 미구분* + observe.
- **구조 다단계**: 감소형 50/30/20·합산≤2%리스크·추가는 "추세확정 후"(2x리스크증분 유리이동). repo=decreasing 테이퍼(P2§b a42d945)+blended-RR — 단 phase-blind.

**진짜 갭(MISSING):** ① 부품 잇는 **연속 TrendPhase state**(distribution→markdown_early→capitulation→bottoming) ② **capitulation 소진→롱 재활성 전이**(현재 차단 only=끝물 롱 못 들어감의 근본) ③ **High-ADX+Low-Hurst 소진 명시탐지** ④ ladder 2/3차 phase-gate.

---

## 3. 설계 — "TrendPhase 합성층 → 방향정책 → 구조 다단계" (B-1, 도리#1 정합)

### 3-1. TrendPhase state (신규 SSOT, *부품 흡수* — 신설엔진 금지)
연속 국면 state dataclass 1개. 기존 부품을 **합성**(난립 금지):
- 입력: regime_classifier(ADX/Hurst/VR/ER)·trend_reversal(CHoCH/BOS)·approach_character(capitulation)·divergence·volume climax.
- 국면: `accumulation / markup / distribution / markdown_early / markdown_mid / capitulation / bottoming`.
- 핵심 전이(정량):
  · markup→distribution: 약세 다이버전스 + 상단 거부.
  · distribution→**markdown_early**: 약세 **CHoCH 확정**(HL 하향 2연속 종가) + H>0.55. ← "하락 초입"
  · markdown→**capitulation**: RSI<30 + climax vol + 급락(6봉≤-3%) + **High ADX + Low Hurst**(소진). ← 끝물 진입
  · capitulation→**bottoming**: 강세 다이버전스 + **상향 CHoCH** + 거래량 감소. ← "끝물 바닥 확인"
- **lookahead-free**: 확정봉만(trend_reversal.py 도리). phase 라벨이 미래봉 미참조(S0).
- ⭐ **접지 검증(0-A, 2026-06-30)**: `classify_trend_range`(regime_classifier.py:127)가 dict `{trend_range, adx, hurst, vr, er, trend_range_4ax}` 반환 — **신규 계산 0**. 소진 시그니처 = `adx > _ADX_TREND(25)` AND `hurst < _HURST_RANGE(0.45)`(regime_classifier.py:61-64 상수). 초입 = `adx>25 AND hurst>0.55`. 두 값 다 이미 산출·반환 중 → 합성층은 이 dict + trend_reversal(CHoCH/BOS) + approach_character(capitulation) read만으로 phase 도출.

### 3-2. Phase→방향정책 (B-1: phase가 방향 *강제 안 함*, setup *활성/승격*)
도리#1("방향=setup") 보존하며 phase는 ① setup 엔진군 활성 routing ② 감지된 전환을 *양의 시나리오 승격*:
| 국면 | 정량 시그니처 | 방향정책(setup 라우팅) |
|---|---|---|
| markdown_early/mid | CHoCH/BOS 하향 + H>0.55 + ADX↑ | **숏 setup 활성/우대, dip-롱 차단** (초입 롱 = 현 손실 근본) |
| capitulation | RSI<30+climax+High ADX+Low Hurst | 숏 청산 우대, **롱 준비(아직 진입X=낙하칼)** |
| bottoming | 강세 다이버전스+상향 CHoCH+vol↓ | **롱 setup 재활성**(capitulation_guard 2-state 해제) ← 끝물 롱 |
| accumulation/range | 0.45<H<0.55, ADX<20 | 레인지 fade or 관망(사이즈↓) |
| markup | BOS 상향+H>0.55 | 롱 setup 활성, dip-숏 차단 |
- 구현: ① `trend_reversal` confirmed flip → 숏/롱 *시나리오 생성*(현 차단전용 승격) ② regime_preset_selector 확장(phase→engine군) ③ `support_dip_long` capitulation_guard **2-state**(진행=차단 / 소진+CHoCH=재활성).

### 3-3. 구조 다단계 (phase-gated ladder)
1차=HTF 구조 앵커(zone_scenario 좌표 SSOT, 이미 존재). 2/3차=**phase 확정 후**(bottoming 확인 / BOS 추세확정)에만 — 감소형(P2§b)+blended-RR(P2§b) 재사용. "1차 적당+큰지지 2차 비중추가"(대표님) = bottoming 확정 시 leg2.

### 3-4. 떼어낼 반창고 (수술 — 2-A 우선순위)
- P1 즉시(무위험 dead): scan-loop alt/micro/adx/news/skew/score_delta·entry_distance_floor·setup_quality_gate(dead 확인 후).
- P2 binary→score: vol_of_vol_freeze·reversal/sr binary(단 reversal은 phase층이 *양의*로 흡수).
- TrendPhase층이 흡수: `_filter_macro_override`(FearGreed)→phase가 끝물에만 contrarian 활성하면 불필요·approach_panic→phase capitulation으로 통합.

## 4. 구현 슬라이스 (설계 후, 각 2-lens)
- **S0 청소** ✅ 완료(2026-06-30): scan candidate-loop 의 alt_gate(IMP-052)·micro_gate(IMP-055)·
  adx_gate observe 블록-로그 + shadow 기록 제거(순수 observe·live consumer 0, safety-reviewer 검증).
  stale 주석 교정(reverse_exit default OFF→ON). **보류**: news/skew/score_delta(=reverse_exit default-ON
  live consumer) + entry_distance_floor/LLM entry_params(헬퍼가 loops.py fire 경로서 live + W3 대표님
  승인 vestige). 풀 pytest = 기존 flaky 3 외 신규 회귀 0.
- **S1 TrendPhase state** ✅ 완료(2026-06-30): `engine/observe/regime/trend_phase.py`
  (`classify_trend_phase`→`TrendPhaseState{phase, phase_bias∈[-1,1], confidence, direction, adx, hurst,
  is_exhaustion, reversal_*, capitulation, ...}`). 부품 흡수(regime_classifier+trend_reversal+
  approach_character+capitulation), 신규 계산 0, lookahead-free. MarketSnapshot.trend_phase 필드 추가 +
  scan 루프 per-symbol compute+inject+log 배선. 단위테스트 9개. 데모 검증: 하락초입+dip→markdown_mid
  (short_favored)·강한상승→markup(long_favored)·레인지→bias≈0.
  ⚠️ **캘리브레이션 교훈**: 크루드 RSI<35/>65 oversold/overbought override 시도 → 추세장 RSI 상시극단·
  레인지 오발화로 역효과(강상승을 distribution, 레인지를 capitulation 오분류) → **기각**(=대표님이 없애려는
  기계적 RSI 딱딱게이트). capitulation/distribution 은 패닉·소진(detect_capitulation_breakdown·panic
  approach·High-ADX/Low-Hurst) 신호로만 판정. 끝물 바닥(bottoming)은 *확정 bullish CHoCH 필수*
  (낙하칼 76.9% 회피, SOTA) — 실데이터 capitulation breakdown 이 잡음(매끄러운 합성하락=markdown 정상).
- **S2 phase→방향 routing** — (a)·(c) ✅ 완료(2026-06-30), (b) 보류:
  - **(a) dip-long 억제** ✅: `engine/execute/execution/trend_phase_size.py` `trend_phase_size_factor` —
    역국면(long↔숏우호 markdown / short↔롱우호 markup) down-only 사이즈 축소(데드밴드 0.3, floor 0.3,
    markdown_early+long→0.3x). executor combined_mult 배선. 방향 veto 아님(도리#1, size만). 테스트 9.
    ⚠️ fire-time zone_aux 가 아니라 *사이징 채널*에 배선 — zone_aux 는 도리#1 로 방향성 입력 enforce 금지
    (품질/추세강도만), phase 는 방향성 → 사이징 소프트 채널(confluence_boost/style_regime 와 동류)이 정합.
  - **(c) 끝물 롱 재활성** ✅: `support_dip_long_signal` capitulation_guard 2-state — 진행중 차단 유지,
    **bottoming(확정 bullish CHoCH+RSI회복) 시 재활성**. 테스트 4(+rollback env).
  - **2-lens 검수(safety+quant) 반영**: S0=0. 공통 finding Q7a — bottoming 을 **KIND_CONFIRMED bullish flip
    한정**(early_warning=dead-cat 통과 위험, 76.9%). 비대칭(bearish 억제=early 허용, bullish 재활성=confirmed만).
    + Q4 dead `is_initiation_trend` 제거. S3(Q1 markdown_early↔capitulation 우선순위·Q6 size 중첩)=Stage-2 cohort.
  - **(b) 추세 초입 진입 *생성* (대칭)** ✅ 완료(2026-06-30, 대표님 교정: "초입 숏" 편중 아닌 *맞는 방향*):
    `engine/decide/signal/trend_initiation_signal.py` `TrendInitiationSignalEngine` — snapshot.trend_phase 의
    **확정(KIND_CONFIRMED) flip + phase + bias 부호 삼중정렬** 시 생성: 하락초입(confirmed bearish+markdown_early+
    bias<0)→숏 / 상승초입(confirmed bullish+bottoming/markup+bias>0)→롱. SL=ATR(1h)±1.5x, TP=1.5R/2.5R,
    swing(추세-라이드, adaptive_time_stop 이 추세-alive 연장으로 보호). scan all_engines + **ALWAYS_ON_META**
    (모든 preset 상시 가동 — TRIPLE_CROWN 3엔진 한계 해소) + 레지스트리 4곳(known/sl_basis/profile). 테스트 11.
    **2-lens 검수 반영**: S0=0·S1=0. dead `markdown_mid` 숏 제거(via-negativa, Q1). 자기-사이즈-자해 REJECTED
    (정렬구조라 trend_phase_size_factor 항상 1.0). S3 defer(thesis_type 명시등록·1h ATR whipsaw)=Stage-2 cohort.
- **S3 ladder phase-gate** ✅ 완료(2026-06-30): leg2(분할진입 추가) **phase-gated 취소** — "큰 지지까지
  기다렸다 2차 추가" 하되 그 지지/저항이 *확정 붕괴/돌파* 중이면 추가 안 함(anti-martingale 강화, 대표님
  "왜 자꾸 1차진입해서 손절"). `trend_phase.is_confirmed_counter_flip(trend_phase, side)`(확정 CHoCH 역행만
  — 임계 fiddling 0) → `pending_maker_cancel.evaluate_cancel` 에 `phase_counter_flip` 추가(parent_flat/
  kill/TTL/side_flip/tp1 *다음* 순서, 우선순위 보존) → lifecycle cancel-pass callable(loops 가 _last_snapshots.
  trend_phase 공급, env CRYPTO_LADDER_PHASE_CANCEL_ENABLED default ON). **de-risk only**(취소만, 노출 증가 0).
  테스트 11(헬퍼 5 + cancel-gate 5 + backward-compat 1). 안전검수 진행.
- 수치=문헌 prior(H 0.45/0.55·ADX 20/25 = repo 동일), Stage-2 cohort 정합.

## 4. 구현 슬라이스 (설계 후)
> 반창고 제거 + 일관 엔진 배선. order-path 슬라이스마다 2-lens. (TBD)

## 진행 로그
- 2026-06-30: 대표님 수술 지시 + 본 SSOT 골격. 자료조사 3-에이전트 가동(반창고·조각·SOTA). 다음=결과 종합→설계.
