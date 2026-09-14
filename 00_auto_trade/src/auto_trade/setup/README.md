# setup/ — 현재 `scenario/` (R1이 여기로 이동)

**책임**: `StrategyOpinion`을 매매 후보(`ScenarioCandidate`)로 구체화한다 — 진입가·무효화·목표·2차진입 선언.

**입력**: StrategyOpinion, LevelBook, `ExecutionFeasibility`(공개 호가 기반).

**출력**: `ScenarioCandidate`(scenario/models.py), `TriggerSpec`/`InvalidationSpec`/`TargetSpec`.

**절대 하지 않는 것**: 트리거 실시간 감시(entry/ 역할) · 리스크 승인 · 주문 전송.

**핵심 파일** (현재 `scenario/`):
- `materializer.py` = "이 StrategyOpinion을 실패 시 닫히는 방식으로 어떻게 ScenarioCandidate로 바꾸나?"
- `arbiter.py` = "경쟁하는 시나리오 중 무엇을 채택하나?"
- `structure_location.py` = "이 진입 위치가 구조와 정합하는가(전 무기 공통 게이트)?"
- `feasibility_builder.py` = "공개 호가로 이 시나리오가 집행 가능한가?"
