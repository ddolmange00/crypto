# strategies/ — 현재 `strategy/` + `weapons/` (R1이 여기로 이동)

**책임**: 시장 사실(SymbolSnapshot+LevelBook)을 보고 `StrategyOpinion`(방향 의견)만 생성한다.

**입력**: SymbolSnapshot, LevelBook, `weapons/<id>`별 선언 요건.

**출력**: `StrategyOpinion`(strategy/models.py), `SignalDetection`.

**절대 하지 않는 것**: 진입·사이징·주문 결정 · setup/entry/risk 로직 포함 · 미래 봉 참조.

**핵심 파일** (현재 `strategy/` + `weapons/`):
- `strategy/evaluator.py` = "로스터의 어떤 탐지기가 이 틱에서 의견을 내는가?"
- `strategy/registry.py` = "이 전략 ID가 등록된 무기와 정확히 1:1로 맞는가?"
- `strategy/promoted_parameters.py` = "이 무기가 선언한 다이얼의 이름·기본값·범위는 무엇인가?"
- `weapons/<id>/detectors.py` + `manifest.py` = "이 무기 고유의 진입 신호 조건과 다이얼 선언은 무엇인가?"
