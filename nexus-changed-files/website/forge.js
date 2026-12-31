(() => {
  const $ = id => document.getElementById(id);
  const WHEN = { always: "Always", chance: "Chance %", boss_below: "Boss below % HP", me_below: "I'm below % HP",
    every: "Every Nth use", boss_has: "Boss has mark (stacks)", i_have: "I have (stacks)" };
  // key: [label, fields, line builder]
  const ACTIONS = {
    hit: ["Hit for damage", ["amount"], a => `hit ${a.amount}`],
    dot: ["Damage over time", ["tag", "amount", "turns", "stacks"], a => `apply boss ${q(a.tag)} damage ${a.amount} max ${a.stacks} for ${a.turns}`],
    stun: ["Stun the boss (turns, max 3)", ["amount"], a => `stun ${a.amount}`],
    mark: ["Mark the boss", ["tag", "turns", "stacks"], a => `apply boss ${q(a.tag)} max ${a.stacks} for ${a.turns}`],
    consume: ["Use up a boss mark", ["tag"], a => `remove boss ${q(a.tag)}`],
    expose: ["Boss takes more damage %", ["tag", "amount", "turns"], a => `apply boss ${q(a.tag)} expose ${a.amount} for ${a.turns}`],
    weaken: ["Boss hits softer %", ["tag", "amount", "turns"], a => `apply boss ${q(a.tag)} weaken ${a.amount} for ${a.turns}`],
    boost: ["Power myself up %", ["tag", "amount", "turns", "stacks"], a => `apply self ${q(a.tag)} boost ${a.amount} max ${a.stacks} for ${a.turns}`],
    summon: ["Summon a clone or creature", ["tag", "amount", "turns", "stacks"], a => `apply self ${q(a.tag)} damage ${a.amount} max ${a.stacks} for ${a.turns}`],
    heal: ["Heal", ["target", "amount"], a => `heal ${a.target} ${a.amount}`],
    regen: ["Heal over time (party)", ["tag", "amount", "turns"], a => `apply party ${q(a.tag)} heal ${a.amount} for ${a.turns}`],
    shield: ["Shield", ["target", "amount"], a => `shield ${a.target} ${a.amount}`],
    block: ["Block % (counter rules only)", ["amount"], a => `block ${a.amount}`],
    pay: ["Pay my own HP", ["amount"], a => `pay ${a.amount}`],
    energy: ["Gain energy", ["amount"], a => `energy ${a.amount}`],
    expand: ["Expand my domain", [], () => "expand"],
    say: ["Shout a line", ["tag"], a => `say ${q(a.tag)}`],
  };
  const q = text => `"${String(text || "mark").replace(/["\r\n]/g, "")}"`;
  const num = (v, d = 0) => Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : d;
  const action = (kind, extra) => ({ do: kind, amount: 20, turns: 3, stacks: 1, tag: "mark", target: "self", ...extra });
  const rule = (actions, extra) => ({ on: "use", when: "always", value: 30, tag: "mark", actions, ...extra });
  const blank = () => ({ cost: 0, cooldown: 0, vows: [], rules: [rule([action("hit", { amount: 30 })])], domain: null });

  const TEMPLATES = {
    "Blank": blank(),
    "Spark Fist (lucky crit)": { cost: 10, rules: [rule([action("hit", { amount: 35 })]),
      rule([action("say", { tag: "BLACK SPARK!" }), action("hit", { amount: 60 }), action("stun", { amount: 1 })], { when: "chance", value: 20 })] },
    "Bleeding Blade (weapon)": { rules: [rule([action("hit", { amount: 25 }), action("dot", { tag: "bleed", amount: 8, turns: 3, stacks: 5 })]),
      rule([action("say", { tag: "Rupture!" }), action("hit", { amount: 90 }), action("consume", { tag: "bleed" })], { when: "boss_has", tag: "bleed", value: 3 })] },
    "Shadow Copies (clones)": { cost: 30, cooldown: 1, rules: [rule([action("hit", { amount: 15 }), action("summon", { tag: "shadow copy", amount: 12, turns: 3, stacks: 4 })])] },
    "Binding Vow (all or nothing)": { vows: ["once", "desperate", "blood"], rules: [rule([action("say", { tag: "Everything, in one strike." }), action("hit", { amount: 250 })])] },
    "Sealed Domain": { cost: 40, cooldown: 4, rules: [rule([action("hit", { amount: 20 }), action("expand")])],
      domain: { name: "Sealed Shrine", rounds: 3, rules: [rule([action("hit", { amount: 25 }), action("weaken", { tag: "pressure", amount: 30, turns: 2 })])] } },
    "Mirror Stance (counter)": { rules: [rule([action("hit", { amount: 20 })]), rule([action("block", { amount: 50 }), action("hit", { amount: 25 })], { on: "hurt", when: "chance", value: 60 })] },
  };
  const REFERENCE = `Sections:  cost N   cooldown N   vow once|desperate|blood|slow|no_healing
  on use { }     when you attack
  on hurt { }    when the boss hits you (hit = counter, block N = % blocked)
  domain "Name" rounds 3 { on round { }  on use { } }     open it with: expand
Commands:  hit N   stun N   say "text"   energy N   pay N
  heal self|party|lowest N      shield self|party|lowest N
  apply boss|self|party "tag" [damage N] [heal N] [boost N] [expose N] [weaken N] [max stacks] for TURNS
  remove boss|self "tag"        set x = ...     repeat N { }     if ... { } else { }
Functions: chance(p) roll(a,b) min(a,b) max(a,b) hp() hp_pct(self|boss) round() uses()
  stacks(boss|self,"tag") has(boss|self,"tag") party() downed() energy() taken()
Maths: + - * / %   < > <= >= == !=   and or not
apply self "..." damage N acts like a clone: it hits the boss at the end of each round.`;

  function compile(b) {
    const condition = r => ({ chance: `chance(${num(r.value)})`, boss_below: `hp_pct(boss) < ${num(r.value)}`,
      me_below: `hp_pct(self) < ${num(r.value)}`, every: `uses() % ${Math.max(1, num(r.value))} == 0`,
      boss_has: `stacks(boss, ${q(r.tag)}) >= ${Math.max(1, num(r.value))}`, i_have: `stacks(self, ${q(r.tag)}) >= ${Math.max(1, num(r.value))}` })[r.when];
    const body = (rules, pad) => rules.flatMap(r => {
      const lines = (r.actions || []).map(a => ACTIONS[a.do][2](a));
      return r.when === "always" ? lines.map(l => pad + l) : [`${pad}if ${condition(r)} {`, ...lines.map(l => pad + "  " + l), pad + "}"];
    });
    const out = [];
    if (b.cost) out.push(`cost ${b.cost}`);
    if (b.cooldown) out.push(`cooldown ${b.cooldown}`);
    (b.vows || []).forEach(v => out.push(`vow ${v}`));
    out.push("on use {", ...body((b.rules || []).filter(r => r.on === "use"), "  "), "}");
    const hurt = (b.rules || []).filter(r => r.on === "hurt");
    if (hurt.length) out.push("on hurt {", ...body(hurt, "  "), "}");
    if (b.domain) out.push(`domain ${q(b.domain.name)} rounds ${Math.max(1, num(b.domain.rounds, 3))} {`, "  on round {", ...body(b.domain.rules || [], "    "), "  }", "}");
    return out.join("\n");
  }

  // Saved data can come back without empty lists, so fill them in.
  const normal = b => ({ cost: 0, cooldown: 0, ...structuredClone(b), vows: b.vows || [],
    rules: (b.rules || []).map(r => ({ ...r, actions: r.actions || [] })),
    domain: b.domain ? { ...b.domain, rules: (b.domain.rules || []).map(r => ({ ...r, actions: r.actions || [] })) } : null });

  const scriptBox = $("script"), codeNote = $("code-note");
  const advanced = $("advanced"), advancedHome = advanced.parentNode, advancedNext = advanced.nextSibling;
  let data = { techniques: {}, vows: {} }, blocks = blank(), mode = "blocks", revision = "", opened = "", timer, dirty = false;

  async function call(path, body) {
    const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(out.detail || "Request failed."), { status: r.status });
    return out;
  }
  const api = body => call("/api/forge/" + $("server").value, body);
  const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
  const script = () => mode === "blocks" ? compile(blocks) : scriptBox.value;
  // Without Advanced Coding only the blocks are sent, and the server builds the script itself.
  const content = () => data.allow_code ? { script: script() } : { blocks };

  function input(label, object, key, type = "number", after) {
    const box = el("input", { type, value: object[key] ?? "" });
    if (type === "number") box.min = 0;
    box.oninput = () => { object[key] = type === "number" ? num(box.value) : box.value; changed(); after?.(); };
    return el("label", {}, label, box);
  }
  function choice(label, object, key, options, redraw) {
    const box = el("select", {}, ...Object.entries(options).map(([v, t]) => new Option(t, v)));
    box.value = object[key];
    box.onchange = () => { object[key] = box.value; changed(); if (redraw) draw(); };
    return el("label", {}, label, box);
  }
  const button = (text, run) => el("button", { type: "button", className: "quiet", textContent: text, onclick: () => { run(); changed(); draw(); } });

  function ruleCard(list, r, inDomain) {
    const synergy = ["boss_has", "i_have"].includes(r.when);
    const head = el("div", { className: "row" }, el("strong", { textContent: `${synergy ? "Synergy" : "Move"} ${list.indexOf(r) + 1}` }));
    if (!inDomain) head.append(choice("Trigger", r, "on", { use: "When I attack", hurt: "When I'm hit" }, true));
    head.append(choice("Condition", r, "when", WHEN, true));
    if (["boss_has", "i_have"].includes(r.when)) head.append(input("Name", r, "tag", "text"));
    if (r.when !== "always") head.append(input("Value", r, "value"));
    head.append(button(synergy ? "Remove synergy" : "Remove move", () => list.splice(list.indexOf(r), 1)));
    const card = el("div", { className: "rule" }, head);
    for (const a of r.actions) {
      const row = el("div", { className: "row" }, choice("Then", a, "do", Object.fromEntries(Object.entries(ACTIONS).map(([k, v]) => [k, v[0]])), true));
      for (const field of ACTIONS[a.do][1]) {
        if (field === "target") row.append(choice("Who", a, "target", { self: "Me", party: "Party", lowest: "Most hurt ally" }));
        else if (field === "tag") row.append(input(a.do === "say" ? "Line" : "Name", a, "tag", "text"));
        else row.append(input({ amount: "Amount", turns: "Turns", stacks: "Max stacks" }[field], a, field));
      }
      row.append(button("✕", () => r.actions.splice(r.actions.indexOf(a), 1)));
      card.append(row);
    }
    card.append(el("div", {}, button("+ Add effect", () => r.actions.push(action("hit")))));
    return card;
  }

  function draw() {
    $("blocks").hidden = mode !== "blocks"; $("tab-blocks").hidden = mode !== "code";
    if (mode !== "blocks") return;
    const vows = el("div", { className: "row" }, el("strong", { textContent: "Vows:" }));
    for (const [key, vow] of Object.entries(data.vows)) {
      const box = el("input", { type: "checkbox", checked: blocks.vows.includes(key) });
      box.onchange = () => { blocks.vows = box.checked ? [...blocks.vows, key] : blocks.vows.filter(v => v !== key); changed(); };
      vows.append(el("label", { className: "tick" }, box, ` ${vow.cost} → +${vow.bonus}%`));
    }
    const parts = [el("div", { className: "row" }, input("Energy cost (0-100)", blocks, "cost"), input("Cooldown rounds", blocks, "cooldown")),
      el("details", { open: blocks.vows.length > 0 }, el("summary", { textContent: "Vows (optional trade-offs)" }), vows),
      ...blocks.rules.map(r => ruleCard(blocks.rules, r)),
      el("div", { className: "row" }, button("+ Add move", () => blocks.rules.push(rule([action("hit")]))),
        button("+ Add synergy", () => {
          const marked = blocks.rules.some(r => r.actions.some(a => a.do === "mark" && a.tag === "mark"));
          if (!marked) {
            if (!blocks.rules.length) blocks.rules.push(rule([action("hit")]));
            blocks.rules[0].actions.push(action("mark"));
          }
          blocks.rules.push(rule([action("hit", { amount: 40 })], { when: "boss_has", value: 1 }));
        }))];
    if (blocks.domain) {
      parts.push(el("div", { className: "rule" }, el("strong", { textContent: "Domain: these happen every round. Add “Expand my domain” to a rule above to open it." }),
        el("div", { className: "row" }, input("Domain name", blocks.domain, "name", "text"), input("Rounds", blocks.domain, "rounds"), button("Remove domain", () => blocks.domain = null)),
        ...blocks.domain.rules.map(r => ruleCard(blocks.domain.rules, r, true)),
        el("div", {}, button("+ Domain rule", () => blocks.domain.rules.push(rule([action("hit")]))))));
    } else parts.push(el("div", {}, button("+ Domain", () => blocks.domain = { name: "My Domain", rounds: 3, rules: [rule([action("hit")])] })));
    $("blocks").replaceChildren(...parts);
  }

  function changed() {
    dirty = true;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const info = await api({ action: "check", ...content() });
        $("rank").textContent = `Forge rank: ${info.rank} · +${Math.round((info.rank_bonus + info.vow_bonus) * 100)}% damage (rank ${Math.round(info.rank_bonus * 100)}%, vows ${Math.round(info.vow_bonus * 100)}%)`;
      } catch (e) { $("rank").textContent = e.message; }
    }, 400);
  }

  function show(name, saved, template) {
    opened = name; revision = saved?.revision || "";
    $("name").value = name; $("statement").value = saved?.statement || "";
    const visual = template || saved?.blocks;
    mode = visual || !saved?.script ? "blocks" : "code";
    $("save").disabled = Boolean(saved?.locked);
    if (mode === "code") advanced.open = true;
    blocks = normal(visual || blank());
    scriptBox.value = saved?.script || compile(blocks);
    codeNote.textContent = "";
    $("note").textContent = saved?.locked ? "This Moveset was written in Advanced Coding. Your invitation doesn't include it, so you can't replace it here."
      : saved && !saved.script && data.allow_code ? "This is an older Moveset. Saving here replaces its old effects with what you build." : "";
    $("result").textContent = ""; draw(); changed(); dirty = false;
  }
  function fill() {
    $("open").replaceChildren(new Option("New Moveset", ""), ...Object.keys(data.techniques).sort().map(n => new Option(n, n)));
    $("admin").hidden = !data.admin; $("limit").value = data.limit;
  }
  function codeAccess() {
    if (data.allow_code) { if (!advanced.isConnected) advancedHome.insertBefore(advanced, advancedNext); }
    else advanced.remove();
  }
  async function load() {
    if (window.forgeSection !== "movesets") { advanced.remove(); $("status").textContent = ""; return; }
    $("app").hidden = false; $("status").textContent = "Loading…";
    try { data = await api(); codeAccess(); advanced.open = false; fill(); show("", null, blank()); $("status").textContent = ""; }
    catch (e) { $("status").textContent = e.message; data = { techniques: {}, vows: {} }; }
  }
  const sure = () => !dirty || confirm("Discard your unsaved changes?");

  $("open").onchange = () => { if (!sure()) return $("open").value = opened; const n = $("open").value; show(n, data.techniques[n], n ? null : blank()); };
  $("template").replaceChildren(new Option("Choose…", ""), ...Object.keys(TEMPLATES).map(n => new Option(n)));
  $("template").onchange = () => {
    const pick = $("template").value; $("template").value = "";
    if (!pick || !sure()) return;
    mode = "blocks"; blocks = normal({ ...blank(), ...TEMPLATES[pick] }); draw();
    changed();
  };
  $("tab-blocks").onclick = () => {
    if (mode === "code" && scriptBox.value !== compile(blocks) && !confirm("The simple editor can't read hand-written code. Go back to your last blocks and drop the code changes?")) return;
    mode = "blocks"; draw(); changed();
  };
  // Opening Advanced Coding shows the current moves as code; typing there takes over from the simple editor.
  advanced.ontoggle = () => { if (advanced.open && mode === "blocks") scriptBox.value = compile(blocks); };
  scriptBox.oninput = () => { if (mode !== "code") { mode = "code"; draw(); } changed(); };
  $("name").oninput = $("statement").oninput = () => dirty = true;
  $("test").onclick = async () => {
    try {
      const out = await api({ action: "test", ...content(), turns: 8 });
      $("result").textContent = [...out.log, `Total: ${out.total} damage`].join("\n");
    } catch (e) { $("result").textContent = e.message; }
  };
  $("save").onclick = async () => {
    const name = $("name").value.trim().replace(/\s+/g, " ");
    try {
      data = await api({ action: "save", name, ...content(), statement: $("statement").value,
        blocks: mode === "blocks" ? blocks : null, revision: name === opened ? revision : "" });
      codeAccess(); fill(); opened = name; revision = data.techniques[name].revision; $("open").value = name; dirty = false;
      $("result").textContent = `Saved “${name}”. Give it to players through a boss reward in the Boss Builder.`;
    } catch (e) { $("result").textContent = e.message; }
  };
  $("set-limit").onclick = async () => {
    try { const out = await api({ action: "limit", limit: Number($("limit").value) }); data.limit = out.limit; $("result").textContent = "Power limit saved."; }
    catch (e) { $("result").textContent = e.message; }
  };
  $("reference").textContent = REFERENCE;
  addEventListener("beforeunload", e => { if (dirty) e.preventDefault(); });
  $("server").onchange = load;
  $("nxl-check").addEventListener("click", async () => {
    try {
      const out = await api({ action: "nxl_check", script: $("nxl").value });
      $("nxl-result").textContent = out.rules.map((r, i) => `Rule ${i + 1} on !${r.trigger}: ` +
        r.actions.map(a => `${a.op} ${a.value}${a.ref ? "% of " + a.ref : ""}`).join(", then ") +
        (r.gate.length ? " (if conditions pass)" : "")).join("\n") || "Headers are valid.";
    } catch (e) { $("nxl-result").textContent = e.message; }
  });
  call("/api/dashboard/guilds").then(d => {
    $("server").replaceChildren(...d.guilds.map(g => new Option(g.name, g.id)));
    const wanted = new URLSearchParams(location.search).get("guild_id");
    if (wanted && /^\d+$/.test(wanted)) {
      if (!d.guilds.some(g => g.id === wanted)) $("server").append(new Option("This server", wanted));
      $("server").value = wanted;
    }
    load();
  }).catch(e => { $("status").textContent = e.message + " "; $("status").append(el("a", { href: "/auth/discord/login?next=" + encodeURIComponent(location.pathname + location.search), textContent: "Sign in" })); });
})();
