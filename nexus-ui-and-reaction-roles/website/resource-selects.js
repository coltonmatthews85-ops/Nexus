/* NEXUS shared searchable picker.
   One component for every single/multi select in the dashboards. It replaces a
   <select> with a trigger button and renders its menu in a fixed-position panel
   attached to <body>, so menus are never clipped by cards, scroll panels, or
   iframes, flip upward near the bottom of the screen, stay inside the viewport,
   and keep full option lists searchable. */
(() => {
  const STATE = { open: null, uid: 0 };

  const style = document.createElement('style');
  /* Styled with the shared NEXUS ORBIT palette (see nexus-ui.css). */
  style.textContent = `
  select[data-nx-mounted="1"]{display:none!important}
  .nxp-trigger{box-sizing:border-box;display:flex;align-items:center;justify-content:space-between;gap:10px;width:100%;min-height:46px;padding:10px 14px;border:1px solid #332a72;border-radius:12px;background:rgba(32,26,74,.82);color:#f4f1ff;font:500 14px "DM Sans",system-ui,sans-serif;text-align:left;cursor:pointer;transition:border-color .2s,box-shadow .2s}
  .nxp-trigger:hover{border-color:#5a49b8}
  .nxp-trigger:focus-visible{outline:none;border-color:#7b5cff;box-shadow:0 0 0 4px rgba(139,110,250,.22)}
  .nxp-trigger:disabled{opacity:.55;cursor:not-allowed}
  .nxp-trigger .nxp-trigger-text{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .nxp-trigger .nxp-trigger-text.nxp-placeholder{color:#77709f}
  .nxp-trigger .nxp-chevron{flex:0 0 auto;width:8px;height:8px;margin:-4px 4px 0 0;border-right:2px solid #b4a5ff;border-bottom:2px solid #b4a5ff;transform:rotate(45deg);transition:transform .34s cubic-bezier(.22,.8,.24,1),margin .34s cubic-bezier(.22,.8,.24,1)}
  .nxp-trigger:hover .nxp-chevron{filter:drop-shadow(0 0 6px rgba(139,110,250,.9))}
  .nxp-trigger[aria-expanded="true"] .nxp-chevron{transform:rotate(225deg);margin-top:4px}
  .nxp-panel{position:fixed;z-index:2147483000;box-sizing:border-box;display:flex;flex-direction:column;gap:8px;padding:10px;border:1px solid #8a7ae4;border-radius:16px;background:rgba(13,9,42,.98);color:#f4f1ff;box-shadow:0 30px 70px -18px #000,0 0 0 1px rgba(139,110,250,.24);font:14px "DM Sans",system-ui,sans-serif;-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px)}
  .nxp-panel[hidden]{display:none!important}
  .nxp-search-row{display:flex;gap:6px;align-items:center;flex:0 0 auto}
  .nxp-search{box-sizing:border-box;flex:1 1 auto;min-width:0;width:100%;padding:9px 12px;border:1px solid #332a72;border-radius:10px;background:rgba(32,26,74,.82);color:#f4f1ff;font:500 14px "DM Sans",system-ui,sans-serif}
  .nxp-search:focus{outline:none;border-color:#7b5cff;box-shadow:0 0 0 4px rgba(139,110,250,.22)}
  .nxp-clear-search{flex:0 0 auto;min-width:36px;min-height:38px;padding:0 10px;border:1px solid rgba(190,175,255,.3);border-radius:10px;background:rgba(139,110,250,.12);color:#f0ebff;font:16px/1 "DM Sans",sans-serif;cursor:pointer;transition:background .2s,transform .3s cubic-bezier(.22,.8,.24,1)}
  .nxp-clear-search:hover{background:rgba(139,110,250,.3);color:#fff;transform:rotate(90deg)}
  .nxp-list{display:flex;flex-direction:column;gap:3px;flex:1 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain;max-height:300px}
  .nxp-option{box-sizing:border-box;display:flex;flex-direction:row;align-items:center;justify-content:flex-start;gap:10px;width:100%;min-height:40px;padding:8px 11px;margin:0;border:1px solid transparent;border-radius:10px;background:transparent;color:#ddd7f8;font:500 14px "DM Sans",system-ui,sans-serif;text-align:left;cursor:pointer;transition:background .16s,border-color .16s}
  .nxp-option:hover{background:rgba(139,110,250,.16);border-color:rgba(190,175,255,.22)}
  .nxp-option.nxp-selected{background:rgba(139,110,250,.28);border-color:rgba(190,175,255,.35);color:#fff}
  .nxp-option input{flex:0 0 19px;width:19px;height:19px;margin:0;padding:0;cursor:pointer}
  .nxp-option span{flex:1 1 auto;min-width:0;white-space:normal;overflow-wrap:anywhere}
  .nxp-option[hidden]{display:none!important}
  .nxp-note{padding:10px;color:#a9a2d4;font-size:13px;line-height:1.5}
  .nxp-note[hidden]{display:none!important}
  .nxp-error{padding:9px 11px;border:1px solid rgba(255,143,168,.5);border-radius:10px;background:rgba(48,14,26,.9);color:#ffc7d1;font-size:12px;line-height:1.5}
  .nxp-error[hidden]{display:none!important}
  .nxp-create{flex:0 0 auto;min-height:40px;padding:8px 12px;border:1px solid rgba(190,175,255,.3);border-radius:10px;background:rgba(139,110,250,.1);color:#d6ceff;font:600 13px "DM Sans",system-ui,sans-serif;text-align:left;cursor:pointer;transition:background .2s}
  .nxp-create:hover{background:rgba(139,110,250,.24);color:#fff}
  .nxp-create[hidden]{display:none!important}
  .nxp-create-row{display:flex;gap:6px;flex:0 0 auto}
  .nxp-create-row[hidden]{display:none!important}
  .nxp-create-row input{flex:1 1 auto;min-width:0;padding:9px 12px;border:1px solid #332a72;border-radius:10px;background:rgba(32,26,74,.82);color:#f4f1ff;font:500 14px "DM Sans",system-ui,sans-serif}
  .nxp-create-row button{flex:0 0 auto;padding:8px 14px;border:1px solid rgba(170,150,255,.5);border-radius:10px;background:linear-gradient(135deg,#8f78ff,#6a4cf0 46%,#371799);color:#fff;font:700 13px "DM Sans",system-ui,sans-serif;cursor:pointer}
  .nxp-create-row button:disabled{opacity:.55;cursor:not-allowed}
  @media(prefers-reduced-motion:reduce){.nxp-trigger .nxp-chevron,.nxp-clear-search{transition:none}}
  `;
  document.head.append(style);

  function guildId(select) {
    const query = new URLSearchParams(location.search);
    return select.dataset.guildId || query.get('guild_id') || document.getElementById('guild-select')?.value || document.getElementById('guild')?.value || '';
  }

  function mount(select) {
    if (!select || select.dataset.nxMounted === '1') return;
    select.dataset.nxMounted = '1';
    const uid = 'nxp' + (++STATE.uid);
    const multi = !!select.multiple;
    select.hidden = true;
    select.setAttribute('aria-hidden', 'true');

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'nxp-trigger';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    const triggerText = document.createElement('span');
    triggerText.className = 'nxp-trigger-text';
    const chevron = document.createElement('span');
    chevron.className = 'nxp-chevron';
    chevron.setAttribute('aria-hidden', 'true');
    trigger.append(triggerText, chevron);
    select.insertAdjacentElement('afterend', trigger);

    const panel = document.createElement('div');
    panel.className = 'nxp-panel';
    panel.hidden = true;
    panel.setAttribute('role', 'dialog');
    const searchRow = document.createElement('div');
    searchRow.className = 'nxp-search-row';
    const search = document.createElement('input');
    search.className = 'nxp-search';
    search.type = 'search';
    search.autocomplete = 'off';
    search.spellcheck = false;
    const clearSearch = document.createElement('button');
    clearSearch.type = 'button';
    clearSearch.className = 'nxp-clear-search';
    clearSearch.textContent = '×';
    clearSearch.title = 'Clear search';
    clearSearch.setAttribute('aria-label', 'Clear search');
    clearSearch.hidden = true;
    searchRow.append(search, clearSearch);
    const list = document.createElement('div');
    list.className = 'nxp-list';
    list.setAttribute('role', 'listbox');
    if (multi) list.setAttribute('aria-multiselectable', 'true');
    const note = document.createElement('div');
    note.className = 'nxp-note';
    note.hidden = true;
    const error = document.createElement('div');
    error.className = 'nxp-error';
    error.hidden = true;
    const create = document.createElement('button');
    create.type = 'button';
    create.className = 'nxp-create';
    create.hidden = true;
    const createRow = document.createElement('div');
    createRow.className = 'nxp-create-row';
    createRow.hidden = true;
    const createInput = document.createElement('input');
    createInput.type = 'text';
    createInput.maxLength = 100;
    createInput.placeholder = 'New name';
    const createConfirm = document.createElement('button');
    createConfirm.type = 'button';
    createConfirm.textContent = 'Create';
    createRow.append(createInput, createConfirm);
    panel.append(searchRow, note, list, error, create, createRow);
    document.body.append(panel);

    // Read when needed: dashboards often tag a dropdown after it has been mounted.
    const createType = () => {
      const kind = (select.dataset.resourceKind || select.dataset.createResource || '').toLowerCase();
      return ['role', 'channel', 'voice', 'category'].find(type => kind.includes(type)) || '';
    };
    const NOUNS = { role: 'role', channel: 'channel', voice: 'voice channel', category: 'category' };
    function showCreate() {
      const type = createType();
      create.hidden = !type || select.hasAttribute('data-nx-no-create');
      createRow.hidden = true;
      if (!type) return;
      create.textContent = '＋ Create a new ' + NOUNS[type];
      createInput.placeholder = 'New ' + NOUNS[type] + ' name';
      createInput.maxLength = 100;
    }

    function labelFor() {
      const chosen = [...select.options].filter(option => option.selected);
      const real = chosen.filter(option => option.value !== '');
      if (!chosen.length) return { text: select.dataset.placeholder || 'Choose…', placeholder: true };
      if (multi) {
        if (!real.length) return { text: select.dataset.placeholder || 'Choose…', placeholder: true };
        const names = real.slice(0, 2).map(option => option.textContent.trim()).join(', ');
        return { text: real.length + ' selected · ' + names + (real.length > 2 ? '…' : ''), placeholder: false };
      }
      const option = chosen[0];
      if (!option.value) {
        const emptyText = (option.textContent || '').trim();
        return { text: emptyText || select.dataset.placeholder || 'Choose…', placeholder: true };
      }
      return { text: (option.textContent || option.value).trim(), placeholder: false };
    }

    function updateTrigger() {
      const label = labelFor();
      triggerText.textContent = label.text;
      triggerText.classList.toggle('nxp-placeholder', label.placeholder);
      trigger.disabled = !!select.disabled;
      trigger.title = label.text;
    }

    function applyFilter() {
      const q = search.value.trim().toLowerCase();
      let visible = 0;
      let total = 0;
      for (const row of list.children) {
        if (!row.classList.contains('nxp-option')) continue;
        total++;
        const match = !q || (row.dataset.search || '').includes(q);
        row.hidden = !match;
        if (match) visible++;
      }
      clearSearch.hidden = !q;
      if (total === 0) {
        note.hidden = false;
        note.textContent = select.dataset.nxLoading === '1'
          ? 'Loading options…'
          : (select.dataset.emptyText || 'No options available yet.');
      } else if (visible === 0) {
        note.hidden = false;
        const kind = (select.dataset.resourceKind || 'options').replace(/s$/, '');
        note.textContent = q ? `No ${kind} match "${q}". Try another name.` : 'No options available yet.';
      } else {
        note.hidden = true;
        note.textContent = '';
      }
      return visible;
    }

    function renderList() {
      list.replaceChildren();
      const options = [...select.options];
      if (!options.length && select.dataset.nxLoading === '1') {
        note.hidden = false;
        note.textContent = 'Loading options…';
      }
      const age = (select.dataset.nxLoading === '1');
      if (age) return;
      for (const option of options) {
        const value = option.value;
        const label = (option.textContent || value || 'None').trim();
        const row = document.createElement('label');
        row.className = 'nxp-option' + (option.selected ? ' nxp-selected' : '');
        row.dataset.search = (label + ' ' + value).toLowerCase();
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', option.selected ? 'true' : 'false');
        const control = document.createElement('input');
        control.type = multi ? 'checkbox' : 'radio';
        control.name = uid;
        control.value = value;
        control.checked = option.selected;
        if (select.disabled) control.disabled = true;
        control.addEventListener('change', () => {
          if (multi) {
            option.selected = control.checked;
          } else {
            select.value = value;
            closePanel();
          }
          select.dispatchEvent(new Event('input', { bubbles: true }));
          select.dispatchEvent(new Event('change', { bubbles: true }));
          renderList();
          updateTrigger();
          if (multi) applyFilter();
        });
        const text = document.createElement('span');
        text.textContent = label;
        row.append(control, text);
        list.append(row);
      }
      applyFilter();
    }

    function position() {
      if (panel.hidden) return;
      const r = trigger.getBoundingClientRect();
      const vw = window.innerWidth || document.documentElement.clientWidth;
      const vh = window.innerHeight || document.documentElement.clientHeight;
      const margin = 10;
      const gap = 6;
      const width = Math.min(Math.max(r.width, 260), Math.max(240, vw - margin * 2), 480);
      panel.style.width = width + 'px';
      panel.style.left = Math.max(margin, Math.min(r.left, vw - width - margin)) + 'px';
      panel.style.maxHeight = 'none';
      const natural = Math.min(panel.scrollHeight || 300, 420);
      const below = vh - r.bottom - gap - margin;
      const above = r.top - gap - margin;
      const openAbove = below < natural && above > below;
      const available = Math.max(150, Math.min(natural, openAbove ? above : below));
      const height = Math.min(natural, available);
      panel.style.maxHeight = height + 'px';
      let top = openAbove ? r.top - gap - height : r.bottom + gap;
      top = Math.max(margin, Math.min(top, vh - margin - height));
      panel.style.top = top + 'px';
      panel.dataset.above = openAbove ? '1' : '0';
    }

    let frame = 0;
    function schedulePosition() {
      if (panel.hidden || frame) return;
      frame = requestAnimationFrame(() => { frame = 0; position(); });
    }

    function closePanel() {
      if (panel.hidden) return;
      panel.hidden = true;
      trigger.setAttribute('aria-expanded', 'false');
      if (STATE.open === api) STATE.open = null;
      document.removeEventListener('pointerdown', onOutsidePointer, true);
      window.removeEventListener('resize', schedulePosition);
      window.removeEventListener('scroll', schedulePosition, true);
    }

    function onOutsidePointer(event) {
      if (panel.hidden) return;
      if (panel.contains(event.target) || trigger.contains(event.target)) return;
      closePanel();
    }

    function openPanel() {
      if (select.disabled) return;
      if (STATE.open && STATE.open !== api) STATE.open.close();
      STATE.open = api;
      panel.hidden = false;
      error.hidden = true;
      trigger.setAttribute('aria-expanded', 'true');
      search.value = '';
      showCreate();
      renderList();
      position();
      document.addEventListener('pointerdown', onOutsidePointer, true);
      window.addEventListener('resize', schedulePosition);
      window.addEventListener('scroll', schedulePosition, true);
      search.focus({ preventScroll: true });
      schedulePosition();
    }

    trigger.addEventListener('click', () => { panel.hidden ? openPanel() : closePanel(); });
    trigger.addEventListener('keydown', event => {
      if (event.key === 'ArrowDown' && panel.hidden) { event.preventDefault(); openPanel(); }
    });
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape') { event.stopPropagation(); closePanel(); trigger.focus(); }
    });
    search.addEventListener('input', applyFilter);
    clearSearch.addEventListener('click', () => { search.value = ''; applyFilter(); search.focus(); });

      create.addEventListener('click', () => {
        create.hidden = true;
        createRow.hidden = false;
        createInput.value = '';
        error.hidden = true;
        createInput.focus();
      });
      createInput.addEventListener('keydown', event => {
        if (event.key === 'Enter') { event.preventDefault(); confirmCreate(); }
        if (event.key === 'Escape') { createRow.hidden = true; create.hidden = false; }
      });
      createConfirm.addEventListener('click', confirmCreate);

    async function confirmCreate() {
      const guild = guildId(select);
      error.hidden = true;
      if (!guild) {
        error.hidden = false; error.textContent = 'Choose a Discord server first.';
        return;
      }
      const type = createType();
      const name = createInput.value.trim();
      if (name.length < 2) {
        error.hidden = false; error.textContent = 'Enter a name with at least 2 characters.';
        createInput.focus();
        return;
      }
      createConfirm.disabled = true;
      createInput.disabled = true;
      const previous = createConfirm.textContent;
      createConfirm.textContent = 'Creating…';
      try {
        const response = await fetch('/api/dashboard/guilds/' + encodeURIComponent(guild) + '/resources', {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ type, field: select.id || select.dataset.roles || 'resource-picker', name }),
        });
        let data = {};
        try { data = await response.json(); } catch {}
        if (!response.ok) throw new Error(data.detail || 'Could not create that ' + NOUNS[type] + '.');
        let option = [...select.options].find(item => item.value === String(data.resource.id));
        if (!option) {
          option = document.createElement('option');
          option.value = String(data.resource.id);
          option.textContent = data.resource.name;
          select.append(option);
        }
        // Offer the new role or channel in every other dropdown of the same type too.
        document.querySelectorAll('select[data-create-resource="' + type + '"]').forEach(other => {
          if (other !== select && ![...other.options].some(item => item.value === option.value)) other.append(new Option(option.textContent, option.value));
        });
        if (multi) option.selected = true;
        else select.value = option.value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
        createRow.hidden = true;
        create.hidden = false;
        renderList();
        updateTrigger();
        position();
        if (!multi) closePanel();
      } catch (err) {
        error.hidden = false;
        error.textContent = err && err.message ? err.message : 'Could not create that ' + NOUNS[type] + '.';
      } finally {
        createConfirm.disabled = false;
        createInput.disabled = false;
        createConfirm.textContent = previous;
      }
    }

    const api = {
      select, trigger, panel, close: closePanel, open: openPanel,
      refresh() {
        select.dataset.nxMounted = '1';
        updateTrigger();
        if (!panel.hidden) { renderList(); position(); }
      },
    };
    select._nxRefresh = api.refresh;
    panel._nxPicker = api;

    const observer = new MutationObserver(() => {
      if (!panel.hidden) { renderList(); position(); }
      updateTrigger();
    });
    observer.observe(select, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'selected'] });

    const searchPlaceholder = select.dataset.searchPlaceholder || ('Search ' + (select.dataset.resourceKind || (multi ? 'options' : 'options')) + '…');
    search.placeholder = searchPlaceholder;
    updateTrigger();
    if (!panel.hidden) renderList();
  }

  function refresh(select) {
    if (!select) return;
    if (select.dataset.nxMounted === '1') {
      if (typeof select._nxRefresh === 'function') select._nxRefresh();
    } else {
      mount(select);
    }
  }

  function mountAll(root = document) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll('select[data-nexus-resource-select],select[multiple]:not([hidden])').forEach(select => mount(select));
  }

  function closeAll() {
    if (STATE.open) STATE.open.close();
  }

  window.NexusResourceSelect = { mount, refresh, mountAll, closeAll };

  const boot = () => {
    mountAll();
    if (document.body && window.MutationObserver) {
      const observer = new MutationObserver(records => {
        for (const record of records) {
          for (const node of record.addedNodes) {
            if (node.nodeType !== 1) continue;
            if (node.matches && node.matches('select[data-nexus-resource-select],select[multiple]:not([hidden])')) mount(node);
            if (node.querySelectorAll) node.querySelectorAll('select[data-nexus-resource-select],select[multiple]:not([hidden])').forEach(select => mount(select));
          }
        }
      });
      observer.observe(document.body, { childList: true, subtree: true });
    }
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot, { once: true });
  else boot();
})();
