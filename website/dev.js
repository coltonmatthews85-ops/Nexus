(async () => {
  const status = document.getElementById("status");
  try {
    const r = await fetch("/api/dev"), data = await r.json();
    if (!r.ok) throw new Error(data.detail);
    status.textContent = data.ready ? `Bot online · ${data.latency_ms} ms · ${data.servers.length} servers` : "Bot is still connecting.";
    document.getElementById("list").replaceChildren(...data.servers.map(s => {
      const card = document.createElement("section");
      card.className = "panel";
      card.textContent = `${s.name} · ${s.members} members · ${s.players} players · ${s.listings} listings · raid: ${s.raid}`;
      return card;
    }));
  } catch (e) { status.textContent = e.message; }
})();
