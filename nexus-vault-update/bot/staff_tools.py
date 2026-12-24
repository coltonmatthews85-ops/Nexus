"""Server forms and one-click lockdown. Both belong to Server Management."""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time

import discord
from discord import app_commands

from . import features

log = logging.getLogger("nexus.staff")
STATUSES = ("Open", "Accepted", "Denied", "Closed")
STATE = {None: "inherit", True: "allow", False: "deny"}  # strings survive the cloud store; None would not
VALUE = {name: value for value, name in STATE.items()}
QUIET = discord.AllowedMentions.none()


def install(client, management):
    form = app_commands.Group(name="form", description="Applications, reports and signups.", guild_only=True)
    lock = app_commands.Group(name="lockdown", description="Lock several channels at once.", guild_only=True)

    async def say(it, text, **kw):
        send = it.followup.send if it.response.is_done() else it.response.send_message
        await send(text[:2000], ephemeral=True, allowed_mentions=QUIET, **kw)

    async def save():
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)

    async def config_for(it, permission=None):
        config = management.gcfg(it.guild.id)
        if not config.get("enabled_modules", {}).get("server_management", False):
            return await say(it, "Server Management is disabled in this server.")
        if permission and not getattr(it.user.guild_permissions, permission):
            return await say(it, f"You need {permission.replace('_', ' ').title()} to do that.")
        return config

    def names_of(key):
        async def complete(it, current: str):
            rows = management.gcfg(it.guild_id).get(key, {})
            return [app_commands.Choice(name=n, value=n) for n in sorted(rows) if current.lower() in n][:25]
        return complete

    # ---- forms ----
    @form.command(name="create", description="Staff: make a form. End a question with (optional) to skip it.")
    async def create(it: discord.Interaction, name: str, inbox: discord.TextChannel,
                     question1: app_commands.Range[str, 2, 56], question2: app_commands.Range[str, 2, 56] = "",
                     question3: app_commands.Range[str, 2, 56] = "", question4: app_commands.Range[str, 2, 56] = "",
                     question5: app_commands.Range[str, 2, 56] = ""):
        config = await config_for(it, "manage_guild")
        if config is None:
            return
        name, forms = name.strip().lower(), config.setdefault("forms", {})
        if not re.fullmatch(r"[a-z0-9_-]{2,32}", name) or (name not in forms and len(forms) >= 25):
            return await say(it, "Use 2-32 letters, numbers or hyphens. A server can have 25 forms.")
        questions = []
        for text in (question1, question2, question3, question4, question5):
            label = text.replace("(optional)", "").strip()[:45]
            if label:
                questions.append({"q": label, "required": "(optional)" not in text})
        if not questions:
            return await say(it, "Add at least one question.")
        forms[name] = {"questions": questions, "channel_id": str(inbox.id)}
        await it.response.defer(ephemeral=True)
        await save()
        await say(it, f"Form `{name}` saved. Members use /form open.")

    async def submit(it, name, answers):
        config = await config_for(it)
        if config is None:
            return
        if not features.on(config, "forms"):
            return await say(it, "Forms are switched off in this server.")
        spec = config.get("forms", {}).get(name)
        if spec is None:
            return await say(it, "That form no longer exists.")
        entries, uid = config.setdefault("form_entries", []), str(it.user.id)
        if any(e["form"] == name and e["user_id"] == uid and e["status"] == "Open" for e in entries):
            return await say(it, "You already have an open submission for this form.")
        entry = {"id": secrets.token_urlsafe(5), "form": name, "user_id": uid, "status": "Open", "at": int(time.time()),
                 "answers": [[q["q"], a.strip()] for q, a in zip(spec["questions"], answers)]}
        entries.append(entry)
        while len(entries) > 200:  # drop the oldest finished entry first
            entries.remove(next((e for e in entries if e["status"] != "Open"), entries[0]))
        await it.response.defer(ephemeral=True)
        await save()
        channel = it.guild.get_channel(int(spec["channel_id"]))
        body = "\n".join(f"**{discord.utils.escape_markdown(q)}**\n{discord.utils.escape_markdown(a) or '-'}" for q, a in entry["answers"])
        try:
            await channel.send(f"`{name}` from <@{uid}> · ID `{entry['id']}`\n{body}"[:2000], allowed_mentions=QUIET)
        except (AttributeError, discord.Forbidden, discord.HTTPException):
            return await say(it, f"Saved as `{entry['id']}`, but I couldn't post it to the staff channel.")
        await say(it, f"Sent. Your submission ID is `{entry['id']}`.")

    @form.command(name="open", description="Fill in a form.")
    @app_commands.autocomplete(name=names_of("forms"))
    async def open_form(it: discord.Interaction, name: str):
        config = await config_for(it)
        if config is None:
            return
        spec = config.get("forms", {}).get(name)
        if spec is None:
            return await say(it, "There is no form with that name.")
        modal = discord.ui.Modal(title=name[:45])
        fields = [discord.ui.TextInput(label=q["q"], required=q["required"], max_length=350,
                                       style=discord.TextStyle.paragraph) for q in spec["questions"]]
        for field in fields:
            modal.add_item(field)

        async def done(submitted):
            await submit(submitted, name, [f.value for f in fields])

        modal.on_submit = done
        await it.response.send_modal(modal)

    @form.command(name="inbox", description="Staff: list open submissions.")
    async def inbox_list(it: discord.Interaction):
        config = await config_for(it, "manage_guild")
        if config is None:
            return
        rows = [e for e in config.get("form_entries", []) if e["status"] == "Open"]
        text = "\n".join(f"`{e['id']}` {e['form']} · <@{e['user_id']}> · <t:{e['at']}:R>" for e in rows[:20])
        await say(it, f"{len(rows)} open\n{text}")

    @form.command(name="status", description="Staff: update a submission.")
    @app_commands.choices(status=[app_commands.Choice(name=s, value=s) for s in STATUSES])
    async def status(it: discord.Interaction, submission_id: str, status: str):
        config = await config_for(it, "manage_guild")
        if config is None:
            return
        entry = next((e for e in config.get("form_entries", []) if e["id"] == submission_id), None)
        if entry is None:
            return await say(it, "No submission has that ID.")
        entry["status"] = status
        await it.response.defer(ephemeral=True)
        await save()
        note = ""
        try:
            await it.guild.get_member(int(entry["user_id"])).send(f"Your `{entry['form']}` submission in {it.guild.name}: {status}.")
        except (AttributeError, discord.Forbidden, discord.HTTPException):
            note = " I couldn't message the member."
        await say(it, f"Marked {status}.{note}")

    @form.command(name="delete", description="Staff: delete a form (submissions are kept).")
    @app_commands.autocomplete(name=names_of("forms"))
    async def delete(it: discord.Interaction, name: str):
        config = await config_for(it, "manage_guild")
        if config is None:
            return
        removed = config.get("forms", {}).pop(name, None)
        await it.response.defer(ephemeral=True)
        await save()
        await say(it, "Deleted." if removed else "There is no form with that name.")

    # ---- lockdown ----
    async def restore(guild, config, reason):
        """Undo only what the lockdown changed. Returns the channels left alone or failed."""
        active, skipped, failed = config.get("lockdown_active"), [], {}
        if not active:
            return skipped
        for channel_id, before in active.get("previous", {}).items():
            channel = guild.get_channel(int(channel_id))
            if channel is None:
                continue
            overwrite = channel.overwrites_for(guild.default_role)
            if overwrite.send_messages is not False:
                skipped.append(channel.mention)  # someone changed it during the lockdown; keep their choice
                continue
            overwrite.send_messages = VALUE[before]
            try:
                await channel.set_permissions(guild.default_role, overwrite=None if overwrite.is_empty() else overwrite, reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                failed[channel_id] = before
                skipped.append(channel.mention)
        if failed:
            active["previous"], active["until"] = failed, time.time() + 300  # try again shortly
        else:
            config.pop("lockdown_active", None)
        config["lockdown_log"] = (config.get("lockdown_log", []) + [{"at": int(time.time()), "what": reason}])[-50:]
        await save()
        return skipped

    @lock.command(name="preset", description="Staff: save which channels a lockdown affects.")
    async def preset(it: discord.Interaction, name: str, channel1: discord.TextChannel,
                     channel2: discord.TextChannel | None = None, channel3: discord.TextChannel | None = None,
                     channel4: discord.TextChannel | None = None, channel5: discord.TextChannel | None = None):
        config = await config_for(it, "manage_channels")
        if config is None:
            return
        name, presets = name.strip().lower(), config.setdefault("lockdown_presets", {})
        if not re.fullmatch(r"[a-z0-9_-]{2,32}", name) or (name not in presets and len(presets) >= 10):
            return await say(it, "Use a short name. A server can have 10 presets.")
        chosen = dict.fromkeys(str(c.id) for c in (channel1, channel2, channel3, channel4, channel5) if c)
        presets[name] = list(chosen)
        await it.response.defer(ephemeral=True)
        await save()
        await say(it, f"Preset `{name}` covers {len(chosen)} channel(s).")

    @lock.command(name="start", description="Staff: stop @everyone posting in a preset's channels.")
    @app_commands.autocomplete(preset=names_of("lockdown_presets"))
    async def start(it: discord.Interaction, preset: str, minutes: app_commands.Range[int, 1, 1440], confirm: bool = False):
        config = await config_for(it, "manage_channels")
        if config is None:
            return
        channels = [c for c in map(lambda i: it.guild.get_channel(int(i)), config.get("lockdown_presets", {}).get(preset, [])) if c]
        if not channels:
            return await say(it, "That preset has no usable channels.")
        if config.get("lockdown_active"):
            return await say(it, "A lockdown is already active. End it first.")
        if any(not c.permissions_for(it.user).manage_channels for c in channels):
            return await say(it, "You can't manage every channel in that preset.")
        if not confirm:
            listed = " ".join(c.mention for c in channels)
            return await say(it, f"This will block @everyone from posting in {listed} for {minutes} min. Run it again with confirm: True.")
        previous = {str(c.id): STATE[c.overwrites_for(it.guild.default_role).send_messages] for c in channels}
        # Record first: if the bot stops halfway, the timer can still undo it.
        config["lockdown_active"] = {"preset": preset, "until": time.time() + minutes * 60, "previous": previous}
        config["lockdown_log"] = (config.get("lockdown_log", []) + [{"at": int(time.time()), "what": f"{preset} started by {it.user.id}"}])[-50:]
        await it.response.defer(ephemeral=True)
        await save()
        failed = []
        for channel in channels:
            overwrite = channel.overwrites_for(it.guild.default_role)
            overwrite.send_messages = False
            try:
                await channel.set_permissions(it.guild.default_role, overwrite=overwrite, reason=f"Lockdown {preset}")
            except (discord.Forbidden, discord.HTTPException):
                failed.append(channel.mention)
                previous.pop(str(channel.id))
        if failed:
            await save()
        warning = f" I could NOT lock: {' '.join(failed)}." if failed else ""
        await say(it, f"Lockdown active.{warning} Roles with their own allow can still post.")

    @lock.command(name="end", description="Staff: restore channels now.")
    async def end(it: discord.Interaction):
        config = await config_for(it, "manage_channels")
        if config is None:
            return
        if not config.get("lockdown_active"):
            return await say(it, "No lockdown is active.")
        await it.response.defer(ephemeral=True)
        skipped = await restore(it.guild, config, f"ended by {it.user.id}")
        await say(it, "Lockdown ended." + (f" Check these yourself: {' '.join(skipped)}" if skipped else ""))

    async def expire(now=None):
        for guild in list(client.guilds):
            config = management.gcfg(guild.id)
            # Runs even if the module was switched off, so channels never stay locked.
            if (config.get("lockdown_active") or {}).get("until", float("inf")) <= (now or time.time()):
                await restore(guild, config, "timer")

    async def loop():
        while not client.is_closed():
            try:
                await expire()
            except Exception:
                log.exception("Lockdown timer failed")
            await asyncio.sleep(30)

    task = None

    async def on_ready():
        nonlocal task
        if task is None:
            task = asyncio.create_task(loop())

    client.add_listener(on_ready, "on_ready")
    return [form, lock], expire
