#!/bin/bash
# R2 전판 배치 파이프라인 — 데이터셋 순차 × 전략 청크 4병렬 (step=5m 실측 판정값)
# 사용: nohup bash scripts/replay/run_batch_pipeline.sh > <log> 2>&1 &
set -u
cd "$(dirname "$0")/../.."
export PYTHONPATH=00_auto_trade/src

STEP="${STEP:-5m}"
# 데이터셋 = CLI 인자 (기간·심볼은 호출자가 결정 — 2026-08-02 대표님: 한 달 단위 금지, 장기 단일 창)
if [ "$#" -lt 1 ]; then
  echo "usage: $0 <dataset_dir> [<dataset_dir> ...]" >&2
  exit 2
fi
DATASETS=("$@")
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
    python3 -m auto_trade.research.replay.batch --dataset "$ds" --step "$STEP" --strategies "$chunk" 2>/dev/null &
    pids+=($!)
  done
  fail=0
  for pid in "${pids[@]}"; do wait "$pid" || fail=1; done
  # 취합 패스 — 전 런 재사용이라 수 초, 최종 19행 JSON이 SSOT
  python3 -m auto_trade.research.replay.batch --dataset "$ds" --step "$STEP" 2>/dev/null
  echo "=== $(date '+%F %T') dataset done: $ds (chunk_fail=$fail) ==="
done
echo "=== $(date '+%F %T') PIPELINE COMPLETE ==="
