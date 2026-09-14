from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.error import HTTPError

import pytest

from auto_trade.storage.briefing_observations import BriefingObservationStore
from dashboard.crypto_reader import _read_briefing_observations
from scripts.macro.fetch_macro_releases import (
    _previous_month,
    build_bls_schedule_rows,
    merge_release_rows,
    reconcile_official_schedule,
)
from scripts.macro import fetch_macro_releases
from scripts.social.fetch_public_figure_posts import parse_public_feed
from scripts.social import fetch_public_figure_posts


UTC = timezone.utc


def _macro_row(**overrides):
    row = {
        "schema": "macro_release.v1",
        "event_id": "US:BLS:CPI:2026-07",
        "kind": "CPI",
        "country": "US",
        "reference_period": "2026-07",
        "scheduled_at_utc": "2026-08-12T12:30:00+00:00",
        "released_at_utc": "2026-08-12T12:30:00+00:00",
        "actual": 2.7,
        "survey_consensus": 2.8,
        "model_nowcast": 2.73,
        "previous_initial": 2.9,
        "previous_revised": 3.0,
        "unit": "% YoY",
        "importance": "HIGH",
        "actual_source": "BLS",
        "consensus_source": "FAIRECONOMY_WEEKLY_EXPORT",
        "consensus_captured_at_utc": "2026-08-12T11:55:00+00:00",
        "source_url": "https://www.bls.gov/news.release/cpi.nr0.htm",
        "quality": "OFFICIAL_ACTUAL_SUPPLEMENTAL_CONSENSUS",
        "received_at_utc": "2026-08-12T12:30:21+00:00",
    }
    row.update(overrides)
    return row


def _post_row(**overrides):
    row = {
        "schema": "public_figure_post.v1",
        "post_id": "fed:press:20260821-1",
        "person_id": "FEDERAL_RESERVE_BOARD",
        "display_name": "Federal Reserve Board",
        "account_type": "OFFICIAL_INSTITUTION",
        "verification": "DOMAIN_OWNED",
        "platform": "RSS",
        "published_at_utc": "2026-08-21T14:00:00+00:00",
        "collected_at_utc": "2026-08-21T14:04:00+00:00",
        "title": "Federal Reserve issues a policy statement",
        "excerpt": "Official policy statement.",
        "url": "https://www.federalreserve.gov/newsevents/pressreleases/test.htm",
        "mapped_symbols": [],
        "mapped_assets": ["BTC", "ETH"],
        "claim": "Policy statement published.",
        "new_information": None,
        "interpretation": None,
        "interpretation_status": "UNINTERPRETED",
    }
    row.update(overrides)
    return row


def test_store_is_observation_only_and_uses_wal(tmp_path):
    store = BriefingObservationStore(tmp_path / "briefing.sqlite3")

    assert not any("order" in name.lower() for name in store.table_names())
    assert set(store.table_names()) == {
        "briefing_source_health",
        "macro_release_snapshots",
        "public_figure_posts",
    }
    assert store.journal_mode().lower() == "wal"


def test_store_closes_sqlite_handles_after_each_operation(tmp_path):
    path = tmp_path / "closeable.sqlite3"
    store = BriefingObservationStore(path)
    assert store.table_names()
    store.capture_macro(
        {
            "schema": "macro_release.v1",
            "event_id": "close-test",
            "actual": 1.0,
            "actual_source": "FIXTURE",
            "released_at_utc": "2026-08-12T12:30:00+00:00",
            "received_at_utc": "2026-08-12T12:30:21+00:00",
        }
    )
    assert store.latest_macro()

    path.unlink()
    assert not path.exists()


def test_crypto_macro_row_matches_shared_json_contract(tmp_path):
    store = BriefingObservationStore(tmp_path / "macro_releases.sqlite3")
    store.capture_macro(
        {
            "schema": "macro_release.v1",
            "event_id": "US:BLS:CPI:2026-07",
            "actual": 2.7,
            "actual_source": "BLS",
            "released_at_utc": "2026-08-12T12:30:00+00:00",
            "received_at_utc": "2026-08-12T12:30:21+00:00",
        }
    )
    row = store.latest_macro()[0]
    assert row["schema"] == "macro_release.v1"
    assert row["actual_source"] == "BLS"


def test_macro_capture_is_append_only_idempotent_and_point_in_time(tmp_path):
    store = BriefingObservationStore(tmp_path / "macro_releases.sqlite3")
    row = _macro_row()

    assert store.capture_macro(row) is True
    assert store.capture_macro(dict(row)) is False
    assert store.latest_macro(
        as_of=datetime(2026, 8, 12, 12, 30, 20, tzinfo=UTC)
    ) == []

    rows = store.latest_macro(
        as_of=datetime(2026, 8, 12, 12, 31, tzinfo=UTC)
    )
    assert len(rows) == 1
    assert rows[0]["actual"] == 2.7
    assert rows[0]["survey_consensus"] == 2.8
    assert rows[0]["model_nowcast"] == 2.73
    assert rows[0]["surprise"] == pytest.approx(-0.1)
    assert rows[0]["revision"] == pytest.approx(0.1)


def test_macro_capture_rejects_post_release_consensus(tmp_path):
    store = BriefingObservationStore(tmp_path / "macro_releases.sqlite3")
    row = _macro_row(consensus_captured_at_utc="2026-08-12T12:31:00+00:00")

    with pytest.raises(ValueError, match="consensus.*before release"):
        store.capture_macro(row)


def test_macro_capture_rejects_future_actual_lookahead(tmp_path):
    store = BriefingObservationStore(tmp_path / "macro_releases.sqlite3")
    with pytest.raises(ValueError, match="actual cannot be received before release"):
        store.capture_macro(
            _macro_row(
                released_at_utc="2026-08-12T16:00:00+00:00",
                received_at_utc="2026-08-12T15:00:00+00:00",
            )
        )


def test_same_macro_identity_with_different_payload_cannot_overwrite(tmp_path):
    store = BriefingObservationStore(tmp_path / "macro_releases.sqlite3")
    row = _macro_row()
    store.capture_macro(row)

    with pytest.raises(ValueError, match="immutable macro snapshot conflict"):
        store.capture_macro(_macro_row(actual=9.9))


def test_public_figure_capture_preserves_verified_original_and_asset_scope(tmp_path):
    store = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3")
    post = _post_row()

    assert store.capture_public_figure(post) is True
    assert store.capture_public_figure(dict(post)) is False
    as_of = datetime(2026, 8, 21, 15, 0, tzinfo=UTC)
    assert store.latest_public_figures(as_of=as_of, mapped_asset="BTC")[0][
        "url"
    ].startswith("https://")
    assert store.latest_public_figures(as_of=as_of, mapped_asset="SOL") == []


def test_public_figure_repoll_preserves_first_seen_timestamp(tmp_path):
    store = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3")
    assert store.capture_public_figure(_post_row()) is True

    assert store.capture_public_figure(
        _post_row(collected_at_utc="2026-08-21T14:09:00+00:00")
    ) is False
    rows = store.latest_public_figures(as_of=datetime(2026, 8, 21, 15, 0, tzinfo=UTC))
    assert rows[0]["collected_at_utc"] == "2026-08-21T14:04:00+00:00"


@pytest.mark.parametrize("verification", ["DISPLAY_NAME_ONLY", "", None])
def test_public_figure_store_rejects_unverified_identity(tmp_path, verification):
    store = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3")
    with pytest.raises(ValueError, match="verified identity"):
        store.capture_public_figure(_post_row(verification=verification))


def test_public_figure_excerpt_is_bounded(tmp_path):
    store = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3")
    with pytest.raises(ValueError, match="25 words"):
        store.capture_public_figure(_post_row(excerpt=" ".join(["word"] * 26)))


def test_source_health_contains_status_not_credentials(tmp_path):
    store = BriefingObservationStore(tmp_path / "briefing.sqlite3")
    store.record_source_health(
        source="BLS",
        status="OK",
        last_attempt_at="2026-08-21T00:00:00+00:00",
        last_success_at="2026-08-21T00:00:00+00:00",
        row_count=12,
        error_code=None,
        next_retry_at=None,
    )

    health = store.source_health()[0]
    assert health["source"] == "BLS" and health["status"] == "OK"
    assert not any(
        secret in json.dumps(health).lower()
        for secret in ("api_key", "authorization", "bearer", "secret")
    )


def test_source_health_failure_preserves_last_success(tmp_path):
    store = BriefingObservationStore(tmp_path / "briefing.sqlite3")
    store.record_source_health(
        source="BLS",
        status="OK",
        last_attempt_at="2026-08-21T00:00:00+00:00",
        last_success_at="2026-08-21T00:00:00+00:00",
        row_count=12,
        error_code=None,
        next_retry_at=None,
    )
    store.record_source_health(
        source="BLS",
        status="ERROR",
        last_attempt_at="2026-08-21T00:05:00+00:00",
        last_success_at=None,
        row_count=0,
        error_code="HTTP_503",
        next_retry_at="2026-08-21T00:10:00+00:00",
    )

    health = store.source_health()[0]
    assert health["status"] == "ERROR"
    assert health["last_success_at"] == "2026-08-21T00:00:00+00:00"


def test_official_actual_merge_preserves_only_pre_release_consensus():
    release = "2026-08-12T12:30:00+00:00"
    official = [_macro_row(survey_consensus=None, consensus_captured_at_utc=None)]
    supplemental = [
        {
            "event_id": "US:BLS:CPI:2026-07",
            "survey_consensus": 2.8,
            "consensus_source": "FAIRECONOMY_WEEKLY_EXPORT",
            "consensus_captured_at_utc": "2026-08-12T11:55:00+00:00",
        }
    ]
    merged = merge_release_rows(official, supplemental, release_time=release)

    assert merged[0]["actual"] == 2.7
    assert merged[0]["survey_consensus"] == 2.8
    assert merged[0]["quality"] == "OFFICIAL_ACTUAL_SUPPLEMENTAL_CONSENSUS"

    supplemental[0]["consensus_captured_at_utc"] = "2026-08-12T12:31:00+00:00"
    rejected = merge_release_rows(official, supplemental, release_time=release)
    assert rejected[0]["survey_consensus"] is None


def test_release_reference_period_crosses_year_boundary():
    assert _previous_month(datetime(2026, 1, 9, tzinfo=UTC)) == "2025-12"


def test_bls_ics_schedule_reconciles_without_overwriting_hazard_time():
    raw = b"""BEGIN:VCALENDAR\r
BEGIN:VEVENT\r
DTSTART;TZID=America/New_York:20260812T083000\r
SUMMARY:Consumer Price Index\r
END:VEVENT\r
END:VCALENDAR\r
"""
    official = build_bls_schedule_rows(
        raw, now=datetime(2026, 8, 1, tzinfo=UTC)
    )
    local = [_macro_row(actual=None, released_at_utc=None)]

    matched = reconcile_official_schedule(local, official)[0]

    assert matched["schedule_status"] == "MATCHED"
    assert matched["scheduled_at_utc"] == "2026-08-12T12:30:00+00:00"
    assert matched["official_scheduled_at_utc"] == "2026-08-12T12:30:00+00:00"


def test_schedule_mismatch_is_visible_but_local_hazard_time_stays_authoritative():
    local = [_macro_row(actual=None, released_at_utc=None)]
    official = [
        {
            "event_id": "US:BLS:CPI:2026-07",
            "official_scheduled_at_utc": "2026-08-12T13:30:00+00:00",
            "source_url": "https://www.bls.gov/schedule/news_release/bls.ics",
        }
    ]

    mismatch = reconcile_official_schedule(local, official)[0]

    assert mismatch["schedule_status"] == "SCHEDULE_MISMATCH"
    assert mismatch["scheduled_at_utc"] == "2026-08-12T12:30:00+00:00"
    assert mismatch["official_scheduled_at_utc"] == "2026-08-12T13:30:00+00:00"


def test_post_release_actual_carries_forward_only_observed_pre_release_consensus(
    tmp_path, monkeypatch
):
    before = _macro_row(
        released_at_utc=None,
        actual=None,
        received_at_utc="2026-08-12T11:55:00+00:00",
    )
    after = _macro_row(
        survey_consensus=None,
        consensus_captured_at_utc=None,
        received_at_utc="2026-08-12T12:31:00+00:00",
    )
    batches = iter([before, after])
    monkeypatch.setattr(
        fetch_macro_releases,
        "collect_macro_releases",
        lambda **_: (
            [dict(next(batches))],
            {"BLS": {"status": "OK", "row_count": 1, "error_code": None}},
        ),
    )

    fetch_macro_releases.run_collection_cycle(
        tmp_path, now=datetime(2026, 8, 12, 11, 55, tzinfo=UTC)
    )
    fetch_macro_releases.run_collection_cycle(
        tmp_path, now=datetime(2026, 8, 12, 12, 31, tzinfo=UTC)
    )

    latest = BriefingObservationStore(tmp_path / "macro_releases.sqlite3").latest_macro(
        as_of=datetime(2026, 8, 12, 12, 32, tzinfo=UTC)
    )[0]
    assert latest["actual"] == 2.7
    assert latest["survey_consensus"] == 2.8
    assert latest["consensus_captured_at_utc"] == "2026-08-12T11:55:00+00:00"
    assert latest["quality"] == "OFFICIAL_ACTUAL_SUPPLEMENTAL_CONSENSUS"


def test_retry_after_is_converted_to_secret_free_utc_receipt():
    now = datetime(2026, 8, 21, 15, 0, tzinfo=UTC)
    error = HTTPError(
        "https://example.com/feed",
        429,
        "rate limited",
        {"Retry-After": "120"},
        None,
    )

    assert fetch_macro_releases._retry_after(error, now) == "2026-08-21T15:02:00+00:00"
    assert fetch_public_figure_posts._retry_after(error, now) == "2026-08-21T15:02:00+00:00"


def test_bls_stale_period_is_not_attached_to_a_new_release(monkeypatch):
    monkeypatch.setattr(
        fetch_macro_releases,
        "_recent_event",
        lambda kind, now: datetime(2026, 8, 12, 12, 30, tzinfo=UTC),
    )
    payload = {
        "Results": {
            "series": [
                {
                    "seriesID": "CUSR0000SA0L1E",
                    "data": [
                        {"year": "2026", "period": "M06", "value": "320.0"},
                        {"year": "2026", "period": "M05", "value": "319.0"},
                    ],
                }
            ]
        }
    }

    assert fetch_macro_releases.build_bls_release_rows(
        payload, now=datetime(2026, 8, 12, 12, 31, tzinfo=UTC)
    ) == []
    assert "CUSR0000SA0L1E" in fetch_macro_releases._BLS_SERIES
    assert "CUUR0000SA0L1E" not in fetch_macro_releases._BLS_SERIES


def test_bls_http_200_application_error_is_not_reported_ok():
    rows, health = fetch_macro_releases.collect_macro_releases(
        now=datetime(2026, 8, 21, 15, 0, tzinfo=UTC),
        fetch_json=lambda _url, _payload=None: (
            {"status": "REQUEST_FAILED", "message": ["bad request"]},
            b"{}",
        ),
        include_official_schedule=False,
        skip_sources=frozenset({"FAIRECONOMY"}),
    )

    assert rows
    assert health["BLS"]["status"] == "ERROR"
    assert health["BLS"]["error_code"] == "BLS_REQUEST_REQUEST_FAILED"


def test_empty_official_schedule_is_stale_not_ok():
    _rows, health = fetch_macro_releases.collect_macro_releases(
        now=datetime(2026, 8, 21, 15, 0, tzinfo=UTC),
        fetch_json=lambda _url, _payload=None: (
            {
                "status": "REQUEST_SUCCEEDED",
                "Results": {
                    "series": [
                        {"seriesID": series_id, "data": []}
                        for series_id in fetch_macro_releases._BLS_SERIES
                    ]
                },
            },
            b"{}",
        ),
        fetch_bytes=lambda _url: b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
        skip_sources=frozenset({"FAIRECONOMY"}),
    )

    assert health["BLS_SCHEDULE"] == {
        "status": "STALE",
        "row_count": 0,
        "error_code": "BLS_SCHEDULE_NO_RELEVANT_EVENTS",
    }
    assert health["BLS"]["status"] == "STALE"


def test_verified_rss_feed_normalizes_original_posts_and_bounds_excerpt():
    source = {
        "person_id": "FEDERAL_RESERVE_BOARD",
        "display_name": "Federal Reserve Board",
        "account_type": "OFFICIAL_INSTITUTION",
        "platform": "RSS",
        "url": "https://www.federalreserve.gov/feeds/press_all.xml",
        "verification": "DOMAIN_OWNED",
        "mapped_assets": ["BTC", "ETH"],
    }
    xml = b"""<?xml version='1.0'?>
    <rss><channel><item><guid>fed-item-1</guid><title>Policy statement</title>
    <link>https://www.federalreserve.gov/newsevents/pressreleases/test.htm</link>
    <pubDate>Fri, 21 Aug 2026 14:00:00 GMT</pubDate>
    <description>One two three four five six seven eight nine ten eleven twelve thirteen
    fourteen fifteen sixteen seventeen eighteen nineteen twenty twenty-one twenty-two
    twenty-three twenty-four twenty-five twenty-six.</description></item></channel></rss>"""

    posts = parse_public_feed(
        source,
        xml,
        collected_at=datetime(2026, 8, 21, 14, 4, tzinfo=UTC),
    )

    assert len(posts) == 1
    assert posts[0]["post_id"] == "FEDERAL_RESERVE_BOARD:RSS:fed-item-1"
    assert posts[0]["source_post_id"] == "fed-item-1"
    assert posts[0]["mapped_assets"] == ["BTC", "ETH"]
    assert len(posts[0]["excerpt"].split()) == 25
    assert posts[0]["url"].startswith("https://www.federalreserve.gov/")


def test_public_feed_source_failure_does_not_suppress_other_sources(tmp_path):
    registry = {
        "schema": "public_figure_sources.v1",
        "sources": [
            {
                "person_id": "BROKEN_SOURCE",
                "display_name": "Broken",
                "url": "https://broken.example/feed.xml",
                "verification": "DOMAIN_OWNED",
                "mapped_assets": ["BTC"],
            },
            {
                "person_id": "FEDERAL_RESERVE_BOARD",
                "display_name": "Federal Reserve Board",
                "url": "https://www.federalreserve.gov/feed.xml",
                "verification": "DOMAIN_OWNED",
                "mapped_assets": ["BTC"],
            },
        ],
    }
    registry_path = tmp_path / "sources.json"
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    valid = b"""<rss><channel><item><guid>fed-ok</guid><title>Policy update</title>
    <link>https://www.federalreserve.gov/test.htm</link>
    <pubDate>Fri, 21 Aug 2026 14:00:00 GMT</pubDate></item></channel></rss>"""

    receipt = fetch_public_figure_posts.run_collection_cycle(
        tmp_path,
        registry_path=registry_path,
        now=datetime(2026, 8, 21, 14, 4, tzinfo=UTC),
        fetch=lambda url: b"<broken" if "broken.example" in url else valid,
    )

    assert receipt["sources"]["BROKEN_SOURCE"]["status"] == "ERROR"
    assert receipt["sources"]["FEDERAL_RESERVE_BOARD"]["status"] == "OK"
    assert receipt["inserted"] == 1
    stored = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3")
    assert stored.latest_public_figures(
        as_of=datetime(2026, 8, 21, 15, tzinfo=UTC)
    )[0]["source_post_id"] == "fed-ok"


def test_public_feed_ids_are_namespaced_across_sources(tmp_path):
    registry = {
        "schema": "public_figure_sources.v1",
        "sources": [
            {
                "person_id": person,
                "display_name": person,
                "url": f"https://{person.lower()}.example/feed.xml",
                "verification": "DOMAIN_OWNED",
                "mapped_assets": ["BTC"],
            }
            for person in ("SOURCE_A", "SOURCE_B")
        ],
    }
    registry_path = tmp_path / "sources.json"
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    feed = b"""<rss><channel><item><guid>1</guid><title>Update</title>
    <link>https://example.com/post</link>
    <pubDate>Fri, 21 Aug 2026 14:00:00 GMT</pubDate></item></channel></rss>"""

    receipt = fetch_public_figure_posts.run_collection_cycle(
        tmp_path,
        registry_path=registry_path,
        now=datetime(2026, 8, 21, 14, 4, tzinfo=UTC),
        fetch=lambda _url: feed,
    )

    assert receipt["inserted"] == 2
    assert all(row["status"] == "OK" for row in receipt["sources"].values() if row.get("status") != "UNAVAILABLE_REQUIRES_X_API")
    posts = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3").latest_public_figures(
        as_of=datetime(2026, 8, 21, 15, tzinfo=UTC)
    )
    assert {row["post_id"] for row in posts} == {
        "SOURCE_A:RSS:1",
        "SOURCE_B:RSS:1",
    }


def test_public_feed_scrubs_secret_like_query_keys_before_storage():
    source = {
        "person_id": "FEDERAL_RESERVE_BOARD",
        "display_name": "Federal Reserve Board",
        "account_type": "OFFICIAL_INSTITUTION",
        "platform": "RSS",
        "url": "https://www.federalreserve.gov/feed.xml?api_key=source-secret&lang=en",
        "verification": "DOMAIN_OWNED",
        "mapped_assets": ["BTC"],
    }
    raw = b"""<rss><channel><item><guid>safe</guid><title>Update</title>
    <link>https://www.federalreserve.gov/post?token=entry-secret&amp;view=full</link>
    <pubDate>Fri, 21 Aug 2026 14:00:00 GMT</pubDate></item></channel></rss>"""

    post = parse_public_feed(
        source, raw, collected_at=datetime(2026, 8, 21, 14, 4, tzinfo=UTC)
    )[0]

    assert "secret" not in post["url"]
    assert post["url"].endswith("?view=full")


def test_rate_limited_macro_source_does_not_suppress_bls_actual(tmp_path):
    store = BriefingObservationStore(tmp_path / "macro_releases.sqlite3")
    store.record_source_health(
        source="FAIRECONOMY",
        status="RATE_LIMITED",
        last_attempt_at="2026-08-21T14:59:00+00:00",
        last_success_at=None,
        row_count=0,
        error_code="HTTP_429",
        next_retry_at="2026-08-21T16:00:00+00:00",
    )
    calls = []

    def fetch_json(url, payload=None):
        calls.append(url)
        return {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    {"seriesID": series_id, "data": []}
                    for series_id in fetch_macro_releases._BLS_SERIES
                ]
            },
        }, b"{}"

    receipt = fetch_macro_releases.run_collection_cycle(
        tmp_path,
        now=datetime(2026, 8, 21, 15, 0, tzinfo=UTC),
        fetch_json=fetch_json,
        fetch_bytes=lambda _url: b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
    )

    assert fetch_macro_releases._BLS_URL in calls
    assert fetch_macro_releases._SUPPLEMENTAL_URL not in calls
    assert "FAIRECONOMY" in receipt["skipped_sources"]


def test_public_sources_obey_independent_retry_and_cadence(tmp_path):
    registry = {
        "schema": "public_figure_sources.v1",
        "sources": [
            {
                "person_id": "OFFICIAL_RSS",
                "display_name": "Official",
                "account_type": "OFFICIAL_INSTITUTION",
                "platform": "RSS",
                "url": "https://official.example/feed.xml",
                "verification": "DOMAIN_OWNED",
                "mapped_assets": ["BTC"],
            },
            {
                "person_id": "PUBLIC_PERSON",
                "display_name": "Person",
                "account_type": "PUBLIC_FIGURE",
                "platform": "RSS",
                "url": "https://person.example/feed.xml",
                "verification": "DOMAIN_OWNED",
                "mapped_assets": ["BTC"],
            },
        ],
    }
    registry_path = tmp_path / "sources.json"
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    store = BriefingObservationStore(tmp_path / "public_figure_posts.sqlite3")
    store.record_source_health(
        source="PUBLIC_PERSON",
        status="RATE_LIMITED",
        last_attempt_at="2026-08-21T14:59:00+00:00",
        last_success_at=None,
        row_count=0,
        error_code="HTTP_429",
        next_retry_at="2026-08-21T16:00:00+00:00",
    )
    calls = []
    feed = b"""<rss><channel><item><guid>1</guid><title>Update</title>
    <link>https://official.example/post</link>
    <pubDate>Fri, 21 Aug 2026 14:00:00 GMT</pubDate></item></channel></rss>"""

    receipt = fetch_public_figure_posts.run_collection_cycle(
        tmp_path,
        registry_path=registry_path,
        now=datetime(2026, 8, 21, 15, 0, tzinfo=UTC),
        fetch=lambda url: calls.append(url) or feed,
    )

    assert calls == ["https://official.example/feed.xml"]
    assert receipt["sources"]["PUBLIC_PERSON"]["skipped"] is True
    assert receipt["sources"]["OFFICIAL_RSS"]["status"] == "OK"
    assert fetch_public_figure_posts._source_interval_seconds(
        registry["sources"][0]
    ) == 300.0
    assert fetch_public_figure_posts._source_interval_seconds(
        registry["sources"][1]
    ) == 600.0


def test_macro_failure_does_not_replace_prior_actual_with_schedule_only(
    tmp_path, monkeypatch
):
    actual = _macro_row(received_at_utc="2026-08-12T12:31:00+00:00")
    schedule_only = _macro_row(
        actual=None,
        actual_source=None,
        previous_initial=None,
        previous_revised=None,
        unit=None,
        survey_consensus=None,
        consensus_captured_at_utc=None,
        quality="SCHEDULE_ONLY",
        received_at_utc="2026-08-12T12:40:00+00:00",
    )
    batches = iter(
        [
            ([actual], {"BLS": {"status": "OK", "row_count": 1, "error_code": None}}),
            ([schedule_only], {"BLS": {"status": "ERROR", "row_count": 0, "error_code": "HTTP_503"}}),
        ]
    )
    monkeypatch.setattr(
        fetch_macro_releases, "collect_macro_releases", lambda **_kwargs: next(batches)
    )

    fetch_macro_releases.run_collection_cycle(
        tmp_path, now=datetime(2026, 8, 12, 12, 31, tzinfo=UTC)
    )
    fetch_macro_releases.run_collection_cycle(
        tmp_path, now=datetime(2026, 8, 12, 12, 40, tzinfo=UTC)
    )

    latest = BriefingObservationStore(
        tmp_path / "macro_releases.sqlite3"
    ).latest_macro(as_of=datetime(2026, 8, 12, 12, 41, tzinfo=UTC))[0]
    assert latest["actual"] == 2.7
    assert latest["actual_source"] == "BLS"
    assert latest["previous_revised"] == 3.0
    assert latest["unit"] == "% YoY"


def test_reader_projects_macro_and_people_at_one_cutoff(tmp_path, monkeypatch):
    macro_path = tmp_path / "macro_releases.sqlite3"
    people_path = tmp_path / "public_figure_posts.sqlite3"
    macro = BriefingObservationStore(macro_path)
    people = BriefingObservationStore(people_path)
    macro.capture_macro(_macro_row())
    people.capture_public_figure(_post_row())
    monkeypatch.setenv("CRYPTO_V3_MACRO_RELEASE_DB", str(macro_path))
    monkeypatch.setenv("CRYPTO_V3_PUBLIC_FIGURE_DB", str(people_path))
    cutoff = datetime(2026, 8, 21, 15, 0, tzinfo=UTC)

    projection = _read_briefing_observations(cutoff)

    assert projection["observational_only"] is True
    assert projection["as_of"] == cutoff.isoformat()
    assert projection["macro_releases"]["status"] == "OBSERVED"
    assert projection["macro_releases"]["rows"][0]["actual"] == 2.7
    assert projection["public_figures"]["status"] == "OBSERVED"
    assert projection["public_figures"]["rows"][0]["post_id"] == "fed:press:20260821-1"


def test_reader_filters_non_crypto_public_figure_scope(tmp_path, monkeypatch):
    macro_path = tmp_path / "macro_releases.sqlite3"
    people_path = tmp_path / "public_figure_posts.sqlite3"
    BriefingObservationStore(macro_path)
    people = BriefingObservationStore(people_path)
    people.capture_public_figure(_post_row(mapped_assets=["EQUITIES"]))
    monkeypatch.setenv("CRYPTO_V3_MACRO_RELEASE_DB", str(macro_path))
    monkeypatch.setenv("CRYPTO_V3_PUBLIC_FIGURE_DB", str(people_path))

    projection = _read_briefing_observations(
        datetime(2026, 8, 21, 15, 0, tzinfo=UTC)
    )

    assert projection["public_figures"]["rows"] == []


def test_reader_health_uses_last_success_and_excludes_future_receipts(
    tmp_path, monkeypatch
):
    macro_path = tmp_path / "macro_releases.sqlite3"
    people_path = tmp_path / "public_figure_posts.sqlite3"
    macro = BriefingObservationStore(macro_path)
    BriefingObservationStore(people_path)
    macro.record_source_health(
        source="BLS",
        status="OK",
        last_attempt_at="2026-08-01T00:00:00+00:00",
        last_success_at="2026-08-01T00:00:00+00:00",
        row_count=1,
        error_code=None,
        next_retry_at=None,
    )
    macro.record_source_health(
        source="BLS",
        status="ERROR",
        last_attempt_at="2026-08-21T15:00:00+00:00",
        last_success_at=None,
        row_count=0,
        error_code="HTTP_503",
        next_retry_at=None,
    )
    monkeypatch.setenv("CRYPTO_V3_MACRO_RELEASE_DB", str(macro_path))
    monkeypatch.setenv("CRYPTO_V3_PUBLIC_FIGURE_DB", str(people_path))

    current = _read_briefing_observations(
        datetime(2026, 8, 21, 15, 1, tzinfo=UTC)
    )["macro_releases"]["source_health"][0]
    historical = _read_briefing_observations(
        datetime(2026, 8, 10, 0, 0, tzinfo=UTC)
    )["macro_releases"]["source_health"]

    assert current["attempt_age_seconds"] == 60.0
    assert current["age_seconds"] > 20 * 86400
    assert current["stale"] is True
    assert historical == []


def test_calendar_month_cpi_gap_and_honest_previous():
    from datetime import datetime, timezone
    points = {"2026-07": 333.918, "2026-06": 334.0, "2025-07": 323.048, "2025-06": 322.561}
    payload = {"Results": {"series": [{"seriesID": "CUUR0000SA0", "data": [
        {"year": k[:4], "period": "M" + k[5:], "value": str(v)} for k, v in points.items()
    ]}]}}
    row = fetch_macro_releases.build_bls_release_rows(payload, now=datetime(2026, 9, 10, tzinfo=timezone.utc))[0]
    assert row["actual"] == 3.3648
    assert row["previous"] == round((334 / 322.561 - 1) * 100, 4)
    assert row["previous_initial"] is None
    assert "최초 발표치 아님" in row["previous_basis"]
    payload["Results"]["series"][0]["data"] = [r for r in payload["Results"]["series"][0]["data"] if not (r["year"] == "2025" and r["period"] == "M07")]
    row = fetch_macro_releases.build_bls_release_rows(payload, now=datetime(2026, 9, 10, tzinfo=timezone.utc))[0]
    assert row["actual"] is None
    assert row["actual_reason"]


def test_calendar_month_mom_does_not_bridge_gap():
    payload = {"Results": {"series": [{"seriesID": "CUSR0000SA0L1E", "data": [
        {"year": "2026", "period": "M07", "value": "103"},
        {"year": "2026", "period": "M05", "value": "100"},
    ]}]}}
    row = fetch_macro_releases.build_bls_release_rows(payload, now=datetime(2026, 9, 10, tzinfo=UTC))[0]
    assert row["actual"] is None


def test_macro_trend_without_consensus():
    from scripts.ops.desk_data import _macro_surface_rows
    row = _macro_surface_rows([_macro_row(previous=2.9, previous_basis="같은 vintage", survey_consensus=None)])[0]
    assert row["analysis"]["trend"] == pytest.approx(-0.2)
    assert "하락" in row["analysis"]["what_changed"]
    assert "예상치가 없어" in row["analysis"]["what_changed"]
    assert row["analysis"]["confirmation_status"] == "UNAVAILABLE_NO_REACTION_BARS"
    assert "긴축 부담" in row["analysis"]["economic_context"]
    assert "수준 자체의 하락을 뜻하지" in row["analysis"]["economic_context"]


@pytest.mark.parametrize("kind,actual,previous,expected", [
    ("CPI", 3.1, 2.9, "금리 인하 기대를 제약"),
    ("NFP", 100, 200, "경기 약화"),
    ("NFP", -100, -200, "순감소"),
    ("UNEMPLOYMENT", 4.3, 4.1, "노동시장 약화"),
    ("CPI", 0, 0, "전월과 같아"),
    ("CPI", None, 3.0, "보류"),
])
def test_macro_economic_context_preserves_ambiguity(kind, actual, previous, expected):
    from scripts.ops.desk_data import _macro_surface_rows
    row = _macro_surface_rows([_macro_row(kind=kind, actual=actual, previous=previous, survey_consensus=None)])[0]
    assert expected in row["analysis"]["economic_context"]
    assert row["analysis"]["confirmation_status"] == "UNAVAILABLE_NO_REACTION_BARS"


def test_hourly_bls_budget_and_history_daily_refresh(tmp_path, monkeypatch):
    calls = []
    def collect(**kwargs):
        calls.append(kwargs["skip_sources"])
        return [], {} if "BLS" in kwargs["skip_sources"] else {"BLS": {"status": "OK", "row_count": 1, "error_code": None}}
    history_calls = []
    def history(path, **kwargs):
        history_calls.append(path)
        return {"series": [{"points": 12}]}
    monkeypatch.setattr(fetch_macro_releases, "collect_macro_releases", collect)
    monkeypatch.setattr(fetch_macro_releases, "collect_monthly_history", history)
    now = datetime(2026, 9, 10, tzinfo=UTC)
    from datetime import timedelta
    for offset in (0, 30, 3600, 86400):
        fetch_macro_releases.run_collection_cycle(tmp_path, now=now + timedelta(seconds=offset), fetch_json=lambda *_: None, history_fetch_bytes=lambda *_: b"")
        if offset == 30:
            health = BriefingObservationStore(tmp_path / "macro_releases.sqlite3").source_health()
            assert next(r for r in health if r["source"] == "BLS")["last_attempt_at"] == now.isoformat()
    assert ["BLS" in c for c in calls] == [False, True, False, False]
    assert len(history_calls) == 2
    assert all(p.parent == tmp_path for p in history_calls)


def test_history_newer_release_vintage_preserves_reference_and_analysis():
    from scripts.ops.desk_data import macro_history_with_releases, _macro_surface_rows
    point = {"period": "2026-07", "actual": 9, "previous": 8}
    history = {"series": [{"kind": "CPI", "unit": "% YoY", "received_at_utc": "2026-09-09T00:00:00Z", "points": [point]}]}
    release = _macro_row(actual=3.3648, previous=3.5314, received_at_utc="2026-09-10T00:00:00Z", previous_initial=None, previous_revised=None)
    merged = macro_history_with_releases(history, _macro_surface_rows([release]))["series"][0]
    assert merged["points"][0]["actual"] == 3.3648
    assert merged["points"][0]["historical_vintage"]["actual"] == 9
    assert merged["latest_analysis_period"] == "2026-07"
    assert merged["latest_analysis"]["trend"] == -0.1666
    assert merged["points"][0]["actual_captured_at_utc"] == "2026-09-10T00:00:00Z"
    assert point["actual"] == 9
    release["actual_captured_at_utc"] = "2026-09-08T00:00:00Z"
    retained = macro_history_with_releases(history, [release])["series"][0]
    assert retained["points"][0]["actual"] == 9
    assert retained["latest_analysis"]["trend"] == 1
