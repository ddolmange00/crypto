# Slice 2b 설계 — chandelier(post-TP1) A→A' 동적 트레일

> 대표님 2026-07-08 Q1: "기존 폐기 아님 — 괜찮은 아이디어는 쓰되 A→A'로 갈아엎기. LLM 동적 실시간
> 관리는 좋으니 유지. 하드코딩식이면 **진짜 동적으로 시장/심볼 데이터 기반**으로 바꾸되 **LLM 참여 유지**."
> 지형 매핑 = researcher(session3). 이론 근거 = investigate researcher(진행중, ADX→mult 매핑 grounding).

## 착수 게이트
- **상위 문제:** post-TP1 chandelier mult = 하드코딩 heuristic 4단(env 3.0 → engine/style dict "GPT-Pro 직관"
  → vol factor → LLM override). engine/style dict 가 라이브 시장상태 무관 정적 lookup = 대표님 불만.
- **시스템 계층:** manage(chandelier_stop) · execute(exit_profile) · learn(LLM trail context, 이미 rich)
- **공통 계약:** peak-anchor·ratchet no-retreat **불가침** 유지 / 하드코딩 mult → 데이터 유도 / LLM 참여
  유지·강화 / **forming 봉 금지(마감봉만, lookahead S0)** / 중복 함수 금지(ADX·swing SSOT 재사용)
- **검증:** pytest + 2-lens(stop_loss/exit S0) + import
- **경계:** ratchet no-retreat·실거래차단·kill·심볼제한 불변. BE trigger(exit_profile resolve_be_trigger_r)는
  **손대지 않음**(W3 2026-07-08 실측 mfe_path 로 이미 데이터 grounded — "직관" 아님).

## 현행(A) mult 체인 — file:line
`chandelier_stop.apply_chandelier_trailing`(249-301): `mult` = 4단 곱/override →
`compute_chandelier_sl` = recent_high − atr×mult(long).
1. `get_atr_mult()` env base **3.0** (66-68) — 하드코딩.
2. `resolve_chandelier_mult(engine, style, base)` (exit_profile.py:75-83) — **engine/style dict "직관"**(30-64). ← 교체 타깃.
3. `_apply_vol_state_to_mult`(220-246) → `chandelier_vol_factor`(threshold_resolver.py, calm0.85/panic1.60) — 이미 데이터 유도(유지).
4. `resolve_position_mult`(80-108) — LLM `trail_atr_mult`(IMP-121, clamp[1,4]) override(유지·강화).

## A' 설계 — 핵심 결정

### ① engine/style 정적 dict → **ADX 추세강도 적응 base mult** (per-symbol·per-tick 데이터 유도)
- 원리(post-TP1 러너 관리): **강추세(high ADX) → 와이드 트레일**(모멘텀 러너 안 털리게) / **약추세·chop
  (low ADX) → 타이트 트레일**(되돌림 전 이익잠금). TP1 이미 도달 = 트레이드 성공 후 러너 관리라 *진입
  엔진 thesis 보다 라이브 추세강도*가 트레일 폭 결정에 적합.
- 매핑: `base_mult = tight + (wide − tight) × clamp((ADX − adx_lo)/(adx_hi − adx_lo), 0, 1)` (선형 보간).
- **ADX SSOT 재사용**: `engine.observe.analysis.indicators.adx(highs, lows, closes, period)`
  (funding_contrarian·snapshot_builders 공용 — 신설 X). 입력 = `candles_by_symbol`(15m, **이미 pre-TP 트레일용
  배선됨** — 재사용). **마감봉만**(forming 봉 제외 → lookahead 회피, drop_forming 사이드카 정합).
- **파라미터(⏳ 이론 researcher grounding 대기)**: `tight_mult`·`wide_mult`·`adx_lo`·`adx_hi`. 잠정 =
  현행 dict 범위(1.5~3.25)·ADX Wilder 표준(25=trending). **연구 근거 확보 후 확정**, env 파라미터로 노출
  (파라미터=허용) + forward 튜닝. 하드코딩 추측 금지(0-A).
- **fallback(graceful)**: candles/ADX 미가용 → 기존 engine/style dict(resolve_chandelier_mult) 로 폴백
  (거동 degrade 안 함). 즉 dict 폐기 아님 = **fallback prior 로 강등**(대표님 "괜찮은 아이디어는 쓰되").

### ② vol_state factor (③단) — 유지
이미 데이터 유도(chandelier_vol_factor). ADX base 위에 곱 유지. 단 ADX(추세축)와 vol_state(변동성축)
직교 확인 — 이중적용 과대감쇠 여부는 이론 researcher §3 로 검증(ATR 자체가 vol 정규화라 중복 우려).

### ③ LLM override (④단) — 유지·강화
LLM 은 이미 rich 컨텍스트(regime_metadata·TFState adx/rsi/ema·MicroSnapshot funding/OI/OBI/liq,
context_builder.py:116-134 + loops.py:1612-1642) 받고 `trail_atr_mult` setattr(action_executor.py:561).
A' 에서 LLM override 는 **ADX-adaptive base 위에 최우선 override 로 유지**(resolve_position_mult 경로 불변).
"강화" = LLM 이 산출하는 동적 base 와 일관되게, 정적 3.0 이 아니라 ADX-base 를 fallback 으로 보게 함.

### ④ 배선
`position_monitor.py:1489` chandelier 호출이 현재 `vol_state` 만 전달 → **candles 추가 전달**
(`candles_by_symbol.get(symbol)`, 이미 check_and_act 파라미터로 존재). `apply_chandelier_trailing`
시그니처에 `candles` 추가. ADX 계산은 chandelier_stop 내부(또는 exit_profile 동적 resolver)에서 SSOT adx 호출.

## 불가침(유지) 뼈대
- `update_position_sl_ratchet`(chandelier_stop.py:174-209) no-retreat — 동적 mult 가 SL 완화 방향 산출해도
  ratchet 이 최종 거부(S1 안전). **동적화가 이 경로 우회 금지.**
- `update_recent_extreme` peak-anchor(151-171) — 유지.
- fail-closed clamp [1.0,4.0](41-42, resolve_position_mult) — 유지.

## 슬라이스 순서(거동보존 우선, §7-8⑤)
1. **동적 resolver 함수 추가**(exit_profile 또는 chandelier_stop) — ADX-adaptive base, fallback=기존 dict.
   단위 테스트(ADX 고/저 → wide/tight, 미가용 → dict fallback). **이 단계는 배선 전 = 거동 무변경.**
2. **배선**(position_monitor 호출 + apply_chandelier_trailing 시그니처 candles) — 거동 변경 → 2-lens REFUTE.
3. 파라미터는 이론 researcher grounding 확정 후.
4. exit_profile dict 테스트(test_exit_profile) 는 fallback 경로로 유지(폐기 아님) — 재작성 최소.

## ✅ 이론 researcher 종합 → 설계 **개정**(2026-07-08, 다출처 교차검증)

**§7-2 근거검증 결과 — 하드코딩 동적 매핑의 load-bearing 근거 반증됨:**
1. **ADX→mult 매핑 = load-bearing 불가.** ADX 임계 25는 "추세 존재" 판정용이지 stop-폭 캘리브레이션 아님.
   매핑 방향 문헌 상충(vendor 강추세→와이드 vs Adaptive SuperTrend vol-기반). "+22%/Sharpe+0.73" 전부
   블로그 단발·방법론 미공개 = UNVERIFIED. → **ADX 임계 룩업 폐기.**
2. **Kaufman Efficiency Ratio(ER) > ADX** — 연속 trendiness(0=chop~1=순수추세), 이진 임계 없음 → mult
   매핑에 원리적. `ER = |net change| / Σ|bar Δ|`. **ADX 대신 ER 채택.**
3. **⭐ 유일 peer-reviewed 앵커 = Kaminski & Lo (2010, J.Financial Markets)**: 트레일 stop edge 는
   **레짐 조건부** — 모멘텀/양의 시계열상관에선 stopping premium 양수, 랜덤/평균회귀에선 음수.
   → **"강추세→느슨(주행) / 추세소멸→타이트(반납방지)" *방향 원리*는 학술 지지**(부호는 앵커 가능).
   단 **구체 magnitude·임계는 앵커 불가**(튜닝 대상).
4. **vol_state × ATR 이중적용 = 이중계상 리스크**(ATR 이미 vol 정규화). 기존 chandelier_vol_factor 는
   default OFF(observe). → **ER-추세축 단일만 도입, vol 축과 곱하지 않음**(curve-fit 회피).
5. **동적 vs static 우위 미검증**(단일출처 백테는 오히려 트레일 열위) + **과최적화 1순위**. → walk-forward
   OOS 로만 확정. 단 대표님 anti-dormancy 도리([[feedback_no_dormant_finish_and_integrate]]: "검증후켜기"
   핑계 금지)라 **OFF-dormant 금지** → 라이브 투입하되 magnitude 는 관례값·단일축·forward-watch.

### 개정 설계 (research-aligned)
- **ADX → ER 로 변경**: `resolve_dynamic_trail_mult` = ER(마감봉 candles) 로 `mult_lo`(chop)~`mult_hi`(추세)
  **선형보간**. 방향 = Kaminski-Lo 앵커(고ER→wide). ER util 은 `technical.py`에 신설(부재 확인 시 — 간단
  primitive, 중복 아님). **candles = 이미 배선된 candles_by_symbol(15m 마감봉)** 재사용.
- **magnitude(mult_lo·mult_hi) = 관례값**(Le Beau 3.0 center, 스타일 2~3.5 범위) env 노출·forward 튜닝.
  load-bearing 아님 명시. 기존 dict 범위(1.5~3.25) 내로 bound(급변 방지).
- **단일축**: vol_state 곱 stacking 안 함(이미 default OFF 유지). ER-추세 하나만 검증.
- **seam 재사용**: `resolve_position_mult` clamp [1.0,4.0] 재사용. LLM override 최우선 유지.
- **engine/style dict → fallback**(ER 미산출 시). 라이브 default = ER-adaptive(대표님 갈아엎어 + anti-dormancy).
- **forward-watch(gate 아님)**: MFE capture vs prior + walk-forward OOS 는 후속 검증 항목(shipping 차단 아님).

### ⚠️ 대표님께 보고할 nuance
동적 트레일의 *우위*는 학술 미검증(오히려 열위 증거도 단일출처 존재), curve-fit 1순위. **방향 원리만
앵커(Kaminski-Lo), magnitude 는 관례값+forward 튜닝.** 즉 "확실히 더 좋은 최적값으로 교체"가 아니라
"원리적으로 옳은 방향 + 튜닝가능 구조로 교체". 기대치 정직화.

## ✅ 구현 완료 + 2-lens REFUTE 반영 (2026-07-08)
- **구현**: `exit_profile.resolve_dynamic_trail_mult(candles,...)→(mult, used_dynamic)` — ER 보간 +
  fallback dict. `chandelier_stop.apply_chandelier_trailing(candles=...)` 배선. position_monitor candles 전달.
- **ADX→ER 확정**: 설계는 ADX 논의했으나 구현은 `regime_classifier.efficiency_ratio`(연속 [0,1], SSOT 재사용,
  임계 불요). 기능 등가·더 단순(quant note).
- **2-lens 둘 다 S0=0 apply now.** lookahead 부재 확정(drop_forming default ON=마감봉, 비학습, ratchet 보호).
  반영한 findings:
  - **(quant S2 §3-J) lo>hi 오설정 방어**: `min/max` 정렬 → 방향 역전(강추세→타이트) 원천차단.
  - **(safety S2/f) ER × vol 이중 적응층 분리**: vol_state default ON 발견 → ER 동적 활성 시 vol 곱 **skip**
    (단일 적응축, forward 귀속 오염·curve-fit 회피). fallback(dict) 경로엔 vol 유지(거동 보존).
  - **(safety S2/d) scalp 급완화 완화**: `mult_lo` 2.0→1.5(구 dict tight floor 일치). 범위 [1.5,3.5]⊂[1.5,3.25 dict].
  - **(quant note) clamp [1,5]→[1,4]**: D6/LLM 천장 일관, HI 오설정도 4.0 상한.
  - **(safety S3/e) 로그**: 정적 `get_atr_mult()` 표기 → "ER-동적 trail"(오도 제거).
  - defer(S3): closes 필터 인접성(발생확률≈0), 설계-구현 ADX/ER divergence(기록됨).
- **테스트**: exit_profile 8건(강추세 3.5/chop 1.5/lo>hi가드/clamp/fallback/OFF/used_dynamic) +
  chandelier 3건(ER→SL 관통·vol-skip·no-candles fallback). 관통 검증(false-comfort 아님).
- **신규 env(파라미터=허용)**: `CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED`(default ON)·`_MULT_LO`(1.5)·`_MULT_HI`(3.5)·
  `_ER_WINDOW`(20). magnitude=튜닝 대상(load-bearing 아님).
- **forward-watch(gate 아님)**: ①scalp 트레일 급완화 MFE capture ②ER 단일축 효과(vol 재합류 판단) ③walk-forward OOS.
