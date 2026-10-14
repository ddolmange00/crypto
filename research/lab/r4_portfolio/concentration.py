"""Asset/atom concentration (자산 집중 + 알파 기여; HHI)."""
from __future__ import annotations

from .trade_stream import Trade


def concentration(trades: list[Trade]) -> dict:
    by_asset: dict[str, float] = {}
    by_alpha: dict[str, float] = {}
    for t in trades:
        by_asset[t.asset] = by_asset.get(t.asset, 0.0) + t.pnl_net
        by_alpha[t.alpha_id] = by_alpha.get(t.alpha_id, 0.0) + t.pnl_net
    total_abs = sum(abs(v) for v in by_asset.values())
    if total_abs == 0:
        return {"by_asset": by_asset, "by_alpha": by_alpha, "hhi": 0.0,
                "max_asset_share": 0.0, "total_net": sum(by_asset.values())}
    shares = {k: abs(v) / total_abs for k, v in by_asset.items()}
    hhi = sum(s * s for s in shares.values())
    return {"by_asset": by_asset, "by_alpha": by_alpha, "hhi": hhi,
            "max_asset_share": max(shares.values()),
            "asset_shares": shares,
            "total_net": sum(by_asset.values())}
