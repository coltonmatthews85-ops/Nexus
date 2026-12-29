"""Runs forged techniques inside a raid. All state is plain JSON stored on the raid and player dicts."""
from __future__ import annotations

import math
import random

from . import nxl
from .forge_script import VOWS, ScriptError, analyze, parse

DEFAULT_LIMIT = 2000          # most damage/healing one action may do; admins can change it per server
NO_LIMIT = 1_000_000_000
MAX_STEPS = 400               # work one event may do
MAX_STATUSES, MAX_VARS = 20, 30
ENERGY_MAX, ENERGY_PER_ROUND = 100, 10


def script_of(technique) -> str:
    kit = technique.get("kit") if isinstance(technique, dict) else None
    return str(kit.get("script") or "") if isinstance(kit, dict) else ""


def limit_of(config: dict) -> int:
    value = config.get("forge_limit", DEFAULT_LIMIT)
    return NO_LIMIT if value == 0 else max(1, min(NO_LIMIT, int(value)))


def _clean(text: str) -> str:
    return " ".join(str(text).split()).replace("@", "@\u200b").replace("*", "").replace("<", "‹")[:80]


def _number(value) -> float:
    if isinstance(value, str) or not math.isfinite(value):
        return 0.0
    return max(-1e9, min(1e9, value))


def _state(raid: dict) -> dict:
    return raid.setdefault("forge", {})


def _mine(player: dict) -> dict:
    return player.setdefault("forge", {})


def energy(raid: dict, player: dict) -> int:
    mine, now = _mine(player), int(raid.get("round", 1))
    value = min(ENERGY_MAX, mine.get("energy", 50) + ENERGY_PER_ROUND * max(0, now - mine.get("energy_round", now)))
    mine["energy"], mine["energy_round"] = value, now
    return value


def check(raid: dict, player: dict, technique: dict, name: str) -> dict:
    """Raise ValueError if the technique can't be used now; changes nothing that matters."""
    if is_nxl(script_of(technique)):
        return nxl.parse(script_of(technique))
    program = parse(script_of(technique))
    mine, now = _mine(player), int(raid.get("round", 1))
    if now < mine.get("ready", {}).get(name, 0):
        raise ValueError(f"{name} is recharging until round {mine['ready'][name]}.")
    if "once" in program["vows"] and mine.get("uses", {}).get(name):
        raise ValueError(f"Your vow allows {name} only once per raid.")
    if "desperate" in program["vows"] and player.get("hp", 0) * 100 >= player.get("max_hp", 100) * 40:
        raise ValueError(f"Your vow only allows {name} below 40% HP.")
    if energy(raid, player) < program["cost"]:
        raise ValueError(f"{name} needs {program['cost']} energy; you have {energy(raid, player)}.")
    return program


def is_nxl(script: str) -> bool:
    return any("<<" in line.split("//")[0] or line.lstrip().startswith("@") for line in script.splitlines())


def inspect(script: str) -> dict:
    """Rank card for either script language."""
    if is_nxl(script):
        nxl.parse(script)
        return {"score": 0, "rank": "NXL", "rank_bonus": 0, "vow_bonus": 0, "vows": []}
    program = parse(script)
    return {**analyze(program), "vows": [VOWS[v][1] for v in program["vows"]]}


def _nxl_apply(raid, player, program, trigger, limit, refs):
    """Run one NXL trigger. Returns damage to the boss; changes only the caster."""
    hp, top = player.get("hp", 0), player.get("max_hp", 100)
    boss, most = raid.get("boss_hp", 0), max(1, raid.get("boss_max_hp", 1))
    phase = 1 if boss * 3 > most * 2 else 2 if boss * 3 > most else 3
    power = energy(raid, player)
    scopes = {"c": {"hp": hp, "mhp": top, "r": power}, "t": {"hp": boss, "mhp": most},
              "r": {"phase": phase, "round": raid.get("round", 1)}}
    refs = {"hp": hp, "mhp": top, "r": power, "mr": ENERGY_MAX, **refs}
    damage = 0
    for effect in nxl.run(program, trigger, scopes, refs):
        op, amount = effect["op"], min(limit, effect["amount"])
        if op == "damage" and effect["target"] == "t":
            damage += amount
        elif effect["target"] != "c":
            continue
        elif op in ("heal", "lifesteal") and player.get("hp", 0) > 0:
            player["hp"] = min(top, player["hp"] + amount)
            player["support"] = True
        elif op == "shield":
            _mine(player)["shield"] = min(limit, _mine(player).get("shield", 0) + amount)
            player["support"] = True
        elif op == "resource":
            _mine(player)["energy"] = min(ENERGY_MAX, energy(raid, player) + amount)
    return damage


def _use_nxl(raid, player, program, technique, name, scale, limit):
    _mine(player)["stance"], _mine(player)["stance_name"] = script_of(technique), name
    base = int(technique.get("damage", 30))
    refs = {"d": base, "md": base}
    total = sum(_nxl_apply(raid, player, program, t, limit, refs) for t in ("M", "H"))
    damage = int(min(limit, total * scale * _exposed(raid)))
    if not damage:
        player["support"] = True
    return damage, ""


def _hurt_nxl(raid, player, incoming, limit):
    mine = _mine(player)
    program = nxl.parse(mine["stance"])
    _nxl_apply(raid, player, program, "D_PRE", limit, {"d": incoming})
    absorbed = min(incoming, mine.get("shield", 0))
    mine["shield"] = mine.get("shield", 0) - absorbed
    taken, counter = incoming - absorbed, 0
    if 0 < taken < player.get("hp", 0):
        # Heal as if the hit already landed; the caller subtracts it afterwards.
        after = {**player, "hp": player["hp"] - taken}
        counter = _nxl_apply(raid, after, program, "D", limit, {"d": taken})
        player["hp"], player["forge"] = after["hp"] + taken, after["forge"]
    note = f"shield absorbed {absorbed}" if absorbed else ""
    return taken, int(min(limit, counter * _exposed(raid))), note


class _Run:
    """One event of one technique."""

    def __init__(self, raid, player, program, name, limit, *, taken=0):
        self.raid, self.player, self.program, self.name, self.limit = raid, player, program, name, limit
        self.hits, self.block, self.taken = 0.0, 0.0, taken
        self.notes, self.steps, self.expanded = [], 0, False

    # -- helpers
    def statuses(self, who: str) -> dict:
        holder = _state(self.raid) if who == "boss" else _mine(self.player)
        return holder.setdefault("boss" if who == "boss" else "status", {})

    def living(self):
        return [p for p in self.raid.get("players", {}).values() if p.get("hp", 0) > 0]

    def targets(self, who):
        if who == "self":
            return [self.player]
        if who == "party":
            return self.living()
        return sorted(self.living(), key=lambda p: p["hp"] / max(1, p.get("max_hp", 100)))[:1]

    # -- expressions
    def value(self, node):
        kind = node[0]
        if kind in ("num", "str"):
            return node[1]
        if kind == "var":
            return _mine(self.player).get("vars", {}).get(self.name, {}).get(node[1], 0)
        if kind == "neg":
            return -_number(self.value(node[1]))
        if kind == "not":
            return float(not self.value(node[1]))
        if kind == "op":
            _, op, left, right = node
            if op == "and":
                return float(bool(self.value(left)) and bool(self.value(right)))
            if op == "or":
                return float(bool(self.value(left)) or bool(self.value(right)))
            a, b = self.value(left), self.value(right)
            if op == "==":
                return float(a == b)
            if op == "!=":
                return float(a != b)
            a, b = _number(a), _number(b)
            if op in ("<", ">", "<=", ">="):
                return float({"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op])
            if op in ("/", "%"):
                return _number(a / b if op == "/" else a % b) if b else 0.0
            return _number(a + b if op == "+" else a - b if op == "-" else a * b)
        return self.call(node[1], [self.value(a) for a in node[2]])

    def call(self, name, args):
        player, raid = self.player, self.raid
        if name == "chance":
            return float(random.random() * 100 < _number(args[0]))
        if name == "roll":
            low, high = sorted(int(_number(a)) for a in args)
            return float(random.randint(low, high))
        if name in ("min", "max"):
            return (min if name == "min" else max)(_number(args[0]), _number(args[1]))
        if name == "hp":
            return float(player.get("hp", 0))
        if name == "hp_pct":
            if args[0] == "boss":
                return raid.get("boss_hp", 0) * 100 / max(1, raid.get("boss_max_hp", 1))
            return player.get("hp", 0) * 100 / max(1, player.get("max_hp", 100))
        if name == "round":
            return float(raid.get("round", 1))
        if name == "uses":
            return float(_mine(player).get("uses", {}).get(self.name, 0))
        if name in ("stacks", "has"):
            found = self.statuses("boss" if args[0] == "boss" else "self").get(str(args[1]))
            count = found["stacks"] if found else 0
            return float(count if name == "stacks" else count > 0)
        if name == "party":
            return float(len(raid.get("players", {})))
        if name == "downed":
            return float(len(raid.get("players", {})) - len(self.living()))
        if name == "energy":
            return float(energy(raid, player))
        return float(self.taken)

    def amount(self, node) -> int:
        return int(max(0, min(self.limit, _number(self.value(node)))))

    # -- statements
    def run(self, statements):
        for statement in statements:
            self.steps += 1
            if self.steps > MAX_STEPS:
                return
            self.do(statement)

    def do(self, statement):
        kind, player = statement[0], self.player
        if kind == "hit":
            self.hits += self.amount(statement[1])
        elif kind in ("heal", "shield"):
            if "no_healing" in self.program["vows"]:
                return
            amount = self.amount(statement[2])
            for target in self.targets(statement[1]):
                if target.get("hp", 0) <= 0:
                    continue
                if kind == "heal":
                    target["hp"] = min(target.get("max_hp", 100), target["hp"] + amount)
                else:
                    pool = _mine(target)
                    pool["shield"] = min(self.limit, pool.get("shield", 0) + amount)
            player["support"] = True
        elif kind == "stun":
            state = _state(self.raid)
            turns = min(3, self.amount(statement[1]))
            if turns and not state.get("stun") and int(self.raid.get("round", 1)) > state.get("immune", 0):
                state["stun"] = turns
                self.notes.append(f"💫 boss stunned for {turns}")
            elif turns:
                self.notes.append("the boss resists the stun")
        elif kind == "apply":
            _, who, tag, stats, turns = statement
            tag, turns = _clean(tag)[:40], min(20, self.amount(turns))
            numbers = {key: self.amount(node) for key, node in stats.items()}
            if "no_healing" in self.program["vows"]:
                numbers.pop("heal", None)
            if not tag or not turns:
                return
            holders = [_state(self.raid).setdefault("boss", {})] if who == "boss" else [
                _mine(p).setdefault("status", {}) for p in ([player] if who == "self" else self.living())]
            for held in holders:
                old = held.get(tag)
                if old is None and len(held) >= MAX_STATUSES:
                    continue
                top = max(1, min(99, numbers.get("max", old["max"] if old else 1)))
                held[tag] = {**{k: v for k, v in numbers.items() if k != "max"}, "max": top, "left": turns,
                             "stacks": min(top, (old["stacks"] if old else 0) + 1), "by": self.owner()}
        elif kind == "remove":
            self.statuses(statement[1]).pop(_clean(statement[2])[:40], None)
        elif kind == "energy":
            value = energy(self.raid, player) + int(_number(self.value(statement[1])))
            _mine(player)["energy"] = max(0, min(ENERGY_MAX, value))
        elif kind == "pay":
            if player.get("hp", 0) > 0:
                player["hp"] = max(1, player["hp"] - self.amount(statement[1]))
        elif kind == "block":
            self.block = max(self.block, min(90, self.amount(statement[1])))
        elif kind == "say":
            if len(self.notes) < 6:
                self.notes.append(f"“{_clean(statement[1])}”")
        elif kind == "set":
            names = _mine(player).setdefault("vars", {}).setdefault(self.name, {})
            if statement[1] in names or len(names) < MAX_VARS:
                value = self.value(statement[2])
                names[statement[1]] = value if isinstance(value, str) else _number(value)
        elif kind == "if":
            self.run(statement[2] if self.value(statement[1]) else statement[3])
        elif kind == "repeat":
            for _ in range(int(max(0, min(20, _number(self.value(statement[1])))))):
                self.steps += 1
                if self.steps > MAX_STEPS:
                    return
                self.run(statement[2])
        elif kind == "expand" and self.program["domain"] and not _state(self.raid).get("domain"):
            domain = self.program["domain"]
            _state(self.raid)["domain"] = {"name": _clean(domain["name"]), "left": domain["rounds"],
                                           "by": self.owner(), "technique": self.name,
                                           "script": self.script}
            self.notes.append(f"🌌 DOMAIN: {_clean(domain['name'])}!")

    def owner(self) -> str:
        return next((uid for uid, p in self.raid.get("players", {}).items() if p is self.player), "")

    script = ""


def _multiplier(program, player, scale=1.0) -> float:
    info = analyze(program)
    boost = sum(s.get("boost", 0) * s["stacks"] for s in _mine(player).get("status", {}).values())
    return scale * (1 + info["vow_bonus"] + info["rank_bonus"] + boost / 100)


def _exposed(raid) -> float:
    return 1 + sum(s.get("expose", 0) * s["stacks"] for s in _state(raid).get("boss", {}).values()) / 100


def _domain_event(raid, event, limit, *, taken=0):
    domain = _state(raid).get("domain")
    if not domain:
        return None
    owner = raid.get("players", {}).get(domain["by"])
    if owner is None or owner.get("hp", 0) <= 0:
        return None
    program = parse(domain["script"])
    body = (program["domain"] or {}).get("on", {}).get(event)
    if not body:
        return None
    run = _Run(raid, owner, program, domain["technique"], limit, taken=taken)
    run.script = domain["script"]
    run.run(body)
    return run


def use(raid: dict, player: dict, technique: dict, name: str, scale: float = 1.0,
        limit: int = DEFAULT_LIMIT) -> tuple[int, str]:
    """Use a technique. Returns (damage to the boss, log text). The caller subtracts the damage."""
    program = check(raid, player, technique, name)
    if "rules" in program:
        return _use_nxl(raid, player, program, technique, name, scale, limit)
    mine, now = _mine(player), int(raid.get("round", 1))
    mine["energy"] = energy(raid, player) - program["cost"]
    cooldown = program["cooldown"] + (2 if "slow" in program["vows"] else 0)
    if cooldown:
        mine.setdefault("ready", {})[name] = now + cooldown + 1
    uses = mine.setdefault("uses", {})
    uses[name] = uses.get(name, 0) + 1
    mine["stance"] = script_of(technique)
    mine["stance_name"] = name
    if "blood" in program["vows"]:
        player["hp"] = max(1, player.get("hp", 0) - round(player.get("max_hp", 100) * 0.15))
    run = _Run(raid, player, program, name, limit)
    run.script = script_of(technique)
    run.run(program["on"]["use"])
    total, notes = run.hits, run.notes
    inside = _domain_event(raid, "use", limit)
    if inside:
        total, notes = total + inside.hits, notes + inside.notes
    damage = int(min(limit, total * _multiplier(program, player, scale) * _exposed(raid)))
    if not damage:
        player["support"] = True
    return damage, " · ".join(notes)


def boss_stunned(raid: dict) -> bool:
    state = _state(raid)
    if state.get("stun", 0) <= 0:
        return False
    state["stun"] -= 1
    if not state["stun"]:
        state["immune"] = int(raid.get("round", 1)) + 1
    return True


def weaken(raid: dict, incoming: int) -> int:
    cut = min(90, sum(s.get("weaken", 0) * s["stacks"] for s in _state(raid).get("boss", {}).values()))
    return round(incoming * (1 - cut / 100))


def hurt(raid: dict, player: dict, incoming: int, limit: int = DEFAULT_LIMIT) -> tuple[int, int, str]:
    """The boss hits a player. Returns (damage taken, counter damage to the boss, log text)."""
    mine, counter, notes, block = _mine(player), 0, [], 0
    if mine.get("stance"):
        if is_nxl(mine["stance"]):
            return _hurt_nxl(raid, player, incoming, limit)
        program = parse(mine["stance"])
        if program["on"].get("hurt"):
            run = _Run(raid, player, program, mine["stance_name"], limit, taken=incoming)
            run.script = mine["stance"]
            run.run(program["on"]["hurt"])
            block, notes = run.block, run.notes
            counter = int(min(limit, run.hits * _multiplier(program, player) * _exposed(raid)))
    incoming = round(incoming * (1 - block / 100))
    absorbed = min(incoming, mine.get("shield", 0))
    if absorbed:
        mine["shield"] -= absorbed
        notes.append(f"shield absorbed {absorbed}")
    return incoming - absorbed, counter, " · ".join(notes)


def end_round(raid: dict, limit: int = DEFAULT_LIMIT) -> tuple[int, list[str]]:
    """Damage and healing over time, summons and domains. Runs once per round."""
    state, now = _state(raid), int(raid.get("round", 1))
    if state.get("ticked") == now:
        return 0, []
    state["ticked"] = now
    total, lines, players = 0, [], raid.get("players", {})

    def credit(uid, damage):
        if uid in players:
            players[uid]["damage"] = players[uid].get("damage", 0) + damage

    def age(held):
        for tag, status in list(held.items()):
            status["left"] -= 1
            if status["left"] <= 0:
                del held[tag]

    boss = state.get("boss", {})
    for tag, status in boss.items():
        damage = min(limit, status.get("damage", 0) * status["stacks"])
        if damage:
            total += damage
            credit(status.get("by"), damage)
            lines.append(f"☠️ {tag} deals {damage}")
    for uid, player in players.items():
        held = _mine(player).get("status", {})
        if player.get("hp", 0) > 0:
            for tag, status in held.items():
                damage = min(limit, status.get("damage", 0) * status["stacks"])
                if damage:
                    total += damage
                    credit(uid, damage)
                    lines.append(f"👥 {tag} strikes for {damage}")
                if status.get("heal"):
                    player["hp"] = min(player.get("max_hp", 100), player["hp"] + status["heal"] * status["stacks"])
        age(held)
    age(boss)
    run = _domain_event(raid, "round", limit)
    if run:
        damage = int(min(limit, run.hits * _exposed(raid)))
        total += damage
        credit(state["domain"]["by"], damage)
        lines.append(f"🌌 {state['domain']['name']}" + (f": {damage}" if damage else "")
                     + (f" · {' · '.join(run.notes)}" if run.notes else ""))
    if state.get("domain"):
        state["domain"]["left"] -= 1
        if state["domain"]["left"] <= 0:
            lines.append(f"{state['domain']['name']} fades.")
            del state["domain"]
    return total, lines


def summary(raid: dict) -> str:
    """One line for the battle screen."""
    state = raid.get("forge") or {}
    parts = [f"{tag} ×{s['stacks']} ({s['left']})" for tag, s in (state.get("boss") or {}).items()]
    if state.get("stun"):
        parts.insert(0, f"💫 stunned ({state['stun']})")
    if state.get("domain"):
        parts.insert(0, f"🌌 {state['domain']['name']} ({state['domain']['left']})")
    return " · ".join(parts)[:1000]


def test_fight(script: str, turns: int = 6, limit: int = DEFAULT_LIMIT) -> dict:
    """A practice dummy that hits back, using exactly the rules a real raid uses."""
    technique = {"kit": {"script": script}}
    info = inspect(script)
    player = {"hp": 200, "max_hp": 200, "damage": 0}
    raid = {"round": 1, "boss_hp": 5000, "boss_max_hp": 5000, "players": {"you": player}}
    log, total = [], 0
    for turn in range(1, max(1, min(12, turns)) + 1):
        raid["round"] = turn
        try:
            damage, note = use(raid, player, technique, "Test", limit=limit)
            line = f"Round {turn}: {damage} damage" + (f" · {note}" if note else "")
        except ScriptError:
            raise
        except ValueError as problem:
            damage, line = 30, f"Round {turn}: basic strike (30). {problem}"
        raid["boss_hp"] = max(0, raid["boss_hp"] - damage)
        total += damage
        log.append(line)
        ticked, lines = end_round(raid, limit)
        raid["boss_hp"] = max(0, raid["boss_hp"] - ticked)
        total += ticked
        log.extend("   " + text for text in lines)
        if not raid["boss_hp"]:
            log.append("The dummy falls!")
            break
        if boss_stunned(raid):
            log.append("   The dummy is stunned.")
        else:
            taken, counter, note = hurt(raid, player, weaken(raid, 25), limit)
            player["hp"] = max(0, player["hp"] - taken)
            raid["boss_hp"] = max(0, raid["boss_hp"] - counter)
            total += counter
            log.append(f"   Dummy hits you for {taken} (you: {player['hp']} HP)"
                       + (f", you counter for {counter}" if counter else "") + (f" · {note}" if note else ""))
        if not player["hp"]:
            log.append("You were knocked out.")
            break
    return {"log": log, "total": total, **info}
