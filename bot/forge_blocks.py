"""Turn the simple editor's blocks into a technique script on the server.

Builders without Advanced Coding never send a script, so nothing they type can become code:
numbers are coerced, choices come from fixed tables and text is stripped of syntax characters.
"""
from __future__ import annotations

from .forge_script import VOWS

# do: (fields, template)
ACTIONS = {
    "hit": (("amount",), "hit {amount}"),
    "dot": (("tag", "amount", "turns", "stacks"), "apply boss {tag} damage {amount} max {stacks} for {turns}"),
    "stun": (("amount",), "stun {amount}"),
    "mark": (("tag", "turns", "stacks"), "apply boss {tag} max {stacks} for {turns}"),
    "consume": (("tag",), "remove boss {tag}"),
    "expose": (("tag", "amount", "turns"), "apply boss {tag} expose {amount} for {turns}"),
    "weaken": (("tag", "amount", "turns"), "apply boss {tag} weaken {amount} for {turns}"),
    "boost": (("tag", "amount", "turns", "stacks"), "apply self {tag} boost {amount} max {stacks} for {turns}"),
    "summon": (("tag", "amount", "turns", "stacks"), "apply self {tag} damage {amount} max {stacks} for {turns}"),
    "heal": (("target", "amount"), "heal {target} {amount}"),
    "regen": (("tag", "amount", "turns"), "apply party {tag} heal {amount} for {turns}"),
    "shield": (("target", "amount"), "shield {target} {amount}"),
    "block": (("amount",), "block {amount}"),
    "pay": (("amount",), "pay {amount}"),
    "energy": (("amount",), "energy {amount}"),
    "expand": ((), "expand"),
    "say": (("tag",), "say {tag}"),
}
CONDITIONS = {
    "chance": "chance({value})", "boss_below": "hp_pct(boss) < {value}", "me_below": "hp_pct(self) < {value}",
    "every": "uses() % {least} == 0", "boss_has": "stacks(boss, {tag}) >= {least}",
    "i_have": "stacks(self, {tag}) >= {least}",
}
TARGETS = ("self", "party", "lowest")


def _number(value, default=0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not 0 <= number <= 1_000_000:  # also rejects NaN
        return default
    return int(number) if number == int(number) else number


def _word(value, fallback="mark") -> str:
    text = "".join(c for c in str(value or "") if c.isprintable() and c not in '"\\<>{}#@')
    return text.strip()[:60] or fallback


def _rules(rows) -> list[dict]:
    if not isinstance(rows, list) or len(rows) > 30:
        raise ValueError("Use at most 30 moves.")
    clean = []
    for row in rows:
        actions = row.get("actions") or []
        if not isinstance(actions, list) or len(actions) > 20:
            raise ValueError("Use at most 20 effects per move.")
        if row.get("on", "use") not in ("use", "hurt") or row.get("when", "always") not in ("always", *CONDITIONS):
            raise ValueError("Unknown trigger or condition.")
        done = []
        for action in actions:
            if action.get("do") not in ACTIONS:
                raise ValueError("Unknown effect.")
            done.append({"do": action["do"], "amount": _number(action.get("amount")),
                         "turns": _number(action.get("turns")), "stacks": _number(action.get("stacks")),
                         "tag": _word(action.get("tag")),
                         "target": action.get("target") if action.get("target") in TARGETS else "self"})
        clean.append({"on": row.get("on", "use"), "when": row.get("when", "always"),
                      "value": _number(row.get("value")), "tag": _word(row.get("tag")), "actions": done})
    return clean


def clean(blocks) -> dict:
    if not isinstance(blocks, dict):
        raise ValueError("Build the Moveset with the editor first.")
    try:
        domain = blocks.get("domain")
        return {
            "cost": _number(blocks.get("cost")), "cooldown": _number(blocks.get("cooldown")),
            "vows": [v for v in VOWS if v in (blocks.get("vows") or [])],
            "rules": _rules(blocks.get("rules") or []),
            "domain": {"name": _word(domain.get("name"), "Domain"), "rounds": max(1, _number(domain.get("rounds"), 3)),
                       "rules": _rules(domain.get("rules") or [])} if domain else None,
        }
    except (AttributeError, TypeError):
        raise ValueError("Those blocks are not valid.") from None


def _body(rules, pad) -> list[str]:
    lines = []
    for rule in rules:
        steps = []
        for action in rule["actions"]:
            values = {**action, "tag": f'"{action["tag"]}"'}
            steps.append(ACTIONS[action["do"]][1].format(**values))
        if rule["when"] == "always":
            lines += [pad + step for step in steps]
        else:
            test = CONDITIONS[rule["when"]].format(value=rule["value"], least=max(1, rule["value"]), tag=f'"{rule["tag"]}"')
            lines += [f"{pad}if {test} {{", *(f"{pad}  {step}" for step in steps), pad + "}"]
    return lines


def compile_script(blocks: dict) -> str:
    """blocks must come from clean()."""
    out = [f"{key} {blocks[key]}" for key in ("cost", "cooldown") if blocks[key]]
    out += [f"vow {vow}" for vow in blocks["vows"]]
    out += ["on use {", *_body([r for r in blocks["rules"] if r["on"] == "use"], "  "), "}"]
    hurt = [r for r in blocks["rules"] if r["on"] == "hurt"]
    if hurt:
        out += ["on hurt {", *_body(hurt, "  "), "}"]
    domain = blocks["domain"]
    if domain:
        out += [f'domain "{domain["name"]}" rounds {domain["rounds"]} {{', "  on round {",
                *_body(domain["rules"], "    "), "  }", "}"]
    return "\n".join(out)
