# ops/ — 외부 시스템 관리 인덱스 (CRYPTO_PROJECT)

> 대표님 지시(2026-06-14): 대시보드·텔레그램 등 *외부/인프라 시스템*을 한 폴더에서 한눈에 관리.
> **원칙: 본 폴더는 *관리/운영 문서*(코드 위치·실행법·상태·계약)를 인덱싱한다.** 프로덕션 코드는
> 현행 V3 트리 `00_auto_trade/src/auto_trade/`와 `scripts/ops/`에 둔다. 제품 순서와 실행 큐의 권위는
> `PHASE.md` → `01_flow_V3/PLAN.md`다.

## 외부/인프라 시스템 한눈에

| 시스템 | 역할 | 관리문서 | 코드 위치(SSOT) | 실행 |
|---|---|---|---|---|
| 데스크(현행 UI) | 상태/PnL/관찰/백테스트·명시적 운영 제어 | [dashboard.md](dashboard.md) (구 UI 이력·현행 Desk 포인터) | `scripts/ops/crypto_desk.py` + `desk_ui.html` · 데이터=`dashboard/crypto_reader.py` 인프로세스 직독 · **:9103** | 데스크톱 앱 / `python3 scripts/ops/crypto_desk.py` |
| 대시보드 (**삭제 2026-08-17**) | 구 시각화 웹서버(:9102) — 데스크로 일원화 완료 | [dashboard.md](dashboard.md) (역사) | *삭제됨* (`dashboard/app.py`·`templates/`) · 데이터 계층 `dashboard/crypto_reader.py` 만 존치 | 없음 (`ctl dash` 타깃 제거) |
| 텔레그램 | 체결알림·상태조회·승인된 관리 명령 | [telegram.md](telegram.md) | `00_auto_trade/src/auto_trade/storage/telegram_desk.py` · 조립=`app/bootstrap.py` | V3 runtime에 포함(credential 없으면 inert) |
| aibrain | 공용 지침·도메인 지식·도구 원장 | [aibrain.md](aibrain.md) | `~/aibrain/` (`project_brain/`은 dormant archive) | 별도 runtime 없음 |

## 운영 경계 (불가침)
- **실거래 차단**: 내부 paper-shadow만. mainnet 공개 GET 마켓데이터만 허용(주문/계좌/HMAC 금지).
- Desk/Telegram의 데이터·LLM 소비는 read-only다. 제어는 확인 뒤 기존 관리 seam에 위임하며 매매 판단·주문 경로를 만들지 않는다.

## 이 폴더 갱신 규칙
- 외부 시스템 추가/변경 시 본 인덱스 1줄 + 개별 관리문서 갱신.
- 코드 위치가 바뀌면(모듈화 등) "코드 위치(SSOT)" 열을 즉시 갱신(따로 놀지 않게).
