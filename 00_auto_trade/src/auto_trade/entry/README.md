# entry/ — R1 이후도 동일 이름

**책임**: 선언된 시나리오 다리(leg)를 감시하다 트리거가 충족되면 `EntryIntent`를 만든다.

**입력**: ScenarioCandidate(LegSpec/TriggerSpec), 최신 SymbolSnapshot.

**출력**: `EntryIntent`(entry/models.py), `PremiseSet`, `TriggerEvidence`.

**절대 하지 않는 것**: 리스크 승인/사이징 · 주문 전송 · 무효화를 무시하고 강행.

**핵심 파일**:
- `trigger.py` = "이 틱에서 트리거 조건이 정확히 충족됐는가?"
- `watcher.py` = "하드 무효화가 우선하는 상태에서 이 다리를 어떻게 진행시키나?"
- `premise.py` = "이 인텐트가 성립하려면 무엇이 참이어야 했나(집행 시점 재확인)?"
- `idempotency.py` = "이 인텐트의 정체성과 페이로드 해시는 무엇인가(중복 방지)?"
