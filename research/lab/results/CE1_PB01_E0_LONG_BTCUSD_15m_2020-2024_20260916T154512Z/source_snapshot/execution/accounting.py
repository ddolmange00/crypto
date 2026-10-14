"""Accounting identity (ACCOUNT-01).

Wallet_t = W0 + realized_price_pnl - fees + signed_funding
Equity_t = Wallet_t + unrealized(mark)
Period-end open inventory is marked, never deleted. Partial closes are not
independent winning trades (campaign-level PnL only).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Ledger:
    w0: float
    realized: float = 0.0
    fees: float = 0.0
    funding: float = 0.0

    @property
    def wallet(self) -> float:
        return self.w0 + self.realized - self.fees + self.funding

    def equity(self, unrealized: float) -> float:
        return self.wallet + unrealized


def position_pnl(side: str, entry: float, mark: float, qty: float) -> float:
    return (mark - entry) * qty if side == "LONG" else (entry - mark) * qty
