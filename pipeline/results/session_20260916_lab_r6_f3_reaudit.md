# Session 2026-09-16 — LAB R6 F3-only re-audit (read-only)

> 범위: RHO_MIN_JOINT=10 + joint-first 판정 FIX의 독립 재검증만. F1/F2 이전 PASS 유지·무접촉.
> 전략/threshold/C-E1/golden/HOLDOUT/OOS/prod 무접촉, golden 재생성 안 함.
> 브랜치 `feature/lab-r6-validation`, tracked 변경 0, 커밋 없음. 프로브 `C:/pt/r6f3/`에만 작성.

## 최종 판정: F3 — PASS (BLOCKER 해소)

## 1. 구현 확인 (read-only)

`alpha/validate.py:107-164`: `RHO_MIN_JOINT = RHO_MIN_OBS_EACH` (=10, 기존값 재사용·신규 튜닝수 없음,
기존 10/20 불변). 판정 순서 고정: ① joint<10 → INCONCLUSIVE (rho 미계산·`rho=None`)
② each<10 또는 union<20 → INCONCLUSIVE (`rho=None`) ③ rho 임계 비교 → PASS/FAIL.
호출자 전수(`pipeline.py:220`, `zoo/runner.py:168,189,192,337`, `combine`)가
`correlation_gate`로 수렴하고, verdict/combo는 `all(d=="PASS")` / `!= "PASS" → skip`이라
INCONCLUSIVE 승격 경로가 없다 (raw `pearson` 병기는 표시용이며 `all PASS`와 AND).

## 2. 독립 재검증 (기존 7건·fix-lane 테스트와 다른 construction)

- P1 blocker 재현 (each=15, joint=0, union=30): 전에는 PASS → **INCONCLUSIVE, rho=None**.
- P2 joint=0..9 sweep (each=15, gate 0.4·0.3·`combine` 양쪽): **11×4 전부 INCONCLUSIVE**.
- P3 극단 rho 불가승격: 동일 9-spike (raw +1.000) → INCONCLUSIVE·None;
  정반대 5-spike (raw −1.000) → INCONCLUSIVE·None. **어떤 rho 값에서도 joint 부족은 PASS 불가.**
- P4 경계 live 확인: joint=10/union=30 → rho 자문 (실측 PASS, |rho|=0.368);
  joint=30 동일 → FAIL. 게이트가 상시-INCONCLUSIVE가 아님을 확인.
- P5 길이 불일치 패딩: disjoint → INCONCLUSIVE (joint=0).
- fix-lane `test_f3_joint_gate.py` + `test_infra_erratum.py`: **12 passed**
  (`--basetemp=C:/pt/r6f3t`, read-only 실행).

## 3. 부기

- F1/F2: 이전 PASS 유지, 재검증·수정 없음.
- golden: 미접촉·미재생성 (지시대로 아직 하지 않음).
- 다음 LAB verdict-bearing 실행의 F3 전제는 충족. (F1-PASS 조건부 golden-v2 권고 상태는 별도 유지.)
