"""Persistent fantasy raid hotbar and battle display."""
from __future__ import annotations

import random

import discord

from . import forge, raid_party

MOVES = {
    "pulse": ("Arcane Pulse", "✨", 0),
    "surge": ("Focused Surge", "🌟", 0),
    "ward": ("Ward", "🛡️", 0),
    "mend": ("Mend", "💚", 1),
    "veil": ("Mist Veil", "🌫️", 1),
    "rally": ("Rally", "📯", 1),
    "skill": ("Class Skill", "🌟", 1),
}
SUPPLIES = {"mend": 2, "veil": 1, "rally": 1}
MEND_HEAL, RALLY_HEAL, SURGE_WAIT = 40, 15, 2


def bar(value: int, maximum: int, width: int = 12) -> str:
    ratio = max(0.0, min(1.0, value / maximum)) if maximum else 0.0
    filled = max(1, round(ratio * width)) if ratio else 0
    block = "🟩" if ratio > .5 else "🟨" if ratio > .25 else "🟥"
    return block * filled + "⬛" * (width - filled)


def kit(player: dict) -> dict:
    return player.setdefault("kit", dict(SUPPLIES))


def heal(player: dict, amount: int) -> int:
    before = int(player.get("hp", 0))
    if before <= 0:
        return 0
    player["hp"] = min(int(player.get("max_hp", 100)), before + amount)
    return player["hp"] - before


def apply_action(raid: dict, player: dict, action: str, power: int, roll: int) -> tuple[int, str]:
    """Resolve one fictional ability turn."""
    round_no = int(raid.get("round", 1))
    if action in SUPPLIES and kit(player).get(action, 0) <= 0:
        raise ValueError("You're out of that support action for this raid.")
    if action == "surge" and round_no < int(player.get("surge_ready", 0)):
        raise ValueError(f"Focused Surge is recharging until round {player['surge_ready']}.")
    if action == "mend" and player["hp"] >= player.get("max_hp", 100):
        raise ValueError("You're already at full health.")
    scale = player.get("power", 1)
    if action == "skill":
        return raid_party.skill(raid, player, max(5, round((power + roll) * scale)))
    if action == "pulse":
        return max(5, min(900, round((power + roll) * scale))), "used Arcane Pulse"
    if action == "surge":
        player["surge_ready"] = round_no + SURGE_WAIT
        return max(5, min(900, round((power + roll) * 1.8 * scale))), "used Focused Surge"
    player["support"] = True
    if action == "ward":
        player["guard"] = True
        return 0, "raised a Ward"
    kit(player)[action] -= 1
    if action == "mend":
        return 0, f"used Mend (+{heal(player, MEND_HEAL)} HP)"
    if action == "veil":
        raid["veil"] = True
        return 0, "raised a Mist Veil"
    total = sum(heal(p, RALLY_HEAL) for p in raid["players"].values())
    return 0, f"used Rally (+{total} party HP)"


def battle_embed(raid: dict, names: dict) -> discord.Embed:
    hp, top = int(raid.get("boss_hp", 0)), int(raid.get("boss_max_hp", 1))
    embed = discord.Embed(
        title=f"✨ {raid.get('boss_name', 'Boss')} · Round {raid.get('round', 1)}",
        description=f"{bar(hp, top, 16)}\n**{hp:,} / {top:,} HP**",
        color=discord.Color.from_str("#376794"),
    )
    party = []
    for uid, player in list(raid.get("players", {}).items())[:12]:
        items = kit(player)
        mark = "💀" if player["hp"] <= 0 else "✅" if player.get("acted_round") == raid.get("round") else "⏳"
        party.append(
            f"{mark} **{discord.utils.escape_markdown(names.get(uid, 'Fighter'))[:24]}** "
            f"{bar(player['hp'], player.get('max_hp', 100), 8)} {player['hp']}\n"
            f"　💚{items['mend']} 🌫️{items['veil']} 📯{items['rally']}"
            + (" 🛡️" if player.get("guard") else "")
        )
    embed.add_field(name="Party", value="\n".join(party)[:1024] or "Nobody yet.", inline=False)
    hidden = len(raid.get("players", {})) - 12
    if hidden > 0:
        embed.add_field(name="More fighters", value=f"+{hidden}", inline=False)
    if raid.get("domain"):
        embed.add_field(name="🌌 Domain active", value=f"**{raid['domain']['name']}** · {raid['domain']['hits']} empowered hits left", inline=False)
    if forge.summary(raid):
        embed.add_field(name="On the boss", value=forge.summary(raid), inline=False)
    embed.add_field(name="Battle log", value="\n".join(raid.get("log", [])[-5:])[:1024] or "The fight begins.", inline=False)
    embed.set_footer(text="✅ acted · ⏳ your move · 💀 down")
    return embed


class BattleView(discord.ui.View):
    """Persistent fantasy ability hotbar."""

    def __init__(self, handler, techniques=None):
        super().__init__(timeout=None)
        for key, (label, emoji, row) in MOVES.items():
            style = discord.ButtonStyle.primary if row == 0 and key != "ward" else discord.ButtonStyle.secondary
            button = discord.ui.Button(
                label=label, emoji=emoji, row=row, style=style,
                custom_id=f"nexus:battle:{key}",
            )

            async def press(interaction, key=key):
                await handler(interaction, key, None)

            button.callback = press
            self.add_item(button)
        names = [str(name)[:100] for name in (techniques or {})][:25]
        select = discord.ui.Select(
            placeholder="✨ Technique abilities", row=2, custom_id="nexus:battle:technique",
            options=[discord.SelectOption(label=name) for name in names]
            or [discord.SelectOption(label="No techniques yet", value="__none__")],
        )

        async def chosen(interaction):
            picked = interaction.data["values"][0]
            await handler(interaction, "pulse", None if picked == "__none__" else picked)

        select.callback = chosen
        self.add_item(select)


# Boss phases and surprise events. Change the numbers here.
PHASE_POWER = {1: 1.0, 2: 1.25, 3: 1.5}
EVENT_CHANCE = 0.25


def phase(raid: dict) -> int:
    ratio = int(raid.get("boss_hp", 0)) / max(1, int(raid.get("boss_max_hp", 1)))
    return 1 if ratio > 2 / 3 else 2 if ratio > 1 / 3 else 3


def round_event(raid: dict) -> str:
    """Sometimes something happens between rounds. Returns the log line, or an empty string."""
    if random.random() >= EVENT_CHANCE:
        return ""
    if random.random() < 0.5:
        for player in raid["players"].values():
            heal(player, 10)
        return "🌧️ Healing rain restores 10 HP to the party."
    raid["veil"] = True
    return "💫 The boss stumbles and will miss its next attack."


TUTORIAL = """📖 **Forge your own technique** (Raid Workshop → Techniques)
**1. Base:** name it and set damage.
**2. Battle cry:** words shown every time it's used.
**3. Rules:** pick WHEN and THEN. Stack up to five.
  • Chance 25 → Bonus damage 100 = a 25% critical
  • Boss below 30 → Bonus damage 80 = a finisher
  • You below 40 → Heal yourself 25 = second wind
  • Every 3 uses → Freeze boss = a combo ender
**4. Domain:** give it a name and chant. After enough uses it expands and powers up the whole party.
Bosses can reward your technique so players unlock it."""


class AttackView(discord.ui.View):
    """The battle message stays clean: one button opens your private attack panel."""

    def __init__(self, open_panel):
        super().__init__(timeout=None)
        button = discord.ui.Button(label="Open attack panel", emoji="⚔️", style=discord.ButtonStyle.danger,
                                   custom_id="nexus:battle:panel")
        button.callback = open_panel
        self.add_item(button)
        book = discord.ui.Button(emoji="📖", style=discord.ButtonStyle.secondary, custom_id="nexus:battle:book")

        async def tutorial(interaction):
            await interaction.response.send_message(TUTORIAL, ephemeral=True)

        book.callback = tutorial
        self.add_item(book)
