# position/ — 현재 `manage/` (R1이 여기로 이동)

**책임**: 이미 연 포지션을 매 틱 관찰해 유지/축소/청산/추가 방향을 결정한다(리스크 증가는 06 재승인 필요).

**입력**: `ManageFrame`(현재 포지션+시장 사실), `Conviction`, `PayoffConfig`.

**출력**: `ManageDecision`(manage/models.py), `ManageTickPlan`, `TradeCampaignParent`(포지션 상태, storage 원장 왕복).

**절대 하지 않는 것**: 06 재승인 없이 리스크 증가 · 결과 없는 침묵(모든 결과를 저널 기록) · 스탑 후퇴.

**핵심 파일** (현재 `manage/`):
- `service.py` = "이 한 틱에 이 포지션을 어떻게 관리할 것인가(ManageFrame→ManageTickPlan)?"
- `classifier.py`/`soft_facts.py` = "지금 이 포지션에 어떤 상황(SituationFact)이 동시에 성립하는가?"
- `stops.py` = "스탑을 방향이 맞고 더 보수적인 쪽으로만 옮겼는가?"
- `journal.py` = "이 결정을 나중에 학습이 재구성할 수 있게 어떻게 기록하나?"
