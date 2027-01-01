"""Calendar RSVPs (on top of /events) and member intro cards. Stored per server."""
from __future__ import annotations

import asyncio
import logging
import time

import discord
from discord import app_commands

from . import features

REMIND_SECONDS = 3600
NO_PINGS = discord.AllowedMentions.none()


def module_on(config: dict, name: str) -> bool:
    return bool(config.get("enabled_modules", {}).get(name, False))


def public_hub(config: dict) -> dict:
    """Website view. Attendee IDs stay private; intro cards appear only if their owner opted in."""
    def event(e):
        return {"title": str(e.get("title", ""))[:100], "description": str(e.get("description", ""))[:500],
                "timestamp": e.get("timestamp", 0), "going": len(e.get("rsvps", [])), "capacity": e.get("capacity", 0)}
    events_on, community_on = module_on(config, "server_management"), module_on(config, "community")
    result = {
        "upcoming": sorted((event(e) for e in config.get("scheduled_events", [])), key=lambda e: e["timestamp"]),
        "past": [event(e) for e in config.get("past_events", [])[:20]],
        "intros": [{"name": c["name"], "answers": c["answers"]}
                   for c in config.get("intro_cards", {}).values() if c.get("public")][:100],
    }
    result["locked"] = events_on and features.on(config, "lockdown") and bool(config.get("lockdown_active"))
    events_shown = events_on and features.on(config, "calendar")
    community_on = community_on and features.on(config, "intros")
    if not events_shown:
        result["upcoming"], result["past"] = [], []
    if not community_on:
        result["intros"] = []
    return result


def toggle_rsvp(event: dict, uid: str) -> str:
    going = event.setdefault("rsvps", [])
    if uid in going:
        going.remove(uid)
        return "You're no longer marked as going."
    if event.get("capacity") and len(going) >= event["capacity"]:
        return "That event is full."
    going.append(uid)
    return "You're going."


def install(client, management, site_url: str):
    calendar = app_commands.Group(name="calendar", description="RSVP to server events.")
    intro = app_commands.Group(name="intro", description="Your introduction card.")

    async def say(it, text, **kw):
        send = it.followup.send if it.response.is_done() else it.response.send_message
        await send(text, ephemeral=True, allowed_mentions=NO_PINGS, **kw)

    async def save():
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)

    async def config_for(it, staff=None, module="community"):
        if it.guild is None:
            return await say(it, "Use this inside a server.")
        config = management.gcfg(it.guild.id)
        feature = "calendar" if module == "server_management" else "intros"
        if not module_on(config, module) or not features.on(config, feature):
            return await say(it, f"{module.replace('_', ' ').title()} is disabled in this server.")
        if staff and not getattr(it.user.guild_permissions, staff):
            return await say(it, f"You need {staff.replace('_', ' ').title()} to do that.")
        return config

    def find(config, message_id):
        return next((e for e in config.get("scheduled_events", [])
                     if str(message_id) in (str(e.get("message_id")), str(e.get("rsvp_message_id")))), None)

    async def pick(it, current: str):
        events = management.gcfg(it.guild_id).get("scheduled_events", []) if it.guild_id else []
        return [app_commands.Choice(name=str(e["title"])[:100], value=str(e["message_id"]))
                for e in events if current.casefold() in str(e["title"]).casefold()][:25]

    async def with_event(it, event_id, staff=None):
        config = await config_for(it, staff, "server_management")
        if config is None:
            return None
        event = find(config, event_id)
        if event is None:
            await say(it, "That event has started or was cancelled.")
        return event

    async def rsvp_for(it, event_id):
        event = await with_event(it, event_id)
        if event is None:
            return
        text = toggle_rsvp(event, str(it.user.id))
        await it.response.defer(ephemeral=True)
        await save()
        await say(it, text)

    class RsvpView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="I'm going / not going", style=discord.ButtonStyle.success, custom_id="nexus:rsvp")
        async def toggle(self, it: discord.Interaction, _button):
            await rsvp_for(it, it.message.id)

    @calendar.command(name="rsvp", description="Join or leave an event.")
    @app_commands.autocomplete(event=pick)
    async def rsvp(it: discord.Interaction, event: str):
        await rsvp_for(it, event)

    @calendar.command(name="who", description="See who is going.")
    @app_commands.autocomplete(event=pick)
    async def who(it: discord.Interaction, event: str):
        row = await with_event(it, event)
        if row is not None:
            names = " ".join(f"<@{u}>" for u in row.get("rsvps", [])[:80]) or "Nobody yet."
            await say(it, f"{len(row.get('rsvps', []))} going: {names}")

    @calendar.command(name="post", description="Staff: post an RSVP button and set a capacity.")
    @app_commands.autocomplete(event=pick)
    async def post(it: discord.Interaction, event: str, capacity: app_commands.Range[int, 0, 500] = 0):
        row = await with_event(it, event, "manage_events")
        if row is None:
            return
        await it.response.defer(ephemeral=True)
        limit = f"{capacity} places" if capacity else "No limit"
        try:
            message = await it.channel.send(f"**{row['title']}** starts <t:{int(row['timestamp'])}:F>. {limit}.",
                                            view=RsvpView(), allowed_mentions=NO_PINGS)
        except (discord.Forbidden, discord.HTTPException):
            return await say(it, "I couldn't post here. Check my channel permissions.")
        row["capacity"], row["rsvp_message_id"] = capacity, str(message.id)
        await save()
        await say(it, "RSVP button posted.")

    @calendar.command(name="board", description="Events and intro cards on the website.")
    async def board(it: discord.Interaction):
        if await config_for(it, module="server_management") is not None:
            await say(it, f"{site_url}/hub?guild_id={it.guild.id}")

    async def send_reminders():
        now, due = time.time(), []
        for guild in list(client.guilds):
            config = management.gcfg(guild.id)
            if not config.get("enabled_modules", {}).get("server_management", False) or not features.on(config, "calendar"):
                continue
            for e in config.get("scheduled_events", []):
                if e.get("rsvps") and not e.get("reminded") and 0 < e.get("timestamp", 0) - now <= REMIND_SECONDS:
                    e["reminded"] = True  # mark first so a restart or slow send cannot repeat it
                    due.append((guild, e))
        if not due:
            return
        await save()
        for guild, e in due:
            channel = guild.get_channel(int(e.get("channel_id") or 0))
            if channel is None:
                continue
            try:
                await channel.send(f"**{e['title']}** starts <t:{int(e['timestamp'])}:R>. "
                                   + " ".join(f"<@{u}>" for u in e["rsvps"][:80]),
                                   allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True))
            except (discord.Forbidden, discord.HTTPException):
                pass

    async def reminder_loop():
        while not client.is_closed():
            try:
                await send_reminders()
            except Exception:
                logging.getLogger("nexus.calendar").exception("Reminder pass failed")
            await asyncio.sleep(60)

    task = None

    async def on_ready():
        nonlocal task
        if task is None:
            client.add_view(RsvpView())
            task = asyncio.create_task(reminder_loop())

    client.add_listener(on_ready, "on_ready")

    # ---- intro cards ----
    def card_text(uid, card):
        lines = [f"**{discord.utils.escape_markdown(q)}**\n{discord.utils.escape_markdown(a)}" for q, a in card["answers"]]
        return f"Meet <@{uid}>\n" + "\n".join(lines)[:1800]

    async def publish(guild, settings, uid, card):
        channel = guild.get_channel(int(settings.get("channel_id") or 0))
        if channel is None:
            return False
        try:
            if card.get("message_id") and card.get("channel_id") == channel.id:
                try:
                    message = await channel.fetch_message(card["message_id"])
                    await message.edit(content=card_text(uid, card), allowed_mentions=NO_PINGS)
                    return True
                except discord.NotFound:
                    pass
            message = await channel.send(card_text(uid, card), allowed_mentions=NO_PINGS)
            card["message_id"], card["channel_id"] = message.id, channel.id
            return True
        except (discord.Forbidden, discord.HTTPException):
            return False

    async def submit(it, questions, answers):
        config = await config_for(it)
        if config is None:
            return
        await it.response.defer(ephemeral=True)
        uid = str(it.user.id)
        cards = config.setdefault("intro_cards", {})
        card = cards.setdefault(uid, {"public": False})
        card["name"] = it.user.display_name[:80]
        card["answers"] = [[q, a.strip()] for q, a in zip(questions, answers) if a.strip()]
        posted = await publish(it.guild, config.get("intro_settings", {}), uid, card)
        await save()
        await say(it, "Card saved and posted." if posted else "Card saved, but I couldn't post it in the intro channel.")

    @intro.command(name="setup", description="Staff: choose the intro channel and questions.")
    async def setup(it: discord.Interaction, channel: discord.TextChannel, question1: app_commands.Range[str, 2, 45],
                    question2: app_commands.Range[str, 2, 45] = "", question3: app_commands.Range[str, 2, 45] = ""):
        config = await config_for(it, "manage_guild")
        if config is None:
            return
        config["intro_settings"] = {"channel_id": channel.id,
                                    "questions": [q for q in (question1, question2, question3) if q]}
        await it.response.defer(ephemeral=True)
        await save()
        await say(it, "Intro cards are ready. Members can use /intro edit.")

    @intro.command(name="edit", description="Write or change your card.")
    async def edit(it: discord.Interaction):
        config = await config_for(it)
        if config is None:
            return
        questions = config.get("intro_settings", {}).get("questions", [])
        if not questions:
            return await say(it, "Staff need to run /intro setup first.")
        old = dict(config.get("intro_cards", {}).get(str(it.user.id), {}).get("answers", []))
        fields = [discord.ui.TextInput(label=q, default=old.get(q), required=False, max_length=300,
                                       style=discord.TextStyle.paragraph) for q in questions]
        modal = discord.ui.Modal(title="Your intro card")
        for field in fields:
            modal.add_item(field)

        async def done(submitted):
            await submit(submitted, questions, [f.value for f in fields])

        modal.on_submit = done
        await it.response.send_modal(modal)

    @intro.command(name="website", description="Show or hide your card on the website.")
    async def website(it: discord.Interaction, show: bool):
        config = await config_for(it)
        if config is None:
            return
        card = config.get("intro_cards", {}).get(str(it.user.id))
        if not card:
            return await say(it, "Create your card with /intro edit first.")
        card["public"] = show
        await it.response.defer(ephemeral=True)
        await save()
        await say(it, "Your card is visible on the website." if show else "Your card is hidden from the website.")

    @intro.command(name="delete", description="Delete your card.")
    async def delete(it: discord.Interaction):
        if it.guild is None:
            return await say(it, "Use this inside a server.")
        card = management.gcfg(it.guild.id).get("intro_cards", {}).pop(str(it.user.id), None)
        await it.response.defer(ephemeral=True)
        await save()
        if card and card.get("message_id"):
            try:
                channel = it.guild.get_channel(card["channel_id"])
                await (await channel.fetch_message(card["message_id"])).delete()
            except (AttributeError, discord.NotFound, discord.Forbidden, discord.HTTPException):
                return await say(it, "Card deleted here. Ask staff to remove the old Discord post.")
        await say(it, "Your card was deleted." if card else "You don't have a card.")

    return [calendar, intro], send_reminders
