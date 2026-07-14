# ops/ — 외부 시스템 관리 인덱스 (CRYPTO_PROJECT)

> 대표님 지시(2026-06-14): 대시보드·텔레그램 등 *외부/인프라 시스템*을 한 폴더에서 한눈에 관리.
> **원칙: 본 폴더는 *관리/운영 문서*(코드 위치·실행법·상태·계약)를 인덱싱한다.** 프로덕션 코드는
> 현 위치(engine/…)에 둔다(import 전수 = 물리 이전은 별도 대규모 작업·codex 검증 필요 — 미실시).
> 트레이딩 *엔진* 모듈화는 `pipeline/board/SYSTEM_REBUILD_EXECUTION_PLAN.md`(별개 트랙).

## 외부/인프라 시스템 한눈에

| 시스템 | 역할 | 관리문서 | 코드 위치(SSOT) | 실행 |
|---|---|---|---|---|
| 대시보드 | 상태/PnL/생각과정 시각화 | [dashboard.md](dashboard.md) | JSON=`trade/infra/ops/crypto_dashboard_state.py` · **웹UI=`dashboard/` :9102** (플로우맵 톤 리디자인) · V3 9101=레거시 | `python3 -m dashboard.app` / 봇 export 루프 |
| 텔레그램 | 체결알림·명령봇 | [telegram.md](telegram.md) | `engine/infra/notify/telegram.py`·`telegram_bot.py` | `python3 bot.py` |
| aibrain | 자율 OODA 뇌·자료분류·backlog SSOT | [aibrain.md](aibrain.md) | `project_brain/`(별도 루프) | `project_brain/engine/LOOP.md` |

## 운영 경계 (불가침)
- **실거래 차단**: paper / binance_virtual(testnet) 만. mainnet 공개 GET 마켓데이터만 허용(주문/계좌/HMAC 금지).
- 대시보드/텔레그램은 *read-only 표시·알림* — 매매 결정·주문 발주 안 함.

## 이 폴더 갱신 규칙
- 외부 시스템 추가/변경 시 본 인덱스 1줄 + 개별 관리문서 갱신.
- 코드 위치가 바뀌면(모듈화 등) "코드 위치(SSOT)" 열을 즉시 갱신(따로 놀지 않게).
