(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const state = $("report-state");
  const card = $("report-card");

  function duration(seconds) {
    const value = Math.max(0, Number(seconds) || 0);
    const minutes = Math.floor(value / 60);
    const remaining = value % 60;
    return minutes ? minutes + "m " + remaining + "s" : remaining + "s";
  }

  function dateLabel(timestamp) {
    const date = new Date((Number(timestamp) || 0) * 1000);
    return Number.isNaN(date.getTime()) ? "Date unavailable" : date.toLocaleString();
  }

  function addPlayer(player, maximum) {
    const row = document.createElement("div");
    row.className = "report-player";
    const name = document.createElement("div");
    name.className = "report-player-name";
    name.textContent = player.name || "Raid member";
    const meta = document.createElement("div");
    meta.className = "report-player-meta";
    meta.textContent = Number(player.damage || 0).toLocaleString() + " damage · " +
      Number(player.coins || 0).toLocaleString() + " coins · " +
      Number(player.xp || 0).toLocaleString() + " XP";
    const bar = document.createElement("div");
    bar.className = "report-bar";
    const fill = document.createElement("span");
    fill.style.setProperty("--damage", Math.max(0, Math.min(100, Number(player.damage || 0) / Math.max(1, maximum) * 100)) + "%");
    bar.append(fill);
    row.append(name, meta, bar);
    const loot = Array.isArray(player.loot) ? player.loot.filter(Boolean) : [];
    if (loot.length) {
      const details = document.createElement("div");
      details.className = "report-loot";
      details.textContent = "Loot & unlocks: " + loot.join(" · ");
      row.append(details);
    }
    return row;
  }

  async function load() {
    const params = new URLSearchParams(location.search);
    const guildId = params.get("guild_id") || "";
    const reportId = params.get("report_id") || "";
    if (!/^\d{5,25}$/.test(guildId) || !/^[A-Za-z0-9_-]{8,80}$/.test(reportId)) {
      state.textContent = "This report link is incomplete or invalid.";
      return;
    }
    try {
      const response = await fetch("/api/public/raid-reports/" + encodeURIComponent(guildId) + "/" + encodeURIComponent(reportId), {
        credentials: "same-origin",
        headers: { "Accept": "application/json" }
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "This battle report could not be found.");
      $("report-guild").textContent = data.guild_name || "NEXUS RAID";
      $("report-boss").textContent = data.boss_name || "Unknown boss";
      $("report-date").textContent = "Completed " + dateLabel(data.ended_at);
      $("report-mvp").textContent = data.mvp || "—";
      $("report-duration").textContent = duration(data.duration_seconds);
      $("report-rounds").textContent = String(Math.max(0, Number(data.rounds) || 0));
      const players = Array.isArray(data.players) ? data.players : [];
      $("report-party").textContent = String(players.length);
      const maxDamage = Math.max(1, ...players.map(player => Number(player.damage) || 0));
      const list = $("report-players");
      list.replaceChildren();
      if (!players.length) {
        const empty = document.createElement("p");
        empty.className = "report-meta";
        empty.textContent = "No player damage was recorded.";
        list.append(empty);
      } else {
        players.forEach(player => list.append(addPlayer(player, maxDamage)));
      }
      const total = players.reduce((sum, p) => sum + (Number(p.damage) || 0), 0);
      Array.from(list.children).forEach((row, i) => {
        if (!players[i] || !total) return;
        const share = document.createElement("div");
        share.className = "report-meta";
        share.textContent = Math.round((Number(players[i].damage) || 0) / total * 100) + "% of party damage";
        row.append(share);
      });
      const moments = Array.isArray(data.moments) && data.moments.length ? data.moments : ["No moments were recorded for this raid."];
      $("report-moments").replaceChildren(...moments.map(text => Object.assign(document.createElement("li"), { textContent: text })));
      state.hidden = true;
      card.hidden = false;
    } catch (error) {
      state.textContent = error && error.message ? error.message : "This battle report could not be loaded.";
    }
  }

  $("report-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      $("report-copy").textContent = "Link copied";
    } catch {
      $("report-copy").textContent = "Copy unavailable";
    }
  });
  load();
})();
