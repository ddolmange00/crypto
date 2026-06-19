# 구현 계획서 — 경험·데이터·학습 시스템 재설계 (2026-05-31 토론 산물)

> 상태: **계획(미구현)**. 토론 합의 내용을 단계별 구현 계획으로 정식화.
> SSOT 후보. 진입 전 대표/주인님 검토용. 각 단계는 단일 플래그·테스트·롤백 원칙(IMP 5단계) 준수.

---

## 0. 운영 도크트린 (모든 단계의 전제)

- **현 목표 = 즉시 수익 ❌ → 다양한 상황·엔진·시나리오를 만나 *대응 결과를 충실히 수집*하고 *학습으로 정교화* ✅.** 궁극 목표는 수익 극대화지만, 지금은 그 토대인 경험/데이터 축적.
- **테스트넷 = 그 엔진. 100% 활용.** 자본 위험 0이므로 게이트의 목적은 **자본 보호 ❌ → 데이터 위생 ✅** (누가 봐도 쓰레기만 차단, 검증할 만한 건 흘려서 관측).
- **신은 없다**: 진입은 확률적·다단·조건부. 평단 아래로 안 간다는 보장 없음 → 구조적 손절 + 분할 + 연속 재검증 + 빠른 컷/스위칭/추매. 감정 없이 봇이 수행하고 결과를 학습.
- **저장 ≠ 계산**: 시나리오는 *계산*으로 무제한 탐색, *저장*은 최소·유한. (Phase 4 핵심)

---

## 1. 완료 — 충실 측정 (IMP-278) ✅

shadow 가 raw sl/tp(허구)로 조기청산하던 것 → **horizon 기반 MFE/MAE + horizon 수익률(geometry-무관)** 기록. 플래그 `CRYPTO_SHADOW_HORIZON_MODE`(default ON). 모든 후속 학습의 **계측기**. (재시작 후 ~90분 누적 시작.)

---

## 2. [IMP-279] 데이터 라이프사이클 — 일일 롤업 + 보존정책 ★최우선

**문제(실측)**: `entry_decisions.jsonl` **7,300/일**(4.5MB), `trade_journal.jsonl` 25K줄/6.5MB, `shadow_trades.jsonl` 249/일. 무한 누적 + export가 10초마다 6.5MB tail = 성능 악취 + 후처리 골치.

**구현**:
- 신규 `engine/learn/review/data_rollup.py`:
  - `rollup_daily(date_kst)` — 그날 raw(entry_decisions/shadow/journal blocks)를 **집계**로 압축:
    - 엔진×레짐×tier×side 별: count, win%, mean horizon_return, MFE/MAE 분포(p25/50/75), block 사유 분포.
  - 출력: `data/rollup/daily_YYYY-MM-DD.json` (작은 집계, **영구 보존**).
  - `prune_raw(retain_days=14)` — N일 지난 raw 레코드 gzip 아카이브(`data/archive/`) 후 원본에서 제거.
- 스케줄: bot.py 일일 데몬(KST 24:00 경계, 멱등) 또는 self_evolution_scheduler(IMP-245)에 훅.
- **export 성능 fix**: producer 의 tail(3000)을 → 최근 N분 윈도우 또는 롤업 집계 우선 참조로 경량화.
- 플래그 `CRYPTO_DATA_ROLLUP_ENABLED`(default ON), `CRYPTO_RAW_RETAIN_DAYS`(default 14).

**테스트**: 합성 raw → 롤업 집계 정확성 / prune 후 N일 이내 보존·이외 제거 / 멱등(중복 롤업 무해) / 아카이브 복원 가능.
**검증**: 롤업 1회 후 raw 라인 수 감소 + 집계 파일 생성 + export 지연 감소.
**롤백**: `CRYPTO_DATA_ROLLUP_ENABLED=0` (raw 그대로 누적).
**의존성**: 없음. 즉시 착수 가능.

---

## 3. [IMP-280] 경험 로그 최소 스키마 (학습/시나리오의 단위)

**목적**: 시나리오 계산·학습이 소비할 **최소 불변 데이터**를 표준화. (가격경로는 저장 안 함 — klines 재현.)

**스키마** `data/experience.jsonl` (또는 기존 shadow/entry_decisions 확장):
```
{ id, ts, symbol, side, engine, score, regime, tier,
  entry_price, structural_sl_basis(어느 구조: swing_low/매물대/donchian/atr),
  context: {trend_1h/4h, rvol, rs_pct, sector, funding, oi, ...},
  decision: {entry_mode(market/limit_ladder), planned_legs[], sl_pct, horizon_min},
  outcome_ref: {entry_ts, horizon_min}  # 경로는 klines 로 재현
}
```
**구현**: entry_decisions/shadow 기록부에 누락 필드 보강(맥락+결정). 별도 파일 분리 검토.
**테스트**: 스키마 완전성 / 누락 필드 graceful.
**의존성**: Phase 2(롤업이 이 스키마 소비).

---

## 4. [IMP-281] 반사실 시나리오 엔진 (롤업 시 계산)

**핵심 원칙**: 시나리오를 **저장하지 않고 롤업 때 계산**. → 무제한 탐색 + 유한 저장.

**구현** `engine/learn/review/counterfactual.py`:
- 일일 롤업 시, 각 경험 레코드에 대해:
  1. **klines 재현**: entry_ts+symbol+horizon 으로 testnet/mainnet klines fetch (당일 실행=신선).
  2. **시나리오 그리드 계산**(경로에서 해석적, 저장 X):
     - SL {0.5/1/1.5/2×구조}, TP {1.5/2/3R}, side flip, horizon {30/60/90}.
     - 각 조합의 결과(tp/sl/horizon 도달, 수익률) 산출.
  3. **집계만 보존**: (엔진×레짐×시나리오)별 mean net-EV·승률 → 롤업 파일에 누적.
- **반박 반영**: "다른 엔진이었다면?"은 반사실 아님(별개 진입) → 제외. "maker 래더 체결?"은 근사(지정가 터치 가정)로 별도 표기.

**테스트**: 합성 경로 → SL/TP/side 변형 결과 정확 / 그리드 조합 수 = 저장 0(집계만) / klines 실패 시 graceful skip.
**검증**: 롤업 집계에 "SL 1.5×가 0.5×보다 +EV" 같은 비교가치 산출.
**의존성**: Phase 1(#1 측정)·2(롤업)·3(스키마).

---

## 5. [IMP-282] 게이트 철학 전환 — 3단 필터

**현 문제**: fee_edge/seq/alt_gate 가 전량 차단(자본보호) → 매매 0건 → 데이터 굶음. 목표(다양 경험)와 충돌.

**구현**: 진입 게이트를 **3단 분류**로 재배치(차단/관측/실행):
- **drop(쓰레기)**: 임계 한참 미달·오더플로우 정반대·유동성 0·중복 → 아예 미기록.
- **shadow(marginal)**: 검증가치 있는 차단분 → shadow 충실 기록(+ 시나리오 대상).
- **execute(양호, 테스트넷)**: 순 R:R(수수료 차감)·구조 SL 조건 통과 → **실제 체결**(자본보호 차단 해제, 데이터 위생만).
- 플래그 `CRYPTO_GATE_MODE`(legacy / data_gen). data_gen 에서 execute 임계 완화 + drop 임계 명시.

**테스트**: drop/shadow/execute 분류 경계 / data_gen 모드 ON·OFF.
**검증**: 재시작 후 테스트넷 체결 다양화 + drop 비율 관측.
**롤백**: `CRYPTO_GATE_MODE=legacy`.
**의존성**: Phase 1·2(측정·저장 먼저, 안 그러면 오염).

---

## 6. [IMP-283] 연속/계층 관찰 루프 (#2)

**현 문제**: 5분 flat 스캔 + 단일 유니버스 → 다양 상황 못 만남.

**구현**:
- **2-tier 관찰**: 메이저(BTC/ETH/SOL/XRP/BNB…) **30~60초 빠른 폴링** + 잡알트 유니버스 **5~10분 스윙스캔**.
- bot.py 스캔 루프 다중 cadence 분리(WS 없이 폴링으로 80% 확보). WS 연속관찰은 후속(task #18 결함 수정 후).
- 플래그 `CRYPTO_TIERED_SCAN_ENABLED`, cadence env.

**테스트**: tier별 cadence 동작 / 유니버스 분리.
**의존성**: 독립(단, Phase 2 롤업이 볼륨 받쳐줘야 — 빠른폴링=더 많은 데이터).

---

## 6.5 [IMP-286] early-SL-guard — 진입 직후 조기 SL 래칫 차단 (HARD_SL 출혈 근본수정) ⭐선행

> **2026-06-01 신설.** 밤사이 testnet 64건 실집계: **HARD_SL_HIT 24건 0%WR -4.98% = 손실 전부**(승자 R은 건강). 원인=타점 아니라 **진입 minute-0 손실측 SL 조임**. 데이터 확정: BTC_FAST_SL 24/24 손실측(`regime_changed` 면 우호이동 없어도 통과), LLM TIGHTEN_SL 44건(`action_executor.py:316` 무가드 직접대입). BE_R(336, 무손실측)·CHANDELIER(23, 이익측)는 HARD_SL 직접원인 아님(GPT 검증). **둘 다 S1.**
**구현**: 공통 helper `engine/execute/execution/stop_tighten_guard.py` 신설. 기준=조임(롱 SL↑/숏 SL↓)이면 **min_hold(180s) OR favorable_r(0.5R) 중 하나 충족 전엔 차단**(둘 다 미충족=조기+우호無 → block). 플래그 `CRYPTO_EARLY_SL_GUARD_ENABLED`(default ON)/`_MIN_HOLD_SEC`/`_MIN_FAVORABLE_R`. **✅ 구현완료(2026-06-01)**: 손실 주범 3경로 배선 — btc_fast_sl(short/long candidate 직전, mark 가용), action_executor TIGHTEN_SL(mark=entry fallback=hold-게이트), action_executor **ADD_PARTIAL new_sl**(codex 적발 S1 누락경로, mark 가용, 차단시 SL만 미적용·add-on 진행). BE_R/Chandelier 미배선(이익측·우호이동 커 자연통과). **검증**: 신규 9 가드테스트 + conftest 격리(단위테스트 guard OFF) + 전체 **2637 passed rc=0**(회귀0). **Codex 안전감사 2라운드**: (1) 로직정합·fail-soft·legacy동작동일 + S1 적발(ADD_PARTIAL 누락) (2) S1 수정 확인 → **accepted S0/S1=0, 완료 게이트 통과**. defer(S2): LLM TIGHTEN mark=entry over-block(180s 전 정당 +R tighten도 차단 가능 — 보수·testnet 수용). **이 min_hold/MFE 창이 곧 IMP-284 leg2 지정가 대기창** = 한 정책. ⚠️ **봇 재시작 필요**(margin 핫픽스·early-SL-guard 모두 미반영 — 라이브봇 출혈 진행중).

---

## 7. [IMP-284] 진입 실행 아키텍처 — 구조 SL + 지정가 래더 + 스케일인 (#3)

**목적**: "한 틱 스탑" 탈피 + 고수식 분할진입 시스템화. 스캘프·스윙 통합(파라미터만 다름).

> **2026-06-01 설계 확정 (주인님 "단타도 2차 의무화" 제안 → GPT-Pro 검토 → 조건부 채택):**
> - **2-leg = 엔진 성격별 조건부**(전부 의무화 ❌). mean-reversion/눌림/구조형(Scalp3m BB·FibonacciPullback·Wyckoff)=2-leg 기본 / momentum·돌파·크로스(Breakdown·Day5m·Scalp1m)=단발 또는 선택. (돌파형 의무화시 leg2 미체결→만성 반쪽사이즈.)
> - **🚫 S1 차단조건**: 레그 합산 risk SSOT `Σ(qty_i×|entry_i−구조SL|) ≤ equity×risk%×combined_mult` 없으면 ladder 구현 금지(현 `_position_size`는 단일주문 기준 → leg2 단순추가시 풀체결 risk% 초과).
> - **POST_ONLY primitive 부재**(OrderRequest에 post_only 없음·LIMIT=GTC) → "maker 보장" claim은 primitive 추가 후. LIMIT pending-leg lifecycle도 신규 범위.
> - **pyramiding(IMP-088, 이긴뒤 불타기=리스크증가)과 별개·정반대** — 충돌 없음, Position 평단병합·risk gate·trade_logger merge 일부만 재사용.
> - **MVP 순서**(GPT-Pro 재우선순위 2026-06-01, 근본원인=스탑구조라 grade gate보다 선행): ① **구조적 SL 단발 MVP** ② risk-budget SSOT helper ③ 2-leg lifecycle.
>
> **✅ MVP① 완료(2026-06-01) — 구조적 SL 단발**: 신규 `engine/execute/execution/structural_stop.py` — 최근 N봉(10) 스윙(롱 min low/숏 max high) ∓ ATR버퍼 → struct_sl. **widen-only**(타이트 스탑만 확장, 이미 넓은 구조형 엔진 no-op), max_pct(3%) cap, TP R:R 보존, 적용시 `sl_basis="structural"`. executor stop_floor *직전*(sizing 前) 배선 → 넓어진 SL→qty 재계산=risk% 자동보존. 플래그 `CRYPTO_STRUCTURAL_STOP_ENABLED`(default ON)/`_LOOKBACK`/`_ATR_BUFFER`/`_MAX_PCT`/`_SCALE_TP`. **검증**: 신규 7테스트 + conftest 격리 + 전체 **2644 passed rc=0**(회귀0). **Codex 안전감사**: widen-only 부호정합·risk% 보존(structural→stop_floor→fee_edge→sizing 순서)·fail-soft·legacy no-op 전부 SAFE, **S0/S1=0 완료게이트 통과**. S2 정리(반영): "RR improved" 주석 정정·sl_basis 통제어휘에 structural 추가. **✅ 재시작 반영(2026-06-01 08:19 PID29653).**
>
> **✅ MVP② 완료(2026-06-01) — 레그 합산 risk SSOT(S1 차단조건)**: 신규 `engine/execute/execution/leg_risk_budget.py` `allocate_leg_risk` 순수계산기 — budget=equity×risk%×sanitize(mult), leg_qty=(budget×w)/|entry−sl|, **불변식 Σ(qty×|entry−sl|)==budget**. 단발=executor `_position_size` parity, sanitize 동일, wrong-side sl invalid. 라이브 미배선(MVP③ 소비). 신규 8테스트+2652 passed. **Codex 퀀트검증 S0/S1=0**. MVP③ 주의: floor후 actual qty로 Σ≤budget 재검증 / 부분체결시 새 plan 재계산(자동재배분 X).
>
> **MVP③ 분해(GPT 확정, 회귀위험 최소순)**: A 순수 LadderPlan 생성기 → B leg1 즉시집행(parity) → C leg2 pending lifecycle(신규 실행시스템). ⚠️ **현재 repo 에 pending open-order reconcile 부재 → leg2 GTC LIMIT 실제 제출+나중체결 기대 시 S1**(GPT). C 까지 leg2 실주문 금지.
>
> **✅ MVP③-A 완료(2026-06-01) — 순수 LadderPlan 생성기**: 신규 `engine/execute/execution/ladder_plan.py` `build_ladder_plan(...)` — whitelist(DEFAULT Scalp3m·Fib·Wyckoff + env `CRYPTO_LADDER_ENTRY_ENGINES`) 적격 + `CRYPTO_LADDER_ENTRY_ENABLED`(default OFF) 시 leg2=entry∓(entry−sl)×frac(`_LEG2_RISK_FRACTION` 0.33 잠정·검증필요) → `allocate_leg_risk`(MVP②) → LadderPlan(legs/total_risk==budget). **순수·주문0·라이브누수0**(codex grep 확인, 자동호출자 없음). 신규 7테스트(불변식·leg2가·short·wrong-side·env) + 2659 passed. **Codex S0/S1=0 완료게이트 통과**. **MVP③-B 주의(codex)**: leg1.qty(weight 0.5)=반쪽budget → 단발 parity로 쓰면 표본오염, single-leg parity 모드 별도 필요.
>
> **✅ MVP③-B 완료(2026-06-01) — LadderPlan OBSERVE 배선(parity)**: executor structural_stop 직후 적격엔진에 `build_ladder_plan` 계산 + journal `ladder_plan_observed`(leg2가격·qty비율·total_risk) + log. **주문/사이징/SL/signal 전혀 무변경**(observe only, `_lp` 다운스트림 미사용) — 라이브 신호로 plan 검증용. 전체 try/except·default OFF inert. **검증**: parity 테스트(ladder ON/OFF 동일 status) + 2660 passed. **Codex S0/S1=0**(순수관찰·주문누수0·예외안전 확인). 가치: ③-C 실주문 전 라이브 신호로 leg2 plan 버그 선검출.
>
> **MVP③-C 하위분해**: ①post_only primitive → ②pending-order store + reconcile → ③leg1+leg2 집행 → ④공유SL·평단·로그.
>
> **✅ MVP③-C① 완료(2026-06-01) — post_only primitive**: `OrderRequest.post_only`(default False) + `binance_virtual._build_order_params`(@staticmethod 추출=동작보존·테스트가능) — LIMIT+post_only→`timeInForce="GTX"`(Binance Futures post-only/maker, 즉시체결시 거부), 아니면 GTC. MARKET 무변경. 신규 5테스트 + 2665 passed. **Codex 안전감사 S0/S1=0**: refactor 동작보존·GTX 공식문서 대조 정확·**실거래누수0**(mainnet 차단유지·default False·런타임 소비자 없음=primitive만). 정책1 불가침 확인.
>
> **다음 = MVP③-C② pending-order store + open-order reconcile**(진짜 신규 시스템): leg2 LIMIT(NEW)이 호가에 걸려 나중 체결되는 걸 추적 — 현재 repo는 제출시점 결과만 봄(NEW=미반영). 필요: pending order 영속 store + open-order query/reconcile(스캔루프 or position_monitor) + NEW→FILLED/PARTIAL/CANCELED 전이 처리. codex 주의(③소비): floor후 actual qty Σ≤budget 재검증·부분체결시 새 plan 재계산.
>
> **grade gate 3단 = IMP-284 뒤로 연기**(구조SL 전 marginal 더 체결=오염 표본↑). `classify_grade_gate(value,threshold)` 설계메모(alt margin 패턴 재사용)만 남기고 실행전환 보류.

**구현** (거래소 지정가 primitive 이미 있음 — 오케스트레이션만):
- `engine/execute/execution/ladder_entry.py`(신규): 진입 구간에 **POST_ONLY(maker) 지정가 레그 N개** 배치.
- **공유 구조 SL**: 구간 무효화 지점(스윙/매물대/donchian) — ATR 타이트 X.
- **레그 합산 리스크 사전배분**: 풀 체결 시 손절 손실 = `equity×risk%` 고정.
- **lifecycle**: 부분체결 추적 / 평단·수량 갱신 / 셋업 무효화·타임아웃 시 미체결 레그 취소 / 공유 SL 집행.
- 진입 거부 규칙: **순 R:R(수수료 차감) < 1.5 면 진입 자체 거부**.
- 플래그 `CRYPTO_LADDER_ENTRY_ENABLED`(default OFF → 검증 후 ON).

### 통합 아키텍처 — 스타일로 스케일만 다르게 (확정 설계)

| 축 | 스윙 | 단타(스캘프) |
|---|---|---|
| 손절 앵커 | HTF 구조(스윙저점·매물대) | LTF 마이크로(꼬리·스윕 너머) |
| 손절 폭 | 넓게 (1~2%) | 좁지만 노이즈 밖 (0.2~0.4%) |
| 목표 | 3~4R | 수수료 대비 ≥0.7% |
| 수수료 | 영향 작음 | **결정적 → 메이커 필수** |
| 분할진입 | 1·2·3차 | 1·2차 마이크로 |
| 사이징 | 레그 합산 risk_budget | 동일 원리 |

### 현재 → 목표 (대체 대상 명시)

| 축 | 지금 (대체됨) | 목표 설계 |
|---|---|---|
| 분할 | pyramiding = 이긴 뒤 불타기(리스크 증가) | 구간 평단 분할(리스크 사전배분) — **정반대 개념, 별개 유지** |
| SL | 주로 타이트 ATR (0.08~0.3%) | 구조 무효화 지점 (넓고 의미있음) |
| 리스크 | 단발 qty 사이징 | 레그 합산 risk_budget 사전배분 |
| 진입 | ENTER_NOW 단발 (taker) | 1차/2차 계획 지정가 레그 (maker) |

**테스트**: 레그 배치/부분체결/미체결취소/공유SL/합산리스크 수식 / maker 보장.
**검증**: 테스트넷에서 지정가 레그 체결·미체결·취소 lifecycle 관측.
**의존성**: Phase 5(실행 허용)·기존 reduce-only 보호주문 인프라 재사용.
**주의**: pyramiding(이긴 뒤 불타기)과 **별개·분리** 명시.

---

## 8. [IMP-285] 학습 루프 (#4) — 결과 → 가설 조정

**목적**: "찍고 반등 → 다음엔 더 아래 진입+SL 여유" 식 자기정교화. 집계(Phase 4) 소비.

**구현**:
- 롤업 집계에서 (엔진×레짐×구조SL유형)별 최적 파라미터 도출 → 권장값(진입 오프셋·SL 배수·horizon) 갱신.
- 기존 self_evolution(IMP-245) + engine_params(IMP-239) 소비 경로 활용(검토중·holdout 전제).
- **review-only → 승인 후 적용** (자동 정책변경 금지, 테스트넷 관측 후).
- 플래그 `CRYPTO_LEARNING_LOOP_ENABLED`(default OFF).

**테스트**: 집계 → 권장값 도출 결정성 / review-only 보장.
**의존성**: Phase 4(집계) 필수 + 충분 표본(N≥30~50).

---

## 9. [지속] 데이터 기반 엔진 컬링

충실 집계(Phase 4)로 **엔진/소스별 horizon-EV** 객관 산출 → 음수 edge 엔진 비활성/축소, 양수 집중. (LongShortRatioExtreme 58% 노이즈 등 후보.) 추측 X, 데이터 X.

---

## 의존성·순서 요약

```
P1 측정(완료) ─┐
P2 롤업+prune ─┼─→ P3 스키마 ─→ P4 시나리오엔진 ─→ P8 학습루프
   (최우선)    └─→ P5 게이트3단 ─→ (테스트넷 다양 실행)
P6 계층관찰(독립, P2 후) ─→ 더 많은 데이터
P7 진입아키텍처(P5 후) ─→ 행동 어휘
P9 엔진컬링(P4 집계 후, 지속)
```

**권고 착수 순서**: **P2(롤업+prune) → P3(스키마) → P5(게이트3단) → P4(시나리오) → P6 → P7 → P8**. P2 가 볼륨/성능 + 모든 학습의 토대라 즉시.

---

## 확정 필요 (진입 전 결정)

1. raw 보존일수(기본 14일?) / 아카이브 vs 삭제.
2. 게이트 3단 "쓰레기 drop" 객관 임계(score·orderflow·유동성·중복 기준).
3. 시나리오 그리드 범위(SL/TP/side/horizon 조합 개수).
4. 진입 실행(P7) 테스트넷 적용 시점 — 측정·게이트 안정 후.
5. P6 메이저 폴링 cadence(30s? 60s?) + 잡알트 스윙스캔 주기.

---

## 작업 방식 — 서브에이전트 검증 프로토콜 (전 단계 공통)

- 각 단계에서 **수치·임계·알고리즘·스키마 등 세부 디테일은 직관으로 박지 않는다.** 구현 전·중에 **검증 서브에이전트**를 띄워 확정한다.
- 서브에이전트 규율: **반드시 실제 파일/코드/데이터를 읽은 근거로** 답하게 한다(훈련지식 추정 금지). 정확성-critical 한 수식은 **적대적/복수 검증**(refute 시도).
- 역할 분담: 주인님 = 방향·철학·운영목표 / 서브에이전트 = 세부 수치·알고리즘 검증 / 메인(나) = 통합·최종책임·0-A 규율·회귀.
- 검증 산출은 해당 IMP 파일 또는 session result 에 근거와 함께 기록.

## 원칙 (전 단계 공통)

- 단일 IMP = 단일 플래그, 롤백 1줄, 회귀 0(pytest), 테스트 동반.
- read-only/측정 단계 우선 → 실행 변경은 측정·위생 안정 후.
- 추측 금지 — 임계·파라미터는 데이터/코드 근거로만.
