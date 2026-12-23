"""Raid battle kit, HP bars and hotbar. Tune the numbers in MOVES and SUPPLIES."""
from __future__ import annotations

import discord

# key: (button label, emoji, row)
MOVES = {"strike": ("Strike", "🗡️", 0), "heavy": ("Heavy Blow", "💥", 0), "guard": ("Guard", "🛡️", 0),
         "potion": ("Potion", "🧪", 1), "smoke": ("Smoke Bomb", "💨", 1), "horn": ("Rally Horn", "📯", 1)}
# Free for every fighter in every raid; nothing is taken from saved inventory.
SUPPLIES = {"potion": 2, "smoke": 1, "horn": 1}
POTION_HEAL, HORN_HEAL, HEAVY_WAIT = 40, 15, 2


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
    """Use one turn. Returns (damage to boss, description). Raises ValueError if not allowed."""
    round_no = int(raid.get("round", 1))
    if action in SUPPLIES:
        if kit(player).get(action, 0) <= 0:
            raise ValueError("You're out of that item for this raid.")
    if action == "heavy" and round_no < int(player.get("heavy_ready", 0)):
        raise ValueError(f"Heavy Blow is recharging until round {player['heavy_ready']}.")
    if action == "potion" and player["hp"] >= player.get("max_hp", 100):
        raise ValueError("You're already at full health.")

    if action == "strike":
        return max(5, min(500, power + roll)), "attacked"
    if action == "heavy":
        player["heavy_ready"] = round_no + HEAVY_WAIT
        return max(5, min(500, round((power + roll) * 1.8))), "landed a Heavy Blow"

    player["support"] = True  # support turns still earn victory rewards
    if action == "guard":
        player["guard"] = True
        return 0, "raised their guard"
    kit(player)[action] -= 1
    if action == "potion":
        return 0, f"drank a potion (+{heal(player, POTION_HEAL)} HP)"
    if action == "smoke":
        raid["smoke"] = True
        return 0, "threw a Smoke Bomb"
    total = sum(heal(p, HORN_HEAL) for p in raid["players"].values())
    return 0, f"blew the Rally Horn (+{total} party HP)"


def battle_embed(raid: dict, names: dict) -> discord.Embed:
    hp, top = int(raid.get("boss_hp", 0)), int(raid.get("boss_max_hp", 1))
    embed = discord.Embed(title=f"⚔️ {raid.get('boss_name', 'Boss')} · Round {raid.get('round', 1)}",
                          description=f"{bar(hp, top, 16)}\n**{hp:,} / {top:,} HP**",
                          color=discord.Color.from_str("#376794"))
    party = []
    for uid, player in list(raid.get("players", {}).items())[:12]:
        items = kit(player)
        mark = "💀" if player["hp"] <= 0 else "✅" if player.get("acted_round") == raid.get("round") else "⏳"
        party.append(f"{mark} **{discord.utils.escape_markdown(names.get(uid, 'Fighter'))[:24]}** "
                     f"{bar(player['hp'], player.get('max_hp', 100), 8)} {player['hp']}\n"
                     f"　🧪{items['potion']} 💨{items['smoke']} 📯{items['horn']}" + (" 🛡️" if player.get("guard") else ""))
    embed.add_field(name="Party", value="\n".join(party)[:1024] or "Nobody yet.", inline=False)
    hidden = len(raid.get("players", {})) - 12
    if hidden > 0:
        embed.add_field(name="More fighters", value=f"+{hidden}", inline=False)
    embed.add_field(name="Battle log", value="\n".join(raid.get("log", [])[-5:])[:1024] or "The fight begins.", inline=False)
    embed.set_footer(text="✅ acted · ⏳ your move · 💀 down")
    return embed


class BattleView(discord.ui.View):
    """Persistent hotbar. handler(interaction, action, technique) resolves the turn."""

    def __init__(self, handler, techniques=None):
        super().__init__(timeout=None)
        for key, (label, emoji, row) in MOVES.items():
            style = discord.ButtonStyle.danger if row == 0 and key != "guard" else discord.ButtonStyle.secondary
            button = discord.ui.Button(label=label, emoji=emoji, row=row, style=style, custom_id=f"nexus:battle:{key}")

            async def press(interaction, key=key):
                await handler(interaction, key, None)

            button.callback = press
            self.add_item(button)
        names = [str(n)[:100] for n in (techniques or {})][:25]
        select = discord.ui.Select(placeholder="✨ Technique moves", row=2, custom_id="nexus:battle:technique",
                                   options=[discord.SelectOption(label=n) for n in names]
                                   or [discord.SelectOption(label="No techniques yet", value="__none__")])

        async def chosen(interaction):
            picked = interaction.data["values"][0]
            await handler(interaction, "strike", None if picked == "__none__" else picked)

        select.callback = chosen
        self.add_item(select)
