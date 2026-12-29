(() => {
  const $ = id => document.getElementById(id);
  const path = () => "/api/crafting/" + $("server").value;
  const list = items => Object.entries(items).map(([k, v]) => `${v}× ${k}`).join(", ");
  const el = (tag, text, click) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (click) node.onclick = click;
    return node;
  };
  async function call(body) {
    const r = await fetch(path(), body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const out = await r.json();
    if (!r.ok) throw new Error(out.detail || "Something went wrong.");
    return out;
  }
  function draw(data) {
    $("bag").textContent = `${data.coins} coins · ${list(data.items) || "no items yet"}`;
    $("recipe-admin").hidden = !data.admin;
    $("recipes").replaceChildren(...Object.entries(data.recipes).map(([name, r]) => {
      const card = el("section", "");
      card.className = "panel";
      card.append(el("p", `${name}: ${list(r.needs)} + ${r.coins} coins → ${r.quantity}× ${r.result}`),
        el("button", "Craft", () => {
          if (confirm(`Use these to make ${r.result}?`)) send({ action: "craft", name, operation: crypto.randomUUID() });
        }));
      if (data.admin) card.append(el("button", "Delete", () => confirm(`Delete ${name}?`) && send({ action: "delete", name })));
      return card;
    }));
  }
  const send = body => call(body).then(d => { draw(d); $("craft-status").textContent = "Done."; })
    .catch(e => { $("craft-status").textContent = e.message; });
  const load = () => call().then(d => { draw(d); $("craft-status").textContent = ""; })
    .catch(e => { $("recipes").replaceChildren(); $("craft-status").textContent = e.message; });
  $("server").addEventListener("change", load);
  document.addEventListener("servers-ready", load);
  $("recipe-save").onclick = () => {
    const needs = {};
    for (const part of $("recipe-needs").value.split(",")) {
      const [, amount, item] = part.trim().match(/^(\d+)\s*x?\s+(.+)$/i) || [];
      if (!item) { $("craft-status").textContent = "Write ingredients like: 2 Iron, 1 Wood"; return; }
      needs[item] = Number(amount);
    }
    send({ action: "save", name: $("recipe-name").value, needs, coins: Number($("recipe-coins").value),
      result: $("recipe-result").value, quantity: Number($("recipe-quantity").value) });
  };
})();
