#!/bin/bash
# scripts/end_session.sh — 세션 종료 직전 안전 검증 (verify_all wrapper 호출)
#
# 2026-05-18: verify_all.py 통합 wrapper 로 단순화. 4종 검사(AST/정책/docloc/smoke).
#
# 사용:
#   ./scripts/end_session.sh           # 검증만 실행 (사람용 출력)
#   ./scripts/end_session.sh --silent  # JSON 출력 (CI/hook 용)
#
# 위반 발견 시 종료코드 1 → 호출처에서 차단 가능

set -e
cd "$(dirname "$0")/../.."

VERIFY_FLAGS="--strict"
if [[ "$1" == "--silent" ]]; then
    VERIFY_FLAGS="$VERIFY_FLAGS --json"
fi

if python3 scripts/diagnostics/verify_all.py $VERIFY_FLAGS; then
    [[ "$1" != "--silent" ]] && echo "" && echo "✅ 세션 종료 검증 통과"
    # 자가 진화 메타 측정 — 오늘 정확도 + 변경 로그 자동 갱신
    python3 scripts/diagnostics/auto_fix_logger.py --session-summary 2>&1 | tail -5

    if [[ "$1" != "--silent" ]]; then
        echo ""
        echo "📝 세션 보고서 자동 생성..."
    fi
    python3 scripts/research/session_report.py 2>&1 | tail -3
    exit 0
else
    echo ""
    echo "🛑 세션 종료 검증 실패 — 위반 사항 정정 필요"
    exit 1
fi
