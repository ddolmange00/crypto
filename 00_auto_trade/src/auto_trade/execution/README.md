# execution/ — 현재 `execute/` (R1이 여기로 이동)

**책임**: 승인된 주문을 섀도우(paper-shadow) 원장에서만 체결·주문 상태를 시뮬레이션한다.

**입력**: `RiskApproval`이 붙은 `ApprovedOrder`, 공개 호가/체결(`PublicTrade`/`PublicCandle`).

**출력**: `ExecutionEvent`(execute/lifecycle.py), `ShadowFill`, `ProtectionEvent`.

**절대 하지 않는 것**: mainnet 주문 전송/서명 · private·account endpoint 호출 · 중복 주문(idempotency 우회).

**핵심 파일** (현재 `execute/`):
- `shadow.py` = "이 공개 호가/체결로 지금 이 주문이 체결됐다고 볼 수 있는가?"
- `lifecycle.py` = "이 주문의 누적 체결 상태는 지금 무엇인가?"
- `approval.py` = "이 승인이 다른 승인과 충돌하는가?"
- `protection.py` = "보호주문(SL/TP)을 어떻게 계획하고 확인하나?"
