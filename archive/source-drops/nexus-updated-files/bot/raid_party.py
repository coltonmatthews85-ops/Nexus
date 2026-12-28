"""Character classes, raid levels and the pre-fight lobby. Tune the numbers in CLASSES."""
from __future__ import annotations

import discord

# key: (label, emoji, extra HP, damage multiplier, what Class Skill does)
CLASSES = {
    "tank": ("Tank", "🛡️", 60, 0.8, "Taunt: the boss attacks you, at half damage."),
    "healer": ("Healer", "💚", 10, 0.7, "Mend the weakest ally."),
    "damage": ("Damage", "⚔️", 0, 1.3, "Burst: a huge hit that needs 3 rounds to recharge."),
}


def raid_level(record: dict) -> int:
    return min(100, 1 + int((max(0, int(record.get("xp", 0))) / 100) ** 0.5))


def equip(player: dict, record: dict) -> None:
    """Apply class and raid level once, when the fight starts."""
    key = record.get("class") if record.get("class") in CLASSES else "damage"
    level = raid_level(record)
    hp = 100 + CLASSES[key][2] + 5 * (level - 1)
    player.update({"class": key, "level": level, "hp": hp, "max_hp": hp,
                   "power": CLASSES[key][3] * (1 + 0.03 * (level - 1))})


def skill(raid: dict, player: dict, power: int) -> tuple[int, str]:
    key, round_no = player.get("class", "damage"), int(raid.get("round", 1))
    if key == "tank":
        player["guard"] = player["support"] = True
        raid["taunt"] = next((uid for uid, p in raid["players"].items() if p is player), "")
        return 0, "taunted the boss"
    if key == "healer":
        hurt = [p for p in raid["players"].values() if 0 < p["hp"] < p.get("max_hp", 100)]
        if not hurt:
            raise ValueError("Nobody needs healing right now.")
        ally = min(hurt, key=lambda p: p["hp"] / p.get("max_hp", 100))
        before = ally["hp"]
        ally["hp"] = min(ally["max_hp"], before + 35 + 2 * player.get("level", 1))
        player["support"] = True
        return 0, f"healed an ally for {ally['hp'] - before} HP"
    if round_no < player.get("burst_ready", 0):
        raise ValueError(f"Burst recharges in round {player['burst_ready']}.")
    player["burst_ready"] = round_no + 3
    return round(power * 2.2), "unleashed a Burst"


def everyone_ready(raid: dict) -> bool:
    players = raid.get("players", {})
    return bool(players) and all(p.get("ready") for p in players.values())


def should_start(raid: dict, now: float) -> bool:
    return (raid.get("status") == "lobby" and bool(raid.get("players")) and bool(raid.get("ready_at"))
            and (now >= raid["ready_at"] or everyone_ready(raid)))


class LobbyView(discord.ui.View):
    def __init__(self, choose, ready, join):
        super().__init__(timeout=None)

        def add(label, emoji, style, cid, handler):
            button = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"nexus:lobby:{cid}")
            button.callback = handler
            self.add_item(button)

        add("Join", "➕", discord.ButtonStyle.primary, "join", join)
        for key, row in CLASSES.items():
            async def pick(interaction, key=key):
                await choose(interaction, key)
            add(row[0], row[1], discord.ButtonStyle.secondary, key, pick)
        add("Ready", "✅", discord.ButtonStyle.success, "ready", ready)


class JoinView(discord.ui.View):
    """The one button on a raid announcement."""

    def __init__(self, join):
        super().__init__(timeout=None)
        button = discord.ui.Button(label="Join raid", emoji="⚔️", style=discord.ButtonStyle.success,
                                   custom_id="nexus:announce:join")
        button.callback = join
        self.add_item(button)
