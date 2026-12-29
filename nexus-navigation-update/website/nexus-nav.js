/* NEXUS global navigation: module dock + command palette on every page.
   Adds a "Modules" menu to the top bar and a Ctrl/Cmd+K palette for jumping
   between modules, tools and quick actions. Pure navigation — page logic is untouched. */
(() => {
  if (window.self !== window.top) return; // never inside an embedded frame
  const bar = document.querySelector('.topbar');
  if (!bar) return;
  const here = (location.pathname.replace(/\/+$/, '') || '/').toLowerCase();
  const simple = bar.hasAttribute('data-nx-simple');
  const esc = t => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const norm = p => (p.replace(/\/+$/, '') || '/').toLowerCase();

  const MODULES = [
    { name: 'Server Management', href: '/server-management', desc: 'Moderation, AutoMod, welcome, tickets, logging, roles', icon: '⌘', group: 'Manage' },
    { name: 'Echo', href: '/echo', desc: 'Your server’s assistant, starters and appearance', icon: '◉', group: 'Manage' },
    { name: 'Games', href: '/games', desc: 'Boss raids, module access and game settings', icon: '◇', group: 'Play & Explore' },
    { name: 'Raid Workshop', href: '/raids', desc: 'Techniques, loot, encounters, rewards and setup', icon: '✦', group: 'Play & Explore' },
    { name: 'Technique Forge', href: '/forge', desc: 'Build any technique, by blocks or code', icon: '⚒', group: 'Play & Explore' },
    { name: 'Characters & Market', href: '/movesets', desc: 'Characters, Move Sets, crafting and the Black Market', icon: '⚔', group: 'Play & Explore' },
    { name: 'Builder Access', href: '/builders', desc: 'Temporary builder invites and sessions', icon: '⚿', group: 'Manage' },
    { name: 'Technique Vault', href: '/vault', desc: 'Carry techniques between your servers', icon: '✧', group: 'Play & Explore' },
    { name: 'Archive', href: '/archives', desc: 'Conversations, quotes and saved knowledge', icon: '▤', group: 'Play & Explore' },
    { name: 'Community', href: '/community', desc: 'Roadmap, intro cards and recaps', icon: '✚', group: 'Play & Explore' },
    { name: 'Guide', href: '/guide', desc: 'Plain-language help for everything', icon: '?', group: 'Explore' },
    { name: 'Home', href: '/', desc: 'Back to the NEXUS front page', icon: '◈', group: 'Explore' },
  ];
  const INVITE = 'https://discord.com/oauth2/authorize?client_id=1578591755048063149&scope=bot%20applications.commands&permissions=8';

  /* ---------- module dock button ---------- */
  if (!simple && !bar.querySelector('.nx-menu')) {
    const groups = [];
    for (const item of MODULES) {
      if (item.href === '/') continue;
      let g = groups.find(x => x.label === item.group);
      if (!g) { g = { label: item.group, items: [] }; groups.push(g); }
      g.items.push(item);
    }
    const wrap = document.createElement('div');
    wrap.className = 'nx-menu';
    wrap.innerHTML = '<button class="nx-menu-btn" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="nx-menu-panel">' +
      '<span class="nx-dock-ico" aria-hidden="true">✦</span>Modules' +
      '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 8l5 5 5-5"/></svg></button>' +
      '<div class="nx-menu-panel" id="nx-menu-panel">' +
      groups.map(g => '<div class="nx-group"><span>' + esc(g.label) + '</span>' + g.items.map(i =>
        '<a class="nx-item" href="' + i.href + '"' + (norm(i.href) === here ? ' aria-current="page"' : '') + '>' +
        '<span class="nx-item-ico" aria-hidden="true">' + i.icon + '</span>' +
        '<span class="nx-item-copy"><strong>' + esc(i.name) + '</strong><small>' + esc(i.desc) + '</small></span></a>').join('') + '</div>').join('') +
      '</div>';
    bar.insertBefore(wrap, bar.querySelector('.top-actions'));
    const btn = wrap.querySelector('.nx-menu-btn');
    const set = open => { wrap.classList.toggle('open', open); btn.setAttribute('aria-expanded', String(open)); };
    btn.addEventListener('click', e => { e.stopPropagation(); set(!wrap.classList.contains('open')); });
    document.addEventListener('click', e => { if (!wrap.contains(e.target)) set(false); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && wrap.classList.contains('open')) { set(false); btn.focus(); } });
  }

  /* ---------- command palette ---------- */
  if (document.querySelector('.nx-pal-backdrop')) return;

  const ACTION_ITEMS = [
    { name: 'Add NEXUS to Discord', desc: 'Open the Discord invite link in a new tab', icon: '＋', group: 'Actions', href: INVITE, external: true, keywords: 'invite install bot discord' },
    { name: 'Sign out', desc: 'End this browser session', icon: '⏻', group: 'Actions', action: 'logout', keywords: 'log out exit' },
    { name: 'Scroll to top', desc: 'Jump back to the top of this page', icon: '↑', group: 'Actions', action: 'top', keywords: 'up' },
  ];
  const ALL_ITEMS = [...MODULES.map(m => ({ ...m, keywords: (m.name + ' ' + m.desc + ' ' + m.group).toLowerCase() })), ...ACTION_ITEMS,
    ...(window.NEXUS_GUIDE || []).map(g => ({ name: g[1], desc: g[3] || g[2], icon: '?', group: 'How do I…', href: '/guide#' + g[0], keywords: g.join(' ').toLowerCase() }))];

  const actions = document.querySelector('.top-actions') || bar;
  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'nx-palette-btn';
  trigger.setAttribute('aria-label', 'Open command palette');
  trigger.innerHTML = '<span class="nx-pal-search-ico" aria-hidden="true">⌕</span><span class="nx-palette-label">Jump to…</span><span class="nx-kbd">Ctrl K</span>';
  actions.insertBefore(trigger, actions.firstChild);

  const backdrop = document.createElement('div');
  backdrop.className = 'nx-pal-backdrop';
  backdrop.hidden = true;
  backdrop.innerHTML = '<div class="nx-pal" role="dialog" aria-modal="true" aria-label="Command palette">' +
    '<div class="nx-pal-input-wrap"><span class="nx-pal-icon" aria-hidden="true">⌕</span>' +
    '<input class="nx-pal-input" type="text" autocomplete="off" spellcheck="false" placeholder="Jump to a module or action…" aria-label="Search modules and actions">' +
    '<span class="nx-pal-kbd">Esc</span></div>' +
    '<div class="nx-pal-list" role="listbox"></div>' +
    '<div class="nx-pal-foot"><span><span class="nx-pal-kbd">↑</span> <span class="nx-pal-kbd">↓</span> move</span><span><span class="nx-pal-kbd">Enter</span> open</span><span><span class="nx-pal-kbd">Esc</span> close</span></div></div>';
  document.body.appendChild(backdrop);
  const input = backdrop.querySelector('.nx-pal-input');
  const list = backdrop.querySelector('.nx-pal-list');
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || '');
  const kbdLabel = trigger.querySelector('.nx-kbd');
  if (kbdLabel) kbdLabel.textContent = isMac ? '⌘ K' : 'Ctrl K';

  let visible = [];
  let active = 0;

  function score(item, query) {
    if (!query) return 1;
    const hay = item.keywords || '';
    const name = item.name.toLowerCase();
    if (name.startsWith(query)) return 3;
    if (name.includes(query)) return 2;
    return hay.includes(query) ? 1 : 0;
  }

  function render() {
    const query = input.value.trim().toLowerCase();
    visible = ALL_ITEMS.map(item => ({ item, s: score(item, query) })).filter(x => x.s > 0)
      .sort((a, b) => b.s - a.s || a.item.name.localeCompare(b.item.name)).map(x => x.item);
    if (active >= visible.length) active = Math.max(0, visible.length - 1);
    if (!visible.length) {
      list.innerHTML = '<div class="nx-pal-empty">No modules or actions match “' + esc(input.value.trim()) + '”. Try “games”, “archive” or “invite”.</div>';
      return;
    }
    let html = '';
    let lastGroup = '';
    visible.forEach((item, i) => {
      if (item.group !== lastGroup) { html += '<div class="nx-pal-group">' + esc(item.group) + '</div>'; lastGroup = item.group; }
      const current = item.href && norm(item.href) === here ? '<small>Current page</small>' : '';
      html += '<div class="nx-pal-item' + (i === active ? ' active' : '') + '" role="option" aria-selected="' + (i === active) + '" data-index="' + i + '">' +
        '<span class="nx-pal-ico" aria-hidden="true">' + item.icon + '</span>' +
        '<span class="nx-pal-item-copy"><strong>' + esc(item.name) + '</strong>' + current + '<small>' + esc(item.desc) + '</small></span></div>';
    });
    list.innerHTML = html;
    const activeEl = list.querySelector('.nx-pal-item.active');
    if (activeEl && activeEl.scrollIntoView) activeEl.scrollIntoView({ block: 'nearest' });
  }

  function run(item) {
    if (!item) return;
    closePalette();
    if (item.href) {
      if (item.external) window.open(item.href, '_blank', 'noopener');
      else location.href = item.href;
      return;
    }
    if (item.action === 'top') window.scrollTo({ top: 0, behavior: 'smooth' });
    if (item.action === 'logout') {
      const btn = document.getElementById('logout');
      if (btn && !btn.classList.contains('hidden') && !btn.hidden) btn.click();
      else location.href = '/';
    }
  }

  function openPalette() {
    backdrop.hidden = false;
    input.value = '';
    active = 0;
    render();
    requestAnimationFrame(() => input.focus());
  }
  function closePalette() { backdrop.hidden = true; }

  trigger.addEventListener('click', openPalette);
  backdrop.addEventListener('mousedown', e => { if (e.target === backdrop) closePalette(); });
  input.addEventListener('input', () => { active = 0; render(); });
  list.addEventListener('mousemove', e => {
    const row = e.target.closest && e.target.closest('.nx-pal-item');
    if (!row) return;
    const idx = Number(row.dataset.index);
    if (idx !== active) { active = idx; [...list.querySelectorAll('.nx-pal-item')].forEach((el, i) => { el.classList.toggle('active', i === idx); el.setAttribute('aria-selected', String(i === idx)); }); }
  });
  list.addEventListener('click', e => {
    const row = e.target.closest && e.target.closest('.nx-pal-item');
    if (row) run(visible[Number(row.dataset.index)]);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(visible.length - 1, active + 1); render(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(0, active - 1); render(); }
    else if (e.key === 'Enter') { e.preventDefault(); run(visible[active]); }
    else if (e.key === 'Escape') { e.preventDefault(); closePalette(); }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !backdrop.hidden) { closePalette(); return; }
    const key = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && key === 'k') { e.preventDefault(); backdrop.hidden ? openPalette() : closePalette(); return; }
    if (key === '/' && backdrop.hidden) {
      const t = e.target;
      const typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);
      if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); openPalette(); }
    }
  });
})();
