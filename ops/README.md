# ops/ — 외부 시스템 관리 인덱스 (CRYPTO_PROJECT)

> 대표님 지시(2026-06-14): 대시보드·텔레그램 등 *외부/인프라 시스템*을 한 폴더에서 한눈에 관리.
> **원칙: 본 폴더는 *관리/운영 문서*(코드 위치·실행법·상태·계약)를 인덱싱한다.** 프로덕션 코드는
> 현 위치(engine/…)에 둔다(import 전수 = 물리 이전은 별도 대규모 작업·codex 검증 필요 — 미실시).
> 트레이딩 *엔진* 모듈화는 `pipeline/board/SYSTEM_REBUILD_EXECUTION_PLAN.md`(별개 트랙).

## 외부/인프라 시스템 한눈에

| 시스템 | 역할 | 관리문서 | 코드 위치(SSOT) | 실행 |
|---|---|---|---|---|
| 데스크(현행 UI) | 상태/PnL/관찰/백테스트 — 라이브 표면 | (문서 미분리 — 코드 주석이 SSOT) | `scripts/ops/crypto_desk.py` + `desk_ui.html` · 데이터=`dashboard/crypto_reader.py` 인프로세스 직독 · **:9103** | 데스크톱 앱 / `python3 scripts/ops/crypto_desk.py` |
| 대시보드 (**삭제 2026-08-17**) | 구 시각화 웹서버(:9102) — 데스크로 일원화 완료 | [dashboard.md](dashboard.md) (역사) | *삭제됨* (`dashboard/app.py`·`templates/`) · 데이터 계층 `dashboard/crypto_reader.py` 만 존치 | 없음 (`ctl dash` 타깃 제거) |
| 텔레그램 | 체결알림·명령봇 | [telegram.md](telegram.md) | `engine/infra/notify/telegram.py`·`telegram_bot.py` | `python3 bot.py` |
| aibrain | 자율 OODA 뇌·자료분류·backlog SSOT | [aibrain.md](aibrain.md) | `project_brain/`(별도 루프) | `project_brain/engine/LOOP.md` |

## 운영 경계 (불가침)
- **실거래 차단**: paper / binance_virtual(testnet) 만. mainnet 공개 GET 마켓데이터만 허용(주문/계좌/HMAC 금지).
- 대시보드/텔레그램은 *read-only 표시·알림* — 매매 결정·주문 발주 안 함.

## 이 폴더 갱신 규칙
- 외부 시스템 추가/변경 시 본 인덱스 1줄 + 개별 관리문서 갱신.
- 코드 위치가 바뀌면(모듈화 등) "코드 위치(SSOT)" 열을 즉시 갱신(따로 놀지 않게).
