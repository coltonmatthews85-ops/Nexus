from __future__ import annotations

import asyncio
import datetime as dt
import logging
import io
import re
import shutil
from collections import defaultdict, deque
from urllib.parse import urlparse
from typing import Any

import aiohttp
import discord
from discord import app_commands

try:
    import yt_dlp
except ImportError:  # Music commands remain available with a clear runtime message.
    yt_dlp = None

log = logging.getLogger("nexus.community")
MUSIC_QUEUES: dict[int, deque[dict[str, Any]]] = defaultdict(deque)
MUSIC_NOW: dict[int, dict[str, Any]] = {}
XP_COOLDOWNS: dict[tuple[int, int], float] = {}
XP_SAVE_TIMES: dict[int, float] = {}
REP_COOLDOWNS: dict[tuple[int, int], str] = {}
SAFE_MEME_SUBREDDITS = ("wholesomememes",)


def _enabled(management, guild_id: int, module: str) -> bool:
    return bool(management.gcfg(guild_id).get("enabled_modules", {}).get(module, False))


async def _persist(management) -> None:
    future = management.save_config(management.config)
    if future is not None:
        try:
            await asyncio.wrap_future(future)
        except Exception:
            log.exception("Community module settings could not be persisted")
            raise


def _xp_needed(level: int) -> int:
    return 100 + max(0, level) * 50


def _level_for_xp(total: int) -> tuple[int, int]:
    level = 0
    remaining = max(0, int(total))
    while remaining >= _xp_needed(level):
        remaining -= _xp_needed(level)
        level += 1
    return level, remaining


def install(client: discord.Client, management) -> list[app_commands.Command | app_commands.Group]:
    music = app_commands.Group(name="music", description="Play music in a voice channel.")
    media = app_commands.Group(name="media", description="Memes, emojis, and server stickers.")
    social = app_commands.Group(name="social", description="Member levels, profiles, and reputation.")

    async def require_module(interaction: discord.Interaction, module: str, label: str) -> bool:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return False
        if not _enabled(management, interaction.guild.id, module):
            await interaction.response.send_message(f"{label} is disabled in this server. Enable it in the NEXUS dashboard.", ephemeral=True)
            return False
        return True

    async def music_track(query: str) -> dict[str, Any]:
        if yt_dlp is None:
            raise RuntimeError("Music playback dependencies are not installed yet.")
        parsed = urlparse(query)
        if parsed.scheme:
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise RuntimeError("Use a normal HTTPS/HTTP music link or search by title.")
            host = parsed.hostname.casefold().rstrip(".")
            supported_hosts = ("youtube.com", "youtu.be", "soundcloud.com", "bandcamp.com", "vimeo.com", "twitch.tv", "mixcloud.com", "archive.org")
            if not any(host == domain or host.endswith("." + domain) for domain in supported_hosts):
                raise RuntimeError("That music link host isn't supported. Search by title or use a supported music provider.")
        options = {
            "format": "bestaudio/best", "noplaylist": True, "quiet": True,
            "no_warnings": True, "default_search": "ytsearch1",
            "extract_flat": False, "skip_download": True,
        }
        def extract():
            with yt_dlp.YoutubeDL(options) as ydl:
                return ydl.extract_info(query, download=False)
        info = await asyncio.to_thread(extract)
        if info and "entries" in info:
            info = next((entry for entry in info["entries"] if entry), None)
        if not info or not info.get("url"):
            raise RuntimeError("I couldn't find a playable audio stream for that search.")
        return {
            "title": str(info.get("title") or "Unknown track")[:180],
            "url": info["url"],
            "webpage_url": info.get("webpage_url") or query,
            "duration": int(info.get("duration") or 0),
            "requester": None,
        }

    async def play_next(guild: discord.Guild) -> None:
        voice = guild.voice_client
        if not voice or voice.is_playing() or voice.is_paused():
            return
        if not MUSIC_QUEUES[guild.id]:
            MUSIC_NOW.pop(guild.id, None)
            return
        track = MUSIC_QUEUES[guild.id].popleft()
        MUSIC_NOW[guild.id] = track
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            try:
                import imageio_ffmpeg
                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            except ImportError:
                ffmpeg = None
        if not ffmpeg:
            MUSIC_QUEUES[guild.id].appendleft(track)
            MUSIC_NOW.pop(guild.id, None)
            raise RuntimeError("FFmpeg is unavailable on the bot host. Install the bundled FFmpeg dependency.")
        source = discord.FFmpegOpusAudio(
            track["url"], executable=ffmpeg,
            before_options="-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
            options="-vn",
        )
        def after(error):
            if error:
                log.warning("Music playback ended with an error in guild %s: %s", guild.id, error)
            future = asyncio.run_coroutine_threadsafe(play_next(guild), client.loop)
            try:
                future.result(timeout=0)
            except Exception:
                pass
        voice.play(source, after=after)

    @music.command(name="play", description="Play a search or audio/video URL in your voice channel.")
    @app_commands.describe(query="A song title or supported URL")
    async def music_play(interaction: discord.Interaction, query: str):
        if not await require_module(interaction, "music", "Music"):
            return
        if not isinstance(interaction.user, discord.Member) or not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("Join a voice channel first.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            track = await music_track(query.strip())
            track["requester"] = interaction.user.id
            guild = interaction.guild
            voice = guild.voice_client
            target = interaction.user.voice.channel
            if voice and voice.channel != target:
                await voice.move_to(target)
            elif not voice:
                await target.connect()
            MUSIC_QUEUES[guild.id].append(track)
            if not guild.voice_client.is_playing() and not guild.voice_client.is_paused():
                await play_next(guild)
            await interaction.edit_original_response(
                content=f"Queued **{discord.utils.escape_markdown(track['title'])}** · position {len(MUSIC_QUEUES[guild.id]) + (1 if guild.id in MUSIC_NOW else 0)}"
            )
            try:
                notice = discord.Embed(
                    title="Music Queue",
                    description=f"**{discord.utils.escape_markdown(track['title'])}** was added to the queue.",
                    color=discord.Color.blurple(),
                )
                if track.get("webpage_url"):
                    notice.url = track["webpage_url"]
                await management.send_module_message(
                    interaction.channel, persona="music", embed=notice,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.Forbidden, discord.HTTPException, RuntimeError):
                log.debug("Music queue announcement could not be sent in guild %s", guild.id)
        except Exception as exc:
            log.exception("Music playback command failed")
            await interaction.edit_original_response(content=f"Music couldn't start: {exc}")

    @music.command(name="skip", description="Skip the current track.")
    async def music_skip(interaction: discord.Interaction):
        if not await require_module(interaction, "music", "Music"):
            return
        voice = interaction.guild.voice_client if interaction.guild else None
        if not voice or not voice.is_playing():
            await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
            return
        voice.stop()
        await interaction.response.send_message("Skipped the current track.", ephemeral=True)

    @music.command(name="pause", description="Pause the current track.")
    async def music_pause(interaction: discord.Interaction):
        if not await require_module(interaction, "music", "Music"):
            return
        voice = interaction.guild.voice_client if interaction.guild else None
        if not voice or not voice.is_playing():
            await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
            return
        voice.pause()
        await interaction.response.send_message("Playback paused.", ephemeral=True)

    @music.command(name="resume", description="Resume paused playback.")
    async def music_resume(interaction: discord.Interaction):
        if not await require_module(interaction, "music", "Music"):
            return
        voice = interaction.guild.voice_client if interaction.guild else None
        if not voice or not voice.is_paused():
            await interaction.response.send_message("Playback isn't paused.", ephemeral=True)
            return
        voice.resume()
        await interaction.response.send_message("Playback resumed.", ephemeral=True)

    @music.command(name="stop", description="Stop playback and clear the queue.")
    async def music_stop(interaction: discord.Interaction):
        if not await require_module(interaction, "music", "Music"):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        voice = interaction.guild.voice_client if interaction.guild else None
        if interaction.guild:
            MUSIC_QUEUES[interaction.guild.id].clear()
            MUSIC_NOW.pop(interaction.guild.id, None)
        if voice:
            if voice.is_playing() or voice.is_paused():
                voice.stop()
            await voice.disconnect()
        await interaction.edit_original_response(content="Playback stopped and the queue was cleared.")

    @music.command(name="queue", description="Show the current track and upcoming queue.")
    async def music_queue(interaction: discord.Interaction):
        if not await require_module(interaction, "music", "Music"):
            return
        guild_id = interaction.guild.id
        current = MUSIC_NOW.get(guild_id)
        queued = list(MUSIC_QUEUES[guild_id])[:10]
        lines = [f"**Now playing:** {current['title']}" if current else "**Now playing:** Nothing"]
        lines.extend(f"{i}. {item['title']}" for i, item in enumerate(queued, 1))
        embed = discord.Embed(title="Music Queue", description="\n".join(lines), color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @music.command(name="playlist_save", description="Save your current queue as a server playlist.")
    @app_commands.describe(name="Playlist name")
    async def music_playlist_save(interaction: discord.Interaction, name: str):
        if not await require_module(interaction, "music", "Music"):
            return
        name = name.strip()[:40]
        if not name:
            await interaction.response.send_message("Enter a playlist name.", ephemeral=True)
            return
        guild_id = interaction.guild.id
        tracks = []
        current = MUSIC_NOW.get(guild_id)
        if current and current.get("webpage_url"):
            tracks.append(current["webpage_url"])
        tracks.extend(track.get("webpage_url") for track in MUSIC_QUEUES[guild_id] if track.get("webpage_url"))
        if not tracks:
            await interaction.response.send_message("Play or queue tracks before saving a playlist.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        playlists = management.gcfg(guild_id).setdefault("music", {}).setdefault("playlists", {})
        playlists[name.casefold()] = {"name": name, "tracks": tracks[:50], "created_by": str(interaction.user.id)}
        await _persist(management)
        await interaction.edit_original_response(content=f"Saved playlist **{name}** with {min(len(tracks), 50)} tracks.")

    @music.command(name="playlist_list", description="List this server's saved playlists.")
    async def music_playlist_list(interaction: discord.Interaction):
        if not await require_module(interaction, "music", "Music"):
            return
        playlists = management.gcfg(interaction.guild.id).get("music", {}).get("playlists", {})
        if not isinstance(playlists, dict) or not playlists:
            await interaction.response.send_message("No saved playlists yet. Use /music playlist_save after queueing tracks.", ephemeral=True)
            return
        lines = [f"**{discord.utils.escape_markdown(value.get('name', key))}** · {len(value.get('tracks', []))} tracks" for key, value in list(playlists.items())[:20] if isinstance(value, dict)]
        embed = discord.Embed(title="Server Playlists", description="\n".join(lines) or "No valid playlists found.", color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @music.command(name="playlist_play", description="Add a saved playlist to the music queue.")
    @app_commands.describe(name="Saved playlist name")
    async def music_playlist_play(interaction: discord.Interaction, name: str):
        if not await require_module(interaction, "music", "Music"):
            return
        if not isinstance(interaction.user, discord.Member) or not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("Join a voice channel first.", ephemeral=True)
            return
        playlists = management.gcfg(interaction.guild.id).get("music", {}).get("playlists", {})
        playlist = playlists.get(name.casefold()) if isinstance(playlists, dict) else None
        if not isinstance(playlist, dict) or not playlist.get("tracks"):
            await interaction.response.send_message("I couldn't find that playlist. Use /music playlist_list to see saved playlists.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        try:
            voice = guild.voice_client
            target = interaction.user.voice.channel
            if voice and voice.channel != target:
                await voice.move_to(target)
            elif not voice:
                await target.connect()
            added = 0
            for source in playlist["tracks"][:20]:
                try:
                    track = await music_track(str(source))
                    track["requester"] = interaction.user.id
                    MUSIC_QUEUES[guild.id].append(track)
                    added += 1
                except Exception:
                    log.warning("Skipping an unavailable track in playlist %s for guild %s", name, guild.id)
            if added and not guild.voice_client.is_playing() and not guild.voice_client.is_paused():
                await play_next(guild)
            if added:
                notice = discord.Embed(
                    title="Music Playlist",
                    description=f"Queued **{discord.utils.escape_markdown(playlist.get('name', name))}** · {added} tracks.",
                    color=discord.Color.blurple(),
                )
                await management.send_module_message(
                    interaction.channel, persona="music", embed=notice,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            await interaction.edit_original_response(content=f"Queued {added} tracks from **{playlist.get('name', name)}**.")
        except (discord.DiscordException, OSError, RuntimeError) as exc:
            await interaction.edit_original_response(content=f"Couldn't start that playlist: {exc}")

    @music.command(name="playlist_delete", description="Delete a saved server playlist.")
    @app_commands.describe(name="Saved playlist name")
    async def music_playlist_delete(interaction: discord.Interaction, name: str):
        if not await require_module(interaction, "music", "Music"):
            return
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server permission to delete playlists.", ephemeral=True)
            return
        playlists = management.gcfg(interaction.guild.id).setdefault("music", {}).setdefault("playlists", {})
        removed = playlists.pop(name.casefold(), None)
        if removed is None:
            await interaction.response.send_message("I couldn't find that playlist.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await _persist(management)
        await interaction.edit_original_response(content=f"Deleted playlist **{removed.get('name', name)}**.")

    @media.command(name="meme", description="Get a safe-for-work meme.")
    async def media_meme(interaction: discord.Interaction):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                for subreddit in SAFE_MEME_SUBREDDITS:
                    async with session.get(f"https://meme-api.com/gimme/{subreddit}") as response:
                        if response.status != 200:
                            continue
                        data = await response.json(content_type=None)
                    image_url = data.get("url", "")
                    if data.get("nsfw") or data.get("spoiler") or not image_url.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                        continue
                    embed = discord.Embed(title=str(data.get("title") or "Meme")[:240], color=discord.Color.blurple())
                    embed.set_image(url=image_url)
                    embed.set_footer(text=f"r/{subreddit} · NEXUS Media")
                    await management.send_module_message(interaction.channel, persona="memes_media", embed=embed, allowed_mentions=discord.AllowedMentions.none())
                    await interaction.edit_original_response(content="Posted a meme.")
                    return
            await interaction.edit_original_response(content="No suitable meme was available right now. Try again later.")
        except (aiohttp.ClientError, asyncio.TimeoutError, discord.DiscordException):
            log.exception("Meme fetch failed")
            await interaction.edit_original_response(content="The meme service is temporarily unavailable.")

    @media.command(name="emojis", description="List this server's custom emojis.")
    async def media_emojis(interaction: discord.Interaction):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        emojis = list(interaction.guild.emojis)
        if not emojis:
            await interaction.response.send_message("This server doesn't have any custom emojis yet.", ephemeral=True)
            return
        lines = [f"{emoji}  ·  ID {emoji.id}  ·  {'Animated' if emoji.animated else 'Static'}  ·  {'Managed' if emoji.managed else 'Custom'}" for emoji in emojis[:40]]
        embed = discord.Embed(title=f"Server Emojis ({len(emojis)})", description="\n".join(lines), color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @media.command(name="stickers", description="List this server's custom stickers.")
    async def media_stickers(interaction: discord.Interaction):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        stickers = list(interaction.guild.stickers)
        if not stickers:
            await interaction.response.send_message("This server doesn't have any custom stickers yet.", ephemeral=True)
            return
        lines = [f"**{discord.utils.escape_markdown(sticker.name)}** · {sticker.format.name.title()} · {sticker.id}" for sticker in stickers[:30]]
        embed = discord.Embed(title=f"Server Stickers ({len(stickers)})", description="\n".join(lines), color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @media.command(name="emoji_add", description="Upload a custom server emoji.")
    @app_commands.describe(name="Emoji name (letters, numbers, underscores)", image="PNG, JPG, GIF, or WEBP image")
    async def media_emoji_add(interaction: discord.Interaction, name: str, image: discord.Attachment):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        if not interaction.user.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message("You need Manage Emojis and Stickers permission.", ephemeral=True)
            return
        if not interaction.guild.me.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message("NEXUS needs Manage Emojis and Stickers permission.", ephemeral=True)
            return
        if not re.fullmatch(r"[A-Za-z0-9_]{2,32}", name):
            await interaction.response.send_message("Emoji names must be 2–32 letters, numbers, or underscores.", ephemeral=True)
            return
        if image.content_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"} or image.size > 256 * 1024:
            await interaction.response.send_message("Upload a PNG, JPG, GIF, or WEBP image under 256 KB.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            emoji = await interaction.guild.create_custom_emoji(name=name, image=await image.read(), reason=f"Requested by {interaction.user}")
            await interaction.edit_original_response(content=f"Created {emoji}.")
        except discord.HTTPException as exc:
            await interaction.edit_original_response(content=f"Discord couldn't create that emoji: {exc}")

    @media.command(name="emoji_remove", description="Remove a custom server emoji.")
    async def media_emoji_remove(interaction: discord.Interaction, emoji_id: str):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        if not interaction.user.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message("You need Manage Emojis and Stickers permission.", ephemeral=True)
            return
        emoji = discord.utils.get(interaction.guild.emojis, id=int(emoji_id)) if emoji_id.isdigit() else None
        if emoji is None:
            await interaction.response.send_message("I couldn't find that emoji in this server. Use /media emojis to see the list.", ephemeral=True)
            return
        emoji_name = emoji.name
        await interaction.response.defer(ephemeral=True, thinking=True)
        await emoji.delete(reason=f"Requested by {interaction.user}")
        await interaction.edit_original_response(content=f"Removed :{emoji_name}:.")

    @media.command(name="sticker_add", description="Upload a custom server sticker.")
    @app_commands.describe(name="Sticker name", description="Short sticker description", emoji="Related emoji", image="Square PNG image")
    async def media_sticker_add(interaction: discord.Interaction, name: str, description: str, emoji: str, image: discord.Attachment):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        if not interaction.user.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message("You need Manage Emojis and Stickers permission.", ephemeral=True)
            return
        if not interaction.guild.me.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message("NEXUS needs Manage Emojis and Stickers permission.", ephemeral=True)
            return
        if not name.strip() or len(name) > 30 or not description.strip() or len(description) > 100 or len(emoji) > 10:
            await interaction.response.send_message("Use a sticker name up to 30 characters, description up to 100, and one related emoji.", ephemeral=True)
            return
        if image.content_type != "image/png" or image.size > 512 * 1024:
            await interaction.response.send_message("Upload a PNG sticker image under 512 KB.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            sticker = await interaction.guild.create_sticker(
                name=name.strip(), description=description.strip(), emoji=emoji,
                file=discord.File(io.BytesIO(await image.read()), filename="nexus-sticker.png"),
                reason=f"Requested by {interaction.user}",
            )
            await interaction.edit_original_response(content=f"Created sticker **{sticker.name}**.")
        except discord.HTTPException as exc:
            await interaction.edit_original_response(content=f"Discord couldn't create that sticker: {exc}")

    @media.command(name="sticker_remove", description="Remove a custom server sticker by ID.")
    async def media_sticker_remove(interaction: discord.Interaction, sticker_id: str):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        if not interaction.user.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message("You need Manage Emojis and Stickers permission.", ephemeral=True)
            return
        sticker = discord.utils.get(interaction.guild.stickers, id=int(sticker_id)) if sticker_id.isdigit() else None
        if sticker is None:
            await interaction.response.send_message("I couldn't find that sticker in this server. Use /media stickers to see sticker IDs.", ephemeral=True)
            return
        sticker_name = sticker.name
        await interaction.response.defer(ephemeral=True, thinking=True)
        await sticker.delete(reason=f"Requested by {interaction.user}")
        await interaction.edit_original_response(content=f"Removed sticker **{sticker_name}**.")

    @media.command(name="post", description="Post an image meme with a caption.")
    @app_commands.describe(image="Upload an image", caption="Caption to display")
    async def media_post(interaction: discord.Interaction, image: discord.Attachment, caption: str):
        if not await require_module(interaction, "memes_media", "Memes, Stickers & Emojis"):
            return
        if image.content_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"} or image.size > 8 * 1024 * 1024:
            await interaction.response.send_message("Upload a PNG, JPG, GIF, or WEBP image under 8 MB.", ephemeral=True)
            return
        embed = discord.Embed(description=caption[:1800], color=discord.Color.blurple())
        embed.set_image(url=image.url)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await management.send_module_message(interaction.channel, persona="memes_media", embed=embed, allowed_mentions=discord.AllowedMentions.none())
            await interaction.edit_original_response(content="Your meme was posted.")
        except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
            await interaction.edit_original_response(content=f"I couldn't post that meme: {exc}")

    @social.command(name="rank", description="View your level and XP progress.")
    @app_commands.describe(member="Member to view")
    async def social_rank(interaction: discord.Interaction, member: discord.Member | None = None):
        if not await require_module(interaction, "levels_social", "Levels & Social"):
            return
        target = member or interaction.user
        cfg = management.gcfg(interaction.guild.id).setdefault("levels_social", {})
        profiles = cfg.setdefault("profiles", {})
        record = profiles.get(str(target.id), {})
        xp = int(record.get("xp", 0))
        level, progress = _level_for_xp(xp)
        embed = discord.Embed(title=f"{target.display_name} · Level {level}", color=discord.Color.blurple())
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Total XP", value=f"{xp:,}", inline=True)
        embed.add_field(name="Progress", value=f"{progress}/{_xp_needed(level)} XP", inline=True)
        embed.add_field(name="Reputation", value=str(int(record.get("rep", 0))), inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @social.command(name="leaderboard", description="Show the top members by XP.")
    async def social_leaderboard(interaction: discord.Interaction):
        if not await require_module(interaction, "levels_social", "Levels & Social"):
            return
        profiles = management.gcfg(interaction.guild.id).setdefault("levels_social", {}).setdefault("profiles", {})
        ranked = sorted(((int(v.get("xp", 0)), uid) for uid, v in profiles.items() if isinstance(v, dict)), reverse=True)[:10]
        if not ranked:
            await interaction.response.send_message("No XP has been earned yet. Chat activity starts the leaderboard.", ephemeral=True)
            return
        lines = []
        for index, (xp, uid) in enumerate(ranked, 1):
            member = interaction.guild.get_member(int(uid))
            name = member.display_name if member else f"Former member ({uid})"
            level, _ = _level_for_xp(xp)
            lines.append(f"**{index}.** {discord.utils.escape_markdown(name)} · Level {level} · {xp:,} XP")
        embed = discord.Embed(title="Server Leaderboard", description="\n".join(lines), color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @social.command(name="profile", description="Set or view your social profile.")
    @app_commands.describe(bio="A short profile bio (leave blank to view)")
    async def social_profile(interaction: discord.Interaction, bio: str | None = None):
        if not await require_module(interaction, "levels_social", "Levels & Social"):
            return
        cfg = management.gcfg(interaction.guild.id).setdefault("levels_social", {})
        profiles = cfg.setdefault("profiles", {})
        record = profiles.setdefault(str(interaction.user.id), {"xp": 0, "rep": 0})
        if bio is not None:
            await interaction.response.defer(ephemeral=True, thinking=True)
            record["bio"] = bio.strip()[:160]
            await _persist(management)
        embed = discord.Embed(title=f"{interaction.user.display_name}'s Profile", description=record.get("bio") or "No bio set yet.", color=discord.Color.blurple())
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.add_field(name="Level", value=str(_level_for_xp(int(record.get("xp", 0)))[0]))
        embed.add_field(name="Reputation", value=str(int(record.get("rep", 0))))
        embed.add_field(name="XP Messages", value=str(int(record.get("messages", 0))))
        badges = record.get("badges", []) if isinstance(record.get("badges", []), list) else []
        embed.add_field(name="Badges", value=" · ".join(badges[:8]) or "None", inline=False)
        if bio is not None:
            await interaction.edit_original_response(embed=embed)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    @social.command(name="achievements", description="View your unlocked social achievements and badges.")
    async def social_achievements(interaction: discord.Interaction):
        if not await require_module(interaction, "levels_social", "Levels & Social"):
            return
        cfg = management.gcfg(interaction.guild.id).setdefault("levels_social", {})
        record = cfg.setdefault("profiles", {}).get(str(interaction.user.id), {})
        achievements = record.get("achievements", []) if isinstance(record.get("achievements", []), list) else []
        badges = record.get("badges", []) if isinstance(record.get("badges", []), list) else []
        embed = discord.Embed(title=f"{interaction.user.display_name} · Achievements", color=discord.Color.blurple())
        embed.add_field(name="Achievements", value="\n".join(f"🏅 {name}" for name in achievements[:20]) or "No achievements unlocked yet.", inline=False)
        embed.add_field(name="Badges", value=" · ".join(badges[:20]) or "No badges earned yet.", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @social.command(name="rep", description="Give another member one reputation point per day.")
    async def social_rep(interaction: discord.Interaction, member: discord.Member):
        if not await require_module(interaction, "levels_social", "Levels & Social"):
            return
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("You can give reputation to another server member, not yourself or a bot.", ephemeral=True)
            return
        cfg = management.gcfg(interaction.guild.id).setdefault("levels_social", {})
        profiles = cfg.setdefault("profiles", {})
        giver = profiles.setdefault(str(interaction.user.id), {"xp": 0, "rep": 0})
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        if giver.get("last_rep_date") == today:
            await interaction.response.send_message("You've already given reputation today.", ephemeral=True)
            return
        receiver = profiles.setdefault(str(member.id), {"xp": 0, "rep": 0})
        await interaction.response.defer(ephemeral=True, thinking=True)
        receiver["rep"] = min(1000000, int(receiver.get("rep", 0)) + 1)
        giver["last_rep_date"] = today
        await _persist(management)
        await interaction.edit_original_response(content=f"You gave {member.mention} one reputation point.")

    async def on_message(message: discord.Message):
        if not message.guild or message.author.bot or (not message.content.strip() and not message.attachments):
            return
        guild_id = message.guild.id
        if not _enabled(management, guild_id, "levels_social"):
            return
        now = asyncio.get_running_loop().time()
        key = (guild_id, message.author.id)
        if now - XP_COOLDOWNS.get(key, 0.0) < 60:
            return
        XP_COOLDOWNS[key] = now
        cfg = management.gcfg(guild_id).setdefault("levels_social", {})
        profiles = cfg.setdefault("profiles", {})
        record = profiles.setdefault(str(message.author.id), {"xp": 0, "rep": 0})
        old_level, _ = _level_for_xp(int(record.get("xp", 0)))
        record["xp"] = min(100000000, int(record.get("xp", 0)) + 15 + (message.author.id % 11))
        record["messages"] = min(100000000, int(record.get("messages", 0)) + 1)
        new_level, _ = _level_for_xp(record["xp"])
        badges = record.setdefault("badges", [])
        achievements = record.setdefault("achievements", [])
        if not isinstance(badges, list):
            badges = record["badges"] = []
        if not isinstance(achievements, list):
            achievements = record["achievements"] = []
        for threshold, badge_name in ((5, "Rising Star"), (10, "Regular"), (25, "Community Pillar"), (50, "NEXUS Legend")):
            if new_level >= threshold and badge_name not in badges:
                badges.append(badge_name)
        for threshold, achievement_name in ((1, "First Steps"), (100, "A Familiar Face"), (500, "Community Voice")):
            if record["messages"] >= threshold and achievement_name not in achievements:
                achievements.append(achievement_name)
        if new_level > old_level:
            channel = message.channel
            try:
                await management.send_module_message(
                    channel, persona="levels_social",
                    content=f"🎉 {message.author.mention} reached **Level {new_level}**!",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            except (discord.Forbidden, discord.HTTPException, RuntimeError):
                log.debug("Level-up announcement could not be sent in guild %s", guild_id)
        if now - XP_SAVE_TIMES.get(guild_id, 0.0) >= 60:
            XP_SAVE_TIMES[guild_id] = now
            try:
                await _persist(management)
            except Exception:
                log.exception("Could not persist XP updates for guild %s", guild_id)

    client.add_listener(on_message, "on_message")
    client.tree.add_command(music)
    client.tree.add_command(media)
    client.tree.add_command(social)
    return [music, media, social]
