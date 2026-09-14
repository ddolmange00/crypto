"""로컬 캔들 이력 저장소 — REST 한 번의 ``limit`` 로는 못 담는 수천 봉을 디스크가 갖는다.

대표님 지시(2026-09-13): *"봉 수집 수백개, 수천개 해야한다."* 시간지평 정책
(:mod:`auto_trade.market_data.horizons`)이 요구하는 L 지평은 15m 3주 = 2,016봉 · 1m 2일 =
2,880봉이고 보관 목표(:data:`~auto_trade.market_data.horizons.CANDLE_RETENTION`)는 그보다 길다.
Binance ``/fapi/v1/klines`` 의 한 요청 상한은 1,500봉이므로 **틱마다 전량을 다시 받는 길은
없다**(받을 수 있어도 6TF × 심볼마다 weight 5 를 매 틱 태운다). 그래서:

* 봉은 **한 번만** 받아서 이 sqlite 에 쌓고,
* 틱마다는 **마지막 저장 봉 이후 + 최근 2봉 revision 재조회**만 REST 로 부르며,
* 보관 목표까지의 과거는 **예산제 백필 lane** 이 페이지 단위로 천천히 메우고,
* 엔진(``observe/capture``)과 데스크 차트가 **같은 저장소**에서 창을 읽는다
  (A1-13: 엔진이 본 봉과 화면이 그린 봉의 cutoff/revision 이 같아진다).

동기화 규율은 R3 리서치 §5 그대로다 — **종결봉만** 저장 · ``open_time`` upsert ·
최근 봉 revision 재조회 · ``Δopen_time ≠ tf`` 이면 **gap 을 기록**(합성 플랫봉으로 채우지
않는다). 저장소는 구멍을 *말하고*, 소비자(실제 timestamp 축 회귀)가 구멍을 견딘다.

PIT 계약 — 읽기는 ``available_at_us <= as_of`` 만 낸다. ``available_at`` 은 **그 payload 가
transport 로 도착한 순간**(거래소 응답 수신 시각)이고, 봉의 값이 실제로 바뀌어 revision 이
올라가면 그 순간으로 갱신된다. 그래서 과거 ``as_of`` 로 읽으면 "그때는 아직 이 값을 몰랐다"가
정직하게 재현되고, 미래 revision 이 과거 결정에 새지 않는다(no-lookahead).

**가시성 seal 을 두지 않은 이유**(``infra/observation_snapshots`` 와의 의도적 차이):
저 평면의 ``visible_at`` 은 *로컬 commit* 이 지식이 되는 순간을 재는 지식시계 fence 이고,
그 fence 가 regression 을 만나면 쓰기가 **실패**한다. 여기는 그래도 되는 평면이 아니다 —
이 저장소가 한 틱이라도 창을 못 내면 그 TF 는 관측 부재가 되어 전 무기가 기권한다. 그리고
캔들의 PIT 좌표는 애초에 로컬 commit 이 아니라 **거래소 응답 수신 시각**이라, 지식시계를
좌표로 쓰면 오히려 거짓이 된다. 대신 동기화 상태의 ``last_received_at_us`` 를 **되돌아가지
못하게**(monotonic) 막아 같은 부류의 시계 역행을 값으로 흡수한다 — 실패가 아니라 보존으로.

주문·계정·서명 경로 없음: 입력은 전부 공개 GET 산출물(:class:`CandleBar`)이다.
"""

from __future__ import annotations

import hashlib
import logging
import math
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple

from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.market_data.horizons import (
    CANDLE_RETENTION,
    HURST_RETURNS,
    PER_BAR_CONVENTIONS,
    POLICY_TIMEFRAMES,
    ROLE_LONG,
    TREND_ANGLE,
    bars_in,
)
from auto_trade.market_data.models import (
    CandleBar,
    Timeframe,
    candle_cadence_errors,
    timeframe_seconds,
)

logger = logging.getLogger(__name__)

#: 같은 subordinate-plane 규율(observation_snapshots): 틱의 임계 경로가 아니므로 접속 타임아웃은
#: 짧게 두고 경합에서는 빨리 실패한다 — 단 여기서는 실패가 "그 TF 창 부재"라서 조용하지 않다.
_CONNECT_TIMEOUT_SECONDS = 2.0

#: 증분 동기화 한 번의 REST ``limit`` 상한. 와이어 상한(1,500)과 같은 값이고, 이 위로는
#: 한 요청으로 못 받으므로 그 구간은 **관측되지 않은 gap** 으로 기록된다(합성 금지).
SYNC_MAX_LIMIT = 1500

#: 매 동기화마다 다시 받는 최근 종결봉 수 — 거래소가 마지막 1~2봉을 정정(revision)하는 사례를
#: 잡기 위한 재조회 폭(R3 §5-4). 2 미만으로 내리면 정정이 영구히 저장소에 남지 않는다.
REVISION_REFETCH_BARS = 2

#: 백필 한 요청이 덮는 봉 수. ``binance_rest._KLINES_RANGE_PAGE_LIMIT`` 과 같은 값으로 두어
#: ``klines_range`` 한 호출 = 한 페이지 = 한 요청이 되게 한다(요청 수를 추정이 아니라 **계수**
#: 하려는 것이 목적 — 5페이지 fail-closed 상한에도 절대 닿지 않는다).
BACKFILL_PAGE_BARS = 1000

#: 창 SELECT 의 열 목록. PIT 필터 SQL 경로(:func:`read_candle_window` — 데스크가 ``mode=ro``
#: 로 쓴다)와 store 의 누적 캐시 경로가 **같은 열**을 읽어야 두 경로의 :class:`CandleWindow`
#: 가 같은 값을 낸다. 한 곳에 적어 두 경로가 갈라지지 못하게 한다.
_WINDOW_COLUMNS = (
    "open_time_ms, close_time_ms, open, high, low, close, volume, "
    "quote_volume, trade_count, taker_buy_volume, taker_buy_quote_volume, "
    "available_at_us, revision"
)

#: in-process 창 캐시가 동시에 들고 있는 (symbol, tf) 항목 수 상한 — CORE_SYMBOLS(5) ×
#: POLICY_TIMEFRAMES(6) = 30 위의 여유. 넘치면 LRU 로 가장 오래된 항목을 버린다.
WINDOW_CACHE_MAX_ENTRIES = 64

#: 캐시 항목이 요청 봉 수 위로 더 들고 있는 여유 줄 수. 갓 저장돼 아직 ``as_of`` 로는 안
#: 보이는(PIT) 최신 줄이 몇 개 섞여도 요청 수만큼의 *보이는* 줄이 캐시 안에 남게 한다.
WINDOW_CACHE_HEADROOM_BARS = 8

_US = 1_000_000


@dataclass(frozen=True)
class CandleHistoryConfig:
    """보관·프루닝 다이얼. 보관 목표 자체는 정책(:data:`CANDLE_RETENTION`)이 소유한다."""

    #: 프루닝 여유 — 보관 목표를 지난 봉을 **즉시** 지우면 그 TF 의 L 지평이 그 순간 끊긴다.
    #: 그래서 목표 + 그 TF 의 빗각 L 지평만큼 더 살려 둔다(정책에서 파생, 리터럴 아님).
    prune_margin_horizon_role: str = ROLE_LONG
    prune_min_interval_sec: float = 3600.0

    def __post_init__(self) -> None:
        value = self.prune_min_interval_sec
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError("prune_min_interval_sec must be a finite positive duration")


@dataclass(frozen=True)
class BackfillBudget:
    """백필 한 호출이 쓸 수 있는 자원 — 예산은 호출자가 아니라 **이 객체**가 소유한다.

    가중치 산술(2026-09-13 기준 Binance USD-M 공개 한도 = 분당 2,400 weight,
    ``klines`` limit 501~1000 = weight 5):

    * 보관 목표 전량 = 심볼당 1m 2,880 + 3m 2,400 + 5m 2,880 + 15m 2,880 + 1h 2,160 +
      4h 2,190 + 1d 1,095 = **16,485봉** → 1,000봉/요청이면 **20요청**(TF 별 올림).
    * 5심볼이면 **100요청 ≈ 500 weight** — 한 번 채우면 끝나는 일회성 비용이고,
      아래 예산이면 ``ceil(100 / max_requests_per_call)`` 번의 lane tick 에 나눠 실린다.
    * 정상 운영 중 lane 부하 = ``max_requests_per_call`` × weight 5 / lane 주기.
      기본값(4요청 / 15초 주기) = 분당 80 weight = 한도의 3.3%.

    ``min_request_interval_seconds`` 는 한 호출 **안에서** 요청을 벌리는 최소 간격이다
    (버스트가 다른 레인의 GET 과 같은 초에 몰리지 않게). lane 은 백그라운드 executor 에서
    돌므로 이 대기는 어떤 틱 예산도 잡아먹지 않는다.
    """

    max_requests_per_call: int = 4
    min_request_interval_seconds: float = 0.25
    page_bars: int = BACKFILL_PAGE_BARS

    def __post_init__(self) -> None:
        if isinstance(self.max_requests_per_call, bool) or not isinstance(
            self.max_requests_per_call, int
        ) or self.max_requests_per_call < 1:
            raise ValueError("max_requests_per_call must be a positive integer")
        if isinstance(self.page_bars, bool) or not isinstance(self.page_bars, int) \
                or not 1 <= self.page_bars <= BACKFILL_PAGE_BARS:
            raise ValueError(
                f"page_bars must be an integer in [1, {BACKFILL_PAGE_BARS}]"
            )
        interval = self.min_request_interval_seconds
        if (
            isinstance(interval, bool)
            or not isinstance(interval, (int, float))
            or not math.isfinite(interval)
            or interval < 0.0
        ):
            raise ValueError("min_request_interval_seconds must be a finite non-negative duration")


@dataclass(frozen=True)
class CandleWindow:
    """PIT 창 하나 — 봉, 그 창이 관측 가능했던 시각, 그리고 **모자라면 그 사유**.

    ``received_at`` 은 이 (symbol, tf) 의 **마지막 성공 동기화 수신 시각**이다. 서빙된 모든
    봉은 자기 수신 시점에 이미 닫혀 있었고 그 수신 시각은 이 값보다 앞서므로
    ``close_time <= received_at`` 불변식이 유지된다(리페인트 승격 불가). *봉의* 수신 시각이
    아니라 *창의* 수신 시각인 이유: ``observe/models.candle_admission_bound`` 가 이 값으로
    창의 **노후**를 재기 때문이다 — 봉 자신의 수신 시각을 쓰면 피드가 죽어도 기준이 같이
    멈춰 ``required_candles_stale`` 이 영원히 발화하지 않는다(안전 가드 무력화).

    ``reason`` 은 요청(``requested_bars``)보다 적게 서빙됐을 때만 채워진다 — 부족을 조용히
    넘기지 않는다.
    """

    symbol: str
    timeframe: Timeframe
    bars: Tuple[CandleBar, ...]
    received_at: Optional[datetime]
    revision_digest: str
    requested_bars: int
    reason: Optional[str] = None


@dataclass(frozen=True)
class SyncReport:
    """증분 동기화 한 번의 결과(요청 수 포함 — 예산 회계의 1차 출처)."""

    symbol: str
    timeframe: Timeframe
    new_bars: int
    revised_bars: int
    rejected_bars: int
    gaps_recorded: int
    requests: int
    requested_limit: int
    received_at: datetime


@dataclass(frozen=True)
class BackfillReport:
    """백필 한 호출의 결과 — 얼마나 내려갔고, 몇 요청을 썼고, 끝났는지."""

    symbol: str
    timeframe: Timeframe
    stored_bars: int
    revised_bars: int
    gaps_recorded: int
    requests: int
    complete: bool
    floor_open_ms: Optional[int]
    target_floor_open_ms: int
    reason: Optional[str] = None


@dataclass(frozen=True)
class SyncState:
    """(symbol, tf) 동기화 커서. 재시작이 이 값을 이어받아 처음부터 다시 받지 않는다."""

    last_closed_open_ms: Optional[int] = None
    backfill_floor_open_ms: Optional[int] = None
    backfill_complete: bool = False
    last_received_at_us: Optional[int] = None


class ClosedBarSource(Protocol):
    """이 저장소가 쓰는 공개 GET 생산자 표면(주문/계정/서명 없음)."""

    def klines_with_received_time(
        self, symbol: str, timeframe: Timeframe, limit: int
    ) -> Tuple[Tuple[CandleBar, ...], datetime]:
        ...

    def klines_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_open_time: datetime,
        end_open_time_exclusive: datetime,
    ) -> Tuple[CandleBar, ...]:
        ...


class CandleHistoryPort(Protocol):
    """``observe/capture`` 가 보는 좁은 표면 — 동기화 한 번, 창 읽기 한 번."""

    def sync(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        source: ClosedBarSource,
        bars: int,
        now: Optional[datetime] = None,
    ) -> SyncReport:
        ...

    def window(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        bars: int,
        as_of: datetime,
    ) -> CandleWindow:
        ...


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


def _to_us(value: datetime, name: str) -> int:
    return int(round(_aware(value, name).timestamp() * _US))


def _from_us(value: int) -> datetime:
    return datetime.fromtimestamp(value / _US, tz=timezone.utc)


def _to_ms(value: datetime, name: str) -> int:
    return int(round(_aware(value, name).timestamp() * 1000.0))


def _from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)


def _normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not normalized:
        raise ValueError("symbol must be non-empty")
    return normalized


def _bar_payload(bar: CandleBar) -> tuple:
    """revision 판정에 쓰는 값 튜플 — 이 튜플이 달라지면 거래소가 그 봉을 정정한 것이다."""
    return (
        _to_ms(bar.close_time, "close_time"),
        float(bar.open),
        float(bar.high),
        float(bar.low),
        float(bar.close),
        float(bar.volume),
        None if bar.quote_volume is None else float(bar.quote_volume),
        None if bar.trade_count is None else int(bar.trade_count),
        None if bar.taker_buy_volume is None else float(bar.taker_buy_volume),
        None if bar.taker_buy_quote_volume is None else float(bar.taker_buy_quote_volume),
    )


def _row_to_bar(row: sqlite3.Row) -> CandleBar:
    return CandleBar(
        open_time=_from_ms(int(row["open_time_ms"])),
        close_time=_from_ms(int(row["close_time_ms"])),
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=float(row["close"]),
        volume=float(row["volume"]),
        quote_volume=None if row["quote_volume"] is None else float(row["quote_volume"]),
        trade_count=None if row["trade_count"] is None else int(row["trade_count"]),
        taker_buy_volume=(
            None if row["taker_buy_volume"] is None else float(row["taker_buy_volume"])
        ),
        taker_buy_quote_volume=(
            None
            if row["taker_buy_quote_volume"] is None
            else float(row["taker_buy_quote_volume"])
        ),
    )


@dataclass(frozen=True, slots=True)
class _StoredBar:
    """저장된 한 줄 = 봉 값 + 그 줄의 PIT 좌표(가시 시각·revision).

    창 의미(``available_at_us`` 필터·revision digest)가 봉 값과 **함께** 다녀야 캐시가
    봉만 들고 있다가 PIT 를 잃어버리는 일이 없다. 캐시가 수만 줄을 상주시키므로
    ``slots`` 로 줄당 dict 를 없앤다(실측 36.6 → 34.8 MB / 55,950 줄).
    """

    open_time_ms: int
    available_at_us: int
    revision: int
    bar: CandleBar


def _stored_bars(rows: Iterable[sqlite3.Row]) -> List[_StoredBar]:
    return [
        _StoredBar(
            open_time_ms=int(row["open_time_ms"]),
            available_at_us=int(row["available_at_us"]),
            revision=int(row["revision"]),
            bar=_row_to_bar(row),
        )
        for row in rows
    ]


def _validate_window_bars(bars: int) -> None:
    if isinstance(bars, bool) or not isinstance(bars, int) or bars < 1:
        raise ValueError("window bars must be a positive integer")


def _history_table_present(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candle_history_v1'"
        ).fetchone()
        is not None
    )


def _read_sync_received_us(
    connection: sqlite3.Connection, symbol: str, timeframe: Timeframe
) -> Optional[int]:
    """그 (symbol, tf) 의 마지막 성공 동기화 수신 시각(us) — 없으면 ``None``."""
    if (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candle_sync_state_v1'"
        ).fetchone()
        is None
    ):
        return None
    row = connection.execute(
        "SELECT last_received_at_us FROM candle_sync_state_v1 WHERE symbol=? AND tf=?",
        (symbol, timeframe.value),
    ).fetchone()
    if row is None or row["last_received_at_us"] is None:
        return None
    return int(row["last_received_at_us"])


def _read_visible_tail(
    connection: sqlite3.Connection,
    symbol: str,
    timeframe: Timeframe,
    *,
    bars: int,
    cutoff_us: int,
) -> List[_StoredBar]:
    """``cutoff`` 에 보이던 마지막 ``bars`` 줄(open 오름차순) — PIT 필터를 SQL 이 건다."""
    rows = connection.execute(
        f"""
        SELECT {_WINDOW_COLUMNS}
        FROM candle_history_v1
        WHERE symbol=? AND tf=? AND available_at_us<=?
        ORDER BY open_time_ms DESC LIMIT ?
        """,
        (symbol, timeframe.value, cutoff_us, bars),
    ).fetchall()
    return _stored_bars(reversed(rows))


def _read_series_tail(
    connection: sqlite3.Connection,
    symbol: str,
    timeframe: Timeframe,
    *,
    limit: int,
    after_open_ms: Optional[int] = None,
) -> List[_StoredBar]:
    """누적 캐시용 **원본** 줄(open 오름차순) — PIT 필터를 여기서 걸지 않는다.

    가시성은 줄마다 ``available_at_us`` 로 들고 다니다가 *서빙 시점*에 메모리에서 건다.
    그래야 같은 캐시가 서로 다른 ``as_of`` (과거 재생 포함)에도 정직하게 답한다.
    ``after_open_ms`` 를 주면 그 봉 **뒤의 꼬리만** 읽는다 = 새로 닫힌 봉만 이어붙인다
    (PK ``(symbol, tf, open_time_ms)`` 범위 seek — 읽는 행이 새 봉 수와 같다).
    """
    if after_open_ms is None:
        rows = connection.execute(
            f"""
            SELECT {_WINDOW_COLUMNS}
            FROM candle_history_v1
            WHERE symbol=? AND tf=?
            ORDER BY open_time_ms DESC LIMIT ?
            """,
            (symbol, timeframe.value, limit),
        ).fetchall()
        return _stored_bars(reversed(rows))
    rows = connection.execute(
        f"""
        SELECT {_WINDOW_COLUMNS}
        FROM candle_history_v1
        WHERE symbol=? AND tf=? AND open_time_ms>?
        ORDER BY open_time_ms ASC LIMIT ?
        """,
        (symbol, timeframe.value, after_open_ms, limit),
    ).fetchall()
    return _stored_bars(rows)


def _compose_window(
    *,
    symbol: str,
    timeframe: Timeframe,
    served: Sequence[_StoredBar],
    last_received_us: Optional[int],
    cutoff_us: int,
    bars: int,
) -> CandleWindow:
    """서빙할 줄들로 :class:`CandleWindow` 를 만든다 — **창 의미의 유일한 소유자**.

    digest · ``received_at`` 규칙 · 부족 사유가 여기서만 정해지므로, PIT 필터 SQL 경로
    (:func:`read_candle_window` — 데스크)와 store 의 누적 캐시 경로가 같은 줄 집합에 대해
    **바이트 같은** 창을 낸다. 두 경로가 각자 조립하면 화면과 엔진의 창 정의가 조용히
    갈라진다(A1-13 이 없애려는 바로 그 이원화).
    """
    digest = hashlib.sha256(
        ";".join(f"{row.open_time_ms}:{row.revision}" for row in served).encode("utf-8")
    ).hexdigest()[:16]
    received_at: Optional[datetime] = None
    if last_received_us is not None and last_received_us <= cutoff_us:
        received_at = _from_us(last_received_us)
    elif served:
        received_at = _from_us(max(row.available_at_us for row in served))
    reason = (
        None
        if len(served) >= bars
        else f"insufficient_history:{timeframe.value}:{bars}/{len(served)}"
    )
    return CandleWindow(
        symbol=symbol, timeframe=timeframe, bars=tuple(row.bar for row in served),
        received_at=received_at, revision_digest=digest, requested_bars=bars, reason=reason,
    )


def _absent_window(symbol: str, timeframe: Timeframe, bars: int) -> CandleWindow:
    """스키마가 아직 없는 파일 — 빈 창 + **사유**(빈 화면으로 위장하지 않는다)."""
    return CandleWindow(
        symbol=symbol, timeframe=timeframe, bars=(), received_at=None,
        revision_digest=hashlib.sha256(b"").hexdigest()[:16], requested_bars=bars,
        reason=f"candle_history_absent:{timeframe.value}",
    )


def read_candle_window(
    connection: sqlite3.Connection,
    *,
    symbol: str,
    timeframe: Timeframe,
    bars: int,
    as_of: datetime,
) -> CandleWindow:
    """이미 열린 (읽기 전용이어도 되는) 연결에서 PIT 창을 읽는다 — 필터 SQL 경로.

    :meth:`SqliteCandleHistoryStore.window` 와 데스크(``mode=ro`` 로 같은 파일을 여는 별
    프로세스)가 **같은 조립기**(:func:`_compose_window`)를 쓴다. 두 곳이 각자 창을 조립하면
    그 순간 화면과 엔진이 다른 창 정의를 갖게 되고(A1-13 이 없애려는 바로 그 이원화)
    커서/PIT 규칙이 조용히 갈라진다. 이 함수는 매 호출 SQL 로 전량을 필터해 읽는 경로이고
    (별 프로세스·별 연결이라 캐시가 없다), store 쪽은 같은 조립기 위에 in-process 누적
    캐시를 얹는다(:meth:`SqliteCandleHistoryStore.window`).

    스키마가 아직 없으면(봇이 한 번도 안 돈 새 파일) 빈 창 + 사유를 돌려준다 — 예외로 화면을
    지우지 않되, 비어 있음을 **정상인 척하지도** 않는다.
    """
    normalized = _normalize_symbol(symbol)
    _validate_window_bars(bars)
    cutoff_us = _to_us(as_of, "as_of")
    connection.row_factory = sqlite3.Row
    if not _history_table_present(connection):
        return _absent_window(normalized, timeframe, bars)
    served = _read_visible_tail(
        connection, normalized, timeframe, bars=bars, cutoff_us=cutoff_us
    )
    return _compose_window(
        symbol=normalized,
        timeframe=timeframe,
        served=served,
        last_received_us=_read_sync_received_us(connection, normalized, timeframe),
        cutoff_us=cutoff_us,
        bars=bars,
    )


def retention_seconds(timeframe: Timeframe) -> int:
    """그 TF 의 보관 목표(초) — 정책 표에서만 온다(리터럴 복제 금지)."""
    return CANDLE_RETENTION[timeframe]


def max_warmup_bars() -> int:
    """P 계급(봉단위 관례) 전체가 수렴하는 데 필요한 **최장** warm-up 봉 수.

    정책 등록부에서 파생한다(리터럴 금지) — 2026-09-13 현재 최댓값은 EMA stack 50 × 3 = 150봉
    (RSI/ATR/ADX 14 × 10 = 140, 슈퍼트렌드 10 × 10 = 100, 볼린저 20 × 3 = 60).
    """
    return max(convention.warmup_bars for convention in PER_BAR_CONVENTIONS.values())


def backfill_target_bars(timeframe: Timeframe) -> int:
    """백필이 실제로 내려가야 하는 봉 수 — **보관 목표만으로는 모자란다**(astra A4 검수).

    산술(전부 정책 파생, 리터럴 0):

    * ``bars_in(CANDLE_RETENTION[tf], tf)`` = 지평 L 을 덮는 길이. 그런데 그 L 창의 **첫 봉에서**
      지표(ATR/EMA/RSI…)가 이미 수렴해 있어야 하므로, L 창 **앞쪽에** warm-up 봉이 더 있어야 한다.
      1m 은 retention 2,880 = L 2,880 이라 warm-up 몫이 **0** 이었고(즉 L 창의 앞부분에서 ATR 이
      아직 안 데워진 채 회귀가 돌았다), 3m 은 2,400 vs 필요 2,550 으로 150봉 모자랐다.
    * ``+ max_warmup_bars()`` 가 그 몫이다(현재 150봉).
    * ``max(..., HURST_RETURNS[1] + 1)`` — 레짐 축의 Hurst 는 1,024 **수익률** = 1,025 종결봉을
      병렬로 요구한다(``observe/conditions`` 의 고정 창). 2026-09-13 표에서는 어느 TF 도 이 항에
      걸리지 않지만(최솟값 1d = 1,095 + 150 = 1,245 > 1,025), 보관 표가 짧아지면 이 항이 바닥이
      된다 — 그 요구를 산술에 남겨 두는 것이 "병렬 요구가 있다"는 사실의 유일한 기록이다.

    ``observe/horizons.py`` 의 표는 **건드리지 않는다**(정책 SSOT). 여유는 소비자인 이 저장소가 더한다.
    """
    return max(
        bars_in(retention_seconds(timeframe), timeframe) + max_warmup_bars(),
        HURST_RETURNS[1] + 1,
    )


def backfill_target_seconds(timeframe: Timeframe) -> int:
    """:func:`backfill_target_bars` 를 초로 — 백필 바닥 좌표 계산의 입력."""
    return backfill_target_bars(timeframe) * timeframe_seconds(timeframe)


def prune_horizon_seconds(timeframe: Timeframe, *, role: str = ROLE_LONG) -> int:
    """프루닝 여유(초) = 그 TF 빗각 지평의 ``role`` 창. 정책 파생."""
    for spec in TREND_ANGLE[timeframe]:
        if spec.role == role:
            return spec.seconds
    raise KeyError(f"trend-angle horizon role not declared: {role}")


@dataclass
class _WindowCacheEntry:
    """한 (symbol, tf) 의 **누적 봉** 캐시 — 과거 봉은 변하지 않는다는 전제 위에 선다.

    ``rows`` 는 PIT 필터 **전**의 원본 줄이라 같은 항목이 서로 다른 ``as_of`` 에도 정직하게
    답한다. ``complete`` 는 "이 (symbol, tf) 의 저장 줄을 **전부** 들고 있다"는 뜻이고,
    그때만 "보이는 줄이 요청보다 적다"를 캐시만으로 확정할 수 있다(아니면 더 오래된 보이는
    줄이 ``capacity`` 밖에 있을 수 있으므로 전량 재읽기로 내려간다).
    """

    rows: List[_StoredBar]
    capacity: int
    complete: bool
    last_received_us: Optional[int] = None
    pending_tail: bool = False

    @property
    def tail_open_ms(self) -> Optional[int]:
        return self.rows[-1].open_time_ms if self.rows else None

    def served(self, *, cutoff_us: int, bars: int) -> Optional[List[_StoredBar]]:
        """``cutoff`` 에 보이던 마지막 ``bars`` 줄 — 캐시만으로 확정 못 하면 ``None``."""
        visible = [row for row in self.rows if row.available_at_us <= cutoff_us]
        if len(visible) >= bars:
            return visible[-bars:]
        return visible if self.complete else None


class SqliteCandleHistoryStore:
    """WAL sqlite 캔들 이력 — 증분 동기화 · 예산제 백필 · PIT 창 읽기 · 보관 프루닝.

    **창 읽기는 in-process 누적 캐시를 거친다**(I2, 2026-09-14). 스캔 틱마다 5심볼 × 6TF 의
    수천 봉을 디스크에서 전량 다시 읽던 경로가 병목이었다(75~520 MB/s · 데스크 응답 30~88초 ·
    매 틱 ``deadline_skipped``). 과거 종결봉은 변하지 않으므로 (symbol, tf) 마다 봉을 메모리에
    누적해 두고, 틱마다는 **새로 닫힌 봉의 꼬리만** 읽어 이어붙인다. 캐시를 **폐기**하는
    사건은 전제가 깨지는 셋뿐이다 — 정정(revision) · 과거 INSERT(백필) · 프루닝. TTL 은 두지
    않는다(시간은 무효화 근거가 아니다 — 쓰기가 근거다).

    캐시는 **이 인스턴스의 쓰기만** 본다. 같은 파일에 다른 *쓰는* 인스턴스가 붙으면 그 쓰기는
    보이지 않는다. 운영 배선이 그 계약을 지킨다: 봇 프로세스는 store 를 하나만 만들어
    (``app/bootstrap``) 스캔·백필 러너가 공유하고, 데스크는 별 프로세스에서 ``mode=ro`` 로
    :func:`read_candle_window` (캐시 없는 필터 SQL 경로)를 쓴다.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        knowledge_clock: Optional[Callable[[], datetime]] = None,
        config: Optional[CandleHistoryConfig] = None,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
    ) -> None:
        self._path = str(path)
        self._config = config or CandleHistoryConfig()
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._connect_timeout = float(connect_timeout)
        self._prune_lock = threading.Lock()
        self._last_prune_monotonic: Optional[float] = None
        # 창 캐시 — 키 = (정규화 symbol, tf value). LRU(OrderedDict) 로 상한을 지킨다.
        # 락 순서는 언제나 cache → sqlite 이다: 쓰기 경로는 커밋하고 **연결을 반납한 뒤에만**
        # 캐시를 만진다(:meth:`_apply_cache_events`). WAL 이라 읽기가 쓰기를 기다리지 않으므로
        # 이 한 방향만 지키면 교착이 없다.
        self._cache_lock = threading.Lock()
        self._window_cache: "OrderedDict[Tuple[str, str], _WindowCacheEntry]" = OrderedDict()
        self._pool = SqliteConnectionPool(
            self._path, timeout=self._connect_timeout, name="candle_history"
        )
        try:
            self._initialize()
        except BaseException:
            self.close()
            raise

    # -- lifecycle -----------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """이 저장소가 연 pooled 핸들을 닫는다(teardown; 반복 호출 안전)."""
        with self._cache_lock:
            self._window_cache.clear()
        self._pool.close()

    # -- window cache --------------------------------------------------------

    def _apply_cache_events(
        self,
        symbol: str,
        timeframe: Timeframe,
        events: Sequence[Tuple[str, int]],
        *,
        received_us: Optional[int] = None,
    ) -> None:
        """커밋된 쓰기를 창 캐시에 반영한다 — **커밋 뒤 · 연결 반납 뒤에만** 부른다.

        새로 닫힌 봉(캐시 꼬리보다 뒤의 INSERT)은 항목을 살려 둔 채 *꼬리 재읽기* 표시만
        남기고, 정정(revision)과 과거 INSERT(백필)는 항목을 **폐기**한다 — "과거 봉은 변하지
        않는다"가 깨지는 경우가 정확히 그 둘이다(프루닝은 :meth:`prune` 이 전량 폐기).
        """
        key = (symbol, timeframe.value)
        with self._cache_lock:
            entry = self._window_cache.get(key)
            if entry is None:
                return
            if received_us is not None:
                entry.last_received_us = (
                    received_us
                    if entry.last_received_us is None
                    else max(entry.last_received_us, received_us)
                )
            for kind, open_ms in events:
                tail = entry.tail_open_ms
                if kind == "insert" and tail is not None and open_ms > tail:
                    entry.pending_tail = True
                    continue
                self._window_cache.pop(key, None)
                return

    def _drop_cache(self) -> None:
        """전량 폐기 — 프루닝처럼 어느 (symbol, tf) 의 과거가 바뀌었는지 모를 때만."""
        with self._cache_lock:
            self._window_cache.clear()

    def _install_cache_entry(
        self, key: Tuple[str, str], entry: _WindowCacheEntry
    ) -> None:
        """캐시 락을 **이미 쥔 채** 부른다 — LRU 상한을 지키며 항목을 넣는다."""
        self._window_cache[key] = entry
        self._window_cache.move_to_end(key)
        while len(self._window_cache) > WINDOW_CACHE_MAX_ENTRIES:
            self._window_cache.popitem(last=False)

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS candle_history_v1 (
                    symbol TEXT NOT NULL,
                    tf TEXT NOT NULL,
                    open_time_ms INTEGER NOT NULL,
                    close_time_ms INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    quote_volume REAL,
                    trade_count INTEGER,
                    taker_buy_volume REAL,
                    taker_buy_quote_volume REAL,
                    received_at_us INTEGER NOT NULL,
                    available_at_us INTEGER NOT NULL,
                    revision INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    PRIMARY KEY (symbol, tf, open_time_ms)
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_candle_history_close
                ON candle_history_v1(symbol, tf, close_time_ms)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS candle_gaps_v1 (
                    symbol TEXT NOT NULL,
                    tf TEXT NOT NULL,
                    gap_start_open_ms INTEGER NOT NULL,
                    gap_end_open_ms INTEGER NOT NULL,
                    bars_missing INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    detected_at_us INTEGER NOT NULL,
                    PRIMARY KEY (symbol, tf, gap_start_open_ms, gap_end_open_ms)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS candle_sync_state_v1 (
                    symbol TEXT NOT NULL,
                    tf TEXT NOT NULL,
                    last_closed_open_ms INTEGER,
                    backfill_floor_open_ms INTEGER,
                    backfill_complete INTEGER NOT NULL DEFAULT 0,
                    last_received_at_us INTEGER,
                    updated_at_us INTEGER NOT NULL,
                    PRIMARY KEY (symbol, tf)
                )
                """
            )
            connection.commit()

    # -- state ---------------------------------------------------------------

    def sync_state(self, symbol: str, timeframe: Timeframe) -> SyncState:
        """(symbol, tf) 동기화 커서 — 없으면 전부 비어 있는 상태."""
        with self._connect() as connection:
            return self._read_state(connection, _normalize_symbol(symbol), timeframe)

    @staticmethod
    def _read_state(
        connection: sqlite3.Connection, symbol: str, timeframe: Timeframe
    ) -> SyncState:
        row = connection.execute(
            """
            SELECT last_closed_open_ms, backfill_floor_open_ms, backfill_complete,
                   last_received_at_us
            FROM candle_sync_state_v1 WHERE symbol=? AND tf=?
            """,
            (symbol, timeframe.value),
        ).fetchone()
        if row is None:
            return SyncState()
        return SyncState(
            last_closed_open_ms=(
                None if row["last_closed_open_ms"] is None else int(row["last_closed_open_ms"])
            ),
            backfill_floor_open_ms=(
                None
                if row["backfill_floor_open_ms"] is None
                else int(row["backfill_floor_open_ms"])
            ),
            backfill_complete=bool(row["backfill_complete"]),
            last_received_at_us=(
                None if row["last_received_at_us"] is None else int(row["last_received_at_us"])
            ),
        )

    def _write_state(
        self,
        connection: sqlite3.Connection,
        symbol: str,
        timeframe: Timeframe,
        state: SyncState,
    ) -> None:
        connection.execute(
            """
            INSERT INTO candle_sync_state_v1
                (symbol, tf, last_closed_open_ms, backfill_floor_open_ms,
                 backfill_complete, last_received_at_us, updated_at_us)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, tf) DO UPDATE SET
                last_closed_open_ms=excluded.last_closed_open_ms,
                backfill_floor_open_ms=excluded.backfill_floor_open_ms,
                backfill_complete=excluded.backfill_complete,
                last_received_at_us=excluded.last_received_at_us,
                updated_at_us=excluded.updated_at_us
            """,
            (
                symbol,
                timeframe.value,
                state.last_closed_open_ms,
                state.backfill_floor_open_ms,
                1 if state.backfill_complete else 0,
                state.last_received_at_us,
                _to_us(self._knowledge_clock(), "knowledge_clock"),
            ),
        )

    # -- write ---------------------------------------------------------------

    def _store_bars(
        self,
        connection: sqlite3.Connection,
        symbol: str,
        timeframe: Timeframe,
        bars: Sequence[CandleBar],
        *,
        received_at: datetime,
        source_label: str,
        cache_events: Optional[List[Tuple[str, int]]] = None,
    ) -> Tuple[int, int]:
        """종결봉을 ``open_time`` 키로 upsert — (신규, 정정) 수를 돌려준다.

        payload 가 그대로면 **아무 것도 쓰지 않는다**: ``received_at``/``available_at`` 을
        건드리면 매 틱 재조회가 그 봉의 PIT 좌표를 앞으로 밀어 과거 ``as_of`` 읽기가
        흔들린다. 값이 실제로 바뀐 봉만 ``revision+1`` 과 함께 새 좌표를 받는다.

        ``cache_events`` 를 주면 실제로 쓴 줄만 ``("insert"|"revise", open_ms)`` 로 적는다 —
        아무 것도 안 쓴 재조회는 아무 사건도 남기지 않아 창 캐시가 그대로 산다. 이 메서드는
        트랜잭션 안이라 캐시를 **직접 만지지 않는다**(롤백이면 사건도 버려진다).
        """
        received_us = _to_us(received_at, "received_at")
        new_bars = 0
        revised = 0
        for bar in bars:
            open_ms = _to_ms(bar.open_time, "open_time")
            payload = _bar_payload(bar)
            row = connection.execute(
                """
                SELECT close_time_ms, open, high, low, close, volume, quote_volume,
                       trade_count, taker_buy_volume, taker_buy_quote_volume, revision
                FROM candle_history_v1 WHERE symbol=? AND tf=? AND open_time_ms=?
                """,
                (symbol, timeframe.value, open_ms),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO candle_history_v1 (
                        symbol, tf, open_time_ms, close_time_ms, open, high, low, close,
                        volume, quote_volume, trade_count, taker_buy_volume,
                        taker_buy_quote_volume, received_at_us, available_at_us, revision, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (symbol, timeframe.value, open_ms, *payload, received_us, received_us,
                     source_label),
                )
                new_bars += 1
                if cache_events is not None:
                    cache_events.append(("insert", open_ms))
                continue
            stored = (
                int(row["close_time_ms"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["volume"]),
                None if row["quote_volume"] is None else float(row["quote_volume"]),
                None if row["trade_count"] is None else int(row["trade_count"]),
                None if row["taker_buy_volume"] is None else float(row["taker_buy_volume"]),
                (
                    None
                    if row["taker_buy_quote_volume"] is None
                    else float(row["taker_buy_quote_volume"])
                ),
            )
            if stored == payload:
                continue
            connection.execute(
                """
                UPDATE candle_history_v1 SET
                    close_time_ms=?, open=?, high=?, low=?, close=?, volume=?, quote_volume=?,
                    trade_count=?, taker_buy_volume=?, taker_buy_quote_volume=?,
                    received_at_us=?, available_at_us=?, revision=revision+1, source=?
                WHERE symbol=? AND tf=? AND open_time_ms=?
                """,
                (*payload, received_us, received_us, source_label, symbol, timeframe.value,
                 open_ms),
            )
            revised += 1
            if cache_events is not None:
                cache_events.append(("revise", open_ms))
        return new_bars, revised

    def _record_gap(
        self,
        connection: sqlite3.Connection,
        symbol: str,
        timeframe: Timeframe,
        *,
        start_open_ms: int,
        end_open_ms: int,
        tf_ms: int,
        kind: str,
    ) -> int:
        """``[start, end)`` 의 빠진 봉을 기록한다 — **채우지 않는다**(R3 §5-6).

        ``kind`` = ``"venue"``(응답 안에서 봉이 비었다 = 거래소에 그 봉이 없다) 또는
        ``"unobserved"``(우리 요청 창이 그 구간을 아예 덮지 못했다). 둘은 다른 사실이므로
        같은 열에 섞지 않는다.
        """
        missing = (end_open_ms - start_open_ms) // tf_ms
        if missing <= 0:
            return 0
        connection.execute(
            """
            INSERT INTO candle_gaps_v1
                (symbol, tf, gap_start_open_ms, gap_end_open_ms, bars_missing, kind, detected_at_us)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, tf, gap_start_open_ms, gap_end_open_ms) DO NOTHING
            """,
            (
                symbol,
                timeframe.value,
                start_open_ms,
                end_open_ms,
                missing,
                kind,
                _to_us(self._knowledge_clock(), "knowledge_clock"),
            ),
        )
        return 1

    def gaps(self, symbol: str, timeframe: Timeframe) -> Tuple[Mapping[str, int | str], ...]:
        """기록된 gap 전량(오름차순) — 관측 증거이지 결정 입력이 아니다."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT gap_start_open_ms, gap_end_open_ms, bars_missing, kind
                FROM candle_gaps_v1 WHERE symbol=? AND tf=? ORDER BY gap_start_open_ms
                """,
                (_normalize_symbol(symbol), timeframe.value),
            ).fetchall()
        return tuple(
            {
                "gap_start_open_ms": int(row["gap_start_open_ms"]),
                "gap_end_open_ms": int(row["gap_end_open_ms"]),
                "bars_missing": int(row["bars_missing"]),
                "kind": str(row["kind"]),
            }
            for row in rows
        )

    # -- sync ----------------------------------------------------------------

    def sync(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        source: ClosedBarSource,
        bars: int,
        now: Optional[datetime] = None,
    ) -> SyncReport:
        """증분 동기화 — 마지막 저장 봉 이후 + 최근 ``REVISION_REFETCH_BARS`` 봉만 받는다.

        ``bars`` 는 **콜드 스타트**(저장된 봉이 없을 때) 한정의 창 길이다. 한 번 채워진
        뒤로는 요청 ``limit`` 이 "마지막 저장 이후 경과 봉 + 재조회 폭"으로 줄어든다 —
        1분 캐이던스 스캔이면 보통 ``limit=3``(weight 1)이고, 창이 2,880봉이어도 매 틱
        2,880봉을 다시 받지 않는다.

        실패는 **올린다**(반환하지 않는다): 호출자에게 "이 TF 는 이번 프레임에 없다"가 되어야
        하고, 오래된 저장 창이 신선한 척 서빙되면 안 된다.
        """
        normalized = _normalize_symbol(symbol)
        tf_seconds = timeframe_seconds(timeframe)
        tf_ms = tf_seconds * 1000
        if isinstance(bars, bool) or not isinstance(bars, int) or bars < 1:
            raise ValueError("sync bars must be a positive integer")
        wall_now = _aware(now or self._knowledge_clock(), "now")

        with self._connect() as connection:
            state = self._read_state(connection, normalized, timeframe)

        if state.last_closed_open_ms is None:
            limit = max(REVISION_REFETCH_BARS, min(SYNC_MAX_LIMIT, bars))
        else:
            elapsed_ms = max(0, _to_ms(wall_now, "now") - state.last_closed_open_ms)
            # 마지막 저장 봉 이후 열린 봉 수(형성 중인 봉 포함) + 정정 재조회 폭.
            opened_since = elapsed_ms // tf_ms
            limit = max(
                REVISION_REFETCH_BARS,
                min(SYNC_MAX_LIMIT, opened_since + REVISION_REFETCH_BARS),
            )

        series, received_at = source.klines_with_received_time(symbol, timeframe, limit)
        _aware(received_at, "received_at")
        closed, rejected = _closed_and_valid(series, timeframe, received_at)

        cache_events: List[Tuple[str, int]] = []
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            state = self._read_state(connection, normalized, timeframe)
            gaps = 0
            repair_floor: Optional[int] = None
            if closed:
                first_open_ms = _to_ms(closed[0].open_time, "open_time")
                if (
                    state.last_closed_open_ms is not None
                    and first_open_ms > state.last_closed_open_ms + tf_ms
                ):
                    # 우리 요청 창이 덮지 못한 구간 — 관측되지 않은 gap. 백필 커서를 이 지점으로
                    # 되돌려 lane 이 과거로 걸어 내려가며 메우게 한다(합성 아님, 재취득).
                    gaps += self._record_gap(
                        connection, normalized, timeframe,
                        start_open_ms=state.last_closed_open_ms + tf_ms,
                        end_open_ms=first_open_ms, tf_ms=tf_ms, kind="unobserved",
                    )
                    repair_floor = first_open_ms
                for left, right in zip(closed, closed[1:]):
                    left_open = _to_ms(left.open_time, "open_time")
                    right_open = _to_ms(right.open_time, "open_time")
                    if right_open != left_open + tf_ms:
                        gaps += self._record_gap(
                            connection, normalized, timeframe,
                            start_open_ms=left_open + tf_ms, end_open_ms=right_open,
                            tf_ms=tf_ms, kind="venue",
                        )
            new_bars, revised = self._store_bars(
                connection, normalized, timeframe, closed,
                received_at=received_at, source_label="rest_klines",
                cache_events=cache_events,
            )
            received_us = _to_us(received_at, "received_at")
            last_open = state.last_closed_open_ms
            if closed:
                newest = _to_ms(closed[-1].open_time, "open_time")
                last_open = newest if last_open is None else max(last_open, newest)
            floor = state.backfill_floor_open_ms
            if closed:
                oldest = _to_ms(closed[0].open_time, "open_time")
                floor = oldest if floor is None else min(floor, oldest)
            complete = state.backfill_complete
            if repair_floor is not None:
                floor = repair_floor
                complete = False
            # 시계 역행 흡수: 수신 시각은 되돌아가지 않는다(실패가 아니라 보존).
            stored_received_us = (
                received_us
                if state.last_received_at_us is None
                else max(state.last_received_at_us, received_us)
            )
            self._write_state(
                connection, normalized, timeframe,
                SyncState(
                    last_closed_open_ms=last_open,
                    backfill_floor_open_ms=floor,
                    backfill_complete=complete,
                    last_received_at_us=stored_received_us,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

        # 커밋 뒤 · 연결 반납 뒤에만 캐시를 만진다(락 순서 cache → sqlite 유지).
        self._apply_cache_events(
            normalized, timeframe, cache_events, received_us=stored_received_us
        )

        return SyncReport(
            symbol=normalized, timeframe=timeframe, new_bars=new_bars, revised_bars=revised,
            rejected_bars=rejected, gaps_recorded=gaps, requests=1, requested_limit=limit,
            received_at=received_at,
        )

    # -- backfill ------------------------------------------------------------

    def backfill(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        source: ClosedBarSource,
        now: datetime,
        budget: BackfillBudget,
        requests_allowed: Optional[int] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> BackfillReport:
        """보관 목표까지 과거로 **예산만큼** 내려간다 — 다음 호출이 이어받는다.

        커서(``backfill_floor_open_ms``)에서 한 페이지씩 뒤로 ``klines_range`` 를 부른다.
        한 호출 = 한 페이지 = 한 요청이라 요청 수를 **계수**할 수 있고
        (``klines_range`` 자체의 5페이지 fail-closed 상한에는 닿지 않는다), 예산이 떨어지면
        커서를 남기고 돌아온다.

        거래소가 그 구간에 봉을 하나도 주지 않으면(상장 이전) ``complete`` 로 닫는다 —
        없는 과거를 계속 두드리지 않는다.
        """
        normalized = _normalize_symbol(symbol)
        tf_seconds = timeframe_seconds(timeframe)
        tf_ms = tf_seconds * 1000
        allowed = budget.max_requests_per_call if requests_allowed is None \
            else min(budget.max_requests_per_call, int(requests_allowed))
        # 보관 목표 + warm-up (+ Hurst 바닥) — :func:`backfill_target_seconds` 가 산술 SSOT.
        target_floor_open_ms = _align_down_ms(
            _to_ms(_aware(now, "now"), "now") - backfill_target_seconds(timeframe) * 1000, tf_ms
        )

        with self._connect() as connection:
            state = self._read_state(connection, normalized, timeframe)
        floor = state.backfill_floor_open_ms
        if floor is None:
            return BackfillReport(
                symbol=normalized, timeframe=timeframe, stored_bars=0, revised_bars=0,
                gaps_recorded=0, requests=0, complete=False, floor_open_ms=None,
                target_floor_open_ms=target_floor_open_ms, reason="awaiting_first_sync",
            )
        if state.backfill_complete:
            # 완료는 **커서가 아니라 상태**다. 보관 목표(now - retention)는 시간이 가면 앞으로
            # 밀리므로 ``floor <= target`` 으로 판정하면, 거래소 이력이 목표보다 짧은 심볼
            # (상장 직후)이 매 lane tick 마다 빈 구간을 한 번씩 두드린다 — 영구 낭비.
            return BackfillReport(
                symbol=normalized, timeframe=timeframe, stored_bars=0, revised_bars=0,
                gaps_recorded=0, requests=0, complete=True, floor_open_ms=floor,
                target_floor_open_ms=target_floor_open_ms, reason=None,
            )
        if allowed < 1:
            return BackfillReport(
                symbol=normalized, timeframe=timeframe, stored_bars=0, revised_bars=0,
                gaps_recorded=0, requests=0, complete=False, floor_open_ms=floor,
                target_floor_open_ms=target_floor_open_ms, reason="budget_exhausted",
            )

        stored_total = 0
        revised_total = 0
        gaps_total = 0
        requests = 0
        complete = floor <= target_floor_open_ms
        reason: Optional[str] = None
        page_ms = budget.page_bars * tf_ms
        while requests < allowed and not complete:
            if requests and budget.min_request_interval_seconds > 0.0:
                sleep(budget.min_request_interval_seconds)
            start_ms = max(target_floor_open_ms, floor - page_ms)
            if start_ms >= floor:
                complete = True
                break
            page = source.klines_range(
                symbol, timeframe, _from_ms(start_ms), _from_ms(floor)
            )
            requests += 1
            received_at = self._knowledge_clock()
            page = tuple(
                bar for bar in page if _to_ms(bar.open_time, "open_time") < floor
            )
            if not page:
                # 거래소가 이 구간에 봉을 갖고 있지 않다 = 상장 이전. 더 내려갈 과거가 없다.
                complete = True
                reason = "venue_history_exhausted"
                floor = start_ms
                break
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                for left, right in zip(page, page[1:]):
                    left_open = _to_ms(left.open_time, "open_time")
                    right_open = _to_ms(right.open_time, "open_time")
                    if right_open != left_open + tf_ms:
                        gaps_total += self._record_gap(
                            connection, normalized, timeframe,
                            start_open_ms=left_open + tf_ms, end_open_ms=right_open,
                            tf_ms=tf_ms, kind="venue",
                        )
                page_events: List[Tuple[str, int]] = []
                stored, revised = self._store_bars(
                    connection, normalized, timeframe, page,
                    received_at=received_at, source_label="rest_range",
                    cache_events=page_events,
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            finally:
                connection.close()
            # 백필은 캐시 꼬리보다 **과거**를 쓴다 — 항목은 폐기된다(전제가 깨지는 경우).
            self._apply_cache_events(normalized, timeframe, page_events)
            stored_total += stored
            revised_total += revised
            floor = start_ms
            complete = floor <= target_floor_open_ms

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            state = self._read_state(connection, normalized, timeframe)
            self._write_state(
                connection, normalized, timeframe,
                SyncState(
                    last_closed_open_ms=state.last_closed_open_ms,
                    backfill_floor_open_ms=floor,
                    backfill_complete=complete,
                    last_received_at_us=state.last_received_at_us,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

        if reason is None and not complete:
            reason = "budget_exhausted"
        return BackfillReport(
            symbol=normalized, timeframe=timeframe, stored_bars=stored_total,
            revised_bars=revised_total, gaps_recorded=gaps_total, requests=requests,
            complete=complete, floor_open_ms=floor,
            target_floor_open_ms=target_floor_open_ms, reason=reason,
        )

    # -- read ----------------------------------------------------------------

    def window(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        bars: int,
        as_of: datetime,
    ) -> CandleWindow:
        """``as_of`` 시점에 알 수 있던 마지막 ``bars`` 개 종결봉(open 오름차순).

        보유량이 요구보다 적으면 **보유량만** 내고 ``reason`` 에 부족을 적는다 — 더 짧은
        창으로 몰래 대체하지 않는다(그 대체가 "1분봉 14개로 그린 빗각"이다).

        읽기는 in-process 누적 캐시를 거친다(I2): 과거 종결봉은 변하지 않으므로 두 번째
        호출부터는 **새로 닫힌 봉의 꼬리만** 읽고(새 봉이 없으면 SQL 0회), PIT 필터
        (``available_at_us <= as_of``)는 메모리에서 건다 — 계약·반환값은 필터 SQL 경로
        (:func:`read_candle_window`)와 같은 조립기가 만들므로 바뀌지 않는다.
        """
        normalized = _normalize_symbol(symbol)
        _validate_window_bars(bars)
        cutoff_us = _to_us(as_of, "as_of")
        key = (normalized, timeframe.value)
        with self._cache_lock:
            entry = self._window_cache.get(key)
            if entry is not None and entry.capacity < bars:
                # 더 긴 창을 요구받았다 — 이 항목의 과거로는 답할 수 없다.
                self._window_cache.pop(key, None)
                entry = None
            if entry is not None and entry.pending_tail:
                entry = self._merge_cache_tail(key, timeframe, entry)
                if entry is None:
                    # 이어붙이기가 이득이 아니다 — 낡은 항목을 버리고 전량으로 다시 세운다.
                    self._window_cache.pop(key, None)
            if entry is not None:
                served = entry.served(cutoff_us=cutoff_us, bars=bars)
                if served is not None:
                    self._window_cache.move_to_end(key)
                    return _compose_window(
                        symbol=normalized, timeframe=timeframe, served=served,
                        last_received_us=entry.last_received_us,
                        cutoff_us=cutoff_us, bars=bars,
                    )
                # 아직 안 보이는(PIT) 최신 줄이 여유분보다 많다 — 전량 재읽기로 확정한다.
                self._window_cache.pop(key, None)
            return self._window_uncached(
                key, normalized, timeframe, bars=bars, cutoff_us=cutoff_us
            )

    def _merge_cache_tail(
        self, key: Tuple[str, str], timeframe: Timeframe, entry: _WindowCacheEntry
    ) -> Optional[_WindowCacheEntry]:
        """새로 닫힌 봉만 읽어 캐시에 이어붙인다 — 캐시 락을 쥔 채 부른다.

        읽는 행 수 = **새 봉 수**다(PK 범위 seek). 꼬리가 창만큼 길면 이어붙이기가 전량
        읽기보다 이득이 없으므로 ``None`` 을 돌려 호출자가 전량 재읽기로 내려가게 한다.
        """
        after = entry.tail_open_ms
        if after is None:
            return None
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            tail = _read_series_tail(
                connection, key[0], timeframe, limit=entry.capacity, after_open_ms=after
            )
        if len(tail) >= entry.capacity:
            return None
        entry.rows = entry.rows + tail
        if len(entry.rows) > entry.capacity:
            entry.rows = entry.rows[-entry.capacity :]
            entry.complete = False
        entry.pending_tail = False
        return entry

    def _window_uncached(
        self,
        key: Tuple[str, str],
        symbol: str,
        timeframe: Timeframe,
        *,
        bars: int,
        cutoff_us: int,
    ) -> CandleWindow:
        """전량 재읽기 — 캐시 락을 쥔 채 부른다(첫 호출·정정·백필·프루닝 뒤에만)."""
        capacity = bars + WINDOW_CACHE_HEADROOM_BARS
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            if not _history_table_present(connection):
                return _absent_window(symbol, timeframe, bars)
            rows = _read_series_tail(connection, symbol, timeframe, limit=capacity)
            last_received_us = _read_sync_received_us(connection, symbol, timeframe)
            entry = _WindowCacheEntry(
                rows=rows,
                capacity=capacity,
                complete=len(rows) < capacity,
                last_received_us=last_received_us,
            )
            served = entry.served(cutoff_us=cutoff_us, bars=bars)
            if served is None:
                # 여유분(WINDOW_CACHE_HEADROOM_BARS)보다 많은 최신 줄이 이 ``as_of`` 로는
                # 아직 안 보인다 = 캐시로 확정 불가. 이번 호출은 필터 SQL 로 정확히 답하고
                # 항목은 넣지 않는다(다음 호출이 다시 시도한다).
                served = _read_visible_tail(
                    connection, symbol, timeframe, bars=bars, cutoff_us=cutoff_us
                )
            else:
                self._install_cache_entry(key, entry)
        return _compose_window(
            symbol=symbol, timeframe=timeframe, served=served,
            last_received_us=last_received_us, cutoff_us=cutoff_us, bars=bars,
        )

    def window_seconds(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        seconds: int,
        as_of: datetime,
    ) -> CandleWindow:
        """시간(초)으로 선언한 창 — 봉 수 환산은 정책(:func:`horizons.bars_in`)이 소유한다."""
        return self.window(symbol, timeframe, bars=bars_in(seconds, timeframe), as_of=as_of)

    def stored_bars(self, symbol: str, timeframe: Timeframe) -> int:
        """저장된 종결봉 수(계측·보고용)."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM candle_history_v1 WHERE symbol=? AND tf=?",
                (_normalize_symbol(symbol), timeframe.value),
            ).fetchone()
        return int(row["n"])

    # -- retention -----------------------------------------------------------

    def prune(self, now: datetime) -> int:
        """보관 목표 + 지평 여유보다 오래된 봉을 지운다(gap/sync_state 는 보존)."""
        now_ms = _to_ms(_aware(now, "now"), "now")
        deleted = 0
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            for timeframe in POLICY_TIMEFRAMES:
                margin = prune_horizon_seconds(
                    timeframe, role=self._config.prune_margin_horizon_role
                )
                # 프루닝 바닥은 **백필 목표보다 반드시 아래**여야 한다 — 아니면 lane 이 방금 받아온
                # warm-up 구간을 prune 이 즉시 지우고 다음 tick 이 다시 받는 무한 왕복이 된다.
                # (``max`` 가 그 불변식이고, 테스트가 전 TF 에서 그것을 잠근다.)
                keep_seconds = max(
                    retention_seconds(timeframe) + margin,
                    backfill_target_seconds(timeframe),
                )
                cutoff_ms = now_ms - keep_seconds * 1000
                cursor = connection.execute(
                    "DELETE FROM candle_history_v1 WHERE tf=? AND close_time_ms<=?",
                    (timeframe.value, cutoff_ms),
                )
                deleted += cursor.rowcount if cursor.rowcount > 0 else 0
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        if deleted:
            # 어느 (symbol, tf) 의 과거가 잘렸는지 DELETE 는 말해 주지 않는다 — 전량 폐기.
            self._drop_cache()
        return deleted

    def maybe_prune(
        self, now: datetime, *, now_monotonic: float, min_interval_seconds: Optional[float] = None
    ) -> bool:
        """레이트리밋 :meth:`prune` — observation_snapshots 와 동일 패턴."""
        interval = (
            self._config.prune_min_interval_sec
            if min_interval_seconds is None
            else float(min_interval_seconds)
        )
        with self._prune_lock:
            last = self._last_prune_monotonic
            if last is not None and (now_monotonic - last) < interval:
                return False
            self._last_prune_monotonic = now_monotonic
        self.prune(now)
        return True


def _align_down_ms(value_ms: int, tf_ms: int) -> int:
    """봉 경계로 내림 — 백필 구간 경계가 항상 실제 open_time 위에 서게 한다."""
    return (value_ms // tf_ms) * tf_ms


def _closed_and_valid(
    series: Iterable[CandleBar], timeframe: Timeframe, received_at: datetime
) -> Tuple[Tuple[CandleBar, ...], int]:
    """수신 시점에 이미 닫혀 있었고 캐이던스가 맞는 봉만 통과 — 나머지는 거부하고 센다.

    ``close_time <= received_at`` 이 종결 판정의 전부다(형성 중인 마지막 봉은 여기서
    떨어진다 = 리페인트가 저장소에 절대 들어오지 않는다).

    **±1ms 경계가 load-bearing 이다.** 와이어의 ``closeTime`` 은 **포함(inclusive)** 이고
    :class:`CandleBar.close_time` 은 거기에 1ms 를 더한 **배타(exclusive)** 경계다
    (``klines_to_candles``). 그래서 데스크 파서의 ``close_ms <= fetched_ms``(포함 좌표)와 여기의
    ``close_time <= received_at``(배타 좌표)는 **같은 순간을 가리킨다** — 두 좌표계를 섞어
    ``close_time < received_at`` 으로 쓰면 경계에 정확히 닿은 봉(방금 닫힌 봉)을 매번 한 틱씩
    늦게 받아들이고, ``close_time - 1ms <= received_at`` 으로 쓰면 아직 형성 중인 봉을 종결로
    승격시킨다. 전자는 지연, 후자는 **리페인트**다. 테스트가 ±1ms 양쪽을 잠근다.

    캐이던스 위반(길이·정렬)은
    ``observe/models.candle_cadence_errors`` 의 판정을 그대로 쓴다 — 두 번째 방언을
    만들지 않는다. 단 ``gapped`` 는 **위반이 아니라 사실**이므로 여기서 거부하지 않는다
    (기록은 :meth:`SqliteCandleHistoryStore._record_gap` 소관).
    """
    kept: List[CandleBar] = []
    rejected = 0
    for bar in series:
        if bar.close_time > received_at:
            continue  # 형성 중 — 거부가 아니라 아직 아닌 것이므로 세지 않는다.
        errors = tuple(e for e in candle_cadence_errors((bar,), timeframe) if e != "gapped")
        if errors:
            rejected += 1
            logger.warning(
                "candle rejected symbol_tf=%s open=%s errors=%s",
                timeframe.value, bar.open_time.isoformat(), ",".join(errors),
            )
            continue
        kept.append(bar)
    return tuple(kept), rejected


class CandleBackfillRunner:
    """예산제 백필 lane — 스캔/워치/매니지 틱 **밖에서** (symbol, tf) 를 라운드로빈한다.

    한 ``run_once`` 는 예산(:class:`BackfillBudget`)만큼의 요청만 쓰고 커서를 남긴다.
    어떤 틱 예산(스캔 40s · 워치 4s · 매니지 4s)도 침범하지 않는 이유는 구조다 — 이 러너는
    그 틱들 어디에서도 호출되지 않고 자기 cadence loop 의 백그라운드 executor 에서만 돈다.
    """

    def __init__(
        self,
        *,
        store: SqliteCandleHistoryStore,
        source: ClosedBarSource,
        symbols: Sequence[str],
        timeframes: Sequence[Timeframe] = POLICY_TIMEFRAMES,
        budget: Optional[BackfillBudget] = None,
        clock: Optional[Callable[[], datetime]] = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not symbols:
            raise ValueError("candle backfill requires at least one symbol")
        self._store = store
        self._source = source
        self._budget = budget or BackfillBudget()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sleep = sleep
        self._monotonic = monotonic
        self._pairs: Tuple[Tuple[str, Timeframe], ...] = tuple(
            (_normalize_symbol(symbol), timeframe)
            for symbol in symbols
            for timeframe in timeframes
        )
        self._cursor = 0

    @property
    def pairs(self) -> Tuple[Tuple[str, Timeframe], ...]:
        return self._pairs

    def run_once(self, now: Optional[datetime] = None) -> Tuple[BackfillReport, ...]:
        """예산 한 몫을 쓴다 — 아직 목표에 못 닿은 첫 (symbol, tf) 부터.

        실패는 **격리**한다: 한 쌍의 REST 실패가 lane 을 죽이면 나머지 쌍이 영원히 밀린다.
        사유는 로그로 남기고 다음 쌍으로 넘어간다(조용한 폴백이 아니라 기록된 건너뜀).
        """
        wall_now = _aware(now or self._clock(), "now")
        remaining = self._budget.max_requests_per_call
        reports: List[BackfillReport] = []
        for _ in range(len(self._pairs)):
            if remaining < 1:
                break
            symbol, timeframe = self._pairs[self._cursor % len(self._pairs)]
            self._cursor = (self._cursor + 1) % len(self._pairs)
            try:
                report = self._store.backfill(
                    symbol, timeframe, source=self._source, now=wall_now,
                    budget=self._budget, requests_allowed=remaining, sleep=self._sleep,
                )
            except Exception:  # noqa: BLE001 — 한 쌍의 실패가 lane 전체를 멈추지 않는다
                logger.warning(
                    "candle backfill failed symbol=%s tf=%s", symbol, timeframe.value,
                    exc_info=True,
                )
                continue
            if report.requests:
                reports.append(report)
                remaining -= report.requests
        self._store.maybe_prune(wall_now, now_monotonic=self._monotonic())
        return tuple(reports)


def retention_bar_target(timeframe: Timeframe) -> int:
    """보관 목표를 봉 수로 — 계측·보고용(정책 초 ÷ TF 초, 반올림 없음)."""
    return bars_in(retention_seconds(timeframe), timeframe)


def backfill_request_estimate(
    symbols: Sequence[str],
    timeframes: Sequence[Timeframe] = POLICY_TIMEFRAMES,
    *,
    page_bars: int = BACKFILL_PAGE_BARS,
) -> int:
    """보관 목표 전량을 채우는 데 드는 ``klines_range`` 요청 수(정책 산술, 일회성)."""
    per_symbol = sum(
        -(-backfill_target_bars(timeframe) // page_bars) for timeframe in timeframes
    )
    return per_symbol * len(symbols)


__all__ = [
    "BACKFILL_PAGE_BARS",
    "BackfillBudget",
    "BackfillReport",
    "CandleBackfillRunner",
    "CandleHistoryConfig",
    "CandleHistoryPort",
    "CandleWindow",
    "ClosedBarSource",
    "REVISION_REFETCH_BARS",
    "SYNC_MAX_LIMIT",
    "SqliteCandleHistoryStore",
    "SyncReport",
    "SyncState",
    "backfill_request_estimate",
    "backfill_target_bars",
    "backfill_target_seconds",
    "max_warmup_bars",
    "prune_horizon_seconds",
    "read_candle_window",
    "retention_bar_target",
    "retention_seconds",
]
