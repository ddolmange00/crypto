## Work goal

대표님 지시: 좋아요/자료/예시에서 생기는 아이디어를 예전처럼 개별 IMP와 env on/off로 흩뜨리지 말고, 하나의 시스템으로 합쳐 업그레이드하는 방향을 지침에 반영한다.

## Files inspected

- `AGENTS.md`: 대표님 의도/Architecture-first, idea loop, material intake 규칙의 상위 권위.
- `project_brain/engine/POLICY.md`: 모든 세션이 따라야 하는 범용 정책.
- `project_brain/MISSION.md`: 자가발전 뇌의 아이디어 파이프라인 원칙.
- `pipeline/material_intake/README.md`: 자료 기반 아이디어 추출 흐름.
- `pipeline/prompts/material_idea_analyst.md`: source material 분석 역할의 SSOT.
- `pipeline/prompts/_SHARED_DOCTRINE.md`: 서브에이전트 공통 독트린.

## Changed files

- `AGENTS.md`: idea promotion을 system-upgrade path로 강제하는 규칙 추가.
- `project_brain/engine/POLICY.md`: 여러 아이디어를 시스템 테마와 공통 계약으로 먼저 묶는 정책 추가.
- `project_brain/MISSION.md`: 아이디어 파이프라인 기둥에 system-upgrade theme 원칙 추가.
- `pipeline/material_intake/README.md`: Required Flow에 `Cluster before promotion` 단계 추가.
- `pipeline/prompts/material_idea_analyst.md`: Material Analyst가 먼저 System Upgrade Theme을 작성하도록 변경.
- `pipeline/prompts/_SHARED_DOCTRINE.md`: 모든 역할이 idea fragmentation을 피하도록 공통 규칙 추가.
- `pipeline/results/session_20260616_system_upgrade_idea_governance.md`: 세션 결과 기록.

## Summary

아이디어 승격 기본값을 바꿨다. 이제 자료/좋아요/예시에서 아이디어가 나오면 바로 IMP/env 토글로 만들지 않고, 먼저 `market_memory`, `thesis_evidence`, `regime_transition`, `strategy_portfolio_quality`, `workflow_hygiene` 같은 system-upgrade theme으로 묶는다.

각 theme은 `producer -> schema -> consumer -> journal -> validation` 계약을 먼저 가져야 한다. 개별 예시는 독립 기능이 아니라 그 계약의 fixture/cohort/evidence로 흡수한다. env flag는 설계 단위가 아니라 rollback, diagnosis, effect separation, opinion inclusion 용도라고 명시했다.

## Research / context checked

- Material intake records used or created: none.
- Agents / specialist roles used: none.
- Task packet or bootstrap used: direct policy/docs patch from existing authority files.
- Role output contract used: session result template.

## Absence / missing-implementation claims checked

- Claim: none.
- Search scope: none.
- Evidence: no absence claim made.
- Result: not applicable.

## Tests run and result

- Command: `python3 scripts/prompt_drift_audit.py`
- Result: PASS
- Exact output or summary: `prompt drift audit: PASS`
- Command: `python3 scripts/aibrain_manifest.py --generate`
- Result: PASS
- Exact output or summary: regenerated `project_brain/engine/MANIFEST.sha256` after the intentional `project_brain/engine/POLICY.md` governance change.
- Command: `python3 scripts/aibrain_manifest.py --verify`
- Result: PASS
- Exact output or summary: `✅ 엔진 무결성 OK (9 파일 MANIFEST 일치)`

## Risk / safety checks

- Mainnet endpoint inspection: no runtime code changed.
- Risk gate / reduce-only / duplicate guard impact: none.
- Secrets or `.env` value changes: none.
- Dependency changes: none.

## Checks before next task

- When implementing liked-post ideas, start by creating/updating a system-upgrade theme and common contract.
- Do not create one IMP/env toggle per source example.

## Blocked items requiring 대표님 decision

- None.

## Phase impact

- Phase affected: R7 workflow/tooling hygiene; also affects future R3/R4/R5 idea promotion.
- Status change: `none`
- Evidence: docs-only governance update.

## Ideas found

- Future helper could lint material intake records for a non-empty System Upgrade Theme section before AB/IMP promotion.

## Applied now

- Added system-upgrade theme governance to project instructions and material-analysis prompts.

## Deferred to phase

- Deferred idea: material-intake linter for theme-first promotion.
- Target Phase: R7 / AB-0015 or AB-0014.
- Reason for deferral: current request was instruction/process correction; linter is optional tooling.

## Notes for PHASE_STATUS.md update

- No phase status change required.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
