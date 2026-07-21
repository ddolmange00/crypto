# 자동 조정 + 승인 버튼 워크플로 — 조사·설계 (구현 아님)

> 작성 2026-07-21 · 담당 opus · **read-only 조사 + 설계만. 구현·커밋 없음.**
> 대표님 요구 2건 → 봇 현행 학습 루프 실측 진단 → 설계(자동/승인/금지 경계 + 승인 큐 UX + 과적합 가드 + 슬라이스 + 결정 항목).
> 모든 file:line 은 `00_auto_trade/src/auto_trade/` 기준 실코드 grep/read 로 확인.

---

## 0. 대표님 요구 (원문)

1. "복기 한 거로 다음날에는 진짜 복기한 거 실수 안 하고 보완할 수 있게 **자동으로 시스템적으로 업그레이드 조정** 기능도 가능하려나."
2. "큼직한 변경 필요한 거는 **대시보드 관리 페이지에 띄워주고 거기서 내가 승인 버튼 누르면 적용**되거나 설명 필요하면 대시보드에서 자세하게 설명."

**해석(리터럴 요청 너머 진짜 목표):** 봇이 스스로 복기(exit-regret)한 것을 **다음날 실제 거동에 반영**하되, 무지성 매일 조정(과적합)이 아니라 **통계로 검증된 것만** 자동 반영하고, **큰 변경은 대표님 승인 게이트**를 거친다. 즉 "측정만 하고 끝나는 현 루프"를 "측정→검증→(소폭 자동 / 큰 변경 승인)→반영" 폐루프로 닫는 것.

---

## 1. 진단 — 현 학습 루프는 자동 조정하지 않는다 (측정만·act 미배선)

봇에는 자동 조정의 **뼈대(shrinkage·effective_n·graduation·LCB·holdout·acceptance)가 이미 존재**하나, **측정→행동을 잇는 단 하나의 다리(graduation)가 의도적으로 fail-closed(미배선)** 이다. 결과: 봇은 **영구 bootstrap 모드**로 돌며 데이터 기반 파라미터 조정이 0이다.

### 1-A. graduation 은 라이브에서 절대 일어나지 않는다 (핵심 발견)

- **증거 1 (미배선 선언):** `app/ticks.py:427-428` —
  > "The monotonicity PROOF runner (record_monotonicity_verification) is NOT wired in this slice, so every cell stays **ungraduated (fail-closed: no arming)** until the proof executor is a follow-up."
- **증거 2 (호출자 0):** `record_monotonicity_verification` 는 `learn/calibration.py:405` 에 **정의만** 있고, 전 코드베이스에서 **호출자가 없다**(grep 결과 = 정의 1건 + ticks.py 주석 1건뿐).
- **증거 3 (판정 게이트가 proof 에 종속):** graduation 승격 판정 `_record_transition_if_eligible`(`calibration.py:581-642`)은 첫 줄에서 `proof = self._latest_monotonicity(...)` 를 읽고 `proof is None: return`(588-590). proof 가 기록된 적이 없으므로 **항상 early-return → `calibration_transitions` 에 ARMED_TIERED 전이가 한 번도 안 쓰인다.**
- **증거 4 (소비 시 항상 ungraduated):** 진입 사이징이 읽는 `lookup`(`calibration.py:668-762`)은 `authoritative_arm`(691-697)이 ARMED_TIERED 전이를 요구하는데 전이가 없으므로 항상 `False` → `resolve_edge_estimate(None, ...)`(705) → **graduated=False 인 bootstrap edge**(`calibration.py:798-820`) 반환.

### 1-B. 그 결과: 봇은 영구 bootstrap — 사이징이 고정, 데이터 조정 0

edge.graduated 가 항상 False 이므로:

- **사이징(`risk/edge_policy.py:26-30`):** ungraduated → `min(max_trade_risk_fraction, base_r)` **고정 bootstrap 분수**. calibration band(A/B/C) tier 배수(`tier_mult[style][band]`, 33행)는 **절대 적용 안 됨**. 즉 셀이 아무리 좋은 실적을 쌓아도 사이징이 커지지 않는다.
- **진입 EV 게이트(`risk/engine.py:87-91`):** 체결후-비용 LCB EV 게이트(`edge_not_selectable_after_current_cost`)와 capacity 게이트가 **graduated edge 에만** 걸린다. bootstrap 진입은 이 EV 게이트를 통과(우회)한다.
- 종합: **관측이 쌓여도 진입·사이징 거동은 변하지 않는다.** 학습 루프가 "다음날 보완"에 개입하는 경로가 현재 0.

### 1-C. 살아있는 것 = 측정(관측 적재·복기), 죽어있는 것 = 행동·검증기

| 컴포넌트 | 배선 상태 | 실코드 근거 |
|---|---|---|
| **calibration 관측 적재** | ✅ **라이브** (매 tick fold) | `worker_group.py:199` → `ticks.py:429` `refresh_from_shadow_fills` — 완결 shadow fill 을 셀별 관측으로 durable 적재(`calibration.sqlite3`). shrunk net-R·LCB 계산됨(`calibration.py:560-579`)이나 행동으로 안 넘어감 |
| **exit-regret 복기** | ✅ **라이브·record-only** | `bootstrap.py:285,426-428` 스토어 구성 + `worker_group.py:210` `exit_review_tick` 스케줄. 완결·markout-성숙 포지션을 조기청산 후회 verdict 로 `learning.sqlite3` 에 적재. **읽어서 반영하는 소비자는 없음**(순수 복기 기록) |
| **graduation 승격** | ❌ **미배선(영구 fail-closed)** | §1-A. proof runner 호출자 0 → 전이 0 → 영구 bootstrap |
| **acceptance / trials(holdout)** | ❌ **app 미배선(dormant)** | `learn/acceptance.py`·`learn/trials.py` 는 `learn/__init__.py` 에서만 import — **app/ 소비자 0**(grep 확인). 라이브러리 scaffolding |
| **numeric_tuning 다이얼** | ❌ **정적·런타임 mutation 0** | `app/__main__.py:157` `RuntimeConfig(mode=RuntimeMode.SHADOW)` → numeric_tuning 빈 dict. `numeric_tuning[` 쓰기 grep = **0건**. 모든 임계·다이얼은 코드 기본값 고정 |

**진단 결론:** 대표님 요구 #1("복기→다음날 자동 보완")의 **왼쪽(복기 측정)은 라이브, 가운데(검증→행동 다리=graduation)는 의도적 미배선, 오른쪽(config 반영)은 정적**. 자동 조정 기능은 **부재**하나, 그 뼈대는 이미 봇에 설계·구현되어 있고 **다리 하나(proof runner)를 켜고 승인 게이트를 얹으면** 요구가 그대로 실현된다. 이것이 exit-regret 이 record-only 인 것과 동일 계열(측정은 되나 반영 미배선)이다.

---

## 2. 설계 — 자동 / 승인 / 절대금지 3-경계

> 도리(SSOT, lead 가 대표님께 확정): 자동 조정 = **무지성 매일 조정 아니라 통계 졸업한 것만**. 자동 허용 = 데이터 학습분(p_win·셀 edge·사이징 배수, graduation 통과). 자동 금지 = 안전선(kill·실거래차단·상한·청산버퍼 = red line). 큰 변경·새 전략 = 대표님 승인.

봇의 기존 graduation 상태기계(`GraduationState`: BOOTSTRAP / ARMED_TIERED / DEMOTED, `calibration.py:77-80`)가 이 3-경계에 거의 1:1로 맞아떨어진다. 이를 활용한다(신규 개념 최소화 = via-negativa).

### 2-A. ⚙️ 자동 (무승인) — "armed 셀 안에서의 연속·소폭 드리프트"

- **대상:** 이미 대표님이 **승인해 armed 된 셀** 안에서, 관측이 쌓이며 shrunk net-R·LCB·n_eff 가 **연속적으로 갱신**되는 것(= `lookup` 이 이미 매 진입 시 하는 계산, `calibration.py:566-578`).
- **왜 자동 안전한가:** ① shrinkage(`credibility = n_eff/(n_eff+k)`, k=150)가 소표본을 prior 로 강하게 끌어당겨 급변 억제 ② LCB(z=1.645 편도 95%, `calibration.py:560-563`)로 보수적 하한만 사용 ③ 사이징 변화폭이 `max_trade_risk_fraction` 하드캡에 항상 클램프(`edge_policy.py:28,35`) — armed tier 여도 상한 불가침 ④ band 자체는 안 바뀜(같은 tier 배수 유지, 연속량만 이동).
- **효과:** 매일 조금씩 나은 추정으로 사이징이 부드럽게 미세조정 — "무지성 매일 조정"이 아니라 이미 통계장치가 걸린 연속 갱신.

### 2-B. 🔔 승인 필요 — "graduation 상태 전이 = 큰 변경"

**대시보드 승인 큐로 올린다.** 세 가지 전이가 대표님 요구 #2 의 "큼직한 변경":

1. **BOOTSTRAP → ARMED (새 셀 승격):** 셀이 고정 bootstrap 사이징에서 **tier 배수 사이징으로 전환**. 사이징 성격이 바뀌는 큰 변경 = 승인.
2. **band 승격/강등(A↔B↔C):** tier 배수(`tier_mult`)가 바뀜 = 사이징 크기 계단 변화 = 승인.
3. **ARMED → DEMOTED:** 실적 악화로 tier 박탈 → bootstrap 복귀. **안전 방향(사이징 축소)이므로 자동 즉시 적용을 허용하되 대시보드에 사후 통지**(승인 대기로 리스크 노출 연장 금지 — thinking-reversibility: 축소는 되돌리기 쉬운 안전 방향).
4. **전략 on/off, 새 전략 편입, 사이징 배수표(`tier_mult`) 자체 변경:** 항상 승인(learning_loop 최중검수 영역, review_stack §5).

> **판정 근거의 통계 게이트(이미 구현됨, `calibration.py:601-609`):** 전이 후보 자격 = `proof.verified` AND `proof_cut_is_current` AND `n_eff ≥ minimum_n_eff(20)` AND `shrunk_net_r ≥ band_c_min` AND `shrunk_lcb > 0`. **승인 큐에는 이 게이트를 통과한 후보만 올린다** — 대표님은 "통계적으로 이미 검증된 것"만 보고 승인/거절만 판단.

### 2-C. 🔒 절대 금지 — 안전선(학습 대상에서 격리 확인됨)

**학습 루프가 건드릴 수 없고, 승인 큐에도 절대 올리지 않는다:**

- kill authority(`infra/kill.py` — KillPolicy·kill_entries 판정), 실거래 차단(정책1), 심볼 제한(정책2).
- 사이징 하드 상한 `max_trade_risk_fraction`(armed tier 여도 클램프, `edge_policy.py:28,35`).
- 청산버퍼·liquidation 게이트(`risk/liquidation.py`), portfolio heat 캡.

**격리 실측 확인:** 학습 경로(calibration lookup)는 오직 `EdgeEstimate` 하나를 생산해 하류(sizing/EV gate)가 소비한다. **kill·캡·버퍼는 `RiskLimits`/`infra/kill.py` 코드 소유**로 학습 산출물이 도달하지 못한다. graduation 이 켜져도 사이징은 `max_trade_risk_fraction` 에서 하드 클램프되어 안전선을 못 넘는다 = **구조적으로 격리됨**(별도 방어 불필요, 현 구조가 이미 red line 을 학습 밖에 둠).

---

## 3. 승인 큐 UX — 대시보드 관리 페이지

### 3-A. 현 대시보드 = read-only Flask (쓰기 경로 부재 → 신설 필요)

- `dashboard/app.py`(177줄) + `dashboard/crypto_reader.py`(5001줄)가 V3 durable sqlite 를 **read-only** 직독: `runtime.sqlite3`(effect store)·`learning.sqlite3`(manage decisions + exit_reviews)·`observations.sqlite3`·`calibration.sqlite3`(셀 graduation 원장) — `crypto_reader.py:5-12` 주석에 소스 명시.
- **승인 큐는 POST(쓰기) 경로가 필요**하나 현 대시보드엔 없음 → 관리 페이지 + 승인 엔드포인트 신설이 이 워크플로의 핵심 구현물.

### 3-B. 제안 카드 (대표님이 보는 것)

승인 큐의 각 항목 = **제안 카드**. 대표님 요구 #2("무엇을·왜 + 설명 필요시 상세"):

```
┌─ 제안 #17 · 셀 승격 (BOOTSTRAP → ARMED band B) ──────────────┐
│ 무엇을:  A6 / trend_up / LONG / swing 셀을 tier 사이징으로 승격  │
│          → 진입 리스크 base_r 0.5% → band B 배수 ×1.4 = 0.7%     │
│ 왜:      shrunk net-R +0.13R · LCB +0.04R(>0) · n_eff 24(≥20)   │
│          monotonicity proof VERIFIED · 데이터컷 최신               │
│ 근거데이터: 최근 24 유효표본 · 승률 xx% · 조기청산 후회 −xxR(복기)  │
│ 예상효과: 이 셀 사이징 +40% (상한 max_trade_risk_fraction 내)      │
│ 리스크:  band B 는 아직 A 아님 · DEMOTE 조건 = LCB≤0 시 자동 축소  │
│ [ 상세 설명 ▾ ]   [ ✅ 승인 ]   [ ❌ 거절 ]                        │
└──────────────────────────────────────────────────────────────┘
```

- **"상세 설명 ▾"**: 셀의 관측 시계열·shrinkage 계산 과정·복기(exit_review) verdict 원문·proof digest 를 펼쳐 봄(대표님 "설명 필요하면 대시보드에서 자세하게").
- 카드의 모든 숫자는 **봇이 실제로 판정한 값 직인용**(`feedback_dashboard_mirror_of_bot` — 대시보드는 봇 사고의 거울, 임의 재판정 금지). shrunk_net_r·LCB·n_eff·proof 는 `calibration.sqlite3` 에서, 복기는 `learning.sqlite3` exit_reviews 에서 직독.

### 3-C. 승인 시 반영 경로 (config 주입)

승인 버튼 → durable `graduation_proposals` 스토어에 `approved` 표기 → **봇이 다음 calibration_tick 에 승인된 전이만 `calibration_transitions` 에 커밋**(= graduation 상태기계가 이미 쓰는 테이블, `calibration.py:625-642`). 이후 `lookup` 이 armed 로 읽어(691-697) tier 사이징 적용. **즉 승인 = "미배선 proof runner 를 대표님 승인으로 게이트해 켜는 것"** — 신규 반영 배관이 아니라 기존 graduation 다리에 승인 밸브를 다는 것.

- 전략 on/off·배수표 변경은 `RuntimeConfig.numeric_tuning`(`infra/config.py:80` NUMERIC_TUNING_KEYS) 주입 또는 전략 레지스트리 토글로 반영(현 정적 → 승인분만 주입하는 로더 신설).

---

## 4. 과적합 가드 (봇 기존 장치 재사용 — 신설 최소)

무지성 매일 조정을 막는 장치가 이미 구현되어 있고, 승인 큐 자격 게이트로 재사용한다:

1. **shrinkage(credibility)** — `calibration.py:566` k=150. 소표본을 prior 로 끌어당겨 급변 억제.
2. **effective_n(`learn/effective_n.py`) + minimum_n_eff=20** — 표본 부족 셀은 승격 후보에서 배제(`calibration.py:606`).
3. **LCB > 0(편도 95% 하한)** — 운 좋은 상방이 아니라 **보수적 하한이 양수**여야 후보(`calibration.py:608`). 노이즈 승격 차단.
4. **monotonicity proof(`proof.verified` + 데이터컷 최신)** — 승격 수학이 단조 검증을 통과해야 함(`calibration.py:602-604`).
5. **DEMOTE 자동 강등** — armed 셀이 자격 상실 시 bootstrap 복귀(`calibration.py:617-622`), 안전 방향.
6. **[제안] 연속 2회 검증** — holdout(`learn/trials.py`, 현재 dormant)을 켜 승격 후보를 **out-of-sample holdout 에서도 통과**해야 큐에 올리는 2차 관문 추가(과적합 2중 방어). 이는 새 배선이나 봇에 이미 있는 trials 모듈 활용.

---

## 5. 슬라이스 분해 (구현은 별도 세션 — 각 슬라이스 검증 후 다음)

| # | 슬라이스 | 산출 | 검증 |
|---|---|---|---|
| S1 | **proof runner 배선** | `record_monotonicity_verification` 를 계산·기록하는 tick 실행부. graduation 판정이 **후보만 산출**(자동 커밋 X) | pytest + 후보가 게이트(§4) 통과분만 나오는지 |
| S2 | **`graduation_proposals` durable 스토어** | 후보 전이를 pending 으로 적재하는 sqlite 테이블 + 근거(stats·proof·복기 verdict) 스냅샷 | 계약 테스트(뮤테이션으로 실효 검증, `feedback_wiring_to_consumer`) |
| S3 | **대시보드 관리 페이지 + 제안 카드(read)** | pending 제안을 카드로 표시(무엇·왜·근거·효과·리스크·상세) | 카드 숫자 = 봇 판정 직인용 대조 |
| S4 | **승인/거절 POST 엔드포인트** | 승인→proposals `approved` 표기(멱등·감사로그). 안전선 항목은 엔드포인트에서 하드 거부 | 승인 흐름 통합테스트 + 안전선 거부 테스트 |
| S5 | **승인→반영 게이트** | calibration_tick 이 `approved` 전이만 `calibration_transitions` 커밋. DEMOTE 는 승인 없이 자동 | armed 후 lookup 이 tier 사이징 반영하는지 end-to-end |
| S6 | **복기 연결 + holdout 2차 관문(선택)** | 제안 카드에 exit_review verdict 근거 결합 + trials holdout 게이트 | 복기 verdict join + holdout 통과분만 승격 |

> 각 슬라이스: 착수 전 §7-1 게이트 → 구현 → pytest + 2-lens(safety-auditor + quant-reviewer) REFUTE → grok 독립검수(learning_loop 최중검수, review_stack §5) → S0=0 확인 후 다음.

---

## 6. 대표님 결정 항목

1. **자동/승인 경계 승인:** ⚙️자동 = armed 셀 내부 연속 드리프트(이미 통계장치 걸림) / 🔔승인 = graduation 상태 전이(새 셀 승격·band 변경·전략 on/off) / 🔒금지 = kill·상한·버퍼. **이 경계가 대표님 의도와 맞습니까?**
2. **DEMOTE(사이징 축소·안전방향) 처리:** 승인 없이 자동 즉시 적용 + 사후 통지 (권장 — 축소는 되돌리기 쉬운 안전방향), vs 축소도 승인 대기. **권장: 자동.**
3. **승인 세분도:** 셀 단위 개별 승인(정밀·건수 많음) vs "이 전략의 모든 승격 일괄 승인"(간편·거친 통제). **권장: 개별 카드 + 전략 단위 일괄 버튼 병행.**
4. **holdout 2차 관문(S6):** 과적합 2중 방어로 켤지(승격 느려짐·안전) vs shrinkage+LCB 1차 게이트로 충분히 보고 생략. **권장: 켬(learning_loop 최중검수 영역).**
5. **안전선 격리 확인:** kill·`max_trade_risk_fraction`·청산버퍼가 학습·승인 큐에서 **영구 격리**된다는 설계(§2-C)를 확정. **불가침 red line 재확인 요청.**

---

## 7. 보고 요약 (원칙15 형식)

- **[원인]** 봇 학습 루프는 관측 적재(calibration_tick)·복기(exit_review)는 라이브지만, 측정→행동을 잇는 graduation 다리가 의도적 미배선(proof runner 호출자 0, `ticks.py:427`·`calibration.py:405,588`) → **영구 bootstrap 사이징, 데이터 기반 자동 조정 0**. acceptance/trials·numeric_tuning 도 미배선/정적. 즉 자동 조정 기능은 **부재하나 뼈대는 완비**.
- **[[설계 내용]]** 기존 graduation 상태기계(BOOTSTRAP/ARMED/DEMOTED)에 얹어: ⚙️자동=armed 셀 내부 연속 드리프트(shrinkage+LCB+캡으로 이미 안전) · 🔔승인=상태 전이를 대시보드 승인 큐(제안 카드: 무엇·왜·근거·효과·리스크·상세 + 승인/거절 버튼, 승인→calibration_transitions 커밋으로 반영) · 🔒금지=kill·상한·버퍼(구조적 격리 확인). 과적합 가드=봇 기존 shrinkage·n_eff·LCB·proof·DEMOTE + holdout 2차 관문. 6 슬라이스 분해.
- **[영향 범위]** 조사 read-only. 설계 문서 1건 생성만. 코드 무변경. 구현 시 review_priority 최중(learning_loop) — 슬라이스별 2-lens+grok 필수.
- **[검증 결과]** 모든 진단 주장 file:line 실코드 grep/read 확인(§1 표). 미배선 = 호출자 0 grep 으로 입증(부분 검색 아닌 전 코드베이스).
- **[남은 위험]** ①proof runner 배선 시 graduation 수학 자체의 lookahead 재검수 필수(S0 급). ②승인 큐 POST 엔드포인트 = 대시보드 첫 쓰기 경로 → 인증·멱등·안전선 하드거부 검증 필요. ③numeric_tuning/전략토글 주입 로더는 신규 배관 — 조용한 폴백 금지, 계약 테스트로 소비 검증.

**목적 기여(§3-M):** 이 설계는 대표님 목표("복기한 실수를 다음날 안 하게 자동 보완 + 큰 변경은 승인")를 봇 기존 뼈대를 켜서 실현하는 경로를 제시 — 감사·정리가 아니라 부재 기능의 구현 설계다.
