#!/bin/sh
# CRYPTO_PROJECT 운영 단일 진입점 (얇은 래퍼 — 로직은 scripts/ops/crypto_ctl.py 가 소유).
#
#   ./ctl bot start|stop|restart|status
#
# 제어 대상은 봇 하나다 — 구 대시보드(:9102)는 2026-08-17 은퇴 집행으로 삭제됐고
# 라이브 UI 는 데스크(:9103, CryptoTrader 앱)이다.
#
# 어디서 실행해도 프로젝트 루트 기준으로 동작한다(cwd 의존 제거).
#
# 인터프리터 = 프로젝트 venv 우선(crypto_ctl.python_bin 과 같은 후보 순서). 시스템 python3 에는
# psutil 이 없을 수 있고, 그러면 Windows 에서 프로세스 열람이 불가해 CLI 가 판정을 보류한다
# (2026-09-05 실사고: 래퍼가 python3 로 실행돼 하트비트 정상인 봇을 "미가동"으로 찍음).
ROOT="$(cd "$(dirname "$0")" && pwd)"
CTL="$ROOT/scripts/ops/crypto_ctl.py"
for PY in "$ROOT/.venv-win/Scripts/python.exe" "$ROOT/.venv/bin/python" "$ROOT/.venv/Scripts/python.exe"; do
  if [ -x "$PY" ]; then
    exec "$PY" "$CTL" "$@"
  fi
done
exec python3 "$CTL" "$@"
