#!/usr/bin/env bash
# aibrain 대시보드 자동 갱신 — git post-commit hook 설치.
# 매 commit(작업 종료) 후 dashboard.html 재생성. (.git/hooks 는 로컬이라 이 스크립트로 설치)
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOOK="$ROOT/.git/hooks/post-commit"
cat > "$HOOK" <<'HK'
#!/usr/bin/env bash
# aibrain 뇌 대시보드 자동 재생성 (post-commit)
python3 "$(git rev-parse --show-toplevel)/scripts/aibrain_dashboard.py" >/dev/null 2>&1 || true
HK
chmod +x "$HOOK"
echo "✅ post-commit hook 설치: $HOOK (매 커밋 후 대시보드 자동 재생성)"
