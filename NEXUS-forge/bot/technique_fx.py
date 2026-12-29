"""Moveset effects. To add one: a row in EFFECTS, a branch in apply(), and the same key in raids.js."""
from __future__ import annotations

import random

EFFECTS = {
    "lifesteal": "🩸 heals you for 40% of the damage",
    "burn": "🔥 adds 10 damage to the next 3 hits on the boss",
    "crit": "⚡ 30% chance to hit twice as hard",
    "execute": "☠️ 80% stronger when the boss is below 30%",
    "shield": "🛡️ guards you while you strike",
    "party_heal": "🌿 heals the whole party 8 HP",
    "stun": "❄️ 30% chance the boss misses its attack",
}


def describe(technique: dict) -> str:
    if (technique.get("kit") or {}).get("script"):
        return "⚒️ forged technique"
    return EFFECTS.get(technique.get("effect"), "💠 pure damage")


def _preset(raid: dict, player: dict, technique: dict | None, damage: int) -> tuple[int, str]:
    """Adjust one hit. Returns (damage, extra log text)."""
    notes = []
    burn = raid.get("burn", 0)
    if damage and burn > 0:
        damage, raid["burn"] = damage + 10, burn - 1
        notes.append("🔥 burn")
    effect = (technique or {}).get("effect")
    if not damage or effect not in EFFECTS:
        return damage, " ".join(notes)

    def mend(target, amount):
        if target.get("hp", 0) > 0:
            target["hp"] = min(target.get("max_hp", 100), target["hp"] + amount)

    if effect == "lifesteal":
        mend(player, round(damage * .4))
        notes.append("🩸 life drained")
    elif effect == "burn":
        raid["burn"] = 3
        notes.append("🔥 boss set ablaze")
    elif effect == "crit" and random.random() < .3:
        damage *= 2
        notes.append("⚡ CRITICAL")
    elif effect == "execute" and raid.get("boss_hp", 0) < raid.get("boss_max_hp", 1) * .3:
        damage = round(damage * 1.8)
        notes.append("☠️ EXECUTE")
    elif effect == "shield":
        player["guard"] = True
        notes.append("🛡️ shielded")
    elif effect == "party_heal":
        for ally in raid.get("players", {}).values():
            mend(ally, 8)
        notes.append("🌿 party healed")
    elif effect == "stun" and random.random() < .3:
        raid["veil"] = True
        notes.append("❄️ boss frozen")
    return damage, " ".join(notes)


def _num(value, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(float(value))))
    except (TypeError, ValueError, OverflowError):
        return default


def _say(text) -> str:
    cleaned = " ".join(str(text or "").split())[:120]
    return cleaned.replace("@", "@\u200b").replace("*", "")


def _mend(target: dict, amount: int) -> None:
    if target.get("hp", 0) > 0:
        target["hp"] = min(target.get("max_hp", 100), target["hp"] + amount)


def _matches(rule: dict, raid: dict, player: dict, uses: int) -> bool:
    when, value = rule.get("when"), _num(rule.get("value"), 0, 100, 50)
    if when == "always":
        return True
    if when == "chance":
        return random.random() * 100 < value
    if when == "boss_below":
        return raid.get("boss_hp", 0) * 100 < raid.get("boss_max_hp", 1) * value
    if when == "me_below":
        return player.get("hp", 0) * 100 < player.get("max_hp", 100) * value
    if when == "every":
        return uses % max(1, value) == 0
    return False


def apply(raid: dict, player: dict, technique: dict | None, damage: int, name: str = "") -> tuple[int, str]:
    """Preset effect, then the builder's own rules, then any Domain. Numbers are clamped here."""
    damage, note = _preset(raid, player, technique, damage)
    notes = [note] if note else []
    if not damage:
        return damage, note
    base = damage
    if technique:
        uses = player.setdefault("uses", {})
        count = uses[name or "technique"] = uses.get(name or "technique", 0) + 1
        if technique.get("statement"):
            notes.append(f"“{_say(technique['statement'])}”")
        for rule in (technique.get("rules") or [])[:5]:
            if not isinstance(rule, dict) or not _matches(rule, raid, player, count):
                continue
            then, amount = rule.get("then"), _num(rule.get("amount"), 1, 500, 20)
            if then == "damage":
                damage += round(base * amount / 100)
            elif then == "heal_self":
                _mend(player, amount)
            elif then == "heal_party":
                for ally in raid.get("players", {}).values():
                    _mend(ally, amount)
            elif then == "shield":
                player["guard"] = True
            elif then == "freeze":
                raid["veil"] = True
            elif then == "burn":
                raid["burn"] = min(10, amount)
            else:
                continue
            notes.append(_say(rule.get("say")) or f"{then.replace('_', ' ')}!")
    domain = raid.get("domain")
    if domain:
        damage += round(base * domain["power"] / 100)
        if domain["effect"] == "heal":
            _mend(player, 10)
        elif domain["effect"] == "shield":
            player["guard"] = True
        domain["hits"] -= 1
        notes.append(f"🌌 {domain['name']}")
        if domain["hits"] <= 0:
            raid.pop("domain")
    own = (technique or {}).get("domain")
    if isinstance(own, dict) and own.get("name") and not domain:
        charge = player.setdefault("charge", {})
        key = name or "technique"
        charge[key] = charge.get(key, 0) + 1
        if charge[key] >= _num(own.get("charge"), 1, 10, 3):
            charge[key] = 0
            raid["domain"] = {"name": _say(own["name"])[:50], "power": _num(own.get("power"), 0, 300, 50),
                              "hits": _num(own.get("hits"), 1, 20, 4), "effect": own.get("effect", "")}
            notes.append(f"🌌 DOMAIN EXPANSION: {raid['domain']['name']}! “{_say(own.get('statement'))}”")
    return min(2000, damage), " ".join(notes)
