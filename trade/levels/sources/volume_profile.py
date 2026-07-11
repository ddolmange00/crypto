"""trade/levels/sources/volume_profile.py — VPVR(POC/VAH/VAL) 레벨 후보 생산자 (trade-rebuild Wave 1 S2).

trade/levels/api.py `_raw_aux_levels` 의 vpvr 생산부를 로직 무변경 이동. 원천 compute_volume_profile
은 engine 경로 import 유지(원천 모듈 이동 아님). → [(price, "vpvr", 0.0)].
prominence=0.0(swing 전용 측정; 강도는 touch/density 가 보완).
fail-open(한 소스 실패가 map 전체를 안 깨게)은 호출측(api._raw_aux_levels)의 except:pass 가 담당.
"""
from __future__ import annotations

from typing import List, Sequence, Tuple


def raw_volume_profile_levels(candles: Sequence[object]) -> List[Tuple[float, str, float]]:
    """그 TF 거래량 노드(POC/VAH/VAL). compute_volume_profile 재사용."""
    from engine.observe.analysis.volume_profile import compute_volume_profile

    out: List[Tuple[float, str, float]] = []
    vp = compute_volume_profile(candles, buckets=20)
    if vp is not None:
        for p in (vp.poc, vp.vah, vp.val):
            if isinstance(p, (int, float)) and p > 0:
                out.append((float(p), "vpvr", 0.0))
    return out
