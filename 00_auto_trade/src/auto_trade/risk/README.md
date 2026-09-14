# risk/ — R1 이후도 동일 이름

**책임**: 진입/추가(ADD) 의도의 허용 여부·수량·스탑을 결정론적으로 승인/거절하는 단일 리스크 게이트.

**입력**: EntryIntent 또는 08 ADD 요청, `RiskLimits`, `PortfolioRiskSnapshot`.

**출력**: `RiskDecision`(risk/models.py), `RiskApproval`, `RiskReservation`.

**절대 하지 않는 것**: 킬스위치·심볼 한도 우회 · 스탑을 리스크 증가 방향으로 후퇴 · 진입 신호 자체 생성.

**핵심 파일**:
- `engine.py` = "이 리스크 증가 인텐트를 승인할 것인가(min-combine 평가)?"
- `sizing.py` = "이 리스크 증가 다리의 수량은 얼마인가?"
- `heat.py` = "포트폴리오 현금 히트 예산이 이 거래를 허용하는가?"
- `liquidation.py` = "격리마진 청산까지 버퍼가 충분한가?"
