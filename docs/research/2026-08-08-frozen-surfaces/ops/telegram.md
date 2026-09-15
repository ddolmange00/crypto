# 텔레그램 — 운영/관리 (ops)

## 무엇인가
체결·킬·기동 알림(out) + long-poll 명령 desk(in). 매매 결정·신규 주문 발주 없음.

## 코드 위치 (V3 SSOT)
| 조각 | 파일 |
|---|---|
| 알림(out) | `00_auto_trade/src/auto_trade/storage/notify.py` |
| 명령 desk(in) + **하단 버튼판** | `00_auto_trade/src/auto_trade/storage/telegram_desk.py` |
| 배선 | `app/bootstrap.py` · `app/worker_group.py` (start/stop) |

## 설정
| 키 | 용도 |
|---|---|
| `TELEGRAM_BOT_TOKEN` | 봇 토큰 |
| `TELEGRAM_CHAT_ID` | allowlist 단일 chat (다른 chat 무시) |

## 하단 버튼 (V2 IMP-294 호환)
```
📊 상태 | 📍 포지션 | 🔎 시장
🧭 매크로 | 📰 뉴스 | 📈 오늘
🩺 진단 | ❓ 도움말 | 🚨 KILL
```
- 버튼 탭 = 라벨 텍스트 도착 → `/status` 등으로 정규화
- `killoff` / `killall` 은 fat-finger 방지로 **버튼 제외** (타이핑만)
- `/keyboard` 로 버튼판 재표시
- 기동 시 `deleteWebhook` + `setMyCommands` + 키보드 1회 push

## 명령 (V2 별칭 포함)
| 명령 | 내용 |
|---|---|
| `/status` `/s` | 생존·kill·계좌·오픈 |
| `/positions` `/p` | 오픈 포지션 |
| `/today` `/stats` | 오늘(KST) 요약 |
| `/market` `/scan` | 마크·레짐·펀딩 |
| `/macro` `/bias` | 지수·FRED·ETF |
| `/news` | 뉴스 |
| `/diagnose` `/diag` `/ai` | 한 장 진단 |
| `/kill` `/killall` | 수동 킬 ON |
| `/killoff` | 수동 킬 OFF |
| `/keyboard` `/help` | UI·도움말 |

## 실행
```bash
./ctl bot restart   # desk 는 run 워커 기동과 함께
```

## 주의
- STOCKBOT 과 토큰 충돌 금지 — CRYPTO 전용 봇
- financial kill 원격 해제 불가
- `/stop` 원격 종료 없음 → `./ctl bot stop`
