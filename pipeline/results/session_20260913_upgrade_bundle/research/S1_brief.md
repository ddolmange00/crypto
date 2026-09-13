# S1 — 라이브 결함: 수익 반납 중 스탑이 못 움직인다 (astra 구현 브리프)

You are implementing in this worktree (cwd). Answer in Korean. Do NOT read the whole codebase — read only the files listed. Deliver a minimal diff.

## 사실 (실측, 2026-09-14 07:1x KST)
- 포지션 `scenario-7d9839b8a5a0140cbf26:leg1:BTCUSDT:short`, 출생 2026-09-11 20:03Z, qty 0.02595, avg entry 77364.20.
- 마지막 원장 기록(learning.sqlite3 `manage_decisions`, 22:09Z): `situation=target_zone_reached action=tighten_stop reason=accepted directive_stop_price=77250.20 favorable_r=1.604 max_favorable_r=3.081 charter_floor_r=0.958 charter_kappa=0.907 charter_phi=0.316 mark_basis=quote_mid`.
- 재기동 #13(20:35Z) 이후 `logs/v3_runtime.log` 의 이 포지션 manage decision 줄 uniq count:
  - 897 `situation=exhaustion_giveback action=tighten_stop route=risk_reduce reason=no_stop_candidate:floor_no_improvement`
  - 73 `exhaustion_giveback ... no_stop_candidate:no_improvement`
  - 45 `regime_transition ... floor_no_improvement` · 7+4 `rung_preserved`
- 즉 peak +3.08R → 현재 +1.60R 로 **1.5R 을 반납하는 동안** 관리가 스탑을 사실상 못 옮겼고(스탑 77250 = 진입 −114 USD ≈ +0.3R 근방), 유일한 선출 액션이 TIGHTEN_STOP 인데 그 후보가 floor 클램프 뒤 개선이 없어 abstain 된다.
- U15(2026-09-14 착륙)가 `floor_no_improvement` 를 "#1 차단(48%)"으로 진단하고 `payoff._self_financing_floored_stop`(cost half 를 net-BE 까지만 면제)를 넣었지만, 라이브에서 여전히 지배적이다.

## 대표님 규칙 (이 슬라이스가 구현할 트레이더 규칙)
"익절라인은 포지션관리하면서 더 빨리 챙길 수도, 더 끌고 갈 수도 있다. 손절선은 너무 타이트 금지." → 반납 국면(EXHAUSTION_GIVEBACK, 증명된 러너)에서는 **peak 기준으로 잠그거나 일부를 실현**해야 한다. mark 기준 노이즈 floor 가 "peak 대비 잠금"을 영원히 막는 것은 결함이다.

## 읽을 파일 (이것만)
- `00_auto_trade/src/auto_trade/manage/payoff.py` — `STOP_ABSTAIN_*`(~139), floor 설명(~92-135), `noise_floored_stop_outcome` / `_self_financing_floored_stop`(~800-930), `runner_trail_stop`.
- `00_auto_trade/src/auto_trade/manage/charter.py` 헤더(1-60, floor_r 의미).
- `00_auto_trade/src/auto_trade/manage/priority.py` 140-160 (EXHAUSTION_GIVEBACK → P3 TIGHTEN_STOP 정책), 450-480.
- `00_auto_trade/src/auto_trade/manage/service.py` 2330-2350, 2650-2700 (giveback 시 slack tier TIGHT 1.0), `_assemble_*` 의 TIGHTEN 경로.
- `00_auto_trade/src/auto_trade/manage/soft_facts.py` 85-125, 188-215 (`_giveback_exhausted`, giveback_cap).
- `00_auto_trade/src/auto_trade/manage/models.py` 94-116 (ManageAction — **이 enum 만 사용, 새 액션 금지**).
- `00_auto_trade/src/auto_trade/app/manage_execution.py` 2540-2570, 2900-2930 (abstain 소비·로그).
- 테스트: `tests/auto_trade/manage/test_stop_noise_floor.py`, `tests/auto_trade/manage/test_service_soft.py`.

## 할 것
1. **원인 산술**: 위 사례 숫자(entry 77364.2, stop 77250.2, favorable_r 1.604, max 3.081, floor_r 0.958, kappa 0.907)로 R 거리·mark·ATR·floor 를 복원하고, 왜 `runner_trail_stop` 후보가 floor 클램프 후 현 스탑을 개선하지 못하는지 한 단락으로 보여라. `_self_financing_floored_stop` 이 이 사례에 왜 안 걸리는지 포함(가설 금지 — 코드 경로로).
2. **수정(규칙 1개, 코드 두 곳 이내)**:
   - (a) EXHAUSTION_GIVEBACK 이 선출된 증명 러너(`max_favorable_r >= proof_r`)의 TIGHTEN 후보는 **peak 기준 잠금선** `entry ± (max_favorable_r − giveback_cap) × R` 이상이어야 하며, 그 잠금선이 net-BE 이상이면 cost/ATR floor 의 mark-relative 클램프를 **잠금선까지** 면제한다(U15 의 net-BE 면제를 giveback 국면의 peak-lock 까지 확장). no-retreat CAS 는 그대로.
   - (b) (a)를 적용해도 후보가 현 스탑을 개선하지 못하면(floor 가 여전히 문다) EXHAUSTION_GIVEBACK 의 정책 액션을 `PARTIAL_EXIT`(기존 enum) 로 강등 선출하여 절반을 실현한다 — `priority.py` `_PolicyEntry` 또는 service 의 선출 경로 중 **기존 seam** 하나로. 상수는 기존 것 재사용(giveback_cap, proof_r); 새 상수가 불가피하면 `# unverified initial` 1개까지.
3. **테스트 1개**: 위 사례를 재구성한 케이스(수정 전 red → 후 green). 기존 테스트 파일에 추가, 새 파일 금지. 실행: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/manage/test_stop_noise_floor.py tests/auto_trade/manage/test_service_soft.py tests/auto_trade/manage/test_payoff.py --basetemp=C:/pt/wt_s1/.pt` (worktree 안에서 1회).
4. **산출**: `git diff > C:/pt/S1.patch` 는 lead 가 뽑는다 — 너는 worktree 에 변경을 남기고, 보고를 `pipeline/results/session_20260913_upgrade_bundle/research/S1_report.md` 에 쓴다: `[원인 산술] [규칙] [변경 파일:함수] [테스트 실행 명령 + 요약 줄 원문] [남은 위험]`. 커밋하지 마라.

## 금지
- 새 파일·새 모듈·새 액션 enum·리스크 증가 경로(ADD/entry)·07 실행·킬스위치·`risk/` 변경 금지.
- 노이즈 floor 상수 값 변경 금지(07-22 스톱압착 참사 — 값이 아니라 **적용 기준**을 고친다).
- 테스트 양산 금지(1개). 전체 스위트 실행 금지.
