"""One-screen builder for self-role (reaction role) menus."""
from __future__ import annotations

import discord

MAX_ROLES = 20
RISKY = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks", "manage_messages",
         "ban_members", "kick_members", "moderate_members", "mention_everyone")


def is_risky(role) -> bool:
    return any(getattr(role.permissions, name) for name in RISKY)


def problem_with(role, actor) -> str | None:
    """Why this role can't be offered to everyone, or None."""
    guild = role.guild
    if role.is_default() or role.managed:
        return "is managed by Discord or an integration"
    if is_risky(role):
        return "has staff permissions"
    if role >= guild.me.top_role:
        return "is above the NEXUS role"
    if actor.id != guild.owner_id and role >= actor.top_role:
        return "is not below your highest role"
    return None


def read_labels(text: str, roles) -> dict[int, tuple[str | None, str]]:
    """One line per role, in order: an optional emoji, then the button name."""
    result = {}
    for role, line in zip(roles, text.splitlines()):
        first, _, rest = line.strip().partition(" ")
        emoji = first if first and (first.startswith("<") or not any(c.isalnum() for c in first)) else None
        label = (rest if emoji else line).strip()[:80] or role.name[:80]
        result[role.id] = (emoji, label)
    return result


class TextModal(discord.ui.Modal, title="Menu text"):
    def __init__(self, builder):
        super().__init__()
        self.builder = builder
        self.heading = discord.ui.TextInput(label="Title", default=builder.heading, max_length=100)
        self.body = discord.ui.TextInput(label="Instructions", default=builder.body, max_length=500,
                                         style=discord.TextStyle.paragraph, required=False)
        self.add_item(self.heading)
        self.add_item(self.body)

    async def on_submit(self, interaction):
        self.builder.heading, self.builder.body = self.heading.value, self.body.value
        await self.builder.redraw(interaction)


class LabelsModal(discord.ui.Modal, title="Button names and emojis"):
    def __init__(self, builder):
        super().__init__()
        self.builder = builder
        lines = [" ".join(filter(None, builder.labels.get(r.id, (None, r.name)))) for r in builder.roles]
        self.lines = discord.ui.TextInput(label="One line per role: emoji then name", default="\n".join(lines)[:2000],
                                          style=discord.TextStyle.paragraph, max_length=2000)
        self.add_item(self.lines)

    async def on_submit(self, interaction):
        self.builder.labels = read_labels(self.lines.value, self.builder.roles)
        await self.builder.redraw(interaction)


class Builder(discord.ui.View):
    def __init__(self, actor, channel, button_class, post):
        super().__init__(timeout=900)
        self.actor_id, self.channel = actor.id, channel
        self.button_class, self.post_message = button_class, post
        self.roles, self.labels, self.required, self.only_one = [], {}, None, False
        self.heading, self.body = "Choose your roles", "Press a button to add a role. Press it again to remove it."
        self.pick_roles = discord.ui.RoleSelect(placeholder=f"1. Pick the roles (up to {MAX_ROLES})", max_values=MAX_ROLES, row=0)
        self.pick_channel = discord.ui.ChannelSelect(
            placeholder="2. Pick the channel to post in", row=1,
            channel_types=[discord.ChannelType.text, discord.ChannelType.news])
        self.pick_required = discord.ui.RoleSelect(placeholder="Optional: role needed to use this menu", min_values=0, row=2)
        self.pick_roles.callback, self.pick_channel.callback, self.pick_required.callback = (
            self._roles, self._channel, self._required)
        for item in (self.pick_roles, self.pick_channel, self.pick_required):
            self.add_item(item)
        self._sync()

    async def interaction_check(self, interaction):
        if interaction.user.id != self.actor_id:
            await interaction.response.send_message("Open your own with `/reaction-roles`.", ephemeral=True)
            return False
        return True

    async def _roles(self, interaction):
        refused = [f"{r.mention} {why}" for r in self.pick_roles.values if (why := problem_with(r, interaction.user))]
        self.roles = [r for r in self.pick_roles.values if not problem_with(r, interaction.user)]
        await self.redraw(interaction, "Left out: " + "; ".join(refused) if refused else "")

    async def _channel(self, interaction):
        self.channel = interaction.guild.get_channel(self.pick_channel.values[0].id)
        await self.redraw(interaction)

    async def _required(self, interaction):
        self.required = next(iter(self.pick_required.values), None)
        await self.redraw(interaction)

    def _sync(self):
        self.post.disabled = not (self.roles and self.channel)
        self.names.disabled = not self.roles
        self.mode.label = "Members can pick: one" if self.only_one else "Members can pick: any"

    def preview(self, note="") -> discord.Embed:
        lines = []
        for role in self.roles:
            emoji, label = self.labels.get(role.id, (None, role.name))
            lines.append(f"{emoji or '•'} **{label}**  {role.mention}")
        embed = discord.Embed(title=self.heading, color=discord.Color.from_str("#376794"),
                              description="\n".join([self.body, "", *lines]).strip())
        if self.only_one:
            embed.set_footer(text="You can hold one of these at a time.")
        if self.required:
            embed.add_field(name="Needed to use this menu", value=self.required.mention)
        if note:
            embed.add_field(name="Note", value=note[:1024], inline=False)
        return embed

    def status(self) -> str:
        if not self.roles:
            return "**Preview.** Start by picking roles."
        return f"**Preview.** Posting to {self.channel.mention}." if self.channel else "**Preview.** Now pick a channel."

    async def redraw(self, interaction, note=""):
        self._sync()
        await interaction.response.edit_message(content=self.status(), embed=self.preview(note), view=self)

    @discord.ui.button(label="Edit text", style=discord.ButtonStyle.secondary, row=3)
    async def text(self, interaction, _button):
        await interaction.response.send_modal(TextModal(self))

    @discord.ui.button(label="Names and emojis", style=discord.ButtonStyle.secondary, row=3)
    async def names(self, interaction, _button):
        await interaction.response.send_modal(LabelsModal(self))

    @discord.ui.button(label="Members can pick: any", style=discord.ButtonStyle.secondary, row=3)
    async def mode(self, interaction, _button):
        self.only_one = not self.only_one
        await self.redraw(interaction)

    @discord.ui.button(label="Post menu", style=discord.ButtonStyle.success, row=4)
    async def post(self, interaction, _button):
        # Roles may have changed while the builder was open.
        bad = [r.mention for r in self.roles if problem_with(r, interaction.user)]
        if bad:
            return await self.redraw(interaction, "These can no longer be offered: " + ", ".join(bad))
        allowed = self.channel.permissions_for(interaction.guild.me)
        if not (allowed.view_channel and allowed.send_messages and allowed.embed_links):
            return await self.redraw(interaction, "NEXUS needs View Channel, Send Messages and Embed Links there.")
        await interaction.response.defer()
        view = discord.ui.View(timeout=None)
        for role in self.roles:
            emoji, label = self.labels.get(role.id, (None, role.name[:80]))
            view.add_item(self.button_class(role_id=role.id, label=label, emoji=emoji, only_one=self.only_one,
                                            req_role_id=self.required.id if self.required else None))
        try:
            await self.post_message(self.channel, embed=self.preview(), view=view)
        except discord.HTTPException:
            return await interaction.edit_original_response(
                content="**Discord rejected the menu.** Check each emoji under Names and emojis, then try again.", view=self)
        self.stop()
        await interaction.edit_original_response(content=f"Posted in {self.channel.mention}.", embed=None, view=None)


async def open_builder(interaction, channel, button_class, post):
    if not interaction.user.guild_permissions.manage_roles:
        return await interaction.response.send_message("You need **Manage Roles** to make a role menu.", ephemeral=True)
    if not interaction.guild.me.guild_permissions.manage_roles:
        return await interaction.response.send_message("Give NEXUS **Manage Roles** first.", ephemeral=True)
    builder = Builder(interaction.user, channel, button_class, post)
    await interaction.response.send_message(builder.status(), embed=builder.preview(), view=builder, ephemeral=True)
