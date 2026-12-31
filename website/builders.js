(() => {
  const $ = id => document.getElementById(id);
  const invite = new URLSearchParams(location.hash.slice(1));
  async function call(path, body) {
    const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const out = await r.json();
    if (!r.ok) throw new Error(out.detail || "Something went wrong.");
    return out;
  }
  const path = () => "/api/builder-sessions/" + $("server").value;
  const fail = e => { $("status").textContent = e.message; };
  function draw(data) {
    $("status").textContent = "";
    $("invite").hidden = !data.admin;
    $("list").replaceChildren(...data.sessions.map(s => {
      const card = document.createElement("section"), text = document.createElement("p"), end = document.createElement("button");
      card.className = "panel";
      text.textContent = `${s.user} · ${s.workspaces.join(", ")} · ${s.active ? "active" : "invite not used"} · code ${s.allow_code ? "on" : "off"} · ends ${new Date(s.expires * 1000).toLocaleString()}`;
      end.textContent = "Revoke";
      end.onclick = () => confirm("End this access now?") && call(path(), { action: "revoke", id: s.id }).then(draw).catch(fail);
      card.append(text, end);
      if (s.active) for (const ws of s.workspaces) {
        const link = document.createElement("a");
        link.href = `/forge?guild_id=${$("server").value}&section=${ws}`;
        link.textContent = `Open ${ws} builder `;
        card.append(link);
      }
      return card;
    }));
    if (!data.sessions.length) $("list").textContent = "No builder sessions.";
  }
  const load = () => { $("link").hidden = true; call(path()).then(draw).catch(fail); };
  $("server").onchange = load;
  $("send").onclick = () => call(path(), { action: "invite", user: $("user").value.trim(), hours: Number($("hours").value),
    workspaces: [...document.querySelectorAll("input[name=ws]:checked")].map(i => i.value), allow_code: $("allow-code").checked }).then(data => {
    draw(data);
    $("link").value = `${location.origin}/builders#guild=${$("server").value}&token=${data.token}`;
    $("link").hidden = false;
    $("status").textContent = "Copy this link now. It's shown once.";
  }).catch(fail);
  call("/api/movesets").then(async d => {
    $("server").replaceChildren(...d.guilds.map(g => new Option(g.name, g.id)));
    if (!d.guilds.length) { $("status").textContent = "No shared servers found."; return; }
    if (invite.get("token")) {
      $("server").value = invite.get("guild");
      const data = await call(path(), { action: "redeem", token: invite.get("token") });
      history.replaceState(null, "", location.pathname);
      draw(data);
    } else load();
  }).catch(fail);
})();
