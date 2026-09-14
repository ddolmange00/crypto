# research/ — R1(2026-09-14) 이동 완료

**책임**: 결정과 실현 결과를 결합해 학습 증거를 만들고, 로컬 데이터셋으로 과거를 재생(replay)한다.

**입력**: position 계층의 결정 저널 + execution의 섀도우 체결, 로컬 replay 데이터셋.

**출력**: `PositionAttribution`(research/learn/attribution.py), `RealizedEconomics`, 리플레이 성적표.

**절대 하지 않는 것**: 미래 시점 데이터로 과거 판단 오염(lookahead) · 원장 소급 수정 · 엔진 재실행 없는 조건 추정.

**핵심 파일**:
- `research/learn/attribution.py` = "이 포지션이 결정한 것과 실제로 실현한 것을 어떻게 하나로 조인하나?"
- `research/learn/point_in_time.py` = "이 피처가 그 시점에 실제로 가용했는가?"
- `research/replay/driver.py` = "이 데이터셋 위에서 프로덕션 런타임 그대로 한 창을 어떻게 재생하나?"
- `research/replay/report.py` = "이 한 번의 리플레이 성적표는 무엇인가?"
