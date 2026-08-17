#!/bin/sh
# CRYPTO_PROJECT 운영 단일 진입점 (얇은 래퍼 — 로직은 scripts/ops/crypto_ctl.py 가 소유).
#
#   ./ctl bot start|stop|restart|status
#
# 제어 대상은 봇 하나다 — 구 대시보드(:9102)는 2026-08-17 은퇴 집행으로 삭제됐고
# 라이브 UI 는 데스크(:9103, CryptoTrader 앱)이다.
#
# 어디서 실행해도 프로젝트 루트 기준으로 동작한다(cwd 의존 제거).
exec python3 "$(cd "$(dirname "$0")" && pwd)/scripts/ops/crypto_ctl.py" "$@"
