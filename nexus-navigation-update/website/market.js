(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, text, click) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (click) node.onclick = click;
    return node;
  };
  async function call(body) {
    const r = await fetch("/api/market/" + $("server").value, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const out = await r.json();
    if (!r.ok) throw new Error(out.detail || "Something went wrong.");
    return out;
  }
  function draw(data) {
    $("sell-item").replaceChildren(...Object.entries(data.items).map(([k, v]) => new Option(`${k} (${v})`, k)));
    $("listings").replaceChildren(...data.listings.map(row => {
      const card = el("section", "");
      card.className = "panel";
      card.append(el("p", `${row.quantity}× ${row.item} · ${row.bid ? "bid " + row.bid : "no bids"} · ends ${new Date(row.ends * 1000).toLocaleString()}` +
        (row.winning ? " · you're winning" : "") + (row.mine ? " · yours" : "")));
      if (!row.mine) card.append(el("button", `Bid ${row.least}+`, () => {
        const amount = prompt(`Your bid (at least ${row.least} coins)`, row.least);
        if (amount) send({ action: "bid", id: row.id, amount: Number(amount) });
      }));
      if (row.cancel) card.append(el("button", "Cancel", () => confirm("Cancel this listing?") && send({ action: "cancel", id: row.id })));
      return card;
    }));
    if (!data.listings.length) $("listings").textContent = "Nothing for sale yet.";
  }
  const status = text => { $("market-status").textContent = text; };
  const send = body => call(body).then(d => { draw(d); status("Done."); }).catch(e => status(e.message));
  const load = () => call().then(d => { draw(d); status(""); }).catch(e => { $("listings").replaceChildren(); status(e.message); });
  $("server").addEventListener("change", load);
  document.addEventListener("servers-ready", load);
  $("market-refresh").onclick = load;
  $("sell-button").onclick = () => send({ action: "sell", id: crypto.randomUUID(), item: $("sell-item").value,
    quantity: Number($("sell-quantity").value), start: Number($("sell-start").value),
    step: Number($("sell-step").value), hours: Number($("sell-hours").value) });
})();
