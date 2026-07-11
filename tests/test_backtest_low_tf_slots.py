"""P4 Slice-3b: 백테 저TF 슬롯 native 공급 + _TF_MAP 시맨틱 정합 검증.

라이브 MarketSnapshot 계약 = **각 candles_* 필드 = 실 TF**. 구식 positional _TF_MAP 은
primary_tf≠15m 에서 candles_1h 슬롯에 상대적 상위 TF(예 5m primary→15m)를 담아 L1 HTF
게이트를 엉뚱한 TF 로 판정했다(§3-J latent). 본 테스트:

- (i)   data_loader 3m interval 지원
- (ii)  저TF ON → scalp 엔진이 native 저TF 슬롯 소비(15m 폴백 아님)
- (iii) 저TF 봉 미래 누설 없음(경계 = primary 봉 i **close** — 결정시점 패리티,
        (bar open, bar close] 닫힌 저TF 봉 포함 · 이후 닫힌 봉 제외. HTF 앵커=bar open 보수 유지)
- (iv)  기본 OFF = 기존 스냅샷 byte-identical(primary=15m: candles_15m/1h/4h/1d 동일 · 저TF 빈)
- (vi)  primary_tf≠15m → candles_1h 슬롯 = 실 1h · primary → native 필드
- _resolve_context_tfs 매핑
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

from engine.infra.backtest.data_loader import _INTERVAL_MS, _VALID_INTERVALS, _drop_forming_tail
from engine.infra.backtest.simulator import (
    _FIELD_BARS,
    _TF_RANK,
    _build_snapshot,
    _resolve_context_tfs,
)
from engine.observe.scanner.market_data import Candle
from trade.strategy.engines.multi_tf.scalp_1m_signal import Scalp1mSignalEngine
from trade.strategy.engines.multi_tf.scalp_3m_signal import Scalp3mSignalEngine
from trade.strategy.engines.multi_tf.day_5m_signal import Day5mSignalEngine

_START = datetime(2026, 1, 1, tzinfo=timezone.utc)

# TF → 분(spacing) — 합성 캔들 생성용. volume 에 TF 분을 인코딩해 어느 TF 가 어느 슬롯에
# 담겼는지 식별한다(예 1h 봉 volume 시작=60_000).
_TF_MIN = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def _series(tf: str, n: int) -> List[Candle]:
    """TF 별 합성 캔들 n개. volume = TF분*1000 + idx → 슬롯 식별 marker."""
    step = _TF_MIN[tf]
    marker = step * 1000
    out: List[Candle] = []
    for i in range(n):
        ts = _START + timedelta(minutes=step * i)
        px = 100.0 + i * 0.01
        out.append(Candle(
            timestamp=ts, open=px, high=px * 1.001, low=px * 0.999,
            close=px, volume=float(marker + i),
        ))
    return out


# ── (i) data_loader 3m interval ───────────────────────────────────────────────
def test_data_loader_supports_3m():
    assert _INTERVAL_MS["3m"] == 180_000
    assert "3m" in _VALID_INTERVALS


def test_data_loader_3m_drop_forming_keeps_closed():
    # 닫힌 3m 봉(과거)은 forming-tail drop 경로에서 KeyError 없이 유지(interval_ms["3m"] 조회).
    old = [Candle(timestamp=_START, open=1, high=1, low=1, close=1, volume=1)]
    assert _drop_forming_tail(old, "3m") == old


# ── _resolve_context_tfs 매핑 ─────────────────────────────────────────────────
def test_resolve_context_tfs_15m_off():
    assert _resolve_context_tfs("15m", load_low_tf=False) == ["1h", "4h", "1d"]


def test_resolve_context_tfs_15m_on():
    tfs = _resolve_context_tfs("15m", load_low_tf=True)
    assert tfs[:3] == ["1h", "4h", "1d"]
    assert set(tfs[3:]) == {"1m", "3m", "5m"}


def test_resolve_context_tfs_5m():
    # primary=5m: 앵커 strict-higher = 15m,1h,4h,1d · 저TF ON = 1m,3m(strict-lower)
    assert _resolve_context_tfs("5m", load_low_tf=False) == ["15m", "1h", "4h", "1d"]
    on = _resolve_context_tfs("5m", load_low_tf=True)
    assert set(on) == {"15m", "1h", "4h", "1d", "1m", "3m"}
    assert "5m" not in on  # primary 는 context 에서 제외


def test_resolve_context_tfs_1m():
    assert _resolve_context_tfs("1m", load_low_tf=True) == ["15m", "1h", "4h", "1d"]


# ── (iv) primary=15m 기본 OFF byte-identical ──────────────────────────────────
def _closed_slice(bars: List[Candle], current_ts, count: int) -> List[Candle]:
    """simulator._ctx_slice 와 동일한 닫힌-봉 규칙(테스트 독립 재계산)."""
    if not bars:
        return []
    if len(bars) >= 2:
        delta = bars[1].timestamp - bars[0].timestamp
        eligible = [b for b in bars if b.timestamp + delta <= current_ts]
    else:
        eligible = [b for b in bars if b.timestamp < current_ts]
    return eligible[-count:] if eligible else []


def test_15m_off_byte_identical():
    primary = _series("15m", 200)
    ctx = {"1h": _series("1h", 200), "4h": _series("4h", 200), "1d": _series("1d", 200)}
    i = 150
    snap = _build_snapshot("BTCUSDT", "15m", primary, i, ctx)
    current_ts = primary[i].timestamp

    # primary → candles_15m (slot_primary 100봉)
    assert list(snap.candles_15m) == primary[max(0, i - 99): i + 1]
    # 앵커 → 자기 native 필드(실 TF), 구 count(60/60/100) 유지
    assert list(snap.candles_1h) == _closed_slice(ctx["1h"], current_ts, 60)
    assert list(snap.candles_4h) == _closed_slice(ctx["4h"], current_ts, 60)
    assert list(snap.candles_1d) == _closed_slice(ctx["1d"], current_ts, 100)
    # 저TF 미적재 → 빈
    assert list(snap.candles_1m) == []
    assert list(snap.candles_3m) == []
    assert list(snap.candles_5m) == []


# ── (vi) primary≠15m → candles_1h 슬롯 = 실 1h ────────────────────────────────
def test_5m_primary_field_semantics():
    primary = _series("5m", 300)
    ctx = {
        "15m": _series("15m", 300), "1h": _series("1h", 300),
        "4h": _series("4h", 300), "1d": _series("1d", 300),
    }
    i = 250
    snap = _build_snapshot("BTCUSDT", "5m", primary, i, ctx)
    current_ts = primary[i].timestamp

    # primary → native candles_5m (구식은 candles_15m 슬롯에 잘못 담았음)
    assert list(snap.candles_5m) == primary[max(0, i - 99): i + 1]
    # candles_1h 슬롯 = 실 1h (구식은 15m 이 담겨 L1 게이트 오판)
    real_1h = _closed_slice(ctx["1h"], current_ts, 60)
    assert list(snap.candles_1h) == real_1h
    assert real_1h and real_1h[-1].volume >= 60_000  # 1h marker(60*1000) — 15m 아님
    # candles_15m 슬롯 = 실 15m (primary 아님)
    assert list(snap.candles_15m) == _closed_slice(ctx["15m"], current_ts, 100)
    assert snap.candles_15m and snap.candles_15m[-1].volume >= 15_000  # 15m marker


# ── (ii) 저TF ON → scalp 엔진 native 슬롯 소비 ────────────────────────────────
def test_scalp_engines_consume_native_low_tf_slot():
    """load_low_tf 격의 context 로 build → candles_1m/3m/5m 채워지고 _select_candles 가 native."""
    primary = _series("15m", 200)
    ctx = {
        "1h": _series("1h", 200), "4h": _series("4h", 200), "1d": _series("1d", 200),
        "1m": _series("1m", 400), "3m": _series("3m", 400), "5m": _series("5m", 400),
    }
    i = 150
    snap = _build_snapshot("BTCUSDT", "15m", primary, i, ctx)

    assert len(snap.candles_1m) > 0 and len(snap.candles_3m) > 0 and len(snap.candles_5m) > 0
    # _select_candles 가 native 저TF 를 반환(15m 폴백 아님) — identity 확인
    assert Scalp1mSignalEngine()._select_candles(snap) is snap.candles_1m
    assert Scalp3mSignalEngine()._select_candles(snap) is snap.candles_3m
    assert Day5mSignalEngine()._select_candles(snap) is snap.candles_5m


def test_scalp_engines_fallback_when_low_tf_empty():
    """저TF OFF(candles_1m/3m/5m 빈) → _select_candles 가 candles_15m 폴백(기존 거동)."""
    primary = _series("15m", 200)
    ctx = {"1h": _series("1h", 200), "4h": _series("4h", 200), "1d": _series("1d", 200)}
    i = 150
    snap = _build_snapshot("BTCUSDT", "15m", primary, i, ctx)

    assert list(snap.candles_1m) == [] and list(snap.candles_5m) == []
    assert Scalp1mSignalEngine()._select_candles(snap) is snap.candles_15m
    assert Scalp3mSignalEngine()._select_candles(snap) is snap.candles_15m
    assert Day5mSignalEngine()._select_candles(snap) is snap.candles_15m


# ── (iii) 저TF 봉 미래 누설 없음(경계 = primary 봉 i **close**) ───────────────
def test_low_tf_no_future_leak():
    """저TF 경계 = bar i close(결정시점 패리티): (bar open, bar close] 에 닫힌 저TF 봉은 포함,
    bar close 이후 닫히는 봉(진짜 미래)은 제외. HTF 앵커는 bar open 기준 유지(별도 테스트)."""
    primary = _series("15m", 200)
    # 1m 봉을 primary 마지막 시각 이후까지 넉넉히 생성 → 경계 초과 봉이 존재하게
    ctx = {
        "1h": _series("1h", 200), "4h": _series("4h", 200), "1d": _series("1d", 200),
        "1m": _series("1m", 6000),
    }
    i = 150
    snap = _build_snapshot("BTCUSDT", "15m", primary, i, ctx)
    bar_open = primary[i].timestamp
    bar_close = bar_open + timedelta(minutes=15)
    delta = timedelta(minutes=1)

    assert len(snap.candles_1m) > 0
    # 경계 불변식: 반환된 모든 1m 봉은 open+1m ≤ bar_close (결정시점까지 닫힌 봉). 미래 봉 없음.
    assert all((c.timestamp + delta) <= bar_close for c in snap.candles_1m)
    # bar i 내부((bar_open, bar_close])에서 닫힌 저TF 봉이 실제로 포함됨(open 기준이면 누락됐을 봉)
    assert any(bar_open < (c.timestamp + delta) <= bar_close for c in snap.candles_1m)
    # 실제로 bar_close 초과 봉이 원본에 존재했음을 확인(테스트가 vacuous 아님)
    assert any(c.timestamp + delta > bar_close for c in ctx["1m"])


def test_htf_anchor_boundary_stays_bar_open():
    """HTF 앵커(1h)는 pre-existing bar-open 보수 경계 유지 — 저TF close-경계 승격의 비영향 확인."""
    primary = _series("15m", 200)
    ctx = {"1h": _series("1h", 200), "4h": _series("4h", 200), "1d": _series("1d", 200)}
    i = 150
    snap = _build_snapshot("BTCUSDT", "15m", primary, i, ctx)
    bar_open = primary[i].timestamp
    assert list(snap.candles_1h) == _closed_slice(ctx["1h"], bar_open, 60)


def test_field_bars_and_rank_sane():
    # 저TF 슬라이스 봉수가 scalp 엔진 min_bars 여유 확보(≥ 최대 44/45/40)
    assert _FIELD_BARS["candles_1m"] >= 60
    assert _FIELD_BARS["candles_3m"] >= 60
    assert _FIELD_BARS["candles_5m"] >= 60
    # rank 단조
    assert _TF_RANK["1m"] < _TF_RANK["5m"] < _TF_RANK["15m"] < _TF_RANK["1h"] < _TF_RANK["1d"]
