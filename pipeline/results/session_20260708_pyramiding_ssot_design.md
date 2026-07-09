# Slice D 설계 — 불타기(pyramiding) SSOT 통일 + 대표님 4조건

> 대표님 불타기 정의: **모든 포지션 수익중 + 추세건강 + 뉴스우호 + 살짝 꺾였다 반등확인 → 추가.**
> 뉴스 = **악재면 차단만**(대표님 2026-07-08, negative veto — 도리 "뉴스≠진입게이트" 정합).
> 지형 매핑 = researcher(session3). 2차진입(물타기, 평단 아래)·E(승격)와 **별개 기능**.

## 착수 게이트
- **상위 문제:** 대표님 불타기(4조건) 미구현. dormant 경로 3개(scan `evaluate_addon`=R+persona+signal재발화 /
  monitor `check_pyramid`=%-profit / LLM ADD)가 **결정 로직 이원화**(트리거·qty·SL-raise 상이).
- **시스템 계층:** manage(pyramiding_engine·style_manager·position_monitor) · decide(scan) · observe(reversal_candle)
- **공통 계약:** 결정 SSOT 하나로 통일(3번째 경로 금지) + 대표님 4조건 게이트 + 코드 활성(env=무기 on/off는 허용) +
  SL-raise·total cap·tier cap 유지 · **실주문 안전은 이미 SSOT**(submit_order_with_risk_gate 관통)
- **검증:** pytest(+3경로 대조 회귀) + 2-lens(position_sizing/execution S0) + import
- **경계:** 실거래차단·kill_switch·F9-a blended add-on 청산버퍼·abs notional·tier cap 불변

## 지형 요약(researcher, file:line)
- **실행/안전 = 이미 SSOT**: 3경로 전부 `risk_submit.submit_order_with_risk_gate`(risk_engine.evaluate_order:
  kill·일손실·leverage·**F9-a blended add-on 청산버퍼(535-573)**·abs notional·heat) 관통. **S0 누수 없음.**
  duplicate/correlation/concurrent 은 same-symbol 증액 carve-out(의도).
- **이원화 = 결정 로직만**: ①`evaluate_addon`(pyramiding_engine.py, R-multiple+persona+**SL-raise 205-211**+total
  cap 193-200) ②`check_pyramid`(style_manager.py:337, %-profit, **SL-raise 없음·cap 없음**) ③LLM ADD.
- **4조건 데이터**: ①수익중 DONE(execution_r) ②추세건강 = `trend_by_symbol`(monitor 틱 주입 269, check_pyramid
  미소비) ③뉴스 = 관리층 MISSING(daily_bias=state.py, scan/loops만) ④반등 = `reversal_candle.detect_reversal_candles`
  (26-118)+peak-retrace(pre_tp_giveback/max_favorable_r) **재사용 가능(신설 0)**, candles monitor 틱 주입.

## 설계 — SSOT 통일 + 4조건 게이트

### 결정 SSOT = `evaluate_addon` (pyramiding_engine.py)
기존 유지: persona `_POLICY`(SWING_TREND max3 R1/2/3, SCALP_BURST max1 R1, REVERT/COUNTER 금지)·SL-raise(직전
평단)·total qty cap·tier cap·TP1 가드. **신규 게이트 파라미터 추가**(optional, None=skip = 하위호환):
- `trend_aligned: Optional[bool]` — False → block(추세건강 미충족). None=skip.
- `news_adverse: bool=False` — True → block(**악재 차단만**, 대표님). daily_bias 역방향/고severity.
- `rebound_confirmed: Optional[bool]` — False → block(살짝꺾였다 반등 미확인). None=skip(signal-refire 트리거).

### 트리거 2경로 → 단일 결정 SSOT
- **monitor 틱(주 트리거 = 대표님 "살짝 꺾였다 반등확인")**: `check_pyramid` **폐기** → `evaluate_addon` 호출로
  교체(이원화 제거). monitor 가 산출: R(수익중)·`trend_aligned`(trend_by_symbol)·`news_adverse`(daily_bias)·
  `rebound_confirmed`(peak 대비 소폭 retrace **후** `detect_reversal_candles`). → 대표님 4조건 완성.
- **scan 재발화(부 트리거)**: 기존 evaluate_addon 유지 + trend/news 게이트 추가(rebound=None). signal 자체가
  추세 재확인이라 rebound 면제. 둘 다 같은 결정 SSOT.

### 반등확인(④) 구성 (재사용, 신설 금지)
`rebound_confirmed` = (peak 대비 소폭 되돌림 발생) AND (`detect_reversal_candles(candles, side)` 반등 캔들).
peak = `max_favorable_r`(position 필드, 이미 추적). "소폭" = retrace ∈ [min, max] R 밴드(env 파라미터, 관례값).
과대 되돌림(추세 훼손)·되돌림 없음(이미 신고가) 둘 다 제외.

### 활성
`CRYPTO_ADDON_ENABLED` default OFF → **ON**(무기 장착 = env on/off 허용, anti-dormancy
[[feedback_no_dormant_finish_and_integrate]]). 실주문 안전 게이트 이미 관통. env rollback 유지.

### 회귀 방어(researcher gap 지적)
**3경로 대조 테스트** — 동일 상황서 monitor·scan 이 같은 결정(SSOT 통일 증명). check_pyramid 폐기 회귀.

## 불가침
risk_engine 전 게이트(kill·F9-a blended liq·heat·cap)·SL no-retreat 락·merge_addon_entry 원장·persona 금지
(REVERT/COUNTER)·TP1 후 금지·total qty cap. 추매가 이 중 무엇도 우회 금지(S0).

## 슬라이스 순서(§7-8⑤)
1. ✅ **evaluate_addon 게이트 확장 완료(거동보존)**: `trend_aligned`/`news_adverse`/`rebound_confirmed` optional
   파라미터(None/False=skip=하위호환) + `is_rebound_confirmed(pos,mark,candles)` helper(peak retrace 밴드
   [min,max]R + `detect_reversal_candles` 재사용, 신설 0) + `_rebound_retrace_band`(env 관례값). 단위테스트
   10건(게이트 3 block·통과·하위호환 + rebound 5 경계). **미배선 = scan default None·ADDON OFF = 라이브 무변경.**
   신규 env: `CRYPTO_ADDON_REBOUND_RETRACE_MIN_R`(0.2)·`_MAX_R`(1.0) 파라미터(튜닝 대상).
2. ✅ **monitor 배선 완료(거동보존, ADDON OFF)**: check_pyramid 호출 → `evaluate_addon` 교체. monitor 산출:
   trend_aligned(`trend_by_symbol`)·news_adverse(`daily_bias_verdict` 역방향/STAND_DOWN, `news_verdict` 파라미터
   + loops.py lock-read 사이드카)·rebound(`is_rebound_confirmed`). **SL-raise 흡수**(`_addon.new_stop_loss`→
   update_position_sl_ratchet, 구 check_pyramid 결여 봉합). 통합테스트 재작성(슬리피지 반영 mark). **ADDON 여전히
   OFF = 라이브 무변경.** ⚠️ slippage 로 진입가>지정가 → R 임계 여유 필요(테스트 mark 66200).
3. ✅ **scan 배선 완료(S2-1 봉합)**: scan.py:1104 evaluate_addon 에 trend(1h EMA)/news(daily_bias veto) 게이트
   추가, rebound=None(재발화=추세 재확인). monitor 와 대칭.
4. **활성(남음, 최종 = fresh 포커스)**: ADDON default ON + **check_pyramid 폐기**(orphan 제거) + 3경로 대조 테스트
   + 봇 재기동. ⚠️ 실 add-on 주문 arming = S0-인접 → 완전 D 최종 재검수 후 활성.

## ✅ 2-lens REFUTE(slice1+2) 반영 (2026-07-08) — 둘 다 S0/S1=0 apply
- **⭐⭐ 내 실수 적발·정정(재발 금지)**: is_rebound_confirmed 을 `favorable_r`로 "수정"했으나 **오류** —
  monitor peak(max_favorable_r)는 `compute_r_multiple`=**execution_r** 로 갱신됨(favorable_r 아님, `_fav_r`
  변수명이 오해 유발). 내 fix 가 오히려 사과-오렌지 mismatch 도입 → **execution_r 로 revert**(2-lens 가 잡음,
  자가검수 선제fix가 틀릴 수 있다는 교훈 — 근거 검증 후 fix). 좌표계 정합 확인.
- **반영(fold)**: F3 short-side rebound 테스트 추가 · _tb(triple_barrier) 의존성 주석(peak 갱신 gated, OFF면
  rebound fail-closed=안전) · S2-1 scan 게이트 대칭(위 slice3).
- **활성 전 남은 것(reviewers 지적)**: S3-1 check_pyramid orphan + swing_pyramid_* 설정 + commands_state 표시
  divergence 정리 · S2-2 SCALP 포지션 1-leg add-on 신규 대상화(persona 기반, 구 SWING/DAY only 확장) forward-watch.
- 독립스택(/deep-review order-path + /indie-review) = 활성 전 권장(reviewers).

## 미결/forward-watch
- daily_bias→monitor news_adverse 배선(신규 사이드카). severity 임계=관례값.
- retrace 밴드 [min,max] R = 관례값+forward 튜닝(load-bearing 아님).
- ADDON default ON = forward 실측(불타기 빈도·add 후 성과). 열위면 env=0 rollback.
