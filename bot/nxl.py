"""NXL: ACTIONS [|| CONDITIONS] << !TRIGGER. Parses to plain data; never uses eval.

run() only returns effects. The raid engine decides how to apply them.
"""
from __future__ import annotations

import operator
import re

from .forge_script import ScriptError

MAX_CHARS, MAX_RULES, MAX_ACTIONS, MAX_AMOUNT = 6000, 40, 8, 2000
TRIGGERS = {"M", "H", "D_PRE", "D", "T", "E", "X"}
# code: (name, default target, allowed triggers). Unlisted codes are rejected.
OPCODES = {
    "01": ("damage", "t", TRIGGERS - {"D_PRE"}),
    "02": ("shield", "c", TRIGGERS),
    "04": ("lifesteal", "c", {"H"}),
    "05": ("heal", "c", TRIGGERS),
    "09": ("resource", "c", TRIGGERS),
}
REFS = {"d", "md", "rd", "hp", "mhp", "r", "mr"}
OPS = {"+>": operator.ge, "-<": operator.le, "::": operator.eq, "!:": operator.ne}
_ACTION = re.compile(r"(\d\d)(?:#(\d+)|%(\d+)([a-z]+))(?:@([ct]))?")
_COND = re.compile(r"~([ctr])\.([a-z_]+)\s*(\+>|-<|::|!:)\s*(\w+)")


class NXLError(ScriptError):
    pass


def _header(line: str, out: dict) -> None:
    if m := re.fullmatch(r"@STAT\s+GAIN:\+(\d{1,3})/hit", line):
        key, value = "gain_per_hit", int(m[1])
    elif m := re.fullmatch(r"@FLAG\s+SLOT_OVERWRITE:([01])", line):
        key, value = "slot_overwrite", bool(int(m[1]))
    else:
        raise NXLError("unsupported header")
    if key in out:
        raise NXLError("duplicate header")
    out[key] = value


def _rule(line: str) -> dict:
    parts = line.split("<<")
    if len(parts) != 2:
        raise NXLError("a rule needs exactly one '<<'")
    body, trigger = parts[0].strip(), parts[1].strip()
    if not trigger.startswith("!") or trigger[1:] not in TRIGGERS:
        raise NXLError(f"unknown or unsupported trigger {trigger!r}")
    trigger = trigger[1:]
    halves = body.split("||")
    if len(halves) > 2:
        raise NXLError("only one '||' is allowed")
    actions = []
    for text in halves[0].split("|"):
        m = _ACTION.fullmatch(text.strip())
        if not m:
            raise NXLError(f"bad action {text.strip()!r}")
        code, flat, percent, ref, target = m.groups()
        if code not in OPCODES:
            raise NXLError(f"opcode {code} is not available")
        name, default, allowed = OPCODES[code]
        if trigger not in allowed:
            raise NXLError(f"{name} can't run on !{trigger}")
        if ref and ref not in REFS:
            raise NXLError(f"unknown percentage base {ref!r}")
        actions.append({"op": name, "target": target or default,
                        "value": int(flat or percent), "ref": ref})
    if len(actions) > MAX_ACTIONS:
        raise NXLError("too many actions in one rule")
    gate = []  # OR of AND groups: '&' binds tighter than '^'
    if len(halves) == 2:
        for group in halves[1].split("^"):
            tests = []
            for text in group.split("&"):
                m = _COND.fullmatch(text.strip())
                if not m:
                    raise NXLError(f"bad condition {text.strip()!r}")
                scope, stat, op, raw = m.groups()
                value = int(raw) if raw.isdigit() else raw
                if op in ("+>", "-<") and not isinstance(value, int):
                    raise NXLError(f"{op} needs a number")
                tests.append([scope, stat, op, value])
            gate.append(tests)
    return {"trigger": trigger, "gate": gate, "actions": actions}


def parse(source: str) -> dict:
    source = str(source)
    if len(source) > MAX_CHARS:
        raise NXLError(f"Scripts can be up to {MAX_CHARS} characters.")
    program = {"version": 1, "headers": {}, "rules": []}
    for number, raw in enumerate(source.splitlines(), 1):
        line = raw.split("//")[0].strip()
        if not line:
            continue
        try:
            if line.startswith("@"):
                _header(line, program["headers"])
            else:
                program["rules"].append(_rule(line))
        except ScriptError as problem:
            raise NXLError(f"Line {number}: {problem}") from None
    if len(program["rules"]) > MAX_RULES:
        raise NXLError("too many rules")
    if not program["rules"] and not program["headers"]:
        raise NXLError("the script is empty")
    return program


def _passes(gate: list, scopes: dict) -> bool:
    def test(scope, stat, op, want):
        have = scopes.get(scope, {}).get(stat)
        if have is None:
            return False
        try:
            return OPS[op](have, want)
        except TypeError:
            return False
    return not gate or any(all(test(*t) for t in group) for group in gate)


def run(program: dict, trigger: str, scopes: dict, refs: dict | None = None) -> list[dict]:
    """Effects for one event. Percent bases come from refs; a missing base skips that action."""
    refs, effects = refs or {}, []
    if trigger == "H" and program["headers"].get("gain_per_hit"):
        effects.append({"op": "resource", "target": "c", "amount": program["headers"]["gain_per_hit"]})
    for rule in program["rules"]:
        if rule["trigger"] != trigger or not _passes(rule["gate"], scopes):
            continue
        for action in rule["actions"]:
            amount = action["value"]
            if action["ref"]:
                if action["ref"] not in refs:
                    continue
                amount = refs[action["ref"]] * amount // 100
            effects.append({"op": action["op"], "target": action["target"],
                            "amount": max(0, min(MAX_AMOUNT, int(amount)))})
    return effects
