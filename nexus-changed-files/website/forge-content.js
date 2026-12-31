/* Bosses, crates and other raid content inside the Forge. */
(() => {
  const $ = id => document.getElementById(id);
  const text = (k, label) => [k, label, "text"], num = (k, label, start = 0) => [k, label, "number", start];
  const basic = [text("name", "Name"), text("description", "Description"), text("rarity", "Rarity")];
  const TYPES = {
    bosses: ["encounters", "boss", [text("name", "Name"), num("hp", "Health", 10000), num("damage", "Damage", 25), text("technique", "Attack name"), num("duration_minutes", "Minutes", 30), text("image_url", "Image link")]],
    crates: ["loot", "crate", [text("name", "Name"), text("description", "Description"), num("pity", "Pity (0 = off)")]],
    items: ["loot", "item", basic], accessories: ["loot", "accessory", basic], enemies: ["encounters", "enemy", basic],
    abilities: ["combat", "ability", [text("name", "Name"), text("description", "Description"), text("technique", "Technique"), num("cooldown", "Cooldown")]],
    synergies: ["combat", "synergy", [text("name", "Name"), text("description", "Description"), ["techniques", "Techniques (comma separated)", "list"]]],
  };
  const REWARDS = [num("coin_reward", "Coins", 500), num("xp_reward", "XP", 350), text("crate_drop", "Crate ID dropped"), num("crate_drop_chance_pct", "Crate chance %"), num("crate_min", "Fewest crates", 1), num("crate_max", "Most crates", 2), text("unlock_technique", "Unlocks technique")];
  const needs = [["needs", "Ingredients, one per line as Item: amount", "needs"], text("result", "Makes"), num("quantity", "How many", 1), num("coins", "Coin cost")];
  Object.assign(TYPES, {
    bosses: ["bosses", "boss", TYPES.bosses[2]], crates: ["crates", "crate", TYPES.crates[2]],
    items: ["items", "weapon", basic], accessories: ["accessories", "accessory", basic], enemies: ["enemies", "enemy", basic],
    abilities: ["abilities", "ability", TYPES.abilities[2]], synergies: ["synergies", "synergy", TYPES.synergies[2]],
    recipes: ["recipes", "recipe", [text("name", "Name"), ...needs]], titles: ["titles", "title", basic], affixes: ["affixes", "affix", basic],
  });
  const SECTIONS = {
    movesets: ["Moveset Builder", []], abilities: ["Ability Builder", ["abilities", "synergies"]], crates: ["Crate Builder", ["crates"]],
    bosses: ["Boss Builder", ["bosses", "enemies"]], recipes: ["Recipe Builder", ["recipes"]], weapons: ["Weapon Builder", ["items"]],
    accessories_titles: ["Accessories & Titles Builder", ["accessories", "titles"]], affixes: ["Affix Builder", ["affixes"]],
  };
  const query = new URLSearchParams(location.search);
  const old = { combat: "movesets", loot: "crates", encounters: "bosses", progression: "accessories_titles", techniques: "movesets", items: "weapons" };
  const asked = query.get("section") || query.get("workspace") || "movesets";
  const section = SECTIONS[asked] ? asked : SECTIONS[old[asked]] ? old[asked] : "movesets";
  window.forgeSection = section;
  const labels = { items: "Weapons" };
  let data;
  const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
  const button = (label, click) => el("button", { type: "button", textContent: label, onclick: click });
  const status = message => { $("content-status").textContent = message; };
  const kind = () => $("kind").value;
  const url = () => `/api/dashboard/guilds/${$("server").value}/config`;
  async function call(path, options) {
    const r = await fetch(path, options), out = await r.json();
    if (!r.ok) throw new Error(out.detail || "Something went wrong.");
    return out;
  }
  const fetchData = () => call(`${url()}?workspace=${TYPES[kind()][0]}`);
  const library = source => structuredClone(source.raid_library?.[kind()] || (kind() === "bosses" ? [] : {}));
  async function load() {
    $("content-list").replaceChildren(); $("content-edit").replaceChildren(); status("Loading…");
    try { data = await fetchData(); draw(); status(""); } catch (e) { data = null; status(e.message); }
  }
  async function save(change, done) {
    try {
      const fresh = library(await fetchData()), values = {};
      values["custom_" + kind()] = fresh;
      change(fresh);
      await call(url(), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ section: "games", builder: TYPES[kind()][0], values }) });
      await load(); status(done);
    } catch (e) { status(e.message); }
  }
  const find = (lib, key, name) => Array.isArray(lib) ? lib.findIndex(x => x.name === name) : key;
  function draw() {
    const lib = library(data), word = TYPES[kind()][1];
    $("content-add").textContent = `+ Add ${word}`;
    $("content-list").replaceChildren(...Object.entries(lib).map(([key, record]) => {
      const row = el("div", { className: "row" }, el("span", { textContent: `${record.name || key} (${key})` }), button("Edit", () => edit(key, record)));
      if (data.permissions?.can_delete !== false) row.append(button(`Remove ${word}`, () => {
        if (confirm(`Remove ${record.name || key}? This can't be undone.`)) save(fresh => {
          const at = find(fresh, key, record.name);
          if (Array.isArray(fresh)) { if (at >= 0) fresh.splice(at, 1); } else delete fresh[at];
        }, "Removed.");
      }));
      return row;
    }));
  }
  function edit(key, record) {
    const draft = structuredClone(record || {}), fields = [...TYPES[kind()][2]];
    if (kind() === "bosses" && data.permissions?.can_edit_rewards !== false) fields.push(...REWARDS);
    const inputs = fields.map(([name, label, type, start]) => {
      const input = type === "needs" ? el("textarea", { rows: 4, value: Object.entries(draft.needs || {}).map(([k, v]) => `${k}: ${v}`).join("\n") })
        : el("input", { type: type === "number" ? "number" : "text", value: draft[name] ?? (type === "number" ? start : "") });
      if (kind() === "recipes" && name === "name") { input.value = key; input.readOnly = Boolean(record); }
      if (type === "list") input.value = (draft[name] || []).join(", ");
      return [name, type, input, el("label", {}, label, input)];
    });
    const drops = el("div", { className: "fg" });
    const addDrop = (drop = {}) => {
      const box = (label, value, type = "number") => el("label", {}, label, el("input", { type, value }));
      const row = el("div", { className: "row" }, box("Item", drop.name ?? drop.item ?? drop.item_id ?? drop.id ?? "", "text"),
        box("Weight", drop.weight ?? drop.chance ?? 1), box("Min", drop.min_quantity ?? drop.min ?? drop.quantity ?? 1), box("Max", drop.max_quantity ?? drop.max ?? drop.quantity ?? 1));
      row.source = drop;
      row.append(button("Remove drop", () => row.remove()));
      drops.append(row);
    };
    if (kind() === "crates") (draft.drops || []).forEach(addDrop);
    const submit = () => {
      for (const [name, type, input] of inputs) draft[name] = type === "needs" ? Object.fromEntries(input.value.split("\n").map(l => l.split(":")).filter(p => p.length === 2 && p[0].trim()).map(([k, v]) => [k.trim(), Number(v)])) : type === "number" ? Number(input.value) : type === "list" ? input.value.split(",").map(s => s.trim()).filter(Boolean) : input.value.trim();
      if (!draft.name) return status("Give it a name.");
      if (kind() === "crates") draft.drops = [...drops.children].map(row => {
        const [item, weight, min, max] = [...row.querySelectorAll("input")].map(i => i.value);
        return { ...row.source, name: item.trim(), weight: Number(weight), min_quantity: Number(min), max_quantity: Number(max) };
      });
      save(fresh => {
        if (Array.isArray(fresh)) {
          const at = record ? fresh.findIndex(x => x.name === record.name) : -1;
          if (fresh.some((x, i) => i !== at && x.name === draft.name)) throw new Error("That name is already used.");
          if (at >= 0) fresh[at] = draft; else fresh.push(draft);
        } else {
          let id = key || (kind() === "recipes" ? draft.name : "") || draft.name.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "entry";
          if (!key) while (fresh[id]) id += "-2";
          fresh[id] = draft;
        }
      }, "Saved.");
    };
    $("content-edit").replaceChildren(el("div", { className: "row" }, ...inputs.map(i => i[3])), drops,
      el("div", { className: "row" }, ...(kind() === "crates" ? [button("+ Add drop", () => addDrop())] : []), button("Save", submit)));
  }
  const kinds = SECTIONS[section][1];
  $("title").textContent = SECTIONS[section][0];
  document.title = `${SECTIONS[section][0]} · NEXUS`;
  $("content-panel").hidden = !kinds.length;
  $("kind").replaceChildren(...kinds.map(k => new Option(labels[k] || k[0].toUpperCase() + k.slice(1), k)));
  $("kind").onchange = load;
  async function nav() {
    const guild = $("server").value;
    $("builder-nav").replaceChildren();
    $("raid-setup").href = `/raid-setup?guild_id=${guild}&workspace=setup`;
    let open = [];
    try { open = (await call(`/api/builder-access/${guild}`)).workspaces; } catch (e) { status(e.message); }
    if (guild !== $("server").value) return;
    $("builder-nav").replaceChildren(...open.filter(w => SECTIONS[w]).map(w => el("a", {
      href: `/forge?guild_id=${guild}&section=${w}`, textContent: SECTIONS[w][0].replace(" Builder", ""),
      className: w === section ? "on" : "" })));
    if (kinds.length) load();
  }
  $("content-add").onclick = () => data && edit("", null);
  $("server").addEventListener("change", nav);
  new MutationObserver(() => setTimeout(nav)).observe($("server"), { childList: true });
})();
