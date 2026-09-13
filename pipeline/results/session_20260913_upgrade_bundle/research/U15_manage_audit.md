# U15 — 08 manage 부검·수리: 시장이 준 것을 왜 하나도 못 잠갔나

> 작성 2026-09-14, opus 구현 일꾼(worktree `agent-U15`, base `c32baaab`). 표본 = 섀도우 2026-09-06~13 청산 80건.
> **모든 숫자는 1차 출처 쿼리 결과다**(`data/auto_trade_runtime/{learning,runtime}.sqlite3` `mode=ro`, `logs/v3_runtime.log`).
> 표본 80건 / give-back 18건은 **방향 판단용이지 통계 단정이 아니다**(§3-N). 효과는 측정 전까지 말하지 않는다.

---

## 1. 원장 추적 — "스탑이 왜 안 움직였나" (Iron Law: 수정 전)

브리프의 18(give-back 패자) + 8(giveback 상위 승자) 포지션을 `logs/v3_runtime.log` 의
`manage decision position=... situation=... action=... route=... reason=...` 저널 줄로 전수 census 했다.

> **먼저 정정(§3-N)**: 브리프가 지목한 `learning.sqlite3 manage_decisions` 에는 **abstain 사유가 없다.**
> 전 10,298 행의 `reason` 은 `hold` / `accepted` / `partial_budget_exhausted` / `add_lane_deferred_42i*` /
> `add_intent_assembled` 5종뿐이다(전수 count). `no_stop_candidate:<code>` 는 `ManageTickPlan.journal_entries`
> 의 per-entry 사유이고 **런타임 로그에만** 남는다(`app/manage_execution.py:2554` 가 유일 소비자).
> 그래서 사유 분포의 1차 출처는 원장이 아니라 로그다. → §8 잠재 결함 1.

### 1-a. 포지션별 지배 차단 사유 (로그 저널 줄, 코호트 26건)

| position (약칭) | net_r | mfe_r | 총 틱 | 최다 사유 (비중) | 2위 사유 |
|---|---|---|---|---|---|
| c2370241 BNB short | -0.31 | **6.47** | 24,109 | `rung_preserved` 18,605 (77%) | `no_improvement` 209 |
| 09926adc BTC short | -0.21 | 3.53 | 8,718 | `rung_preserved` 2,746 | `floor_no_improvement` 1,219 |
| 7689cad7 BNB long | -0.80 | 0.86 | 13,276 | `rung_preserved` 5,660 | `floor_no_improvement` 1,199 |
| aa6e2188 XRP long | -0.28 | 1.00 | 2,091 | `rung_preserved` 1,303 | `no_improvement` 444 |
| 7e18a3d6 BTC short | -0.50 | 0.74 | 1,978 | `rung_preserved` 1,037 | `below_proof` 43 |
| d5459c37 SOL long | -0.41 | 1.22 | 1,999 | `no_improvement` 683 | `rung_preserved` 548 |
| a10cce58 ETH long | -0.86 | 1.10 | 1,725 | `floor_no_improvement` 1,328 (77%) | `no_improvement` 186 |
| 86f9dae7 SOL short | -0.21 | 0.95 | 644 | `floor_no_improvement` 348 | `no_improvement` 242 |
| cd6ba4fb BNB short | -0.65 | 0.56 | 3,839 | `floor_no_improvement` 707 | `below_proof` 229 |
| 618b97aa BTC short | -0.77 | 0.93 | 383 | `floor_no_improvement` 146 | `no_improvement` 71 |
| 08a11c9e BNB long | -0.96 | 0.60 | 500 | `no_improvement` 364 | `floor_no_improvement` 125 |
| a1652d8d XRP short | -1.04 | 0.55 | 680 | `no_improvement` 351 | `below_proof` 62 |
| b99eac49 ETH long | -0.39 | 0.75 | 1,991 | `no_improvement` 475 | `floor_no_improvement` 164 |
| 031f1e6f BTC long | -0.27 | 1.58 | 501 | `no_improvement` 177 | `floor_no_improvement` 90 |
| 0f4793a5 BTC long | -1.05 | 0.87 | 1,141 | `no_improvement` 61 | `floor_no_improvement` 46 |
| 99359f06 XRP long | -0.36 | 0.79 | 87 | `no_improvement` 34 | — |
| **0fd751a4 SOL long** | -0.87 | 0.64 | 607 | **`hold` 607 (100%)** | — (tighten 상황 자체가 0회) |
| **f2e866e4 ETH short** | -0.49 | 0.52 | 1,219 | **`hold` 1,218** | — (tighten 상황 자체가 0회) |

승자 코호트 8건(48,129 틱) 합계: `rung_preserved` 32.6% · `no_improvement` 25.5% ·
`floor_no_improvement` 9.0% · `below_proof(+trail)` 0.9% · `accepted` 2.0%.

### 1-b. 사유 클래스 명명

세 사유가 전부인데 **뿌리는 두 개**다.

* **C1 — R-무지(R-blind) 보호 기하** (`floor_no_improvement` + `no_improvement`)
  스탑 레인의 모든 거리 — 트레일의 노이즈 버퍼(ATR 배수)와 보호 하한(마크 대비 가격 비율) — 이
  **시장 단위**로 정해져 있는데, 잠가야 할 것은 **포지션 고유의 리스크 단위 R**(태생 스탑 거리)이다.
  R 이 그 거리들보다 좁으면 **보호는 산술적으로 도달 불가**이고, 스탑은 영원히 손실권을 래칫한다.
* **C2 — 유령 rung 인질** (`rung_preserved`)
  체결되지도 않은 2차 진입 계획이 **해제 조건 없이** 실현된 초과수익을 태생 무효화에 묶어둔다.
* (C3 — 관리 상황 미발화 2건: `0fd751a4`·`f2e866e4` 는 tighten 상황이 한 번도 안 떴다. §8-4 참조.)

---

## 2. C1 의 산술 — 16/18 은 관리층이 무엇을 했든 본절 도달 불가였다

보호 하한 `noise_floor_distance = max(mark x round_trip_cost x 1/0.33, 0.5 x ATR)` 중
**비용 절반**은 `0.0012 x 3.0303 = 0.3636 %` of mark 다. 이것을 각 포지션의 R(= `initial_risk_cash/qty`)로
환산하면(`shadow_account_fills` 진입 체결 79건 조인):

| 지표 | 값 |
|---|---|
| 비용 하한만으로 본 `floor_in_R` | **중앙 1.04R** (p25 0.70 / p75 1.37 / max 2.34) |
| 자기 R 단위보다 넓은 하한을 진 진입 | **41 / 79** |
| 태생 스탑 폭(진입가 대비) 중앙 | 0.33 % (T1 §2-a 와 일치) |

스탑은 마크에서 `floor` 만큼 떨어져야 하므로, 스탑이 **본절선(net-BE)에 닿으려면**
`MFE >= floor_in_R + BE_offset` 이 필요하다. 실제 저널된 `charter_floor_r`(태생 ATR 포함 실측치)로 재판정하면:

**give-back 패자 18건 중 본절 도달이 산술적으로 가능했던 것은 2건뿐이다.** 나머지 16건은
트레일이 완벽히 동작했어도 스탑이 손실권을 벗어날 수 없었다.

`a10cce58`(ETH, MFE 1.10R, net -0.86R)이 그 표본이다 — 원장에 **15회 tighten 이 `accepted` 로 기록**돼 있고
스탑은 2530.96 -> 2534.42 로 계속 올라갔는데, 그 최고점조차 진입 아래였다. 래칫은 돌았고 잠긴 것은 0 이다.

> 이 결함은 이미 **진단된 채 방치**돼 있었다: `manage/charter.py` 헤더가 `floor_r > 1` 인 포지션은
> "본절 스탑에 도달할 수 없다"고 적고 `floor_no_improvement` 를 "#1 라이브 래칫 차단 사유 48%"로
> 기록하면서 **"MEASURED only — 노이즈 하한 VALUE 는 건드리지 않는다(노브 왕복 금지)"** 로 닫았다.
> 그 판단은 *다이얼을 되돌리는 것*에 대해서는 옳다. 이번 수리는 다이얼이 아니라 **기준(reference) 교정**이다.

### 2-a. 왜 비용 하한이 마크 기준인 것이 오류인가

비용 하한의 헌장은 *"제 나갈 값도 못 하는 스탑은 스탑이 아니다"* 이고, 근거가 된 2026-07-22 실사고는
**진입 대비 -0.032 %** 로 짓눌린 스탑이었다(gross 양수 / net 음수). 즉 그것은 `스탑 vs 진입` 속성이고,
정확히 `net_breakeven_price` 가 푸는 방정식이다. 그런데 하한은 `mark - stop` 으로 재므로
**유리한 이동폭 전체를 시험에 얹어**, 스탑이 이미 제 나갈 값을 버는 지점까지 계속 구속한다.
실사고가 사는 분기(본절 **아래** 스탑)는 교정 후에도 그대로 구속된다.

---

## 3. C2 의 증거 — 체결되지 않은 계획이 실현 수익을 인질로 잡았다

`scaling_cap_active` 는 2상이다. phase 1 = rung 이 아직 **계획만** 됨 -> 무조건 `True`(해제 조건 없음).
phase 2 = rung 이 **체결**됐고 확대 포지션이 새 평단에서 미증명 -> 블렌드 평단 수익 시험.

`shadow_account_fills` 로 각 포지션의 실제 ADD 체결을 확인했다:

| position | ADD 체결 | `rung_preserved` 틱 | 원인 상 |
|---|---|---|---|
| 09926adc · 7689cad7 · aa6e2188 · 7e18a3d6 · d5459c37 | **0건** | 2,746 / 5,660 / 1,303 / 1,037 / 548 | **phase 1 확정** (체결이 없으면 phase 2 는 `False` 를 반환하므로 다른 원인이 불가능) |
| c2370241 | 3건 | 18,605 | phase 1 추정(피크 구간에서 블렌드 이득이 하한보다 훨씬 커 phase 2 는 해제됐을 것) — **미확인**으로 남긴다 |
| 9981d3d0 (승자, MFE 8.22 -> net 2.48) | 1건 | 15,011 | **미확인** |

즉 **rung-지배 패자 6건 중 5건은 체결된 적도 없는 계획**이 스탑을 태생 무효화에 묶은 것이다.
`c2370241` 은 그 1,781분 동안 `breakeven_earned` 가 **11,492회** 발화했고(그 포지션 최다 상황),
같은 기간 최다 사유는 `rung_preserved` **18,605회**였다 — 본절 이동이 계속 요구되고 계속 기각된 서명이다.
(틱 단위 1:1 대응은 per-(situation,action,reason) 3중 census 를 따로 돌려야 확정된다 — 미확인.)

---

## 4. (i)~(vi) 판정 — 원장 근거로 채택/기각

| # | 브리프 제안 | 판정 | 근거 |
|---|---|---|---|
| (i) | 잠금 버퍼를 초기 R 단위와 정합 | **채택(재구성)** | 뿌리는 버퍼 배수가 아니라 C1 전체. 버퍼를 1R로 자르는 안은 **기각** — `no_improvement` 을 "앵커 미전진" vs "버퍼 과대"로 분리할 census 코드가 없어 귀속 불가(§3-E)이고, 저-kappa 코호트에서 2026-07-25 missed_runner 결함을 되열 위험. 대신 **본절선까지의 도달 가능성**만 복원했다(R1·R2). |
| (ii) | 첫 반대 구조에서 부분 익절 + 스탑 본절 | **절반 기각 / 절반 채택** | 부분 익절 레인은 **이미 발화하고 있다** — `PROFIT_BARRIER_REJECTION` 이 c2370241(favR 0.56)·09926adc(1.48)·7689cad7(0.50)·618b97aa(0.61)에서 각 1회 `partial_exit accepted`. 새 병렬 경로 불필요. **빠져 있던 것은 "스탑 본절" 절반뿐**이고 그것이 R1·R2 다. |
| (iii) | 진입 앵커 종가 되잃음 = 조기 EXIT | **기각(경계 밖)** | `PositionSnapshot`(`manage/ports.py:54-250`) 전 필드를 확인했다 — 진입 앵커 좌표가 **없다**(무효화 경계·판정가·TP1 뿐). 배선하려면 04/05 를 건드려야 하는데 브리프 §4 금지 경계다. 18건은 C1·C2 로 설명되므로 추정 신설을 얹지 않는다. |
| (iv) | 진전 없음 N봉 정리 | **기각(코호트 불일치)** | 이 규칙의 대상은 MFE<0.3R 코호트인데 본 슬라이스 18건은 정의상 MFE>=0.5R 이다. T1 §2-c 는 그 24건을 **진입 자리 문제(U12/U13)** 로 귀속한다. `TIME_BUDGET_EXHAUSTED` 옆에 두 번째 시간 경로를 만드는 것은 이원화. |
| (v) | BE 9분 시간 규칙 개정 | **기각(구속하지 않았음)** | BREAKEVEN_EARNED 는 코호트 26건 중 **3건**에서만 발화했고, 패자 18건 중에서는 1건(c2370241)뿐이며 그 1건은 전부 `rung_preserved` 로 기각됐다. 바(bar) 게이트 기인 `below_proof` 는 승자 census 의 **0.9 %**. 나머지 15건은 애초에 `fav >= be_earn_r(1.0R)` 에 도달한 적이 없다 -> **시간 규칙은 결함이 아니다.** 근거 없이 건드리지 않는다. |
| (vi) | ADD 는 증명 뒤에만 | **이미 구현됨(무변경)** | `adds.proof_preserving_add_quantity_cap`(`manage/adds.py:568-587`)이 블렌드 후 `peak_R_post >= min_proven_r` 를 보장한다 — 0.5R에서 가용 유닛 0, 1.0R에서 1:1. 요구된 불변식이 이미 사이징에서 emerge 한다. 추가 게이트는 중복. |

---

## 5. 구현 — 기존 lattice 확장, 병렬 경로 0, **신규 상수 0**

세 변경 모두 기존 단일 깔때기(`producer -> noise floor -> rung cap -> apply_stop_update` CAS) 안에 있다.
새 `Situation`·새 `ManageAction`·새 다이얼·새 상수를 **하나도** 만들지 않았다 — 세 규칙 모두
이미 선언된 SSOT(`net_breakeven_price`, `min_stop_atr_mult`, `charter.giveback_cap_r`)만 읽는다.

### R1. 구조가 본절을 증명하면 스탑은 최악이어도 본절
`payoff._structure_proven_breakeven` (신규 private 헬퍼) — `runner_trail_stop_outcome` 이 호출.
**규칙**: 트레일의 구조 앵커(확정 스윙 피벗 / VPVR major)가 이미 `net_breakeven_price` 를 넘었으면
후보는 그 선에서 바닥친다. 앵커가 본절 아래면 아무것도 바뀌지 않는다.
**근거**: 라이브 `kappa`(= S/ATR) 중앙 **1.33**(p25 0.95, `manage_decisions.charter_kappa` 115건)이라
강러너 버퍼 `0.5x1.4x3.0 = 2.1 ATR` 가 포지션이 감수한 리스크 전체보다 넓다 -> `anchor - buffer` 가
구조는 수익권인데 진입 아래로 떨어진다.
**불변**: 롱은 `max(candidate, net_be)` = 보호 방향으로만. 느슨해질 수 없다.

### R2. 비용 하한은 본절선을 넘은 스탑을 손실권으로 되밀지 못한다
`payoff._self_financing_floored_stop` (신규 private 헬퍼) + `_noise_floor_halves` (분리).
**규칙**: 후보가 이미 `net_breakeven_price` 이상이면 비용 절반은 **본절선까지만** 완화되고
**그 너머로는 가지 않는다**; 변동성(ATR) 절반은 그 위에 그대로 얹힌다. 본절 아래 후보는 전체 하한 유지.
**의도적으로 "비용 절반을 떼고 ATR 로만 클램프"가 아니다** — 그렇게 하면 얇은 ATR 에서 스탑이 마크에
들러붙어 07-22 교훈의 나머지 절반(`test_the_lower_trail_bar_never_glues_the_stop_to_the_mark`)을 깬다.
실제로 1차 구현이 그 테스트 5건을 깼고, 그 실패를 신호로 규칙을 **본절선까지**로 좁혔다.
**보존**: `noise_floor_distance` 의 **값은 불변** — `charter.floor_r` census·`levels/query`·
`scaling_cap_active` 가 읽는 숫자는 그대로다(계약 테스트 추가).

### R3. 시장이 떠나버린 계획은 스탑을 더 붙잡지 못한다
`service._planned_rung_is_live` (신규 private 헬퍼). `scaling_cap_active` 의 **시그니처·본문은 원복**했다 —
캡의 기하는 payoff 소관이고 "계획이 아직 살아 있나"는 service 소관이라, 호출부에서
`_plan_has_ladder_rung(...) and _planned_rung_is_live(...)` 로 합성한다(payoff API 변경 0).

**1차 안은 이 세션에서 반증됐다(§3-N).** 처음엔 "피크가 proof bar(0.5R)를 넘으면 은퇴"로 냈는데,
레포 자체의 guard 케이스(`test_a_tighten_is_capped_below_the_rung_so_the_2nd_entry_survives`)가
그것을 깼다 — 거기서는 **현재가가 rung 밴드(99,101) 안에** 있고 2차가 곧 체결될 참이다. 그 상태에서
계획을 은퇴시키면 사려던 바로 그 딥에서 털리는 **2026-07-22 결함이 되살아난다.** 수익은 계획을
죽이지 않는다 — **거리**가 죽인다.

**채택 규칙**: rung 으로 **되돌아가는 데 필요한 반납분**이 이 포지션이 허용하는 giveback 을 넘으면
그 계획은 죽은 것이다. 허용치는 신규 상수가 아니라 그 틱의 `tick_giveback_cap_r`(charter 의 LeBeau
profit-milestone 사다리 — `EXHAUSTION_GIVEBACK` 이 발화하는 바로 그 값)이다. 그래서 이것은 임계값
선택이 아니라 **내부 정합성** 조건이다: 되돌아가는 비용이 giveback 캡을 넘으면, 가격이 거기 닿을
때쯤엔 이미 EXHAUSTION_GIVEBACK 이 tighten 을 요구하고 있을 것이고 캡은 격자가 이미 내린 결정을
가로막고 있는 셈이다. R 단위는 `charter.stop_distance`, 밴드 edge 는 되돌림이 **먼저 닿는** 쪽
(롱=천장/숏=바닥)을 써서 계획이 최대한 오래 살게 한다.

**FAIL-SAFE**: charter 부재(=R 단위 없음)·밴드 부재·피크 부재·캡 부재 = **계획 유지**(U15 이전 거동).
레거시/미charter 포지션은 계획을 절대 은퇴시키지 않는다. 그래서 위 guard 테스트 2건이 다시 통과한다.
**phase 2(실제 체결)는 손대지 않았다.**

---

## 6. 사후 재판정 — "본절이 산술적으로 도달 가능했나" (효과 단정 아님)

`charter_floor_r`(현행) vs `min_stop_atr_mult / kappa`(R1·R2 적용 후 이익측 구속) 로 재계산.
**이것은 기하학적 *도달 가능성*(필요조건)이지 실현 R 의 약속이 아니다**(§3-N).

| 코호트 | 필요 MFE 중앙 (현행 -> 수리 후) | 본절 도달 가능 건수 (현행 -> 수리 후) |
|---|---|---|
| give-back 패자 18건 | 1.63R -> **0.87R** | **2/18 -> 9/18** |
| 승자 29건 | 1.02R -> **0.61R** | 24/29 -> **29/29** |
| 전체 79건 | 1.32R -> **0.71R** | — |

즉 **여전히 9/18 은 도달 불가**다 — 그 9건의 남은 병목은 관리층이 아니라 **태생 스탑 폭**(kappa)이고,
U13(구조 스탑)이 kappa 를 Turtle 앵커 쪽으로 올리면 같은 코드가 더 많이 잠근다. C2(rung) 해제분은
이 표에 **포함되지 않았다**(별개 축 — §3 의 6건).

### 6-a. 왜 "틱 단위 재적용"이 아니라 도달 가능성 표인가 (브리프 §3-4 전제 확인)

브리프가 지목한 `exit_reviews.payload_json` 의 `mark_path_*` 는 **실존한다**(113행 전수 확인:
`mark_path_mfe_r` · `mae_r` · `peak_giveback_r` · `time_to_peak_seconds` · `sample_count` ·
`coverage` · `basis` · `max_gap_seconds`). 다만 전부 **경로의 요약 통계이지 경로 자체가 아니다** —
틱별 mark 시계열이 아니므로 "이 틱에 새 규칙이면 스탑이 어디였겠나"를 재생할 수 없다.
`manage_decisions` 의 `favorable_r`/`max_favorable_r` 이 유일한 in-trade R 경로인데
**중복 제거되어 희소**하다(포지션당 중앙 56행, 최소 3행 — 최악 give-back 인 `c2370241` 이 3행).
그래서 §6 표는 **필요조건(기하학적 도달 가능성)** 으로 냈고, 실현 R 은 주장하지 않는다(§3-N).
진짜 틱 재생이 필요하면 `observation_snapshots` 기반 replay 하니스가 선행돼야 한다(본 경계 밖).

---

## 7. 검증

모두 `C:/pt/lowprio.py` 경유(라이브 봇과 디스크 공유 — 호스트 전역 heavy-run 락 준수), 각 1회.

```
843 passed in 13.51s
```
(변경 모듈 + 직접 소비자 11개: test_payoff · test_stop_noise_floor · test_rung_preserving_stop ·
test_charter_thresholds · test_adds · test_service · test_service_soft · test_conflict_matrix ·
test_classifier · test_manual_only_mode · test_playbook)

중간 경과(정직하게 남긴다): 최초 광역 회귀 `3 failed, 2133 passed in 2880.23s (0:48:00)` 였고,
그 3건이 **R1·R3 의 설계 결함을 잡아냈다**(위 R3 반증 + R1 census 단계 귀속 변화). 셋 다 수리 후 위 결과.

**뮤테이션 프로브 3/3** (`C:/pt/u15_mutations.py` — 워크트리 무편집, in-process monkeypatch 후 복원):
```
MUTATION CAUGHT   R1 structure-proven breakeven
MUTATION CAUGHT   R2 cost half lifted to break-even
MUTATION CAUGHT   R3 a rung the market left behind is retired
all three rules restored in-process: True
```

**불변식**: `manage/stops.py`(no-retreat CAS 단일 깔때기) diff **0줄** · `app/manage_execution.py`
(kill-exit allowlist) 무변경 · `manage/priority.py`(격자) 무변경 · `payoff.__all__` 공개 API 무변경
(신규는 전부 private 헬퍼) · `noise_floor_distance` **값** 불변(계약 테스트 추가).
kill 관련 테스트(test_service::kill_exit_resolves_to_a_flatten_directive ·
test_classifier::kill_exit_required_fires · test_manual_only_mode::the_kill_exit_lane_still_flattens ·
test_conflict_matrix kill 4건 · test_playbook::a_kill_demanded_flatten_tick_is_untouched)는 위 843 에 포함.

---

## 8. §3-J 현재 무해하나 미래 결합에서 터질 결함

1. **abstain 사유가 원장에 없다 (S2, 관측 계층)** — `manage_decisions.record_json.reason` 은
   plan-level 사유만 싣고 `no_stop_candidate:<code>` 는 로그에만 남는다. 로그는 회전·프루닝 대상이므로
   **이 슬라이스의 근거 자체가 영속적이지 않다.** 효과 측정(n>=40 재산출)이 로그에 의존하게 되는데,
   그 사이 로그가 잘리면 재현 불가. 소유 = `app/manage_execution.py` / `manage/journal.py`(본 경계 밖).
2. **`no_improvement` 단일 코드가 두 원인을 덮는다 (S2)** — 생산자 단계의 `no_improvement` 은
   "앵커가 전진하지 않음"과 "버퍼가 과대해 앵커 전진분을 삼킴"을 구분하지 못한다. RUN-1 이 floor 단계에
   대해 한 stage-split 을 생산자 **내부**에도 해야 (i) 의 버퍼 축을 근거 있게 판정할 수 있다. 이것이
   본 슬라이스에서 버퍼 캡을 **기각**한 이유이고, 다음 슬라이스의 선행 조건이다.
3. **C2 해제가 rung 체결률을 낮춘다 (S2, 의도된 교환)** — R3 로 캡이 풀리면 스탑이 fill 존 안에
   앉을 수 있어, 2차를 채워줬을 딥이 대신 본절 스크래치가 된다. 측정 대상: 캠페인 ADD 체결 건수
   (현재 legs>=2 6건)가 수리 후 줄어드는지. 줄어들더라도 -0.31R~-0.80R give-back 과의 교환이 우선이다.
4. **`0fd751a4`·`f2e866e4` 는 tighten 상황이 한 번도 안 떴다 (S2, 미해결)** — MFE 0.64R/0.52R 인데
   `no_material_change` + `invalidation_zone_approached`(P4 HOLD 관측) 만 발화했다. soft fact 게이트
   (`momentum_value`/`structure_value` 가용성)의 문제로 보이나 **본 슬라이스에서 원인을 확정하지 못했다**
   — `decision_contexts` 가 zlib blob 이라 게이트 입력을 복원하려면 별도 디코더가 필요하다. 미확인.
5. **`charter.floor_r` census 의 의미가 바뀐다 (S3)** — 값은 불변이지만, 이제 `floor_r > 1` 이
   "본절 도달 불가"를 뜻하지 않는다(R2 가 본절선을 열었다). `manage/charter.py` 헤더 주석이
   그 해석을 담고 있어 다음 독자를 오도할 수 있다 — 주석에 U15 단서를 달았다.

---

## 9. 남은 위험

* **표본이 작다(80건 / give-back 18건).** §6 표는 기하학적 도달 가능성이고 실현 R 이 아니다.
  효과는 T1 §5 대로 **n>=40 청산 재산출 전까지 말하지 않는다.**
* **R3 의 0.5R 바는 측정된 최적값이 아니라** 기존 `min_proven_r` SSOT 의 재사용이다(신규 상수 회피가
  우선). rung-지배 패자 6건의 MFE 는 0.74~6.47R 이라 어느 값이든 전부 잡히므로, 이 표본으로는
  0.5 와 1.0 을 구분할 수 없다 — forward 재가중 대상.
* **`c2370241`·`9981d3d0` 의 `rung_preserved` 가 phase 1 인지 phase 2 인지 미확인**(ADD 체결이 있어
  양쪽 다 가능). 나머지 5건은 체결 0건이라 phase 1 확정.
* **모델-독립 검수 미수행** — 브리프 지시대로 2렌즈 REFUTE 는 생략했다(lead 가 보낸다).
  현 상태 = `self-reviewed, no cross-model`.
