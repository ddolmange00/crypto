---
type: design
slice: 청산 결함 2종 — (A) 러너 홀드(트레일 재설계) · (B) structural_invalidation reclaim 관용
date: 2026-07-25
status: A 구현중 · B 다음 iteration · 정책급(stop_loss/liquidation) = 3렌즈 필수
owner_directive: 대표님 — "지금 시스템으로는 이때 안 잃었겠다/더 먹었겠다. 왜 못하는지 회고하며 부족한 부분 찾자."
---

# 청산 결함 2종 — 실측 반사실 진단 + 수정

## 0. 실측 근거 (learning.sqlite3 exit_reviews, 95건)

현 시스템(post-S1, 20건)은 **+2.89R·승률65%**(pre-S1 −12.0R·35%에서 개선). 그러나 병목이 이동:
- **missed_runner 45%(9/20)** — 승자를 정상 눌림에 조기청산. 8/9가 `trend_alive/tighten_stop → protective_leg`.
  실증(BNB숏 07-24): peak +0.59R → 트레일 스탑 +0.33R → **0.26R 눌림 wick에 청산(+0.2R)** → 이후 **+2.24R**.
- **premature_stop 4건(전부 BNB)** — `structural_invalidation/full_exit` 후 +0.52~0.68R 반등.

## 1. 근본 원인 (조사 검증 — file:line)

### A. 러너 트레일 (missed_runner)
`runner_trail_stop`(payoff.py:176-282)이 **가장 가까운 미세-swing에 앵커** = `max(latest confirmed swing pivot
k=2, nearest VPVR major) − buffer`. buffer = ATR(14)×0.5×conviction(0.6-1.4)×slack(1.0|1.5) ≈ **0.5-1.05×ATR**.
chandelier(extreme−3×ATR)의 정반대 — 신선한 미세-swing을 hugging → **정상 ~0.3R 눌림이 tag**. S2 slack(1.5)은
buffer만 넓히고 앵커는 그대로(band-aid). **wilder_adx(추세강도)는 계산되나 트레일이 미사용**(conditions.py가 숫자
버림). EXHAUSTION_GIVEBACK(0.5R giveback)은 이 케이스서 미발화(giveback 0.39R<0.5R) — **트레일이 범인, giveback 아님.**

**외부 합의(cited):** chandelier/supertrend/turtle 전부 extreme 앵커 + ATR×2.5-3.0 + **강추세엔 넓게(School A ADX)**
+ close-confirmed 붕괴에만 조임. 학술(York): 3-5% 타이트 트레일 열위, 최적 ~12% wide. Crypto(arXiv 2602.11708):
동적 트레일이 Sharpe +0.73. giveback은 우측꼬리 포획의 대가.

### B. structural_invalidation (premature_stop)
`classifier.py:106`이 `breached and decisive is not False`에 P1 FULL_EXIT. 이미 (a)closed-bar break (b)ATR-decisive
(S1, atr_mult 0.25/chop 0.5) (c)intra-bar wick reclaim(ports.py:77-82) 게이트 보유. **GAP = 다음-봉 reclaim**:
한 봉이 decisive하게 뚫고 FULL_EXIT → 다음 봉이 안으로 복귀. 4 BNB가 정확히 이 클래스(decisive break가 0.25-0.5
ATR 밴드까지 클리어 후 다음봉 reclaim). S1 marginal-noise 게이트로 못 잡음(marginal 아니므로).

## 2. 설계

### A. 러너 트레일 = trend-strength·구조 slack 다이얼 (buffer 벡터 — no-retreat CAS 유일 호환)
`_runner_slack_mult`(service.py:1287)를 이진(1.0/1.5) → 3단:
- `EXHAUSTION_GIVEBACK` 발화 → **1.0**(giving back, 조임 — 기존 단락 보존).
- proven runner(peak≥min_proven_r) + TREND_ALIVE/HEALTHY_PULLBACK 아님 → **1.0**.
- **regime==TREND ∧ continuation_intact(barrier_room_ok)** → **`trail_runner_slack_strong`(3.0)** = 눌림 견디는 room.
- 그 외 proven runner(RANGE/TRANSITION regime 또는 구조caution) → **`trail_runner_slack`(1.5, 현행)**.

**핵심:** 눌림엔 momentum<0(HEALTHY_PULLBACK 정의) → momentum 게이트 불가. **regime**(눌림에 유지되는 추세강도)로
게이트. **어떤 경우도 오늘보다 타이트해지지 않음**(proven runner 하한 1.5 유지, TREND에서만 3.0으로 wide) = 순수 widening,
회귀 0. **giveback 안전** = wide는 안 밀릴 때만, 밀리기 시작(giveback>0.5R)하면 EXHAUSTION_GIVEBACK이 slack→1.0으로
조임. continuation_intact = B1 `pyramid_reads.barrier_room_ok` 재사용(같은 major-VPVR SSOT, 이미 계산됨).

**paper-tune(0-A):** 3.0 = chandelier/supertrend 리터러시 기본, extreme 아닌 미세-swing 앵커라 buffer 0.9-2.1×ATR.
crypto 1m/5m 재튠 대상. 앵커 자체 교체(chandelier extreme)는 이 슬라이스로 불충분 판정 시 후속 레버(측정 먼저).

### B. structural_invalidation reclaim = 1봉 hold 확인
`entry/invalidation.py`의 `_closed_invalidation_series`(전체 닫힌 시리즈, durable state 0)에 hold 규칙:
`series[-2]` AND `series[-1]` 둘 다 경계 너머 close여야 FULL_EXIT. 다음봉 reclaim(series[-1] 복귀)이면 미발화.
프레임에 `invalidation_held` Optional[bool] 노출(manage_execution.py:1697 옆) → classifier.py:106에 AND.
**fail-safe:** 시리즈<2봉이면 기존 단일봉 발화로 degrade(보호 약화 금지). **provisional break도 add-block 유지**
(pyramid이 붕괴로 안 들어가게 — 실패① 보존). 정지 backstop = resting SL·LIQUIDATION_IMMINENT(intra-bar mark) 불변.

## 3. 불변식 보존 (조사 위험 → 가드)
- no-retreat CAS(stops.py) = wide는 처음부터 넓게, 나중 loosening 아님(§Q4 확인).
- EXHAUSTION_GIVEBACK 단락(1.0) + exhausted tri-state 상호배제 보존.
- noise_floored_stop·earned-progress peak 게이트는 widening 하류(우회 불가).
- [자기모순 해소 2026-07-27, S5 0-DOC] §3 이 행("phase-2 미적용")과 §6("phase-2가 pyramid도 캡")이
  충돌했다 — **워킹 트리 판정 = §6 이 맞다**: `scaling_cap_active`는 `open>initial`로 pyramid 확대도
  캡했고, 유일한 예외였던 partial-then-add(`open<=initial`) 구멍은 **S5 가 `has_filled_add` 승격으로
  봉합**했다(잔여 S2 해소, `tests/.../test_rung_preserving_stop.py::test_s5_partial_then_add_*` lock).
- B(reclaim): STRUCTURAL_INVALIDATION은 _THESIS_DEATH·_SCALE_IN_INVALIDATION·blocking_fact 3레인 load-bearing —
  provisional은 death/rung-retire에 안 새게, add-block엔 유지.

## 4. 검증
슬라이스별: pytest + 2렌즈 REFUTE(safety-auditor+quant-reviewer) + grok. S0=회귀/노이즈-내부 스탑/실거래.
페이퍼: missed_runner↓·correct_invalidation giveback 불증가(tradeoff)·structural death→resting-SL 전환율 감시.

## 5. 완료 정의
A·B 각각 3렌즈 S0=0·pytest PASS·B1 회귀 0·슬라이스 커밋. 효과=재가동 페이퍼 표본 후 측정(배포 시 미확정).

## 6. 3렌즈 검수 결과 (safety-auditor + quant-reviewer + grok · 2026-07-25)

**S0 = 0 (3렌즈 합치).** 반증됨(rejected): 노이즈-내부 스탑(wide는 mark서 멀어짐·floor 미결속)·회귀(순수
widening, proven runner 하한 1.5)·B1 pyramid 확대 캡(scaling_cap phase-2가 `open_qty>initial`로 pyramid도
캡 — 제 B1-우려 완화)·부호/대칭·lookahead(닫힌봉만)·실거래 leak·fail-safe(held None→발화)·double-suppress
(정확히 1봉 지연)·add 누출.

**accepted/uncertain → 반영 완료 (행동 변경 0, 수사 정직화·fail-closed):**
- **A#2 giveback "0.5R 상한" 과장 정정(§3-N)**: EXHAUSTION_GIVEBACK은 0.5R에서 **조임 시작**이지 하드캡
  아님 — 실현 giveback ≈ 0.5R + wide buffer, 페이퍼 측정 대상. payoff/service 주석·본 doc 정정.
- **continuation_intact 기본값 True→False(§3-J fail-closed)**: barrier_room_ok(False)와 대칭. 라이브
  caller는 실값 주입이라 무영향.
- **hold 창 "1 tick"→"무효화 TF 1봉" 주석 정정**(manage_execution).
- **held docstring에 LADDER 기하 보호 추가**(add-block이 PYRAMID fav<0 + LADDER resume-geometry 둘 다에
  의존) + **regression lock 테스트**(breakdown 봉에 add 0 — test_adds).

**잔여 위험(문서 lock — 페이퍼 관측, 코드 미변경):**
- (S2) B#6: 실 non-reclaim 붕괴에서 1봉 hold가 resting SL(무효화보다 넓으면)까지 1봉 더 태움 = (SL−무효화)
  추가 손실. resting SL·LIQUIDATION_IMMINENT(intra-bar mark) bounded. SL-vs-무효화 gap·deferred-loss 분포 측정.
- (S2) 경계 진동(break/reclaim 교대): held=False 반복→resting SL까지. 1봉(N봉 아님) 확인이라 flicker latch 불가,
  decisive 게이트로 추가 필터. 고변동 경계 chop 관측.
- (S2) A#5: HEALTHY_PULLBACK 승자(momentum<0·fav>0) + 비방향 TREND + room → wide(0.5R EXHAUSTION bound). 반전 지연 관측.
- (S2) A#3 잔여: 확대 pyramid가 blended 평단서 proven되면 wide 적용(no-retreat + 구조앵커 bound). 확대 트레일폭 관측.
