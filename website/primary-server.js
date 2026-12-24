// Primary server: remembered in this browser and selected first on every page with a server picker.
(() => {
  const select = document.getElementById("guild-select");
  if (!select) return;
  const KEY = "nexus-primary-guild";
  const read = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  const button = document.createElement("button");
  button.type = "button";
  const paint = () => {
    const isPrimary = !!select.value && read() === select.value;
    button.textContent = isPrimary ? "★ Primary server" : "☆ Set as primary";
    button.disabled = !select.value || isPrimary;
  };
  button.addEventListener("click", () => {
    try { localStorage.setItem(KEY, select.value); } catch {}
    paint();
  });
  select.addEventListener("change", paint);
  select.after(button);
  let applied = false;
  const apply = () => {
    const options = [...select.options].filter(o => o.value);
    if (!applied && options.length) {
      applied = true;
      const saved = read();
      const linked = new URLSearchParams(location.search).get("guild_id");
      if (!linked && saved && saved !== select.value && options.some(o => o.value === saved)) {
        select.value = saved;
        select.dispatchEvent(new Event("change"));
      }
    }
    paint();
  };
  new MutationObserver(apply).observe(select, { childList: true });
  apply();
})();
