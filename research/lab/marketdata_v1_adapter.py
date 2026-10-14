"""Read-only adapter: shared marketdata.crypto -> existing LAB Bar model.
No runtime or existing strategy_campaign_bt module is modified.
"""
from __future__ import annotations
import sys
from pathlib import Path

ORCA_ROOT=Path(__file__).resolve().parents[3]
if str(ORCA_ROOT) not in sys.path: sys.path.insert(0,str(ORCA_ROOT))

from marketdata.crypto import CryptoQuery,DEFAULT_CRYPTO_DB
from research.lab.strategy_campaign_bt.data.models import Bar

CORE=("BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT")
TF=("5m","15m","1h","4h","1d")

def load_bars(asset:str,timeframe:str,start_ts:int|None=None,end_ts:int|None=None,db=DEFAULT_CRYPTO_DB)->list[Bar]:
    if asset not in CORE: raise ValueError(f"unsupported core asset: {asset}")
    if timeframe not in TF: raise ValueError(f"unsupported timeframe: {timeframe}")
    with CryptoQuery(db) as q: raw=q.bars("BINANCE_SPOT",asset,timeframe,start_ts,end_ts)
    return [Bar(idx=i,ts=b.open_ts,open=b.price("open_i"),high=b.price("high_i"),low=b.price("low_i"),close=b.price("close_i"),volume=float(b.volume_base)) for i,b in enumerate(raw)]
