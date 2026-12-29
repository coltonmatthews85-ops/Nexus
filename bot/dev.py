"""Owner-only, read-only status page data. Only Discord user ID 1457242725400444988 is the NEXUS bot owner."""
from __future__ import annotations

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from .move_history import is_owner


def install(app, client, management, session):
    @app.get("/api/dev", include_in_schema=False)
    async def dev(request: Request, response: Response):
        data = await session(request, response)
        if not data or not is_owner(data["user"]["id"]):
            return JSONResponse({"detail": "Only the bot owner can see this page."}, status_code=403)
        servers = []
        for guild in client.guilds:
            config = management.gcfg(guild.id)
            servers.append({"name": guild.name, "members": guild.member_count,
                            "players": len(config.get("raid_player_stats", {})),
                            "listings": len(config.get("black_market", {})),
                            "raid": (config.get("active_raid") or {}).get("status", "none")})
        ready = client.is_ready()
        return {"ready": ready, "latency_ms": round(client.latency * 1000) if ready else None, "servers": servers}
