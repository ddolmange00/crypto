#!/bin/bash
# scripts/sync_learning_assets.sh — 학습 자산 git 동기화
# 신설: 2026-05-18 — 멀티 세션 학습 공유 인프라

set -e
cd "$(dirname "$0")/../.."

# 추적 대상
ASSETS=(
    "data/inspection_history.jsonl"
    "data/doc_location_history.jsonl"
    "data/auto_fix_history.jsonl"
    "data/auto_fix_regression_patterns.jsonl"
    "data/pitfall_count.json"
)

# 존재하는 것만 add
EXISTS=()
for f in "${ASSETS[@]}"; do
    [[ -f "$f" ]] && EXISTS+=("$f")
done

if [[ ${#EXISTS[@]} -eq 0 ]]; then
    echo "[WARN] 학습 자산 파일 없음"
    exit 0
fi

# 변경 사항 있는지 확인
CHANGED=$(git diff --name-only "${EXISTS[@]}" 2>/dev/null || true)
UNTRACKED=$(git ls-files --others --exclude-standard "${EXISTS[@]}" 2>/dev/null || true)

if [[ -z "$CHANGED" && -z "$UNTRACKED" ]]; then
    echo "[OK] 학습 자산 변경 없음 (커밋 X)"
    exit 0
fi

# add + commit
git add "${EXISTS[@]}"
git commit -m "chore(learning): sync 학습 자산 누적 갱신 ($(date +%Y-%m-%d))" || {
    echo "[WARN] 커밋 실패 (변경 없음 또는 staged 충돌)"
    exit 0
}
echo "[OK] 학습 자산 git 동기화 완료: ${#EXISTS[@]}개 파일"
