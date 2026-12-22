"""Server-scoped seasonal and weekly raid competition records.

The first iteration records real completed raid victories. It does not alter
combat balance or grant additional rewards.
"""
from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any


def period_keys(timestamp: int | float) -> tuple[str, str]:
    moment = datetime.fromtimestamp(float(timestamp), tz=timezone.utc)
    quarter = (moment.month - 1) // 3 + 1
    iso = moment.isocalendar()
    return f"{moment.year}-Q{quarter}", f"{iso.year}-W{iso.week:02d}"


def raid_elapsed_seconds(raid: dict[str, Any], ended_at: int | float) -> int:
    """Measure combat time from the actual start, excluding time spent in the lobby.

    Older active raids have no started_at value, so their creation time remains
    the compatibility fallback for already-running raids during an upgrade.
    """
    started_at = raid.get("started_at") or raid.get("created_at") or ended_at
    try:
        return max(0, int(float(ended_at) - float(started_at)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _ranked_players(report: dict[str, Any]) -> list[dict[str, Any]]:
    players = report.get("players", [])
    if not isinstance(players, list):
        return []
    clean = []
    for player in players[:25]:
        if not isinstance(player, dict):
            continue
        name = str(player.get("name") or "Player")[:80]
        damage = max(0, int(player.get("damage", 0) or 0))
        if damage:
            clean.append({"name": name, "player_id": str(player.get("player_id", ""))[:25], "damage": damage})
    return sorted(clean, key=lambda item: item["damage"], reverse=True)


def record_victory(config: dict[str, Any], report: dict[str, Any]) -> None:
    """Update current season totals, Hall of Fame rollover, and weekly clear record."""
    ended_at = int(report.get("ended_at") or 0)
    if ended_at <= 0 or report.get("result") != "victory":
        return
    season_key, week_key = period_keys(ended_at)
    root = config.setdefault("raid_competitions", {})
    if not isinstance(root, dict):
        root = {}
        config["raid_competitions"] = root

    hall = root.setdefault("hall_of_fame", [])
    if not isinstance(hall, list):
        hall = []
        root["hall_of_fame"] = hall
    current = root.get("current_season")
    if not isinstance(current, dict):
        current = None
    if current and current.get("id") != season_key:
        hall.insert(0, {
            "id": str(current.get("id", "unknown")),
            "closed_at": ended_at,
            "rankings": (list(current.get("rankings", {}).values()) if isinstance(current.get("rankings"), dict) else list(current.get("rankings", [])))[:10],
        })
        del hall[20:]
        current = None
    if current is None:
        current = {"id": season_key, "started_at": ended_at, "rankings": {}}
        root["current_season"] = current
    rankings = current.setdefault("rankings", {})
    if not isinstance(rankings, dict):
        rankings = {}
        current["rankings"] = rankings

    players = _ranked_players(report)
    for player in players:
        # Stable identity is private in storage; public serializers omit player_id.
        player_id = player.get("player_id", "")
        key = f"discord:{player_id}" if str(player_id).isdigit() else f"name:{player['name'].casefold()}"
        row = rankings.setdefault(key, {
            "name": player["name"],
            "player_id": str(player_id) if str(player_id).isdigit() else "",
            "points": 0, "wins": 0, "damage": 0,
        })
        row["name"] = player["name"]
        row["points"] = min(2_000_000_000, int(row.get("points", 0)) + 100 + player["damage"])
        row["wins"] = min(2_000_000_000, int(row.get("wins", 0)) + 1)
        row["damage"] = min(2_000_000_000, int(row.get("damage", 0)) + player["damage"])

    current["rankings"] = sorted(
        rankings.values(),
        key=lambda row: (int(row.get("points", 0)), int(row.get("wins", 0)), int(row.get("damage", 0))),
        reverse=True,
    )[:100]
    # Keep the dictionary bounded to the displayed top 100 after each update.
    current["rankings"] = {
        (f"discord:{row['player_id']}" if str(row.get("player_id", "")).isdigit() else f"name:{str(row['name']).casefold()}"): row
        for row in current["rankings"]
    }

    weekly = root.setdefault("weekly_gauntlet", {})
    if not isinstance(weekly, dict):
        weekly = {}
        root["weekly_gauntlet"] = weekly
    week = weekly.setdefault(week_key, {"id": week_key, "records": []})
    if not isinstance(week, dict):
        week = {"id": week_key, "records": []}
        weekly[week_key] = week
    duration = max(0, int(report.get("duration_seconds", 0) or 0))
    if duration:
        record = {
            "report_id": str(report.get("id", ""))[:80],
            "boss_name": str(report.get("boss_name", "Unknown Boss"))[:100],
            "duration_seconds": duration,
            "ended_at": ended_at,
            "players": [p["name"] for p in players[:5]],
        }
        records = week.setdefault("records", [])
        if not isinstance(records, list):
            records = []
            week["records"] = records
        records.append(record)
        records.sort(key=lambda item: int(item.get("duration_seconds", 0)))
        week["records"] = records[:10]
    # Retain only the latest 12 weekly boards.
    for old_key in sorted(weekly)[:-12]:
        weekly.pop(old_key, None)


def public_competitions(config: dict[str, Any], timestamp: int | float | None = None) -> dict[str, Any]:
    """Return an allow-listed public snapshot, never raw config or Discord IDs."""
    root = config.get("raid_competitions", {})
    if not isinstance(root, dict):
        root = {}
    now = time.time() if timestamp is None else float(timestamp)
    current_season_key, current_week_key = period_keys(now)
    current = root.get("current_season") or {}
    if isinstance(current, dict) and current.get("id") and current.get("id") != current_season_key:
        # Project the new season on read without mutating stored data on a GET.
        projected_hall = list(root.get("hall_of_fame", [])) if isinstance(root.get("hall_of_fame"), list) else []
        old_rankings = current.get("rankings", {})
        old_rows = list(old_rankings.values()) if isinstance(old_rankings, dict) else list(old_rankings) if isinstance(old_rankings, list) else []
        projected_hall.insert(0, {"id": str(current.get("id")), "closed_at": int(now), "rankings": old_rows[:10]})
        root = {**root, "hall_of_fame": projected_hall[:20]}
        current = {"id": current_season_key, "rankings": []}
    elif not isinstance(current, dict) or not current.get("id"):
        current = {"id": current_season_key, "rankings": []}
    rankings = current.get("rankings", []) if isinstance(current, dict) else []
    if isinstance(rankings, dict):
        rankings = list(rankings.values())
    hall = root.get("hall_of_fame", [])
    weekly = root.get("weekly_gauntlet", {})
    latest_week = current_week_key if isinstance(weekly, dict) and current_week_key in weekly else None
    records = (weekly.get(latest_week) or {}).get("records", []) if latest_week else []
    return {
        "season": {
            "id": str(current.get("id", "")) if isinstance(current, dict) else "",
            "rankings": [
                {
                    "name": str(row.get("name", "Player"))[:80],
                    "points": max(0, int(row.get("points", 0) or 0)),
                    "wins": max(0, int(row.get("wins", 0) or 0)),
                    "damage": max(0, int(row.get("damage", 0) or 0)),
                }
                for row in rankings[:10] if isinstance(row, dict)
            ] if isinstance(rankings, list) else [],
        },
        "hall_of_fame": [
            {
                "id": str(row.get("id", "")),
                "closed_at": max(0, int(row.get("closed_at", 0) or 0)),
                "rankings": [
                    {
                        "name": str(player.get("name", "Player"))[:80],
                        "points": max(0, int(player.get("points", 0) or 0)),
                        "wins": max(0, int(player.get("wins", 0) or 0)),
                        "damage": max(0, int(player.get("damage", 0) or 0)),
                    }
                    for player in row.get("rankings", [])[:10] if isinstance(player, dict)
                ],
            }
            for row in hall[:10] if isinstance(row, dict)
        ] if isinstance(hall, list) else [],
        "weekly_gauntlet": {
            "id": str(latest_week or ""),
            "records": [
                {
                    "report_id": str(row.get("report_id", ""))[:80],
                    "boss_name": str(row.get("boss_name", "Unknown Boss"))[:100],
                    "duration_seconds": max(0, int(row.get("duration_seconds", 0) or 0)),
                    "ended_at": max(0, int(row.get("ended_at", 0) or 0)),
                    "players": [str(name)[:80] for name in row.get("players", [])[:5]],
                }
                for row in records[:10] if isinstance(row, dict)
            ] if isinstance(records, list) else [],
        },
    }
