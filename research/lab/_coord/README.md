# R0 Research Orchestrator — 운영 README

단일 control plane에서 LAB 연구 상태·의존성·승인·handoff를 관리한다.
R1(Alpha) · R2(Data) · R3(Execution) · R4(Portfolio, gated) · R6(Adversarial)
세션을 개별 순회하지 않고 여기서 본다.

## R0가 하지 않는 것 (순수 orchestration)

alpha 생성·튜닝·백테스트 결과 선택 금지. `r0/*.py`가 연구·프로덕션
코드를 import/호출하지 않음은 `tests/test_r0_purity.py`가 증명한다.

## 한 번에 보는 법

```bash
.venv-win/Scripts/python.exe research/lab/_coord/r0cli.py status
.venv-win/Scripts/python.exe research/lab/_coord/r0cli.py next
```

`status` 한 번에: 연구원별 현재 작업·진행/차단 이유·최근 commit/tests·
의존성·지금 결정해야 할 항목(pending approvals, blocked rules).

## 명령

```bash
r0cli.py status [--json]            # 전체 대시보드
r0cli.py next                       # 지금 dispatch 가능한 task + 대기 승인
r0cli.py dispatch T-XXX [--backend manual] [--brief ...]
r0cli.py approve A-XXX --by representative [--note ...]
r0cli.py reject  A-XXX --by representative [--note ...]
r0cli.py hold A-XXX --by representative --note ...  # PENDING->ON_HOLD 동결
r0cli.py create-approval A-XXX <kind> <subject> --requested-by R0 [--note ...]
r0cli.py create-task T-XXX <title> --owner R6 [--depends-on D1] [--approval A-XXX] [--status QUEUED] [--note ...]
r0cli.py gate-task T-XXX --approval A-XXX [--note ...]  # 승인 뒤에 묶고 BLOCKED
r0cli.py block R1 --reason <why>    # worker BLOCKED
r0cli.py resume R1                  # BLOCKED/FAILED/IDLE -> IDLE
r0cli.py handoff --from R2 --to R1 --subject ... [--payload-json ...]
r0cli.py propose --worker R1 --path <p> [--path ...] --reason ...
r0cli.py verify completions/C-X.json  # completion artifact 검증 -> DONE
r0cli.py backends                   # dispatch backend 가용성 probe
r0cli.py history [--limit N]        # event log tail
r0cli.py recover                    # crash/restart recovery 점검
```

종료코드: 0 ok · 2 사용/상태 오류 · 3 의존성 hard-fail ·
4 safety fence/git-isolation 위반 · 5 backend unavailable.

## Dispatch 정직성

`codex`·`claude`·`grok`·`opencode` CLI는 설치돼 있지만, worker 세션을
프로그래밍으로 생성·감시할 API가 없다. 그래서 `manual` backend만 ACTIVE:
dispatch packet(`dispatch_packets/D-<task>-<worker>.json/.md`)을 사람이
worker 세션에 전달한다. `auto` backend는 인터페이스만 있고 오늘은
hard-fail한다(가장하지 않는다). `backends`로 확인.

Worker 종료 시 machine-readable completion artifact를 남기면
`verify`가 증거(필수: test_suite + 통과 수)를 검증하고 task를 DONE으로
뒤집는다. 증거 없는 PASS·타인 task 승격은 거부된다.
결과가 `UNVERIFIED`(증거 기록됨, 독립 재감사 전)인 artifact는
`verify`가 승격을 거부한다 — 재감사 PASS 없이는 DONE이 될 수 없다.
승인은 PENDING/APPROVED/REJECTED 외에 대표님이 사유와 함께 동결하는
`ON_HOLD`가 있다(ON_HOLD는 APPROVED가 아니므로 게이트 task는 차단 유지,
`approve`/`reject`로 ON_HOLD에서 해제 가능).
Task owner가 registry 미등록(`EXT` = 외부/manual fix lane)인
task는 manual backend로만 dispatch packet을 발행하고 auto는 거부된다.
EXT는 영구 registry에 절대 등록되지 않고(코드 강제), 연구 의사결정
권한이 없으며, completion은 항상 UNVERIFIED로만 제출한다. 검증된
증거로의 승격은 대응하는 R6 독립 재감사 PASS를 통해서만 가능하고,
그 경로 역시 코드·승인으로 강제된다.
Task에 `acceptance` 계약({증거 키: 기대값}, 예: scope F3-only +
f1_f2_untouched)을 걸면 `verify`가 증거에 해당 서약이 없거나 다르면
승격을 거부한다 — F1/F2 재수정 금지는 이 서약 + 재감사로 강제된다.

## 의존성 (코드로 강제, `r0/deps.py`)

| 규칙 | 의미 | 현재 |
|---|---|---|
| D1 | R2 integrity PASS → R1 Phase-2 prereg enabled | SATISFIED (14→16 gates 실측) |
| D2 | R3 execution DONE → R6 execution audit enabled | SATISFIED (24 passed) |
| D3 | R1 validated alpha가 `r4_alpha_criteria` 전부 만족 → R4 task 생성 가능 | BLOCKED (적격 alpha 0) |

미충족 task 실행은 hard-fail(exit 3)하고 큐를 건드리지 않는다.
R4 게이트 판정 함수 `evaluate_r4_gate`는 테스트로 증명된다
(현재 freeze verdicts → CLOSED, 합성 ALIVE → OPEN).

## Git isolation (`r0/safety.py`)

- worker는 자기 STATUS + `registry.json`의 `ownership_paths`만 write.
  타 worker 파일·산출물은 read-only. 위반은 거부된다.
- `git add .`류 repo-wide staging 금지 — owned path만 stage.
- 타 worker untracked 파일 삭제/이동 금지.
- 공용 파일은 `propose` → 대표님 승인 → 승인 경로만 write.
- worker 자기 validation gate(`gate_paths`)는 본인도 승인 없이 수정 금지.
  R0 자기 계약(`dependencies.json`, `r0/safety.py`, `r0/deps.py`)도
  R0가 조용히 못 고친다(동일 규칙 적용).

## 안전 fence (최상위 불변조건)

R0·전 worker 공통 거부: production(`00_auto_trade/`, `tests/`,
`config/`) 쓰기 · C-E1 frozen(`strategy_campaign_bt/config.py`) ·
HOLDOUT(`final_manifest.json`, `holdout.lock`, `run_final.py` 실행,
`freeze_manifest`/`run_final_once` 호출) · 실거래 주문 capability
(주문 endpoint·venue flag는 repo SSOT 정규식 재사용, 자국어 중복 없음) ·
`.env`/secrets 쓰기·인라인 · gate 자기수정 · 결과 자기승격.
`tests/test_safety_fence.py` + `test_git_isolation.py`가 증명하고,
repo 정적 스캐너(`safety_invariant_check.py --paths ...`)도 PASS해야 한다.

## 상태 파일

`registry.json` · `tasks.json` · `dependencies.json` · `approvals.json` ·
`status/<W>.json` (state/branch/worktree/current_task/commit_hash/tests/
artifacts/blocked_by/needs_approval/next_action/timestamps/seq) ·
`handoffs/H-*.json` · `completions/C-*.json` · `events.jsonl`(append-only).
 저장은 tmp+fsync+os.replace 원자 쓰기, STATUS는 낙관적 seq
(`ConcurrentUpdateError` 시 재시도 — 조용한 손실 없음).
`recover`는 stale `*.tmp` 제거 + STATUS/이벤트 리플레이 점검을 보고한다.

## 테스트

```bash
.venv-win/Scripts/python.exe -m pytest -o addopts= -q research/lab/_coord/tests --basetemp=C:/pt/r0
```

80 tests → 81 tests: safety-fence 27 (golden-overwrite ban 포함) · git-isolation 12 · ops(hold/create/gate/
UNVERIFIED/EXT/acceptance) 14 · dependencies 6 · completion 6 ·
backends 5 · concurrency 3 · crash-recovery 5 · purity 3.

## 알려진 운영 사건 (2026-09-16)

외부 레인이 같은 워크트리에서 `feature/lab-r6-validation` →
`data/kraken-ingest-20260916`로 브랜치 전환 + `4ec3e04a` 커밋을
R0 부트스트랩 중에 수행. untracked `_coord`는 생존, 전환 창구에만
걸린 pytest 결과는 폐기·재실행했다. 교훈: worker별 worktree 분리가
없으면 R0도 관찰·적응만 할 수 있다 — registry에 branch를 명시하고
`EXTERNAL_TREE_SWITCH` 이벤트로 남긴다. 절대 다른 레인 파일을 건드려
되돌리려 하지 않는다.
