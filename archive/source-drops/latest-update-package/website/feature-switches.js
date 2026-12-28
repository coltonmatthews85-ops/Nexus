/* Per-feature on/off switches, shown under the module toggle. Data comes from bot/features.py. */
(() => {
  const picker = document.getElementById("guild-select"), anchor = document.querySelector(".module-control");
  if (!picker || !anchor) return;
  const make = (tag, props = {}) => Object.assign(document.createElement(tag), props);
  const wanted = location.pathname.includes("community") ? ["community"] : ["server_management", "games"];
  const panel = make("section", { className: "panel" }), status = make("p"), grid = make("div", { className: "feature-grid" });
  status.setAttribute("role", "status");
  panel.append(make("h2", { textContent: "Feature switches" }), status, grid);
  anchor.after(panel);
  let shown = "";
  async function api(id, options) {
    const r = await fetch(`/api/dashboard/guilds/${encodeURIComponent(id)}/config`, { headers: { "Content-Type": "application/json" }, ...options });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "Couldn't reach NEXUS. Try again.");
    return data;
  }
  function draw(id, list) {
    grid.replaceChildren(...(list || []).filter(f => wanted.includes(f.module)).map(f => {
      const row = make("label", { className: "feature-row" }), box = make("input", { type: "checkbox", checked: f.on }), text = make("span");
      text.append(make("strong", { textContent: f.label }), make("small", { textContent: f.help + (f.module_on ? "" : " (Module is off.)") }));
      box.onchange = async () => {
        box.disabled = true; status.textContent = "Saving…";
        try {
          const result = await api(id, { method: "PATCH", body: JSON.stringify({ section: "modules", values: { features: { [f.key]: box.checked } } }) });
          if (picker.value !== id) return;
          status.textContent = f.label + (box.checked ? " is on." : " is off.");
          draw(id, result.features);
        } catch (e) { box.checked = !box.checked; box.disabled = false; status.textContent = e.message; }
      };
      row.append(box, text);
      return row;
    }));
  }
  setInterval(async () => {
    const id = picker.value;
    if (id === shown) return;
    shown = id; grid.replaceChildren(); status.textContent = "";
    if (!id) return;
    try { const data = await api(id); if (picker.value === id) draw(id, data.features); }
    catch (e) { status.textContent = e.message; }
  }, 700);
})();
