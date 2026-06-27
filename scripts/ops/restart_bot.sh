#!/bin/bash
# scripts/restart_bot.sh — CRYPTO_PROJECT 봇 한 번에 재시작
# 2026-05-24 신설 — STOCKBOT 패턴 참고. 다중 인스턴스 가동 사고 방지.
#
# 사용법:
#   bash scripts/restart_bot.sh             # 가동 중인 봇 X 시만 시작 (충돌 방지)
#   bash scripts/restart_bot.sh --force     # 기존 봇 전부 종료 + 새로 시작 (한 번에)
#   bash scripts/restart_bot.sh --restart   # --force 별칭
#   bash scripts/restart_bot.sh --status    # 현재 가동 상태
#   bash scripts/restart_bot.sh --stop      # 모든 봇 종료 (재시작 X)
#
# 효과:
#   - 다중 가동 시 SIGTERM → 3초 대기 → SIGKILL
#   - 새 봇은 nohup + python3 -u (line-buffered) + 로그 분리
#   - .env 는 bot.py 가 load_dotenv(override=True) 로 자체 처리
set -euo pipefail

PROJECT_DIR="/Users/ljm/CRYPTO_PROJECT"
LOG_FILE="${CRYPTO_LOG_FILE:-/tmp/cryptobot.log}"
OUT_FILE="${CRYPTO_OUT_FILE:-/tmp/cryptobot.out}"
PYTHON_BIN="${CRYPTO_PYTHON:-python3}"

# bot.py 매칭 — macOS Xcode Python 은 대문자 `Python` 실행파일이므로 [Pp] 매칭.
# screen 래퍼/부모 shell 명령줄에도 `python3 -u bot.py` 문자열이 포함되므로
# 첫 토큰이 Python 실행파일인 실제 봇 프로세스만 잡는다.
BOT_PATTERN='^[^ ]*[Pp]ython[^ ]* -u bot\.py$'

# ── helpers ────────────────────────────────────────────────────────

status() {
    local pids
    pids=$(pgrep -f "$BOT_PATTERN" 2>/dev/null || true)
    if [ -z "$pids" ]; then
        echo "❌ 가동 중인 봇 없음"
        return 1
    fi
    local count
    count=$(echo "$pids" | wc -l | tr -d ' ')
    echo "=== 가동 중인 봇 ($count 개) ==="
    for pid in $pids; do
        local etime cmd
        etime=$(ps -o etime= -p "$pid" 2>/dev/null | tr -d ' ' || echo "?")
        cmd=$(ps -o command= -p "$pid" 2>/dev/null || echo "?")
        echo "  PID=$pid uptime=$etime"
    done
    if [ "$count" -gt 1 ]; then
        echo "  ⚠️ 다중 가동 — Telegram 409 Conflict 위험"
    fi
    return 0
}

stop_all() {
    if pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
        echo "🛑 봇 종료 중..."
        pkill -f "$BOT_PATTERN" || true
        sleep 3
        if pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
            echo "⚠️ SIGTERM 무시 — SIGKILL 강제"
            pkill -9 -f "$BOT_PATTERN" || true
            sleep 1
        fi
        if pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
            echo "❌ 일부 봇 종료 실패"
            return 1
        fi
        echo "✅ 모든 봇 종료"
    else
        echo "ℹ️ 가동 중인 봇 없음"
    fi
    return 0
}

start() {
    cd "$PROJECT_DIR"
    # FD 누수 방어 (Binance WS / Telegram polling 다중)
    ulimit -n 65536 || true
    # CRYPTO_LOG_FILE 환경변수로 bot.py 가 RotatingFileHandler 자동 추가 (IMP-038).
    #
    # Codex/desktop non-interactive shell 에서는 `nohup ... &` job 이 부모 shell 종료와
    # 함께 내려가는 케이스가 있어 macOS 기본 `screen` 을 우선 사용한다. screen 이 없으면
    # 기존 nohup 경로로 fallback.
    # nohup 직접 기동 (재사용 — screen 실패 시 폴백). 봇 PID 를 echo.
    _start_nohup() {
        CRYPTO_LOG_FILE="$LOG_FILE" \
            nohup "$PYTHON_BIN" -u bot.py > "$OUT_FILE" 2>&1 &
        echo "$!"
    }

    local new_pid
    if command -v screen >/dev/null 2>&1 && [ "${CRYPTO_BOT_USE_SCREEN:-1}" != "0" ]; then
        screen -S cryptobot -X quit >/dev/null 2>&1 || true
        screen -dmS cryptobot bash -lc \
            "cd '$PROJECT_DIR'; ulimit -n 65536 >/dev/null 2>&1 || true; CRYPTO_LOG_FILE='$LOG_FILE' exec '$PYTHON_BIN' -u bot.py > '$OUT_FILE' 2>&1"
        sleep 2
        new_pid=$(pgrep -f "$BOT_PATTERN" | head -1 || true)
        # 구식 screen(macOS 4.00.03 등)이 세션은 만들되 python 을 못 띄우는 케이스 →
        # 봇 프로세스가 안 보이면 죽은 screen 정리 후 nohup 으로 자동 폴백.
        if [ -z "${new_pid:-}" ]; then
            echo "⚠️ screen 기동 실패 감지 — nohup 으로 폴백"
            screen -S cryptobot -X quit >/dev/null 2>&1 || true
            new_pid=$(_start_nohup)
            sleep 2
        fi
    else
        new_pid=$(_start_nohup)
        sleep 2
    fi
    if [ -n "${new_pid:-}" ] && kill -0 "$new_pid" 2>/dev/null; then
        echo "✅ 봇 시작: PID=$new_pid"
        echo "  로그: tail -f $LOG_FILE"
        echo "  상태: bash $0 --status"
        echo "  종료: bash $0 --stop"
    else
        echo "❌ 봇 시작 실패 — 로그 확인: tail -50 $OUT_FILE"
        exit 1
    fi
}

# ── main ──────────────────────────────────────────────────────────
FORCE=0
ACTION="start"

for arg in "$@"; do
    case "$arg" in
        --status) ACTION="status" ;;
        --stop)   ACTION="stop"   ;;
        --force|--restart) FORCE=1 ;;
        -h|--help)
            cat <<EOF
사용법: bash $0 [옵션]

옵션:
  (없음)            가동 중인 봇 X 시만 시작 (충돌 방지)
  --force           기존 봇 전부 종료 후 새로 시작 (한 번에 재시작)
  --restart         --force 별칭
  --status          현재 가동 상태 표시
  --stop            모든 봇 종료 (재시작 X)
  -h, --help        본 도움말

예시:
  bash $0 --force       # 한 번에 재시작 (다중 가동 정리용)
  bash $0 --status      # 상태 확인
EOF
            exit 0
            ;;
        *)
            echo "알 수 없는 옵션: $arg"
            echo "도움말: bash $0 --help"
            exit 1
            ;;
    esac
done

case "$ACTION" in
    status) status || exit 1 ;;
    stop)   stop_all ;;
    start)
        if [ "$FORCE" -eq 1 ]; then
            stop_all
            start
        else
            if pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
                echo "⚠️ 봇이 이미 가동 중입니다. 강제 재시작은 --force"
                status
                exit 1
            fi
            start
        fi
        ;;
esac
