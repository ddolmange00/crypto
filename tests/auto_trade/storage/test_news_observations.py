"""News observation sink — append-only, idempotent, lookahead-ceilinged (display-only plane)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.news_observations import SqliteNewsObservationStore

NOW = datetime(2026, 7, 22, 12, 0, tzinfo=timezone.utc)


def _store(tmp_path) -> SqliteNewsObservationStore:
    return SqliteNewsObservationStore(
        tmp_path / "news_observations.sqlite3", wall_clock=lambda: NOW
    )


def _record(store, *, article_id="a1", headline="h1", observed=NOW, published=None, **kw):
    return store.record(
        observed_at=observed,
        published_at=published or (observed - timedelta(minutes=5)),
        article_id=article_id,
        headline=headline,
        source=kw.get("source", "CoinDesk"),
        url=kw.get("url", "https://example/1"),
        summary=kw.get("summary", ""),
    )


def test_record_then_read_back(tmp_path) -> None:
    store = _store(tmp_path)
    assert _record(store) is True

    rows = store.recent(NOW)
    assert len(rows) == 1
    assert rows[0].headline == "h1" and rows[0].source == "CoinDesk"


def test_record_is_idempotent_on_article_id(tmp_path) -> None:
    """THE RE-POLL LOCK: every cycle returns the same recent articles, so a duplicate must be a
    no-op — otherwise the panel would fill with repeats and the table would grow without bound."""
    store = _store(tmp_path)
    assert _record(store, article_id="dup") is True
    assert _record(store, article_id="dup") is False
    assert _record(store, article_id="dup", observed=NOW + timedelta(minutes=30)) is False

    assert len(store.recent(NOW + timedelta(hours=1))) == 1


def test_recent_is_ceilinged_by_as_of(tmp_path) -> None:
    """Lookahead guard (macro-plane parity): a replay never sees a headline recorded after it."""
    store = _store(tmp_path)
    _record(store, article_id="past", observed=NOW - timedelta(hours=1))
    _record(store, article_id="future", observed=NOW + timedelta(hours=1))

    ids = [r.article_id for r in store.recent(NOW)]
    assert ids == ["past"]


def test_recent_orders_by_publisher_time_not_record_time(tmp_path) -> None:
    """"최신 뉴스" means the VENDOR's publish time — recording order is an artifact of polling."""
    store = _store(tmp_path)
    _record(store, article_id="older", observed=NOW, published=NOW - timedelta(hours=3))
    _record(store, article_id="newer", observed=NOW, published=NOW - timedelta(minutes=1))

    assert [r.article_id for r in store.recent(NOW)] == ["newer", "older"]


def test_recent_honours_limit(tmp_path) -> None:
    store = _store(tmp_path)
    for index in range(5):
        _record(store, article_id=f"a{index}", published=NOW - timedelta(minutes=index))
    assert len(store.recent(NOW, limit=3)) == 3


@pytest.mark.parametrize("bad", ["", "   "])
def test_record_rejects_empty_identity(tmp_path, bad) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        _record(store, article_id=bad)
    with pytest.raises(ValueError):
        _record(store, headline=bad)


def test_record_requires_timezone_aware_timestamps(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="must be timezone-aware"):
        store.record(
            observed_at=datetime(2026, 7, 22, 12, 0),  # naive
            published_at=NOW,
            article_id="naive",
            headline="h",
            source="S",
            url="https://x",
        )
