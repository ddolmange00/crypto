"""Audited marketdata.crypto/v1 reader. Selection hashes, not a raw-data copy."""
import hashlib
import json
import math
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from ..models import Bar

TIMEFRAMES = {'5m': 300, '15m': 900, '1h': 3600, '4h': 14400, '1d': 86400}
SYMBOLS = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT')
SCHEMA = 'marketdata.crypto/v1'
MODES = ('FETCHED_SNAPSHOT', 'BACKFILL_CLOSE_ASSUMPTION')
COLUMNS = ('venue symbol timeframe open_ts close_ts open_i high_i low_i close_i '
           'volume_base volume_quote trades quote_scale source fetched_at').split()


def utc_seconds(text):
    d = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('UTC_OFFSET_REQUIRED')
    return math.ceil(d.timestamp())


@dataclass(frozen=True)
class Selection:
    start: int
    end: int
    as_of: int
    symbols: tuple = SYMBOLS
    timeframes: tuple = tuple(TIMEFRAMES)
    availability: str = 'FETCHED_SNAPSHOT'
    venue: str = 'BINANCE_SPOT'
    max_rows: int = 50000
    read_seconds: float = 10.0

    def __post_init__(self):
        if not 0 <= self.start < self.end <= self.as_of:
            raise ValueError('INVALID_SELECTION_TIME')
        if self.start % 300 or self.end % 300:
            raise ValueError('SELECTION_MUST_ALIGN_TO_5M')
        if self.availability not in MODES or self.venue != 'BINANCE_SPOT':
            raise ValueError('UNSUPPORTED_AVAILABILITY_OR_VENUE')
        if not self.symbols or set(self.symbols) - set(SYMBOLS):
            raise ValueError('UNSUPPORTED_SYMBOL')
        if len(set(self.symbols)) != len(self.symbols) or not self.timeframes:
            raise ValueError('DUPLICATE_SYMBOL_OR_EMPTY_TIMEFRAMES')
        if len(set(self.timeframes)) != len(self.timeframes) or set(self.timeframes) - set(TIMEFRAMES):
            raise ValueError('UNSUPPORTED_OR_DUPLICATE_TIMEFRAME')
        if self.max_rows < 1 or not math.isfinite(self.read_seconds) or self.read_seconds <= 0:
            raise ValueError('INVALID_READ_BUDGET')


def connect_readonly(path, seconds=10.0):
    path = Path(path).resolve(strict=True)
    con = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA query_only=ON')
    deadline = time.monotonic() + seconds
    con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    return con


def normalize(row, selection):
    r = dict(row)
    step = TIMEFRAMES[r['timeframe']]
    if r['venue'] != selection.venue or r['symbol'] not in selection.symbols:
        raise ValueError('STREAM_IDENTITY_MISMATCH')
    start, stop = r['open_ts'], r['close_ts'] + 1
    if start % step:
        raise ValueError('OPEN_TS_OFF_GRID')
    # Source-confirmed short base candles are real exchange irregularities, not
    # synthetic full bars. Reject them explicitly; their absence becomes a gap
    # boundary so higher-timeframe state cannot bridge across partial intervals.
    if stop - start != step:
        if r['timeframe'] == '5m' and 0 < stop - start < step and r['source'] == 'binance_spot':
            return None
        raise ValueError('CLOSE_TS_INTERVAL_INVALID')
    scale = r['quote_scale']
    if type(scale) is not int or scale <= 0:
        raise ValueError('INVALID_QUOTE_SCALE')
    if any(type(r[x]) is not int for x in ('open_i', 'high_i', 'low_i', 'close_i')):
        raise ValueError('PRICE_MUST_BE_SCALED_INTEGER')
    fetched = utc_seconds(r['fetched_at'])
    if not r['source'] or fetched > selection.as_of or stop > selection.as_of:
        return None
    available = max(stop, fetched) if selection.availability == MODES[0] else stop
    prices = [float(Decimal(r[x]) / Decimal(scale)) for x in ('open_i', 'high_i', 'low_i', 'close_i')]
    source = f"{r['venue']}|{r['symbol']}|{r['source']}|{selection.availability}"
    return Bar(r['symbol'], start, stop, available, *prices, float(Decimal(r['volume_base'])), source)


def read_selection(path, selection):
    con = connect_readonly(path, selection.read_seconds)
    streams, audit, total = {}, {}, 0
    try:
        con.execute('BEGIN')  # One bounded read snapshot, released before computation.
        columns = [x['name'] for x in con.execute('PRAGMA table_info(crypto_bars)')]
        if columns != COLUMNS:
            raise ValueError('SCHEMA_DRIFT:crypto_bars')
        version = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if not version or version[0] != SCHEMA:
            raise ValueError('SCHEMA_VERSION_MISMATCH')
        coverage = [dict(x) for x in con.execute('SELECT * FROM crypto_coverage ORDER BY venue,symbol,timeframe')]
        for symbol in selection.symbols:
            for tf in selection.timeframes:
                bars, digest, fetched, rejected = [], hashlib.sha256(), [], 0
                rows = con.execute('SELECT * FROM crypto_bars WHERE venue=? AND symbol=? AND timeframe=? '
                                   'AND open_ts>=? AND open_ts<? ORDER BY open_ts LIMIT ?',
                                   (selection.venue, symbol, tf, selection.start, selection.end,
                                    selection.max_rows-total+1))
                for row in rows:
                    total += 1
                    if total > selection.max_rows:
                        raise ValueError('READ_ROW_BUDGET_EXCEEDED')
                    digest.update((json.dumps(dict(row), sort_keys=True, separators=(',', ':'))+'\n').encode())
                    # Keep only bars completely inside the requested [start,end) interval.
                    if row['close_ts'] + 1 > selection.end:
                        rejected += 1
                        continue
                    bar = normalize(row, selection)
                    if bar is None:
                        rejected += 1
                        continue
                    if bars and bar.open_at < bars[-1].close_at:
                        raise ValueError('DUPLICATE_OR_OVERLAPPING_BAR')
                    bars.append(bar)
                    fetched.append(row['fetched_at'])
                key, step = (symbol, tf), TIMEFRAMES[tf]
                first_grid = (selection.start+step-1)//step*step
                expected = max(0, (selection.end-first_grid)//step)
                streams[key] = bars
                audit[symbol+'/'+tf] = {
                    'rows': len(bars), 'expected_full_bars': expected, 'missing': expected-len(bars),
                    'excluded_unavailable_or_partial': rejected, 'rows_sha256': digest.hexdigest(),
                    'first_open': bars[0].open_at if bars else None,
                    'last_close_exclusive': bars[-1].close_at if bars else None,
                    'gap_events': sum(y.open_at != x.close_at for x,y in zip(bars,bars[1:])),
                    'fetched_at_min': min(fetched) if fetched else None,
                    'fetched_at_max': max(fetched) if fetched else None}
        schema = con.execute("SELECT sql FROM sqlite_master WHERE name='crypto_bars'").fetchone()[0]
    finally:
        con.close()
    return streams, {'schema': SCHEMA, 'schema_sha256': hashlib.sha256(schema.encode()).hexdigest(),
                     'availability': selection.availability, 'original_pit_certified': False,
                     'reported_coverage_not_recounted': coverage, 'selection': audit,
                     'db_mode': 'ro', 'query_only': True, 'source_writes': 0,
                     'limitation': 'Single latest row per key; original historical revisions are unavailable.'}
