---
type: design
slice: B1 — structure-confirmed pyramid (승자 키우기 / 불타기)
date: 2026-07-25
revised: 2026-07-25 (구현 세션 — 라이브 ledger 실측으로 근본원인 정정 + 3렌즈 검수 반영)
status: IMPLEMENTED · 3렌즈(safety+quant+grok) S0=0 · pytest 3284 PASS · 페이퍼 검증(봇 재시작) 대기
owner_directive: 대표님 — "불타기를 잘하려면 진짜 정교해야 해. 끝물에 불타고 스탑 끌어올려서 바로 털리는
  일 없도록 제대로. 이긴 걸 키워야 고수익."
---

# B1 — 구조-확인 불타기 (structure-confirmed pyramid)

## 0. 문제 — 승자 키우기가 죽어있다 (실측)

`PYRAMID_PROOF_READY`(승자 불타기) 발화 = **0회 (전 기간 12,743 결정, 부활 후 4,160 결정 포함).**
add_partial 7건은 **전부 `PLANNED_LADDER_READY`**(underwater 물타기 rung)다. 청산(S1~S3b)은 강해졌으나
**이긴 포지션을 키우는 반쪽이 완전히 잠들어 있다.** "위/아래 다 발라먹기"의 나머지 반쪽.

## 1. 근본 원인 (2026-07-25 라이브 `learning.sqlite3` 실측 — 초기 설계 §1 전제를 정정)

**초기 설계 §1의 전제("PYRAMID이 발화할 때마다 BREAKEVEN_EARNED(P3)가 co-fire 해 항상 out-rank →
리졸버가 강등 → 실행 0")는 실측으로 반증됐다:**

1. **reachability 는 이미 배선돼 있다.** `_assemble_augmentation_add_intent`(service.py:931-983,
   슬라이스 42i-g, 2026-07-19)가 benign HOLD/TIGHTEN_STOP 선출 옆에 add 를 동반 조립한다 — add_facts 를
   **직접** 읽어 main-election 의 P3>P5 억제를 우회한다. `ManageTickPlan.__post_init__`(service.py:356-365)
   가 `TightenDirective + add_intent` 공존을 명시 허용한다. app 이 planned_add_leg·cell_key 를 thread 하고
   06 R4''→07 까지 end-to-end 배선돼 있다. **설계가 "구현해야 한다"던 companion lane 은 이미 존재한다.**
2. **BREAKEVEN_EARNED 은 전 기간 3회만 선출**됐다(12,743 중). 지배적 선출은 `trend_alive`(1,412)·
   `healthy_pullback`(779) = **TIGHTEN_STOP** — 둘 다 augmentation benign gate 를 만족한다. 즉 PYRAMID 이
   생산되기만 하면 그 2,191틱 위에서 augmentation lane 을 타고 발화한다. BE 는 병목이 아니다.
3. **PYRAMID_PROOF_READY 은 저널 어디에도 0회** — 선출도, `suppressed_situations` 도, augmentation 도 아니다.
   → **억제(suppressed)가 아니라 아예 생산(produced)되지 않는다.**

**진짜 근본 원인 = 생산 트리거(`classify_add_situations`)가 단일·협소한 pullback-resume 모드뿐이다.**
발화하려면 동시에: proven winner(`favorable_r>=1.0R`) ∧ shallow retrace `[0.2,1.0]R`(⟹ **peak≥1.2R**) ∧
`momentum>0` ∧ resume 확인봉 ∧ 평가가능 favorability ∧ MOMENTUM/CONTINUATION 플랜 ∧ regime≠UNKNOWN.
실측: **13/100 포지션이 peak≥1.2R 도달**했으나 PYRAMID 0회 — retrace-타이밍이 resume 봉·momentum 과
동시 정렬되는 창이 사실상 안 온다. (승자 상당수가 `trend_alive` 트레일에 먼저 청산 = 승자 절단, S1 청산과민과
결합된 문제.)

## 2. 대표님이 지목한 2대 실패 (설계가 반드시 막아야)

1. **끝물 불타기** — 추세 소진 국면에 추가 진입 → 바로 반전.
2. **스탑 끌어올려 바로 털림** — 불타기 후 blended 스탑을 노이즈 안쪽으로 조여 즉시 손절.

## 3. 정정된 설계 — 5개 축 (binding constraint 재배치: §3.3 트리거 unlock + §3.2 안전 = 진짜 작업)

### 3.1 [reachability] — **이미 완료(검증만)**

augmentation companion lane 이 이미 "elected=BE/trend 보호, add_intent=pyramid 성장, 동반"을 구현한다
(service.py:931-983). **신규 배선 불필요.** B1 은 PYRAMID 이 이 lane 을 실제로 타는지 단위테스트로 lock 하고,
F3-stale 억제(`_tighten_invades_add_band`, service.py:964-983)와의 상호작용을 §3.4 에서 검증한다.

### 3.2 [끝물 필터] 소진 국면 불타기 금지 (대표님 실패① — **주 신규 안전작업**)

현행 생산 게이트는 `favorable_r` **하한(1.0R)만** 있고 상한·배리어·소진 배제가 **없다**. 추가:
- **favorable_r 상한(`pyramid_favorable_max_r`)**: `favorable_r > max` = 이미 easy move 끝 = 금지(끝물).
  > ⚠️ [정정 2026-07-27, S5 0-DOC] 이 R-상한 다이얼은 **PYR-1(2026-07-26)이 폐기**했다(`adds.py` — 근거
  > 없는 2.0R 캡이 강추세를 정확히 차단, Turtle 은 유닛 수로 캡). 현행 끝물 방어 = 소진/거부 배제 +
  > 배리어-여유 + **유닛 캡**(레거시 3, chartered = 통합 가족 예산) + **S5 `add_fav_ceiling`**(fav_pre 를
  > 사이징 입력에서 클램프 — 상한 초과 시 금지가 아니라 유닛 크기 유계화).
- **소진/거부 배제**: `EXHAUSTION_GIVEBACK`·`PROFIT_BARRIER_REJECTION` 은 P3 라 현재 `blocking_fact_present`
  (≤P2) 게이트를 **트립하지 않는다** → 이 두 P3 fact 가 이번 틱에 발화하면 생산을 명시 차단(service 가
  boolean 으로 thread). "반전 신호에 불타지 않는다."
- **배리어 여유(`pyramid_min_barrier_room_r`)**: mark 에서 가장 가까운 반대편 major profit barrier 까지
  R-거리가 최소 미만이면 금지(배리어 코앞에서 불타면 바로 stall). breakout 모드에선 자연히 *다음* 배리어까지.
- **leg-count**: [정정 2026-07-27] PYR-1 이 scenario-당-1회를 **Turtle 유닛 캡(K=3)** 으로 대체했고
  (`AddConfig.pyramid_max_adds`), S5 부터 chartered 포지션은 pyramid+secondary **통합 가족 예산**
  (`charter.add_ladder.units` — CONT 3 · MOM 2 · MR 1)에서 함께 차감한다.

### 3.3 [구조-확인] S3b 엔진 반대면 — pullback-resume 에 **breakout/continuation 트리거 추가** (주 unlock)

S3b `classify_profit_barrier_situation`(barrier_facts.py) 은 nearest 반대편 major VPVR level 에서 **거부**
(`LONG: high>=level>close`)면 익절한다. B1 은 **같은 레벨의 반대 close 조건** = **돌파**(`LONG: close>level`
/ `SHORT: close<level`)면 불탄다 — barrier_facts 가 명시적으로 비워둔 케이스("A decisive BREAK ... does NOT
fire", barrier_facts.py:19-22). 이 두 번째 생산 트리거가 §1 의 pullback-resume 협소함을 **positive 구조
확인**으로 우회한다(임계 완화가 아니라 확인봉 돌파). 둘 다 확인봉 필수(bare touch/신고가 chase 금지):
- (a) 현행: shallow structural pullback 후 resume 확인봉(현행 PYRAMID, peak≥1.2R 창).
- (b) 신규: thesis 방향 nearest major level 을 **닫힌봉이 결정적으로 돌파**(연속 확정, `close` 관통).
둘 다 proven winner(fav≥proof) + 끝물 필터(§3.2) 통과 필수. reachability 는 §3.1 로 공유.

### 3.4 [스탑 관리] 불타기 후 스탑은 *구조 뒤*에 — 절대 노이즈 안쪽 아님 (대표님 실패② — **대부분 존재, 갭 봉합**)

이미 존재(검증·재사용): `noise_floored_stop`(S2 fee+ATR floor, payoff.py:308)·`scaling_cap_active`+
`rung_preserving_stop`(post-fill 스탑을 invalidation 에 고정, 확대 포지션이 새 blended 평단서 noise floor
넘어 수익 낼 때까지, payoff.py:380/429)·`enforce_no_retreat`/`apply_stop_update` CAS·F3-stale 억제. **갭**:
- `_plan_has_ladder_rung`(service.py:1031)이 permission-only pyramid(band=None)를 rung 에서 제외 → PRE-fill
  scaling cap 이 permission-only pyramid 엔 미적용(POST-fill blended-profit cap 과 earned-progress gate 만
  보호). B1 은 이 보호 프로파일이 의도된 것인지 확인하고, 부족하면 permission-only 도 POST-fill cap 이
  걸리게 `initial_quantity`·`invalidation_price` durable 세팅을 보장한다.
- **불탄 leg 의 정당화 구조**(돌파당한 레벨 = reclaim 시 실패, 또는 pullback 저점) 뒤 + S2 floor 를 스탑
  후보로. blended 를 현재가로 바짝 조임 금지. blended 위험 상한 = 06 R4''(`evaluate_management_intent`
  blended-RR/liquidation, management.py:255-280).

### 3.5 [사이징·조건부] 마틴게일 아님 — **대부분 존재(검증)**

감소 사이징은 **blended-R 보존에서 emergent**(`existing_leg_risk_cash` 가 후속 add 예산을 줄임,
sizing.py:110-128) — leg-count 배수 불필요. 셋업 재판정 = `SCALE_IN_INVALIDATED`(08 lane, service.py:1045)
+ `blocking_fact_present`(≤P2) 생산 게이트. B1 은 이들을 재사용하고, favorability 합성 게이트(adds.py:285)로
"동적 판단 나쁘면 add 안 함"을 유지([[feedback_scale_in_conditional_not_martingale]]).

## 4. 재사용 자산 (실측 file:line)

S3b `barrier_facts.classify_profit_barrier_situation`(반대면 템플릿) · `levels.query.nearest_resistance`/
`nearest_support`(kinds=`_MAJOR_ANCHOR_KINDS`) · `payoff.noise_floored_stop`/`scaling_cap_active`/
`rung_preserving_stop`/`runner_trail_stop` · `risk.management.evaluate_management_intent`(R4'' blended) ·
현행 `adds.py`(PYRAMID 트리거·add_favorability·retrace band·pyramid_add_band·AddConfig) · augmentation lane
(service.py:931-983) · permission-only `PlannedAddLeg`(manage_execution.py:2145-2151). **codex
opposing_profit_barrier 는 불필요** — barrier_facts.py 가 live·tested·wired 로 대체(codex-m11-ref 의존 없음).

## 5. 실패-모드 방지 매핑 (대표님 2대 실패)

| 실패 | 방지 |
|---|---|
| 끝물 불타기 | 소진/거부(EXHAUSTION_GIVEBACK·PROFIT_BARRIER_REJECTION) 배제 + 배리어-여유 최소 + 유닛 캡(레거시 3 / chartered 통합 예산) + S5 fav ceiling — [정정: R-상한·K=1 은 PYR-1/S5 로 대체] |
| 스탑 끌어올려 털림 | §3.4 스탑=구조 뒤 + S2 noise floor + scaling_cap post-fill(invalidation 고정); blended 바짝 조임 금지, 06 R4'' 상한 |

## 6. 구현 계획 (슬라이스)

- **S1 producer(adds.py + AddConfig)**: §3.2 끝물 필터 3종(favorable_max_r·소진/거부 배제 boolean·배리어-여유)
  + §3.3 continuation-break 트리거(닫힌봉 돌파, service 가 boolean 계산해 주입). 순수 유지(LevelBook 의존은
  service 가 계산해 주입).
- **S2 service 배선**: continuation_break·barrier_room·exhaustion/barrier 배제 boolean 계산·thread;
  augmentation lane 가 실제 PYRAMID 을 assemble 하는지 확인.
- **S3 §3.4 스탑 갭 봉합/검증**: permission-only pyramid POST-fill 보호·구조-뒤 스탑.
- **S4 단위테스트**: 끝물 금지·continuation 발화·pullback 발화·배리어여유·소진배제·스탑 여유·대칭(long/short)·
  augmentation 경로 lock.
- **S5 검수**: 2렌즈 REFUTE(safety-auditor + quant-reviewer) + grok 독립 + `pytest -q tests/auto_trade`.
- **S6 페이퍼**: 재가동 후 pyramid 발화·승자 성장·즉시털림/끝물반전 손실 불증가 실측.

## 7. 완료 정의

불타기가 (a) 확인된 구조 연속(pullback-resume **또는** breakout)에만 (b) 끝물 아닐 때만 (c) 구조-뒤 스탑으로
발화하고, PYRAMID 발화율이 0→의미있게 오르며, 2렌즈 S0=0·pytest PASS 후 페이퍼로 "불타기가 승자를 키우되
즉시-털림/끝물-반전 손실을 안 늘린다"가 실측될 때. (효과는 페이퍼 표본 축적 후 확인 — 배포 시점엔 미확정.)

## 8. 3렌즈 검수 결과 (safety-auditor + quant-reviewer + grok · 2026-07-25)

**S0 = 0 (3렌즈 합치):** execute 미변경·add는 06 R4'' kill-gated·closed-bar 계약(lookahead 없음).

**accepted → 반영 완료:**
- **끝물 배제집합 불완전(3렌즈)** — `pyramid_blocked_by_adverse_context` 집합에 `REGIME_TRANSITION·
  TIME_BUDGET_EXHAUSTED·EVENT_WINDOW_APPROACHING` 추가(conviction→TIGHTEN으로 aug lane 도달). `SIGNAL_
  DECAY`(PARTIAL 선출→aug 스킵)·`REVERSAL_EVIDENCE`(≤P2 생산차단)는 quant REFUTE로 제외. lock=
  `test_conflict_matrix.py::test_pyramid_block_set_is_the_intended_p3_caution_facts`.
- **blow-off blind spot(safety+grok)** — continuation 모드에 **forward_barrier(정의된 다음 목표) 필수**.
  최상단 레벨 돌파→blue sky는 climax와 구분 불가 → 측정된 이동(다음 노드 향)만 발화. pullback 모드는 불변
  (established 추세는 clear-runway OK). lock=`test_continuation_break_into_blue_sky_is_barred`.
- **favorable_max 3.0→2.0R** — Turtle 2-unit 조기 add 창(2.9R = 늦은 추격). lock=cap 테스트.
- **barrier_room_ok 기본값 True→False** — fail-closed API(grok #7).

**rejected(실코드 반증):** None-initial scaling_cap 홀(favorable_r=None이면 pyramid 자체 불발) · permission-
only post-fill leap(scaling_cap phase-2 open>initial 발동·rung_preserving invalidation 캡) · 부호/대칭·경계·
double-add·lookahead·mainnet leak.

**잔여 위험(문서 lock — 페이퍼 관측):**
- (S2) partial(TP1)-then-add로 `open<initial`이면 scaling_cap phase-2 미발동 → invalidation-캡 부재. 단
  noise_floored_stop이 노이즈-내부 스탑을 backstop(즉시털림 최악은 방지, 추가 캡만 결여). 페이퍼서 발생·영향 관측.
- (S2) forward_barrier+room+momentum이 있어도 국소 천장일 수 있음 — 모멘텀-가격 divergence 오실레이터 부재
  (데이터 갭, 코드 버그 아님). B2 학습/장비 후 divergence 신호로 보강 후보.
- (S3) 'decisive break'는 level.mid 기준(S3b rejection과 동일 SSOT) — 존 상단 접전 중 발화 가능(페이퍼 튠).
