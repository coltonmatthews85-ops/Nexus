(() => {
  const $ = id => document.getElementById(id);
  async function call(path, body) {
    const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const out = await r.json();
    if (!r.ok) throw new Error(out.detail || "Something went wrong.");
    return out;
  }
  const path = () => "/api/movesets/" + $("server").value;
  const fail = e => { $("status").textContent = e.message; };
  function draw(data) {
    const now = data.equipped, active = data.slots.find(s => s.active);
    const send = body => call(path(), body).then(draw).catch(fail);
    $("slots").replaceChildren(...data.slots.map(s => {
      const card = document.createElement("section"), text = document.createElement("p");
      const use = document.createElement("button"), rename = document.createElement("button");
      card.className = "panel";
      text.textContent = `${s.name} · ${s.class} · level ${s.level} · ${s.xp} XP · ${s.mode === "permadeath" ? "Permadeath" : s.mode ? "Never Die" : "mode not chosen (Never Die)"}`;
      use.textContent = s.active ? "Active" : "Switch";
      use.disabled = s.active;
      use.onclick = () => send({ action: "switch", slot: s.id });
      rename.textContent = "Rename";
      rename.onclick = () => {
        const name = prompt("Character name", s.name);
        if (name) send({ action: "rename", slot: s.id, name });
      };
      card.append(text, use, rename);
      if (!s.mode) for (const [mode, label] of [["never_die", "Never Die"], ["permadeath", "Permadeath"]]) {
        const pick = document.createElement("button");
        pick.textContent = label;
        pick.onclick = () => {
          const warning = mode === "permadeath" ? " If this character is knocked out, its save and equipped Move Set are deleted." : "";
          if (confirm(`Lock in ${label} for ${s.name}? You can't change it.${warning}`)) send({ action: "mode", slot: s.id, mode });
        };
        card.append(pick);
      }
      return card;
    }));
    $("status").textContent = now ? `Equipped: ${now.name} (${now.id})` : "Nothing equipped.";
    $("list").replaceChildren(...data.owned.map(set => {
      const card = document.createElement("section"), text = document.createElement("p"), button = document.createElement("button");
      card.className = "panel";
      text.textContent = `${set.name} (${set.id}) ${set.statement}`;
      button.textContent = now && now.id === set.id ? "Equipped" : "Equip";
      button.disabled = Boolean(now && now.id === set.id);
      button.onclick = async () => {
        if (now && !confirm(`Replace ${now.name} (${now.id}) with ${set.name} (${set.id})?`)) return;
        try { draw(await call(path(), { slot: active.id, id: set.id, replacing: now ? now.id : "" })); }
        catch (e) { fail(e); }
      };
      card.append(text, button);
      return card;
    }));
    $("memorials").replaceChildren(...data.memorials.map(m => {
      const line = document.createElement("p");
      line.textContent = `💀 ${m.name} · level ${m.level}${m.moveset ? " · lost " + m.moveset : ""}`;
      return line;
    }));
    if (!data.owned.length) $("list").textContent = "You haven't earned any Move Sets yet.";
  }
  const load = () => { $("list").replaceChildren(); $("slots").replaceChildren(); call(path()).then(draw).catch(fail); };
  $("server").onchange = load;
  call("/api/movesets").then(d => {
    $("server").replaceChildren(...d.guilds.map(g => new Option(g.name, g.id)));
    if (d.guilds.length) { load(); document.dispatchEvent(new Event("servers-ready")); } else $("status").textContent = "No shared servers found.";
  }).catch(fail);
})();
