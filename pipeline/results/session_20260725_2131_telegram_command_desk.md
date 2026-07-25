---
type: session_result
date: 2026-07-25
time_kst: 21:31
agent: grok
topic: telegram_command_desk
status: done
---

# Session — Telegram 조회·관제 명령 desk

## 1. Work goal

밖에서 봇 상태·포지션·시장/뉴스/매크로·오늘 요약·킬 상태를 보고, 수동 킬은 확인 후 해제.

## 2. Changed files

- `00_auto_trade/src/auto_trade/infra/telegram_desk.py` **신설**
- `00_auto_trade/src/auto_trade/app/bootstrap.py` — desk 조립
- `00_auto_trade/src/auto_trade/app/worker_group.py` — start/stop 수명
- `tests/auto_trade/infra/test_telegram_desk.py` **신설**
- `PHASE.md` · `01_flow_V3/CHECKLIST.md` — Phase 4 부분 갱신

## 3. Summary

### 명령
| 명령 | 내용 |
|---|---|
| `/help` | 목록 |
| `/status` `/s` | 생존·kill·equity·오픈 수·관측 신선도 |
| `/positions` `/p` | 열린 포지션 + mark 대략 u% |
| `/today` `/day` | KST 당일 equityΔ·체결 |
| `/market` `/m` | 스냅샷 마크·레짐·펀딩 |
| `/news` | 최근 뉴스 |
| `/macro` `/cal` | index/fred/etf 최신 셀 |
| `/kill` | kill 상세 |
| `/killclear confirm` | **수동** 킬만 해제 |
| `/killclear metric reducer` | 운영 메트릭 킬 (allowlist) |

### 안전
- `TELEGRAM_CHAT_ID` allowlist only
- 주문/서명 경로 0
- financial kill 원격 해제 불가
- fail-soft · credentials 없으면 inert
- worker start 시 poll 시작 (build_runtime만으로는 네트워크 안 염)

## 4. Tests

```
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/infra/test_telegram_desk.py
→ 7 passed
```

Live formatter smoke on `data/auto_trade_runtime` OK (read-only).

## 5. Checks before next task

- **봇 재시작 필요** (현재 프로세스에 신규 모듈 미로드) — 대표님 승인 후 `./ctl bot restart`
- 재시작 후 텔레그램에 `/help` 전송으로 확인
- webhook이 켜져 있으면 getUpdates 충돌 가능 → deleteWebhook 필요할 수 있음

## 6. Phase impact

Phase 4 조회 관제 **구현 착지** (운용 활성 = 재시작 후).

## 7–10

- Ideas: 주기 다이제스트 push, manage 요약 `/manage` — defer
- Blocked: 재시작 승인
