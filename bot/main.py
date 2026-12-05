import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import discord
from discord import app_commands
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
import uvicorn

ROOT = Path(__file__).resolve().parent.parent
WEBSITE = ROOT / "website"
TOKEN = os.getenv("NEXUS_TOKEN")
PORT = int(os.getenv("PORT", "10000"))
SITE_URL = os.getenv("SITE_URL", "https://nexus.onrender.com/").strip()

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus")

intents = discord.Intents.none()
intents.guilds = True  # Non-privileged intent; needed for normal guild command context.
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


def directory_embed() -> discord.Embed:
    embed = discord.Embed(
        title="NEXUS | Bot Directory",
        description=(
            "Your starting point for the NEXUS ecosystem. "
            "Choose a service below to learn what it does."
        ),
        color=discord.Color.from_rgb(105, 125, 255),
    )
    embed.add_field(
        name="NEXUS",
        value="The public directory. Use `/help` to receive this guide.",
        inline=False,
    )
    embed.add_field(
        name="SERVER MANAGEMENT",
        value="Tools for configuring, organizing, and managing Discord communities. **Coming soon.**",
        inline=False,
    )
    embed.add_field(
        name="ECHO",
        value="Custom server responses and automation. **Coming soon.**",
        inline=False,
    )
    embed.add_field(
        name="GAME",
        value="Community games, Raids, and DOMINION. **Coming soon.**",
        inline=False,
    )
    embed.add_field(
        name="ARCHIVE",
        value="A home for books, notes, and saved knowledge. **Coming soon.**",
        inline=False,
    )
    if SITE_URL:
        embed.add_field(name="Website", value=f"[Visit NEXUS]({SITE_URL})", inline=False)
    embed.set_footer(text="NEXUS • One directory. A connected ecosystem.")
    return embed


@tree.command(name="help", description="Get the NEXUS bot directory in your DMs.")
async def help_command(interaction: discord.Interaction) -> None:
    try:
        await interaction.user.send(embed=directory_embed())
    except (discord.Forbidden, discord.HTTPException):
        await interaction.response.send_message(
            "I couldn't DM you. Please allow direct messages from server members, "
            "then run `/help` again."
            + (f" Website: {SITE_URL}" if SITE_URL else ""),
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "I've sent you the NEXUS directory in a DM!", ephemeral=True
        )


@client.event
async def on_ready() -> None:
    try:
        synced = await tree.sync()
        log.info("Synced %s application command(s).", len(synced))
    except Exception:
        log.exception("Could not sync application commands.")
    log.info("NEXUS logged in as %s", client.user)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not TOKEN:
        raise RuntimeError("Missing NEXUS_TOKEN environment variable.")
    bot_task = asyncio.create_task(client.start(TOKEN))
    await asyncio.sleep(0)
    yield
    await client.close()
    bot_task.cancel()
    try:
        await bot_task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="NEXUS", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/", include_in_schema=False)
async def homepage():
    return FileResponse(WEBSITE / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "nexus"}


@app.get("/{asset_path:path}", include_in_schema=False)
async def assets(asset_path: str):
    candidate = (WEBSITE / asset_path).resolve()
    if not candidate.is_relative_to(WEBSITE.resolve()) or not candidate.is_file():
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(candidate)


if __name__ == "__main__":
    uvicorn.run("bot.main:app", host="0.0.0.0", port=PORT)
