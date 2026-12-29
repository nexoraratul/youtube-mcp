"""Client-side YouTube API quota tracking.

Google's current granular quota (verified 2026-12-29) has three separate
daily buckets, resetting at midnight Pacific Time:

* ``videos.insert``: 100 calls/day (cost 1 per call, own bucket)
* ``search.list``: 100 calls/day (cost 1 per call, own bucket)
* all other endpoints: 10,000 quota units/day combined

Uploads and searches therefore do not consume the 10,000-unit pool.
This module tracks each bucket and hard-fails when one is exhausted.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo


def _today_pt() -> date:
    """Current date in Pacific Time; Google quota resets at midnight PT."""
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()


class QuotaExhaustedError(Exception):
    def __init__(self, used: int, limit: int, bucket: str = "other"):
        self.used = used
        self.limit = limit
        self.bucket = bucket
        unit = "calls" if bucket in BUCKET_LIMITS else "units"
        super().__init__(
            f"YouTube API quota exhausted ({bucket}): {used}/{limit} {unit} "
            f"used today. Resets at midnight Pacific Time."
        )


# Operations with their own daily call bucket (limit = calls/day, cost 1 each).
BUCKET_LIMITS = {
    "video_insert": 100,  # videos.insert
    "search": 100,  # search.list
}

# Quota unit costs for operations charged to the shared 10,000-unit pool.
# video_insert/search are listed at their in-bucket cost of 1 for reference;
# they are never charged to the shared pool.
QUOTA_COSTS = {
    "list": 1,
    "insert": 50,
    "update": 50,
    "delete": 50,
    "search": 1,
    "video_insert": 1,
    "caption_insert": 400,
    "caption_update": 450,
    "thumbnail_set": 50,
}


class QuotaTracker:
    """Track the three granular YouTube quota buckets.

    ``used``/``remaining``/``limit`` keep their historical meaning: the
    shared 10,000-unit pool for all endpoints other than videos.insert
    and search.list. ``status()`` additionally reports every bucket.
    """

    def __init__(
        self,
        daily_limit: int = 10_000,
        video_insert_limit: int = BUCKET_LIMITS["video_insert"],
        search_limit: int = BUCKET_LIMITS["search"],
    ):
        self.daily_limit = daily_limit
        self.bucket_limits = {
            "video_insert": video_insert_limit,
            "search": search_limit,
        }
        self._used = 0
        self._bucket_used = {name: 0 for name in self.bucket_limits}
        self._date = _today_pt()

    def _reset_if_new_day(self):
        today = _today_pt()
        if today != self._date:
            self._used = 0
            self._bucket_used = {name: 0 for name in self.bucket_limits}
            self._date = today

    def consume(self, operation: str, count: int = 1):
        """Consume quota for an operation. Raises QuotaExhaustedError if exhausted."""
        self._reset_if_new_day()
        if operation in self.bucket_limits:
            limit = self.bucket_limits[operation]
            if self._bucket_used[operation] + count > limit:
                raise QuotaExhaustedError(self._bucket_used[operation], limit, operation)
            self._bucket_used[operation] += count
            return
        cost = QUOTA_COSTS.get(operation, 1) * count
        if self._used + cost > self.daily_limit:
            raise QuotaExhaustedError(self._used, self.daily_limit)
        self._used += cost

    @property
    def used(self) -> int:
        """Units used from the shared 10,000-unit pool (excl. upload/search buckets)."""
        self._reset_if_new_day()
        return self._used

    @property
    def remaining(self) -> int:
        self._reset_if_new_day()
        return self.daily_limit - self._used

    def status(self) -> dict:
        self._reset_if_new_day()
        buckets = {
            name: {
                "used": self._bucket_used[name],
                "remaining": limit - self._bucket_used[name],
                "limit": limit,
                "unit": "calls/day",
            }
            for name, limit in self.bucket_limits.items()
        }
        buckets["other"] = {
            "used": self._used,
            "remaining": self.remaining,
            "limit": self.daily_limit,
            "unit": "units/day",
        }
        return {
            "used": self._used,
            "remaining": self.remaining,
            "limit": self.daily_limit,
            "date": str(self._date),
            "buckets": buckets,
            "resets": "midnight Pacific Time",
        }
