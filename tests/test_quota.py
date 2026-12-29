"""Tests for quota tracking (Google granular quota buckets)."""

from datetime import date
from unittest.mock import patch

import pytest

from youtube_mcp.utils.quota import QuotaExhaustedError, QuotaTracker


def test_initial_state():
    tracker = QuotaTracker(daily_limit=10_000)
    assert tracker.used == 0
    assert tracker.remaining == 10_000
    buckets = tracker.status()["buckets"]
    assert buckets["video_insert"] == {
        "used": 0, "remaining": 100, "limit": 100, "unit": "calls/day"}
    assert buckets["search"] == {
        "used": 0, "remaining": 100, "limit": 100, "unit": "calls/day"}
    assert buckets["other"] == {
        "used": 0, "remaining": 10_000, "limit": 10_000, "unit": "units/day"}


def test_consume_list():
    tracker = QuotaTracker()
    tracker.consume("list")
    assert tracker.used == 1


def test_search_uses_own_bucket_not_shared_pool():
    tracker = QuotaTracker()
    tracker.consume("search")
    assert tracker.used == 0  # shared 10,000-unit pool untouched
    assert tracker.status()["buckets"]["search"]["used"] == 1


def test_consume_multiple():
    tracker = QuotaTracker()
    tracker.consume("list")
    tracker.consume("search")
    tracker.consume("list", count=3)
    assert tracker.used == 4  # 1 + 3 shared units; search is bucketed
    assert tracker.status()["buckets"]["search"]["used"] == 1


def test_100_video_inserts_succeed_101st_fails():
    tracker = QuotaTracker()
    for _ in range(100):  # includes the requested 20/day, and far beyond
        tracker.consume("video_insert")
    assert tracker.used == 0  # uploads never touch the shared pool
    assert tracker.status()["buckets"]["video_insert"]["remaining"] == 0
    with pytest.raises(QuotaExhaustedError) as exc_info:
        tracker.consume("video_insert")
    assert exc_info.value.used == 100
    assert exc_info.value.limit == 100
    assert exc_info.value.bucket == "video_insert"


def test_search_bucket_independent_of_uploads_and_pool():
    tracker = QuotaTracker()
    for _ in range(100):
        tracker.consume("search")
    with pytest.raises(QuotaExhaustedError) as exc_info:
        tracker.consume("search")
    assert exc_info.value.bucket == "search"
    # Uploads and shared-pool calls still work after search is exhausted.
    tracker.consume("video_insert")
    tracker.consume("list")
    assert tracker.used == 1


def test_shared_pool_independent_of_buckets():
    tracker = QuotaTracker(daily_limit=50)
    tracker.consume("list", count=50)
    with pytest.raises(QuotaExhaustedError):
        tracker.consume("list")
    # Buckets still work after the shared pool is exhausted.
    tracker.consume("video_insert")
    tracker.consume("search")


def test_exhaust_quota():
    tracker = QuotaTracker(daily_limit=50)
    tracker.consume("list", count=50)
    with pytest.raises(QuotaExhaustedError) as exc_info:
        tracker.consume("list")
    assert exc_info.value.used == 50
    assert exc_info.value.limit == 50


def test_status_backward_compatible_keys():
    tracker = QuotaTracker(daily_limit=10_000)
    tracker.consume("search")
    tracker.consume("video_insert")
    tracker.consume("list")
    status = tracker.status()
    assert status["used"] == 1
    assert status["remaining"] == 9_999
    assert status["limit"] == 10_000
    assert status["date"] == str(date.today())
    assert status["buckets"]["search"]["used"] == 1
    assert status["buckets"]["video_insert"]["used"] == 1


def test_resets_on_new_day():
    tracker = QuotaTracker(daily_limit=10_000)
    tracker.consume("search")
    tracker.consume("video_insert")
    tracker.consume("list")
    assert tracker.used == 1

    with patch("youtube_mcp.utils.quota.date") as mock_date:
        tomorrow = date(2099, 1, 1)
        mock_date.today.return_value = tomorrow
        mock_date.side_effect = lambda *args, **kw: date(*args, **kw)
        assert tracker.used == 0
        assert tracker.remaining == 10_000
        buckets = tracker.status()["buckets"]
        assert buckets["search"]["used"] == 0
        assert buckets["video_insert"]["used"] == 0


def test_unknown_operation_defaults_to_1():
    tracker = QuotaTracker()
    tracker.consume("some_unknown_op")
    assert tracker.used == 1
