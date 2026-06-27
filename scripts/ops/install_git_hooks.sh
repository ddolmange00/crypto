#!/bin/bash
# scripts/install_git_hooks.sh — 검수 자동화 git hook 설치 (수동 활성화 전용)
#
# 2026-05-18: verify_all.py 통합 wrapper 를 git pre-push hook 에 연결.
# 2026-05-18 (확장): pre-commit hook 추가 — verify_* 변경 즉시 self-test,
#                    코드 변경 시 verify_all (smoke 제외) 빠른 검증.
# 사용자가 직접 실행해야 활성화됨 (자동 활성화 X — 침습성 회피).
#
# 활성화 후:
#   - git commit 전: verify_* 변경 → self-test / 코드 변경 → verify_all (smoke 제외)
#   - git push   전: verify_all --strict (full)
#   - bypass: git commit --no-verify / git push --no-verify (긴급 시만)
#
# 제거: rm .git/hooks/pre-commit .git/hooks/pre-push

set -e
cd "$(dirname "$0")/../.."

if [[ ! -d ".git/hooks" ]]; then
    echo "⚠️ .git/hooks 디렉터리 없음 — git 저장소가 아닙니다."
    exit 1
fi

# ─────────────────────────────────────────────────────────────────────────
# pre-commit — 코드/패턴 변경 즉시 self-test 실행
# ─────────────────────────────────────────────────────────────────────────
PRE_COMMIT=".git/hooks/pre-commit"
cat > "$PRE_COMMIT" <<'EOF'
#!/bin/bash
# STOCKBOT_V2 pre-commit: self-test 자동 실행
# 변경된 파일에 verify_*.py 있으면 self-test 강제 (새 패턴 추가 즉시 검증)
# Bypass: git commit --no-verify

CHANGED=$(git diff --cached --name-only)

# verify_doc_locations.py 변경 시 self-test
if echo "$CHANGED" | grep -q "scripts/diagnostics/verify_doc_locations.py"; then
    echo "🔍 verify_doc_locations.py 변경 감지 → self-test 실행"
    if ! python3 scripts/diagnostics/verify_doc_locations.py --self-test; then
        echo "🛑 self-test FAIL — 패턴 보강 필요"
        exit 1
    fi
fi

# 다른 verify 스크립트도 self-test 옵션 있으면 자동 실행
for script in scripts/diagnostics/ast_safety_check.py scripts/diagnostics/verify_policy_consistency.py; do
    if echo "$CHANGED" | grep -q "$script"; then
        if python3 "$script" --help 2>&1 | grep -q "self-test"; then
            echo "🔍 $script 변경 → self-test"
            if ! python3 "$script" --self-test; then
                echo "🛑 $script self-test FAIL"
                exit 1
            fi
        fi
    fi
done

# 코드 변경 시 verify_all 빠른 모드 (smoke 제외)
if echo "$CHANGED" | grep -qE "\.py$"; then
    if ! python3 scripts/diagnostics/verify_all.py --skip smoke --strict; then
        echo "🛑 verify_all (smoke 제외) FAIL"
        exit 1
    fi
fi

exit 0
EOF
chmod +x "$PRE_COMMIT"
echo "✅ pre-commit hook 설치 완료: $PRE_COMMIT"

# ─────────────────────────────────────────────────────────────────────────
# pre-push — verify_all --strict full
# ─────────────────────────────────────────────────────────────────────────
PRE_PUSH=".git/hooks/pre-push"
cat > "$PRE_PUSH" <<'EOF'
#!/bin/bash
# STOCKBOT_V2 pre-push: verify_all 자동 검수 실행 (full)
# Bypass: git push --no-verify (긴급 시만)

echo "🔍 verify_all 자동 검수 실행 중..."
if ! python3 scripts/diagnostics/verify_all.py --strict; then
    echo ""
    echo "🛑 git push 차단 — 위반 사항 정정 후 재시도"
    echo "   bypass: git push --no-verify (긴급 시만)"
    exit 1
fi
EOF
chmod +x "$PRE_PUSH"
echo "✅ pre-push hook 설치 완료: $PRE_PUSH"

echo ""
echo "📌 활성화됨:"
echo "   pre-commit: verify_* 변경 시 self-test 자동 / 코드 변경 시 verify_all (smoke 제외)"
echo "   pre-push:   verify_all --strict (full)"
echo "📌 Bypass: git commit --no-verify / git push --no-verify"
echo ""
echo "참고: PR 코멘트 자동 첨부는 GitHub Actions/CI 별도 설정 필요 (로컬 hook 범위 밖)."
