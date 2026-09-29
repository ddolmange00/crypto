#!/usr/bin/env bash
# R07-a grid over the RESEARCH window (PLAN I33 C90-03; STRATEGY EVID-00 튜닝 규약; rows = config/v3/r07a_grid.v1.json).
# Every row × BTC ETH SOL XRP standalone kernel replay with the ③ manifests; outputs under
# data/research_v3/studies/i33_ladder/r07a/row_NN/ (ARCHITECTURE §3 store q). Existing complete outputs are skipped.
# Usage: scripts/research/r07a_grid_run.sh <first_row> <last_row> [parallel]
set -u
cd "$(dirname "$0")/../.."
FIRST=${1:?first row}; LAST=${2:?last row}; PAR=${3:-6}
BIN=rust/target/release/crypto-runtime.exe
MAN=pipeline/results/session_20260929_v3_i33/c90_02_runs
OUT=data/research_v3/studies/i33_ladder/r07a
run_one() {
  local row=$1 sym=$2 dir
  dir=$(printf "%s/row_%02d" "$OUT" "$row"); mkdir -p "$dir"
  if [ -s "$dir/run_$sym.jsonl" ] && grep -q '"crypto.v3.kernel_replay.summary.v1"' "$dir/run_$sym.jsonl"; then return 0; fi
  "$BIN" replay --stage kernel --grid "$row" --run-manifest "$MAN/manifest_$sym.json" --out "$dir/run_$sym.jsonl" > "$dir/stdout_$sym.txt" 2>&1
  echo "row=$row sym=$sym rc=$?" >> "$OUT/progress.log"
}
mkdir -p "$OUT"
for row in $(seq "$FIRST" "$LAST"); do
  for sym in BTC ETH SOL XRP; do
    run_one "$row" "$sym" &
    while [ "$(jobs -rp | wc -l)" -ge "$PAR" ]; do sleep 5; done
  done
done
wait
