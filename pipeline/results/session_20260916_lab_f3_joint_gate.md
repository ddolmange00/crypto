# Session 2026-09-16 — LAB F3 joint-gate fix (R6 재감사 BLOCKER only)

> 승인 범위: F3만 최소 수정. F1/F2·전략/파라미터/threshold값·C-E1·golden·HOLDOUT/OOS·
> production 무접촉. 기존 Phase-1 verdict/erratum 보존. 자체 PASS 승격 없음.
> 브랜치: `feature/lab-r6-validation`. 커밋 없음(대표님 OK 대기).

## 1. 목표

- `correlation_gate`/`rho_decision`에서 n_joint가 minimum joint observation threshold
  미만이면 rho 값과 무관하게 반드시 INCONCLUSIVE (판정 순서 강제).
- R6 최소 재현 each=15, joint=0, union=30, rho≈+0.0061 → PASS가 아닌 INCONCLUSIVE.
- n_joint 계산만 하고 사용하지 않는 현재 경로 제거.
- zoo combination gate 포함 verdict-bearing 전 호출 경로가 동일 rule 사용 + 우회 없음.

## 2. 변경 파일 (F3 2건만)

| 파일 | 변경 |
|---|---|
| `research/lab/strategy_campaign_bt/alpha/validate.py` | `RHO_MIN_JOINT = RHO_MIN_OBS_EACH`(=10, 기존 최소값 재사용 — 신규 튜닝값 없음, 기존값 불변). `correlation_gate` 판정 순서 고정: ①joint 미달→INCONCLUSIVE(rho 미계산·`rho: None`) ②each/union 미달→INCONCLUSIVE ③rho 비교→PASS/FAIL. `combine()`은 위임 구조 그대로라 자동 상속 |
| `research/lab/strategy_campaign_bt/tests/test_f3_joint_gate.py` | 신규 5건(§4). 기존 `test_infra_erratum.py`(F1/F2 7건) 바이트 무수정 |

verdict-bearing 호출 전수(동일 choke point `correlation_gate` 사용 확인):
`combine()`(pipeline screening `rho_decision`) · zoo 자산별 verdict
(`rho_gate_ok`=전 자산 PASS 필요, `zoo/runner.py:282-286`) · zoo pooled(표시용, verdict
미소비) · zoo combos(`!= "PASS"` 제외, `zoo/runner.py:343`, gate 0.3). 원시 `pearson`
직접 호출 3곳(runner:175,195,336)은 표시용(`rho_vs_c1*`)으로 pass/fail에 미사용 — 우회 없음.

## 3. 무접촉 증적

- F1/F2 소스(`experiments/baseline.py`·`experiments/portfolio.py`·`execution/fills.py`·
  F2 정규화부) 무수정. `RHO_MIN_OBS_EACH=10`·`RHO_MIN_UNION=20`·`RHO_GATE=0.4`·
  combos 0.3·`MIN_TRADES` 불변. C-E1·golden·production 무수정.
- `alpha/ledger.json`(정규화 키 없음 유지)·`alpha/zoo/ledger_zoo.json`(Z1 WEAK/
  RESEARCH/PROVISIONAL 유지) 무수정. `final_manifest.json`/`holdout.lock` 부재 유지.
- 범위 내 tracked 변경 0 (`git status` 해당 경로 clean).

## 4. 실행한 테스트와 결과

- R6 최소 재현(수정 전 probe): each=15/joint=0/union=30 shape에서
  `gate@0.4=PASS`, `gate@0.3=PASS`, `combine rho_decision=PASS` — BLOCKER 재현됨.
- 신규 `tests/test_f3_joint_gate.py` — **5 passed** (`--basetemp=C:/pt/f3j`):
  1. `test_r6_repro_joint_zero_is_inconclusive` (counts 15/15/0/30 + vacuous rho + INCONCLUSIVE + `rho is None`)
  2. `test_r6_repro_inconclusive_on_all_verdict_paths` (gate 0.4/0.3 + combine 0.4/0.3 전 경로 INCONCLUSIVE)
  3. `test_no_pass_promotion_below_joint_minimum` (joint=0..9 sweep, 전 경로 INCONCLUSIVE)
  4. `test_decision_ignores_rho_magnitude` (값 재조정 3종도 INCONCLUSIVE)
  5. `test_sufficient_joint_still_decided_on_merits` (경계 joint=10은 merits 판정 + 저rho control PASS)
- 전체 LAB `research/lab/strategy_campaign_bt/tests` — **58 passed, 1 failed**
  (`--basetemp=C:/pt/f3a2`). 유일 실패는 기존 `test_c1_golden_parity_holds`(F1 erratum
  파급 4 problems, golden freeze 유지 — 본 턴과 무관, 수정 금지 범위).

## 5. 남은 위험·인계 (PASS 승격 아님)

1. 본 수정은 infra gate 교정이며 어떤 후보의 수용/기각도 바꾸지 않았다(원장 무수정).
   Phase-1 verdict 전체는 `INVALIDATED_BY_INFRA_ERRATUM` 유지.
2. `RHO_MIN_JOINT`(=10, 기존값 재사용)는 `# unverified initial` infra guard다.
3. 외부 검수(§11) 미수행. 대표님 OK 시 커밋 + 저우선순위 전체 회귀 1회 수행.
