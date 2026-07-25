#!/bin/sh
# CRYPTO_PROJECT 운영 단일 진입점 (얇은 래퍼 — 로직은 scripts/ops/crypto_ctl.py 가 소유).
#
#   ./ctl bot  start|stop|restart|status
#   ./ctl dash start|stop|restart|status
#   ./ctl all  start|stop|restart|status
#
# 어디서 실행해도 프로젝트 루트 기준으로 동작한다(cwd 의존 제거).
exec python3 "$(cd "$(dirname "$0")" && pwd)/scripts/ops/crypto_ctl.py" "$@"
