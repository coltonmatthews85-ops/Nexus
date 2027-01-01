"""Privacy-safe serializers and lightweight abuse controls for public NEXUS APIs."""
from __future__ import annotations

import math
import time
from typing import Any


class PublicRateLimiter:
    """Per-process fixed-window limiter; suitable for the single Wispbyte API process."""

    def __init__(self, limit: int = 60, window_seconds: int = 60, max_keys: int = 5000):
        self.limit = max(1, int(limit))
        self.window_seconds = max(1, int(window_seconds))
        self.max_keys = max(100, int(max_keys))
        self._buckets: dict[str, tuple[float, int]] = {}

    def allow(self, key: str, now: float | None = None) -> tuple[bool, int]:
        moment = time.monotonic() if now is None else float(now)
        started, count = self._buckets.get(str(key), (moment, 0))
        if moment - started >= self.window_seconds or moment < started:
            started, count = moment, 0
        if count >= self.limit:
            retry_after = max(1, math.ceil(self.window_seconds - (moment - started)))
            return False, retry_after
        self._buckets[str(key)] = (started, count + 1)
        if len(self._buckets) > self.max_keys:
            cutoff = moment - self.window_seconds
            self._buckets = {
                bucket_key: value for bucket_key, value in self._buckets.items()
                if value[0] > cutoff
            }
            while len(self._buckets) > self.max_keys:
                self._buckets.pop(next(iter(self._buckets)))
        return True, 0


def public_raid_finder_posts(posts: Any, now: float | None = None) -> list[dict[str, Any]]:
    """Expose party size, never Discord member IDs or account identifiers."""
    moment = time.time() if now is None else float(now)
    if not isinstance(posts, list):
        return []
    public: list[dict[str, Any]] = []
    for item in posts:
        if not isinstance(item, dict) or item.get("status", "open") != "open":
            continue
        try:
            created_at = float(item.get("created_at", 0) or 0)
            capacity = max(2, min(25, int(item.get("max_players", 5))))
        except (TypeError, ValueError, OverflowError):
            continue
        if max(created_at, item.get("starts_at") or 0) <= moment - 86400 or created_at > moment + 300:
            continue
        players = item.get("players", [])
        if not isinstance(players, list):
            players = []
        player_count = min(25, sum(1 for value in players if str(value).isdigit()))
        public.append({
            "starts_at": item.get("starts_at"),
            "id": str(item.get("id", ""))[:40],
            "boss_name": str(item.get("boss_name", "Open raid"))[:80],
            "when": str(item.get("when", "Time not specified"))[:80],
            "roles_needed": str(item.get("roles_needed", "Any role"))[:100],
            "max_players": capacity,
            "player_count": player_count,
            "created_at": created_at,
        })
    return public[:10]


def public_battle_report(report: dict[str, Any]) -> dict[str, Any]:
    """Allow-list report fields and remove private player identity metadata."""
    fields = (
        "id", "guild_id", "guild_name", "boss_name", "result", "started_at",
        "ended_at", "duration_seconds", "rounds", "mvp",
    )
    result = {key: report.get(key) for key in fields}
    players = report.get("players", [])
    result["players"] = [
        {
            key: player.get(key)
            for key in ("name", "damage", "coins", "xp", "loot")
            if key in player
        }
        for player in players[:25]
        if isinstance(player, dict)
    ] if isinstance(players, list) else []
    return result
