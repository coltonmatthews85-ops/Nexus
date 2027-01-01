(() => {
  const TABS = { overview: "Overview", movesets: "Move Sets", guilds: "Servers", crates: "Crates", player: "Players", sessions: "Builder sessions", market: "Black Market", audit: "Audit log" };
  const view = document.getElementById("view"), status = document.getElementById("status"), nav = document.getElementById("nav");
  let ticket = 0;

  // Everything is added as text, never HTML: names and scripts are written by other people.
  const el = (tag, props = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...kids.filter((k) => k !== null && k !== undefined));
    return node;
  };
  const show = (value) => value === null || value === undefined || value === "" ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);
  const button = (label, onclick, main) => el("button", { type: "button", textContent: label, onclick, className: main ? "main" : "" });
  const json = (title, value) => [el("h3", { textContent: title }), el("pre", { textContent: typeof value === "string" ? value : JSON.stringify(value, null, 2) })];

  async function get(kind, args = {}) {
    const r = await fetch(`/api/owner/${kind}?${new URLSearchParams(args)}`), data = await r.json();
    if (!r.ok) throw new Error(data.detail);
    return data;
  }

  async function change(action, args, warning, after) {
    if (warning && !confirm(warning)) return;
    try {
      const r = await fetch("/api/owner/action", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...args, action, confirm: Boolean(warning) }) });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail);
      await after();
      status.textContent = "Saved.";
    } catch (e) { status.textContent = e.message; }
  }

  function table(rows, columns, actions) {
    if (!rows.length) return el("p", { textContent: "Nothing to show." });
    return el("div", { className: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ...columns.map((c) => el("th", { textContent: c.replaceAll("_", " ") })), actions ? el("th") : null)),
      el("tbody", {}, ...rows.map((row) => el("tr", {}, ...columns.map((c) => el("td", { textContent: show(row[c]) })), actions ? el("td", {}, ...actions(row)) : null)))));
  }

  function form(fields, submit, label) {
    const node = el("form", {}, ...fields.map(([name, text, value]) => el("input", { name, placeholder: text, value: value || "", ariaLabel: text })), el("button", { className: "main", textContent: label }));
    node.onsubmit = (event) => { event.preventDefault(); submit(Object.fromEntries(new FormData(node))); };
    return node;
  }

  // Loads data, then draws; a slower, older request never overwrites a newer screen.
  async function load(title, kind, args, draw) {
    const mine = ++ticket;
    status.textContent = "Loading…";
    try {
      const data = await get(kind, args);
      if (mine !== ticket) return;
      view.replaceChildren(el("h2", { textContent: title }), ...draw(data).flat());
      status.textContent = "";
    } catch (e) {
      if (mine !== ticket) return;
      view.replaceChildren();
      status.textContent = e.message;
    }
  }

  const movesets = (filters = {}) => load("Move Sets", "movesets", filters, (data) => [
    form([["q", "Name or ID", filters.q], ["guild", "Server ID", filters.guild], ["creator", "Creator ID", filters.creator], ["owner", "Owner ID", filters.owner], ["status", "Status", filters.status], ["version", "Latest version", filters.version]], movesets, "Search"),
    el("p", { textContent: `${data.total} found. Page ${data.page} of ${data.pages}. Statuses: active, disabled, archived, invalid, deleted, missing, private (vault).` }),
    table(data.rows, ["name", "id", "scope", "guild_id", "status", "versions", "creator", "owners", "equipped"],
      (row) => row.status === "missing" ? [] : [button("Inspect", () => moveset(row, filters))]),
    el("div", { className: "actions" },
      data.page > 1 ? button("Previous page", () => movesets({ ...filters, page: data.page - 1 })) : null,
      data.page < data.pages ? button("Next page", () => movesets({ ...filters, page: data.page + 1 })) : null),
  ]);

  function moveset(row, filters) {
    const args = row.scope === "vault" ? { scope: "vault", name: row.name, owner: row.owner_id || "" } : { guild: row.guild_id, name: row.name };
    const again = () => load(row.name, "moveset", args, (d) => {
      const base = { guild: row.guild_id, name: row.name };
      const actions = row.scope === "vault" ? [] : [
        d.state ? button("Restore", () => change("moveset_restore", base, "", again), true) : null,
        !d.state && d.definition ? button("Disable", () => change("moveset_disable", base, `Disable “${row.name}”? ${d.equipped.length} player(s) have it equipped and will lose its use. Ownership stays.`, again)) : null,
        !d.state && d.definition ? button("Archive", () => change("moveset_archive", base, `Archive “${row.name}”? Players can't use it until you restore it.`, again)) : null,
      ];
      return [
        el("div", { className: "actions" }, button("Back to results", () => movesets(filters)), ...actions),
        table([d], ["id", "guild_id", "status", "language", "creator", "validation", "dependencies"]),
        json("Source", d.script || "No script."),
        json("Headers, triggers and opcodes", { headers: d.headers, triggers: d.triggers, opcodes: d.opcodes }),
        json("Parsed", d.parsed), json("Definition", d.definition),
        json("Players who own it", d.owners), json("Players with it equipped", d.equipped),
        el("h3", { textContent: "Versions" }),
        table(d.history, ["version", "at", "by"], (v) => [button("Roll back to this", () => change("moveset_rollback", { ...base, version: v.version, revision: d.revision }, `Replace the current definition of “${row.name}” with version ${v.version}?`, again))]),
      ];
    });
    again();
  }

  function serverCards(rows, actions) {
    const grid = el("div", { className: "cards" });
    const search = el("input", { type: "search", placeholder: "Search by server or owner", ariaLabel: "Search servers" });
    search.oninput = () => {
      const q = search.value.trim().toLowerCase();
      grid.replaceChildren(...rows.filter((r) => `${r.name} ${r.id} ${r.owner_name} ${r.owner_id}`.toLowerCase().includes(q)).map((r) =>
        el("div", { className: "card" }, el("b", { textContent: r.name }),
          el("p", { textContent: `${show(r.members)} members. Owner: ${show(r.owner_name)}.${r.bot_present ? "" : " NEXUS has left."}${r.owner_disabled?.length ? ` Disabled: ${r.owner_disabled.join(", ")}.` : ""}` }),
          el("div", { className: "actions" }, ...actions(r).filter(Boolean)))));
    };
    search.oninput();
    return [el("div", { className: "actions" }, search), grid];
  }

  const guilds = () => load("Server Directory", "guilds", {}, (data) => [
    el("p", { textContent: `${data.rows.length} server(s) currently known to NEXUS. Servers without saved NEXUS data are still listed.` }),
    serverCards(data.rows, (row) => [
      button("Inspect", () => guild(row.id), true),
      row.bot_present ? button("Join server", async () => {
        try {
          status.textContent = "Creating a one-use invite…";
          const r = await fetch(`/api/owner/invite/${encodeURIComponent(row.id)}`, { method: "POST" });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || "Could not create invite.");
          status.textContent = `Server invite ready from #${d.channel}. Opening Discord so you can join.`;
          window.open(d.url, "_blank", "noopener");
        } catch (e) { status.textContent = e.message; }
      }) : null
    ]),
  ]);

  const guild = (id) => load("Server", "guild", { guild: id }, (d) => [
    el("div", { className: "actions" }, button("Back to servers", guilds), button("Its Move Sets", () => movesets({ guild: id }))),
    table([d], ["name", "id", "owner_name", "owner_id", "members", "joined_at", "bot_present"]),
    !d.bot_present ? el("p", { textContent: "NEXUS is no longer in this server. Saved records are shown where available; invite creation is unavailable." }) : null,
    table(Object.entries(d.modules).map(([module, on]) => ({ module, state: d.owner_disabled.includes(module) ? "disabled by you" : on ? "on" : "off" })), ["module", "state"],
      (row) => [row.state === "disabled by you"
        ? button("Re-enable", () => change("guild_enable", { guild: id, module: row.module }, "", () => guild(id)), true)
        : button("Disable", () => change("guild_disable", { guild: id, module: row.module }, `Disable ${row.module} in ${d.name}? No data is deleted.`, () => guild(id)))]),
    json("Raid", d.raid), json("Raid configuration", d.raid_config),
  ]);

  const player = (args = {}) => {
    const search = form([["guild", "Server ID", args.guild], ["user", "User ID", args.user]], player, "Look up");
    if (!args.guild || !args.user) { ticket++; status.textContent = ""; view.replaceChildren(el("h2", { textContent: "Players" }), search); return; }
    load("Players", "player", args, (d) => [search, json("Problems found", d.issues.length ? d.issues.join("\n") : "None."), json("Move Sets owned", d.owned_movesets), json("Memorials", d.memorials), json("Full record", d.record)]);
  };

  const sessions = () => load("Builder sessions", "sessions", {}, (data) => [
    table(data.rows, ["guild_id", "user", "workspaces", "state", "expires", "by"], (row) => [button("Revoke", () => change("session_revoke", { guild: row.guild_id, id: row.id }, `Revoke builder access for ${row.user}?`, sessions))]),
  ]);

  const picker = (label, options) => el("select", { ariaLabel: label }, new Option(label, ""), ...options.map((o) => new Option(o.name, o.id)));

  async function crates(gid = "") {
    const mine = ++ticket;
    status.textContent = "Loading…";
    try {
      const servers = (await get("guilds")).rows.filter((g) => g.bot_present);
      const data = gid ? await get("crates", { guild: gid }) : null;
      if (mine !== ticket) return;
      const server = picker("Choose a server", servers);
      server.value = gid;
      server.onchange = () => crates(server.value);
      const nodes = [el("h2", { textContent: "Crates" }), el("div", { className: "actions" }, server)];
      if (data) {
        const id = el("input", { placeholder: "Crate ID", ariaLabel: "Crate ID" });
        const name = el("input", { placeholder: "Name", ariaLabel: "Name" });
        const about = el("input", { placeholder: "Description", ariaLabel: "Description" });
        const drops = el("textarea", { rows: 5, placeholder: "One drop per line as Item: weight", ariaLabel: "Drops" });
        const save = button("Save crate", () => change("crate_save", { guild: gid, crate: id.value.trim(), name: name.value, description: about.value,
          drops: drops.value.split("\n").filter((l) => l.trim()).map((l) => { const at = l.lastIndexOf(":"); return { name: l.slice(0, at).trim(), weight: Number(l.slice(at + 1)) }; }) }, "", () => crates(gid)), true);
        const which = picker("Crate", data.crates), who = picker("Player", data.players);
        const count = el("input", { type: "number", min: 1, max: 100, value: 1, ariaLabel: "Quantity" });
        let operation = crypto.randomUUID();
        which.onchange = who.onchange = count.onchange = () => { operation = crypto.randomUUID(); };
        const grant = button("Grant crate", () => {
          if (!which.value || !who.value) { status.textContent = "Choose a crate and a player."; return; }
          change("crate_grant", { guild: gid, crate: which.value, user: who.value, quantity: Number(count.value), operation },
            `Grant ${count.value} × ${which.selectedOptions[0].text} to ${who.selectedOptions[0].text}?`, () => crates(gid));
        }, true);
        nodes.push(
          table(data.crates.map((c) => ({ ...c, drops: c.drops.map((d) => `${d.name}: ${d.weight ?? d.chance ?? 1}`).join(", ") })), ["id", "name", "drops"], (row) => [
            button("Edit", () => { id.value = row.id; name.value = row.name; about.value = row.description; drops.value = row.drops.split(", ").join("\n"); }),
            button("Delete", () => change("crate_delete", { guild: gid, crate: row.id }, `Delete ${row.name}?`, () => crates(gid)))]),
          el("h3", { textContent: "Create or edit a crate" }), el("div", { className: "actions" }, id, name, about, drops, save),
          el("h3", { textContent: "Grant to a player" }), el("div", { className: "actions" }, which, who, count, grant));
      }
      view.replaceChildren(...nodes);
      status.textContent = "";
    } catch (e) { if (mine === ticket) status.textContent = e.message; }
  }

  const screens = {
    crates: () => crates(),
    overview: () => load("Overview", "overview", {}, (d) => [
      el("div", { className: "cards" }, ...Object.entries(d).filter(([k]) => k !== "recent_actions").map(([item, value]) =>
        el("div", { className: "card" }, el("p", { textContent: item.replaceAll("_", " ") }), el("b", { className: "big", textContent: show(value) })))),
      el("h3", { textContent: "Recent owner actions" }), table(d.recent_actions, ["at", "actor", "action", "target", "detail"]),
    ]),
    movesets: () => movesets(), guilds, player: () => player(), sessions,
    market: () => load("Black Market", "market", {}, (d) => [table(d.rows, ["guild_id", "item", "quantity", "seller", "bidder", "bid", "ends", "overdue"])]),
    audit: () => load("Audit log", "audit", {}, (d) => [table(d.rows, ["at", "actor", "action", "target", "detail"])]),
  };

  function open(key) {
    [...nav.children].forEach((b) => b.toggleAttribute("aria-current", false));
    nav.querySelector(`[data-key="${key}"]`).setAttribute("aria-current", "page");
    screens[key]();
  }
  for (const [key, label] of Object.entries(TABS)) {
    const b = button(label, () => open(key));
    b.dataset.key = key;
    nav.append(b);
  }
  open("overview");
})();
