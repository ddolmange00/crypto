# 텔레그램 — 운영/관리 (ops)

## 무엇인가
체결/바이어스 알림 + long-polling 명령봇. 매매 결정·주문 발주는 안 함(알림·조회 전용).

## 코드 위치 (SSOT)
| 조각 | 파일 |
|---|---|
| 알림(체결/바이어스) | `engine/infra/notify/telegram.py` (`TelegramNotifier`) |
| 명령봇 엔진(폴링) | `engine/infra/notify/telegram_bot.py` (`TelegramCommandBot`) |
| 러너 | `bot.py` (메인 — 봇 polling 기동) |

## 실행
```bash
python3 bot.py
# 파일 로그 + 백그라운드:
CRYPTO_LOG_FILE=/tmp/cryptobot.log nohup python3 -u bot.py > /tmp/cryptobot.out 2>&1 &
```

## 설정 (env)
| 키 | 용도 |
|---|---|
| `TELEGRAM_BOT_TOKEN` | 봇 토큰(필수) |
| `TELEGRAM_CHAT_ID` | 알림 대상 chat(필수) |

## 명령어 (대표)
- `/positions` — 보유 포지션(engine·MFE/MAE·보유시간·R-multiple)
- (그 외 telegram_bot.py 핸들러 참조)

## ⚠️ 주의
- **STOCKBOT_V2 와 토큰 충돌** → CRYPTO 전용 봇 별도 생성됨. 기동 시 `deleteWebhook` 선행 호출로 409 Conflict 예방.
- 알림만 — 텔레그램 경로로 주문/리스크 우회 없음(실거래 차단 불가침).

## 상태 (2026-06-14)
가동 중. 토큰/챗ID 연결 완료(2026-05-16).
