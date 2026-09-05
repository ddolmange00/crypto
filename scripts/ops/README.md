# scripts/ops — 운영 제어

## crypto_ctl.py — 봇 단일 진입점 (V3)

```bash
./ctl bot <action> [옵션]                       # 래퍼 = 프로젝트 venv 인터프리터 우선(Windows .venv-win)
python3 scripts/ops/crypto_ctl.py bot <action>   # 직접 실행 — psutil 없는 인터프리터면 Windows 에서 판정 보류(rc 2)
```

> **:9102 대시보드는 삭제됐습니다 (2026-08-17, U-i 은퇴 집행 완료).** 라이브 UI 는 데스크
> (`scripts/ops/crypto_desk.py`, :9103)이고 데스크는 `dashboard/crypto_reader.py` 를
> 인프로세스로 직독합니다. 마지막 미이관 표면이던 LLM 복기 2면(청산 채점 집계·관리 섀도우
> 비교)은 데스크 `/api/llm/reviews` + 자가발전 페이지로 이관됐고, `dash`/`all` 타깃과
> `--with-dash` 옵션은 함께 제거됐습니다. (`dashboard/crypto_reader.py` 는 존치 — 데이터 계층)

| target | action | 동작 |
|---|---|---|
| `bot` | `start` | 봇 기동 (이미 살아 있으면 중복 기동하지 않음) |
| `bot` | `stop` | 봇 종료 (graceful → 유예 초과 시 강제) |
| `bot` | `restart` | 봇 종료 → 봇 기동 |
| `bot` | `status` | 봇 상태 — 아래 §상태 판정 |

**옵션**

| 옵션 | 기본 | 설명 |
|---|---|---|
| `--dry-run` | off | 실제로 기동·종료하지 않고 수행할 절차만 출력 |
| `--grace SEC` | `20` | SIGTERM 후 SIGKILL 까지 유예 |
| `--log-lines N` | `8` | `status` 로그 tail 줄수 |
| `CRYPTO_OPS_PYTHON` (env) | `sys.executable` | 기동에 쓸 인터프리터 |

## Passive tape conflict 해소

coverage conflict는 tape가 불완전하다는 뜻이므로 `coverage_state='ok'` 직접 수정이나
빈 구간 체결량 추정을 금지한다. 아래 명령은 `runtime.sqlite3`를 수동 편집하지 않고
**immutable operator request**를 적재한다. 실제 경제 상태 변경은 런타임의 기존
`effect-outbox` fencing 아래에서만 적용된다.

```bash
# 1) 현재 conflict와 exact version 확인(read-only, mode=ro)
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app \
  passive-conflict-status --data-dir data/auto_trade_runtime

# 2-A) 저장된 gap target까지 public aggTrades를 연속 재수집해 복구
# 기본은 dry-run. --apply도 '해결 완료'가 아니라 request STAGED다.
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app \
  passive-conflict-recover --data-dir data/auto_trade_runtime \
  --client-order-id <exact-id> --expected-version <n> \
  --command-id <unique-id> --operator <operator-id> --reason "<note>" --apply

# 2-B) 확인된 체결·STOP은 보존하고 unknown residual만 명시 종결
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app \
  passive-conflict-abandon --data-dir data/auto_trade_runtime \
  --client-order-id <exact-id> --expected-version <n> \
  --command-id <unique-id> --operator <operator-id> --reason "<note>" \
  --ack-unknown-fills --apply

# RECOVER가 영구 불능이면 pending 명령을 감사행과 함께 취소한 뒤 ABANDON 선택 가능
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app \
  passive-resolution-cancel --data-dir data/auto_trade_runtime \
  --command-id <id> --operator <operator-id> --reason "<note>" --apply

# staged/applied/canceled/missing 확인
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app \
  passive-resolution-status --data-dir data/auto_trade_runtime --command-id <id>
```

- `status`, `resolution-status`, dry-run은 SQLite `mode=ro`; DB·schema를 만들거나 고치지 않는다.
- `recover --apply`는 request만 적재한다. collector가 public `/fapi/v1/aggTrades` 원문을
  연속 재생하고, entry lane이 known fill 반영·전량 STOP 보호·terminal 정산까지 끝낸 뒤에만
  outcome이 `applied`가 되고 same-symbol 차단이 풀린다.
- `abandon --apply`는 `--ack-unknown-fills`를 durable request에 기록한다. zero-fill은
  CANCELED/DENIED/RELEASED, partial은 확인 체결·포지션·STOP을 그대로 두고 residual cap만
  CONSUMED/TERMINAL로 닫는다. 포지션 flatten은 이 명령의 책임이 아니다.
- stale version, live fence 경합, proof gap, tape↔projection 불일치, 보호수량 부족은 모두
  상태 변경 없이 실패한다.

### 상태 판정 — "봇이 살아서 일하고 있나"

`status` 는 "프로세스 살아있음"으로 끝내지 않는다. **2026-07-20 사고**(프로세스는
정상인데 kill 래치로 하루 종일 신규 진입 차단, 아무도 모름)의 재발 방지가 목적이라
아래 3가지를 함께 보여주고 마지막 `▶ 종합` 한 줄로 판정한다.

1. **관측 하트비트** — `observations.sqlite3 / flow_observations.observed_at` 의 최신값.
   scan tick 마다 append 되므로 이게 신선해야 봇이 *실제로* 시장을 읽는 것이다.
   300초 초과 시 🚨.
2. **kill 래치** — `runtime.sqlite3 / authority_versions.kill_entries`.
   `1` 이면 프로세스가 살아 있어도 **신규 진입 전면 차단**. 해제는 `kill-clear`.
3. **열린 포지션 수** — `shadow_account_positions`.

세 조회 모두 `mode=ro` URI 로 열어 **라이브 store 를 절대 쓰지 않는다.**

### 오탐 방지 (중요)

이 기기에는 다른 프로젝트가 **같은 형태의 모듈 프로세스**로 떠 있을 수 있다(과거 실측:
`-m dashboard.app` 이 CRYPTO 와 STOCKBOT_V3 양쪽에 존재했다 — 그 표면은 2026-08-17
삭제됐지만 규칙은 그대로 유효하다). 따라서 `pgrep -f auto_trade` 로 죽이면 **남의 프로젝트를
죽인다.**

`crypto_ctl.py` 의 판정 규칙:

1. argv 에 `-m auto_trade.app run --data-dir <우리 store>` (필요조건, 불충분)
2. **cwd 가 확인됐는데 이 프로젝트 루트가 아니면 hard-exclude** ← 타 프로젝트 배제 지점
3. 소유 증명 최소 1개: `cwd`(루트 일치) / `lock`(`runtime.lock` PID 일치)
4. 증명 0개(cwd 미확인 + 그 외 없음)면 **죽이지 않는다**(fail-closed)

`status` 는 매칭된 PID 옆에 `소유증명 cwd+lock` 처럼 근거를 항상 표시한다.

### `.env` 자동 소싱 (텔레그램 연동)

`infra/notify.py` 는 `os.getenv` 만 읽고 `load_dotenv` 를 하지 않는다. 따라서
`.env` 소싱 없이 봇을 띄우면 **텔레그램 알림 4종이 전부 silent no-op** 이 된다.
`crypto_ctl.py bot start` 가 `.env` 를 파싱해 자식 프로세스 env 로 주입한다
(python-dotenv 비의존 — 서드파티 부재로 운영 CLI 가 죽지 않게).

**값은 어떤 경로로도 출력·로깅하지 않는다.** 표시되는 것은 요약 한 줄뿐:

```
.env 소싱: 40개 키 주입 (값 비노출) | TELEGRAM_BOT_TOKEN configured=True | TELEGRAM_CHAT_ID configured=True | 텔레그램 알림=활성
```

데스크(:9103)는 `.env` 를 자기가 소싱하지 않는다 — 알림이 필요한 것은 봇 프로세스뿐이고
비밀값 노출면을 최소로 둔다.

### 실거래 불변

이 CLI 는 거래 관련 인자·env 를 **새로 만들지 않는다.** 봇 인자는 실측된 라이브
기동 형태(`run --data-dir data/auto_trade_runtime`)와 동일하고, `.env` 는 이미
존재하는 파일을 그대로 주입할 뿐이다(교환소 키 없음 — testnet 키는 2026-07-17 삭제).

### 로그

| 대상 | 경로 |
|---|---|
| 봇 | `logs/v3_runtime.log` |
| 대시보드 | `logs/dashboard.log` |

기동 시 append 되며 구분선이 기록된다: `===== crypto_ctl start <ISO8601> :: <명령> =====`

---

## 알려진 잔여 문제 (이 CLI 범위 밖)

- **`bot_healthcheck.py` 는 V2 유물** — purge 된 `main.py --profile=` 프로세스를
  찾으므로 V3 봇이 돌아도 "미가동"으로 잘못 보고한다. `crypto_ctl.py ... status`
  가 대체한다.
- **crontab 이 없는 파일을 가리킨다** — `*/5 * * * *` 항목이
  `scripts/ops/cryptobot_healthcheck.py` 를 호출하는데 그 파일은 존재하지 않는다
  (현재 조용한 no-op). crontab 편집은 Claude 셸 권한 밖이라 대표님 터미널에서
  직접 처리해야 한다.
- (2026-07-21) 죽은 V2 `bot_ctl.py` 는 삭제됨 — V3 봇 가동 중에도 "미가동"으로
  보고해 오히려 위험했다.
