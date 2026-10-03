#!/usr/bin/env bash
# R07-a registered grid over RESEARCH; the Rust command owns exact-identity reuse and sealing.
# Binary namespaces preserve old artifacts; binary hashes never enter the semantic RunKey.
# Usage: r07a_grid_run.sh <first_row> <last_row> [parallel] [output_root] [binary]
set -euo pipefail
cd "$(dirname "$0")/../.."
FIRST=${1:?first row}
LAST=${2:?last row}
PAR=${3:-6}
for value in "$FIRST" "$LAST" "$PAR"; do
  [[ "$value" =~ ^[1-9][0-9]*$ ]] || { printf 'positive integer required\n' >&2; exit 2; }
done
(( FIRST <= LAST && LAST <= 38 )) || { printf 'registered rows are 1..38\n' >&2; exit 2; }
BIN=${5:-rust/target/release/crypto-runtime.exe}
MAN=pipeline/results/session_20260929_v3_i33/c90_02_runs
ROOT=${4:-data/research_v3/studies/i33_ladder/r07a}
BIN_HASH=$(sha256sum "$BIN")
BIN_HASH=${BIN_HASH%% *}
OUT="$ROOT/build_$BIN_HASH"
run_one() {
  local row=$1 sym=$2 dir rc
  dir=$(printf '%s/row_%02d' "$OUT" "$row")
  mkdir -p "$dir"
  if "$BIN" replay --stage kernel --resume --grid "$row" \
      --run-manifest "$MAN/manifest_$sym.json" --out "$dir/run_$sym.jsonl" \
      >> "$dir/stdout_$sym.txt" 2>&1; then
    rc=0
  else
    rc=$?
  fi
  printf 'row=%s sym=%s rc=%s\n' "$row" "$sym" "$rc" >> "$OUT/progress.log"
  return "$rc"
}
status=0
pids=()
wait_batch() {
  local pid rc
  for pid in "${pids[@]}"; do
    if wait "$pid"; then
      :
    else
      rc=$?
      if (( status == 0 )); then status=$rc; fi
    fi
  done
  pids=()
}
mkdir -p "$OUT"
for row in $(seq "$FIRST" "$LAST"); do
  for sym in BTC ETH SOL XRP; do
    run_one "$row" "$sym" &
    pids+=("$!")
    if (( ${#pids[@]} >= PAR )); then wait_batch; fi
  done
done
wait_batch
exit "$status"
