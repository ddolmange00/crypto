# LAB golden v2: 원격 독립 재실행 보고서

- 실행 ID: `20260916T073138Z`
- 기준 HEAD: `4ec3e04ac4accaa1e270dd5f011dee3e223b5cb3`
- 작업 브랜치: `feature/lab-r6-validation`
- 판정: **golden v2 재현 및 현재 테스트 묶음 PASS. 연구 실행/승격 승인은 별도.**

## 실제 수행
기존 c1_golden_v2.json과 parity.py의 v2 참조는 이번 작업 시작 시 이미 존재했다. 새로 만들었다고 주장하지 않으며 기존 파일은 덮어쓰지 않았다.
고정된 150봉, 4신호, 2개 종료 거래를 두 번 재생하고 v2와 비교했다. 아래 검증 10건이 통과했다.

- old_hash_matches_approved_baseline: PASS
- old_bars_and_signals_preserved: PASS
- frozen_spec_unchanged: PASS
- v2_matches_independent_rebuild: PASS
- two_rebuilds_identical: PASS
- v2_verify_empty: PASS
- old_fixture_detects_execution_drift: PASS
- tampered_equity_rejected: PASS
- tampered_entry_time_rejected: PASS
- tampered_frozen_parameter_rejected: PASS

## 회귀검사
```text
........................................................................ [ 51%]
....................................................................     [100%]
140 passed in 3.03s
exit_code=0
```
실행 범위: research/lab/strategy_campaign_bt/tests 및 research/lab/_coord/tests. Python UTF-8 모드, bytecode/cache 쓰기 억제, 외부 pytest plugin 자동로드 비활성화, 저우선순위 실행. 테스트를 선택적으로 skip/xfail 처리하거나 기존 테스트를 변경하지 않았다.

## 안전 및 보존
- 기존 golden SHA256: `142ffec86196b4fda822cfe0d6c135f26e703d6dd201c4218c4be49192a01dfb`
- v2 SHA256: `b3df8e6f5b52b91bbe12bea0d00ae79932a9c4a885efb5c11ddb2df930bfbd77`
- 승인된 A-005 spec SHA256: `35f97ac9ae72ee5bf01f6153141415568bf6a0cb7fe91c26f3afa3ea1960c3d6`
- 소스 manifest SHA256: `f09e98e5518270e2236c22b218de22d14a4a6209caec0acade675f6f5f4cc9a7`
- 대상 Python 파일 96개 및 보호 파일 8개의 실행 전후 SHA256 일치.
- 기존 C-E1 파라미터, approvals.json, tasks.json, 기존 completion 파일 변경 없음.
- safety invariant check: PASS. --skip-env-keys로 비밀값 파일 열람 및 환경 전체 스캔을 제외했다.
- 실제 HOLDOUT/최종 OOS 실행 없음. 잠금 테스트는 임시 fixture에서만 실행됐다.
- git checkout/stage/commit/push 없음. 전략/production 코드 변경 없음.

## 아직 완료라고 부르면 안 되는 것
- 수익성/12년 전략검증/실거래 검증: 이번 작업 범위 밖.
- production C-E1 동일성: 이 fixture는 LAB frozen-spec의 재현성만 증명.
- R3 artifact 연계 및 R3 테스트, tests/auto_trade 전체 회귀: 이번에 실행하지 않음.
- AGENTS §11 지정 외부검수: 이번 보고서로 대체하지 않음.
- A-001=ON_HOLD, A-002/A-003=PENDING 유지. 기존 EXT completion은 UNVERIFIED 상태.

## 다음 인계
R0/R6는 이 증거를 기존 T-GOLDEN-V2 결과와 연결해 수용 여부를 검토한다. 기존 v2를 다시 생성하지 않는다. A-003 인프라 수용과 A-001 연구계획 발효를 자동 승인하지 않는다.

세부 로그와 command/source hash: `pipeline/results/session_20260916T073138Z_gpt_golden_v2_bundle/`
