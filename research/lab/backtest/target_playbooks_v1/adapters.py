"""Pure response normalizers: no keys, network clients, collectors, or DB writes."""
from datetime import datetime, timezone
from math import isfinite
from .models import Bar, Fact


def epoch(value: str) -> int:
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return int((dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).timestamp())


def korean_candles(rows: list[dict], venue: str, minutes: int, received_at: int) -> list[Bar]:
    if venue not in ('upbit', 'bithumb') or minutes not in (1, 3, 5, 10, 15, 30, 60, 240):
        raise ValueError('UNSUPPORTED_CANDLE_PROFILE')
    out = []
    for r in rows:
        opened = epoch(r['candle_date_time_utc'])
        closed = opened + minutes * 60
        if closed > received_at:
            continue  # do not convert forming candles into historical closed candles
        out.append(Bar(r['market'], opened, closed, received_at,
                       *[float(r[k]) for k in ('opening_price', 'high_price', 'low_price', 'trade_price', 'candle_acc_trade_volume')],
                       venue + ':spot:' + r['market'].split('-')[0]))
    out.sort(key=lambda b: b.open_at)
    if len({b.open_at for b in out}) != len(out):
        raise ValueError('DUPLICATE_CANDLE')
    return out  # gaps retained, NEVER forward-filled


def cmc_global(row: dict, available_at: int, expires_at: int) -> dict[str, Fact]:
    observed = epoch(row.get('timestamp') or row['last_updated'])
    quote = row['quote']['USD']
    raw = {'btc_dominance': (row['btc_dominance'], 'percent'),
           'total_market_cap': (quote['total_market_cap'], 'USD'),
           'volume_24h': (quote['total_volume_24h'], 'USD/24h')}
    return {k: Fact(float(v), unit, observed, available_at, expires_at,
                    'coinmarketcap:global:USD', 'cmc-global-v1') for k, (v, unit) in raw.items()}


def korean_premium(krw_spot: Fact, usdt_spot: Fact, krw_per_usdt: Fact, now: int,
                   max_skew: int = 60) -> float | None:
    inputs = ((krw_spot, 'KRW/base'), (usdt_spot, 'USDT/base'), (krw_per_usdt, 'KRW/USDT'))
    if any(not f.usable(now, unit) or f.value <= 0 for f, unit in inputs):
        return None
    timestamps = [f.observed_at for f, _ in inputs]
    if max(timestamps) - min(timestamps) > max_skew:
        return None
    return 10000 * (krw_spot.value / (usdt_spot.value * krw_per_usdt.value) - 1)


def residual_z(asset_returns: list[float], btc_returns: list[float]) -> tuple[float, float]:
    """Last return is evaluation only; beta/mean/std use prior observations."""
    if len(asset_returns) != len(btc_returns) or len(asset_returns) < 4:
        raise ValueError('INSUFFICIENT_SYNCHRONIZED_RETURNS')
    if not all(isfinite(v) for v in asset_returns + btc_returns):
        raise ValueError('NONFINITE_RETURNS')
    x, y = btc_returns[:-1], asset_returns[:-1]
    mx, my = sum(x)/len(x), sum(y)/len(y)
    var = sum((v-mx)**2 for v in x)
    if var == 0: raise ValueError('UNMEASURED_BETA')
    beta = sum((a-mx)*(b-my) for a, b in zip(x, y)) / var
    residuals = [b-beta*a for a, b in zip(x, y)]
    mean = sum(residuals)/len(residuals)
    std = (sum((r-mean)**2 for r in residuals)/(len(residuals)-1))**.5
    if std == 0: raise ValueError('UNMEASURED_RESIDUAL_VARIANCE')
    return beta, (asset_returns[-1]-beta*btc_returns[-1]-mean)/std
