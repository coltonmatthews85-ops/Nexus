"""NEXUS Script: the small language behind forged techniques.

Player-written text is parsed into plain tuples and walked by forge.py. It is never handed to
Python's eval/exec, and there is no way to name a file, a module, the network or the database.
"""
from __future__ import annotations

import re

MAX_CHARS, MAX_DEPTH, MAX_NODES = 6000, 8, 600
EVENTS = {"use", "hurt", "round"}
VOWS = {
    # key: (damage bonus, what you give up)
    "once": (0.60, "usable once per raid"),
    "desperate": (0.50, "only usable below 40% HP"),
    "blood": (0.30, "costs 15% of max HP each use"),
    "slow": (0.25, "2 extra rounds of cooldown"),
    "no_healing": (0.20, "this technique cannot heal or shield"),
}
FUNCTIONS = {"chance": 1, "roll": 2, "min": 2, "max": 2, "hp": 0, "hp_pct": 1, "round": 0, "uses": 0,
             "stacks": 2, "has": 2, "party": 0, "downed": 0, "energy": 0, "taken": 0}
STATS = ("damage", "heal", "boost", "expose", "weaken", "max")
_TOKEN = re.compile(r'[ \t\r]+|#[^\n]*|(?P<str>"[^"\n]*")|(?P<num>\d+(?:\.\d+)?)|(?P<name>[A-Za-z_]\w*)'
                    r'|(?P<op><=|>=|==|!=|[-+*/%<>=(),{};\n])')


class ScriptError(ValueError):
    pass


class _Parser:
    def __init__(self, text: str):
        if len(text) > MAX_CHARS:
            raise ScriptError(f"Scripts can be up to {MAX_CHARS} characters.")
        self.tokens, line, at = [], 1, 0
        while at < len(text):
            found = _TOKEN.match(text, at)
            if not found:
                raise ScriptError(f"Line {line}: I can't read {text[at:at + 12]!r}.")
            at = found.end()
            kind = found.lastgroup
            if kind:
                value = found.group(kind)
                self.tokens.append((kind, value, line))
                line += value == "\n"
        self.at, self.nodes = 0, 0

    def peek(self):
        return self.tokens[self.at][1] if self.at < len(self.tokens) else None

    def fail(self, message):
        line = self.tokens[min(self.at, len(self.tokens) - 1)][2] if self.tokens else 1
        raise ScriptError(f"Line {line}: {message}")

    def take(self, expected=None, kind=None):
        if self.at >= len(self.tokens):
            self.fail("the script ends too early. Is a } missing?")
        token = self.tokens[self.at]
        if expected and token[1] != expected:
            self.fail(f"expected {expected!r}, found {token[1]!r}.")
        if kind and token[0] != kind:
            self.fail(f"expected a {'quoted name' if kind == 'str' else kind}, found {token[1]!r}.")
        self.at += 1
        self.nodes += 1
        if self.nodes > MAX_NODES * 4:
            self.fail("this script is too big.")
        return token[1]

    def skip(self):
        while self.peek() in ("\n", ";"):
            self.at += 1

    def text(self):
        return self.take(kind="str")[1:-1][:80]

    # expressions, lowest precedence first
    def expr(self, depth=0, level=0):
        if depth > MAX_DEPTH * 3:
            self.fail("too many brackets.")
        levels = (("or",), ("and",), ("<", ">", "<=", ">=", "==", "!="), ("+", "-"), ("*", "/", "%"))
        if level == len(levels):
            return self.atom(depth)
        left, count = self.expr(depth, level + 1), 0
        while self.peek() in levels[level]:
            op, count = self.take(), count + 1
            if count > 30:
                self.fail("that line is too long. Split it with set.")
            left = ("op", op, left, self.expr(depth, level + 1))
        return left

    def atom(self, depth):
        token = self.peek()
        if token == "(":
            self.take()
            inner = self.expr(depth + 1)
            self.take(")")
            return inner
        if token in ("-", "not"):
            self.take()
            if depth > MAX_DEPTH * 3:
                self.fail("too many brackets.")
            return ("not" if token == "not" else "neg", self.atom(depth + 1))
        if self.at >= len(self.tokens):
            self.fail("a value is missing.")
        kind = self.tokens[self.at][0]
        value = self.take()
        if kind == "num":
            return ("num", min(float(value), 1e9))
        if kind == "str":
            return ("str", value[1:-1][:40])
        if kind != "name":
            self.fail(f"a value can't start with {value!r}.")
        if value in ("self", "boss"):
            return ("str", value)
        if self.peek() != "(":
            return ("var", value)
        if value not in FUNCTIONS:
            self.fail(f"there is no function called {value}().")
        self.take("(")
        args = []
        while self.peek() != ")":
            args.append(self.expr(depth + 1))
            if self.peek() != ")":
                self.take(",")
        self.take(")")
        if len(args) != FUNCTIONS[value]:
            self.fail(f"{value}() takes {FUNCTIONS[value]} value(s).")
        return ("call", value, args)

    def block(self, depth):
        if depth > MAX_DEPTH:
            self.fail("blocks are nested too deeply.")
        self.skip()
        self.take("{")
        out = []
        self.skip()
        while self.peek() != "}":
            out.append(self.statement(depth))
            self.skip()
        self.take("}")
        return out

    def target(self, allowed):
        value = self.take()
        if value not in allowed:
            self.fail(f"choose one of: {', '.join(allowed)}.")
        return value

    def statement(self, depth):
        word = self.take(kind="name")
        if word == "hit":
            return ("hit", self.expr())
        if word in ("heal", "shield"):
            return (word, self.target(("self", "party", "lowest")), self.expr())
        if word in ("stun", "energy", "pay", "block"):
            return (word, self.expr())
        if word == "say":
            return ("say", self.text())
        if word == "expand":
            return ("expand",)
        if word == "remove":
            return ("remove", self.target(("boss", "self")), self.text())
        if word == "apply":
            target, tag, stats = self.target(("boss", "self", "party")), self.text(), {}
            while self.peek() in STATS:
                key = self.take()
                stats[key] = self.expr()
            self.take("for")
            return ("apply", target, tag, stats, self.expr())
        if word == "set":
            name = self.take(kind="name")
            self.take("=")
            return ("set", name[:30], self.expr())
        if word == "repeat":
            times = self.expr()
            return ("repeat", times, self.block(depth + 1))
        if word == "if":
            test = self.expr()
            then, other, mark = self.block(depth + 1), [], self.at
            self.skip()
            if self.peek() == "else":
                self.take()
                self.skip()
                other = [self.statement(depth + 1)] if self.peek() == "if" else self.block(depth + 1)
            else:
                self.at = mark
            return ("if", test, then, other)
        self.fail(f"I don't know the command {word!r}.")

    def whole_number(self, high):
        value = self.take(kind="num")
        return max(0, min(high, int(float(value))))

    def program(self):
        program = {"cost": 0, "cooldown": 0, "vows": [], "on": {}, "domain": None}
        self.skip()
        while self.peek() is not None:
            word = self.take(kind="name")
            if word == "cost":
                program["cost"] = self.whole_number(100)
            elif word == "cooldown":
                program["cooldown"] = self.whole_number(20)
            elif word == "vow":
                vow = self.take(kind="name")
                if vow not in VOWS:
                    self.fail(f"vows are: {', '.join(VOWS)}.")
                if vow not in program["vows"]:
                    program["vows"].append(vow)
            elif word == "on":
                self.event(program["on"])
            elif word == "domain":
                domain = {"name": self.text(), "on": {}}
                self.take("rounds")
                domain["rounds"] = max(1, self.whole_number(20))
                self.skip()
                self.take("{")
                self.skip()
                while self.peek() == "on":
                    self.take()
                    self.event(domain["on"])
                    self.skip()
                self.take("}")
                program["domain"] = domain
            else:
                self.fail("start each section with cost, cooldown, vow, on or domain.")
            self.skip()
        if "use" not in program["on"]:
            raise ScriptError("Add an 'on use { ... }' section so the technique does something.")
        return program

    def event(self, into):
        name = self.take(kind="name")
        if name not in EVENTS:
            self.fail("events are: on use, on hurt, on round.")
        into.setdefault(name, []).extend(self.block(1))


def parse(text: str) -> dict:
    try:
        program = _Parser(str(text)).program()
        stack = [(program, 0)]
        while stack:  # keep the tree shallow enough to walk safely
            node, depth = stack.pop()
            if depth > 120:
                raise ScriptError("That script has a formula that is too long. Split it with set.")
            items = node.values() if isinstance(node, dict) else node if isinstance(node, (list, tuple)) else ()
            stack.extend((item, depth + 1) for item in items)
        return program
    except RecursionError:
        raise ScriptError("That script is nested too deeply.") from None


def analyze(program: dict) -> dict:
    """Forge rank, worked out from what the script actually uses."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            for item in node.values():
                walk(item)
        elif isinstance(node, (list, tuple)):
            if node and isinstance(node[0], str):
                if node[0] in {"hit", "heal", "shield", "stun", "apply", "expand", "block", "pay", "remove", "energy"}:
                    found.add(node[0])
                if node[0] in {"if", "set", "repeat"}:
                    found.add(node[0])
                if node[0] == "call":
                    found.add("call:" + node[1])
            for item in node:
                walk(item)

    walk(program)
    found |= {"vow:" + v for v in program["vows"]}
    found |= {"on:" + e for e in program["on"] if e != "use"}
    if program["domain"]:
        found.add("domain")
    score = len(found) + len(program["vows"])  # vows are a real sacrifice, so they count twice
    for floor, rank, bonus in ((16, "Grandmaster", 0.20), (11, "Master", 0.12), (6, "Adept", 0.05), (0, "Apprentice", 0.0)):
        if score >= floor:
            break
    return {"score": score, "rank": rank, "rank_bonus": bonus,
            "vow_bonus": round(sum(VOWS[v][0] for v in program["vows"]), 2)}
