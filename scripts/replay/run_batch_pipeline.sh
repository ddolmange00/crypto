#!/bin/bash
# R2 전판 배치 파이프라인 — 데이터셋 순차 × 전략 청크 4병렬 (step=5m 실측 판정값)
# 사용: nohup bash scripts/replay/run_batch_pipeline.sh > <log> 2>&1 &
set -u
cd "$(dirname "$0")/../.."
export PYTHONPATH=00_auto_trade/src

STEP="${STEP:-5m}"
DATASETS=(
  data/replay/datasets/BTCUSDT_2026-07-01_2026-07-30_3c5a186bee3f
  data/replay/datasets/SOLUSDT_2026-07-01_2026-07-30_c1035bdf227e
  data/replay/datasets/XRPUSDT_2026-07-01_2026-07-30_06610019d26c
  data/replay/datasets/BTCUSDT_2026-05-31_2026-06-29_ef0594c0a0fd
  data/replay/datasets/BTCUSDT_2026-04-01_2026-04-30_ae0d6e216a7f
  data/replay/datasets/BTCUSDT_2026-05-01_2026-05-30_bdc967245d07
  data/replay/datasets/ETHUSDT_2026-07-01_2026-07-30_a597a1c4aca7
)
CHUNKS=(
  "A5_htf_day_pullback,A6_breakdown_short_swing,A_pullback_swing,BM1_momentum_burst_scalp,BM2_vol_contraction_scalp"
  "BM3_day5m_transition_day,B_breakout_day,C1_topping_reversal_swing,C2_bear_continuation_swing,L1_fvg_reclaim_day"
  "L2_naked_poc_magnet_scalp,L3_trendline_bounce_day,L4_scalp3m_mr_scalp,RF1_band_fade_scalp,RF3_crowd_fade_scalp"
  "RF4_funding_fade_scalp,RF6_lsr_flat_funding_scalp,R_gex_reversal_scalp,S_sweep_reversal_swing"
)

for ds in "${DATASETS[@]}"; do
  echo "=== $(date '+%F %T') dataset: $ds (step=$STEP) ==="
  pids=()
  for chunk in "${CHUNKS[@]}"; do
    python3 -m auto_trade.replay.batch --dataset "$ds" --step "$STEP" --strategies "$chunk" 2>/dev/null &
    pids+=($!)
  done
  fail=0
  for pid in "${pids[@]}"; do wait "$pid" || fail=1; done
  # 취합 패스 — 전 런 재사용이라 수 초, 최종 19행 JSON이 SSOT
  python3 -m auto_trade.replay.batch --dataset "$ds" --step "$STEP" 2>/dev/null
  echo "=== $(date '+%F %T') dataset done: $ds (chunk_fail=$fail) ==="
done
echo "=== $(date '+%F %T') PIPELINE COMPLETE ==="
