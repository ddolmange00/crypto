#!/usr/bin/env bash
# Hypothesis rows vs the same-binary baseline (session_20260930_entry_diag): per run dir the
# D-1 daily ladder (crypto_research.ladder_daily over the 4 standalone runs) and the campaign
# diagnosis (scripts/research/entry_diag.py). Usage: scripts/research/hyp_compare.sh <run_dir>...
set -eu
cd "$(dirname "$0")/../.."
PY=python/.venv/Scripts/python.exe
for dir in "$@"; do
  cat "$dir"/run_BTC.jsonl "$dir"/run_ETH.jsonl "$dir"/run_SOL.jsonl "$dir"/run_XRP.jsonl > "$dir/all.jsonl"
  PYTHONPATH=python/src "$PY" -m crypto_research.ladder_daily --input "$dir/all.jsonl" --json "$dir/ladder.json" > "$dir/ladder.txt"
  rm -f "$dir/all.jsonl"
  "$PY" scripts/research/entry_diag.py "$dir" --out "$dir/diag.parquet" > /dev/null
done
