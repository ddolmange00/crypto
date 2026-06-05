# Session 2026-05-27 22:14 — v3 플랜 지침 보강

## Priority Snapshot

- 완료/정상: accepted v3 critical path, Exit Evidence Standard, paired trade SSOT, crypto 운영 변수, rollback rule, 0-R/5-W/7-Q 트랙을 `AGENTS.md`, `PHASE_STATUS.md`, `REGISTRY.md`에 반영.
- 중요 문제/리스크: 코드/런타임 변경 없음. `.env`, 주문 경로, 리스크 정책, Binance endpoint 변경 없음.
- 차단/대표님 결정 필요: controlled restart 자체는 아직 실행하지 않음. 다음 단계는 IMP-210 `phase_3r_validate.py` 구현 후 3-R 재시작/검증 흐름 진입.
- 다음 단계: 3-R validation CLI 구현, 검증 후 controlled restart 여부 실행.

1. Work goal:

대표님이 수락한 CRYPTO_PROJECT v3 발전 플랜을 실제 repo 운영 지침에 맞게 영구 보강하고, 필요 시 서브에이전트 사용 허용 규칙까지 현재 지침에 반영한다.

2. Changed files:

- `AGENTS.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/REGISTRY.md`
- `pipeline/results/session_20260527_2214_v3_plan_instruction_reinforcement.md`

3. Summary:

- `AGENTS.md`에 accepted v3 execution guardrails 추가:
  - `3-R -> 3-N -> 3-N+ -> 5-L -> 5-G -> 4-C -> 6-S`
  - `0-R`, `7-Q`, `5-W` 병렬/별도 트랙
  - 3-R validation, Net-R SSOT, paired-trade SSOT, crypto 운영 변수, recovery evidence 보존, rollback one-line rule
  - 대표님 승인에 따른 v3 phase 작업의 전문 서브에이전트 사용 기준
- `PHASE_STATUS.md`를 roadmap v3로 갱신:
  - Accepted v3 Critical Path
  - v3 Exit Evidence Standard
  - v3 Quantitative Gates
  - v3 Paired Trade SSOT
  - v3 Crypto Operating Variables
  - v3 Rollback Rule
  - Backlog에 3-R, 3-N, 3-N+, 5-L, 5-G, 5-W, 6-S, 0-R, 7-Q 항목 추가
- `REGISTRY.md`에 IMP-210~IMP-218 신규 추적 항목 등록:
  - 3-R validation CLI, Net-R SSOT, paired trade SSOT, recovery backup, append-only ledger, risk governor, SetupTracker/champion drift, 7-Q observability, WS sprint
  - 각 항목에 rollback 문구 또는 read-only rollback 성격 명시
- Documentation Curator 서브에이전트 1개 사용:
  - read-only로 AGENTS/PHASE_STATUS/REGISTRY 검토
  - PHASE_STATUS v3 갱신, 3-R 승격, Net-R/paired trade 항목화, REGISTRY 신규 IMP 추적 권고를 반영

4. Tests run and result:

- `python3 scripts/prompt_drift_audit.py`
  - Result: PASS
- `python3 scripts/task_packet.py --goal "v3 crypto plan instruction reinforcement" --paths AGENTS.md pipeline/improvements/PHASE_STATUS.md pipeline/improvements/REGISTRY.md`
  - Result: docs/prompt scope 확인, prompt audit required 확인
- `rg` checks for accepted v3 terms and stale `v2 Phase board` wording
  - Result: active instruction wording updated. Historical/imported result references remain as history.
- `git status --short`
  - Result: failed because this checkout has no `.git` metadata. No repo status claim made.
- `python3 scripts/crypto_ledger_audit.py --json`
  - Result: `total_trades=155`, `open_positions=0`, all issue counts 0.
- `python3 scripts/ai_native_shadow_readiness.py --json`
  - Result: active mode `binance_virtual_applied`, qualified evidence `19/30`, remaining `11`, current issues `no_open_position` and `testnet_applied_regime_metadata_floor_not_met`.

5. Checks before next task:

- Implement IMP-210 before controlled restart:
  - `scripts/phase_3r_validate.py --json`
  - Include PID/start-time check, boot log scan, ledger audit, readiness, and post-reload evidence checks.
- Before any runtime claim, run:
  - `python3 scripts/crypto_ledger_audit.py --json`
  - `python3 scripts/ai_native_shadow_readiness.py --json`
  - new `phase_3r_validate.py --json` once implemented

6. Phase impact:

- Phase board authority moved from v2 wording to accepted v3 critical path while preserving legacy/v2 mapping for old labels.
- Phase 3 remains ACTIVE/PARTIAL. No Phase completion or promotion was marked.
- Phase 6 remains BLOCKED until paired trade SSOT and sample gates exist.
- Phase 0-R and Phase 7-Q are now explicit backlog tracks.

7. Ideas found:

- None net-new beyond the accepted v3 plan.

8. Applied now:

- v3 critical path and safety gates encoded in project instructions.
- REGISTRY tracking rows IMP-210 through IMP-218 created.
- Rollback one-line rule made explicit in AGENTS/PHASE_STATUS and each new REGISTRY row.
- Sub-agent usage was applied as Documentation Curator read-only review.

9. Deferred to phase:

- IMP-210: 3-R validation CLI — Phase 3 immediate next implementation.
- IMP-211: Net-R / metric SSOT — Phase 3-N.
- IMP-212: paired trade SSOT — Phase 6-S prerequisite.
- IMP-213: backup/restore — Phase 0-R.
- IMP-214/215: append-only ledger and risk governor/gate pipeline — Phase 5.
- IMP-216: SetupTracker/champion drift — Phase 4-C.
- IMP-217: invariant/retention/Telegram/Pine/docs cadence — Phase 7-Q.
- IMP-218: WS event execution sprint — Phase 5-W deferred.

10. Blocked items requiring 대표님 decision:

- Controlled restart execution is still a runtime operation. Proceed only when 대표님 confirms the bot should be restarted after IMP-210 validation tooling is in place.
