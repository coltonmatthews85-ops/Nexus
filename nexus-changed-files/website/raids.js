/* NEXUS Moveset Forge.
   One connected place for building raid content: Combat (techniques, abilities,
   synergies), Loot (crates, items, accessories), Encounters (bosses, enemies),
   Progression & Rewards, plus a separate administrator-only Raid Setup area.
   Storage shapes are unchanged, so existing saved content and the Discord bot
   keep working. */
(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const enc = encodeURIComponent;
  const clone = value => value === undefined ? undefined : JSON.parse(JSON.stringify(value));
  const isObj = value => !!value && typeof value === 'object' && !Array.isArray(value);
  const has = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const num = (value, fallback = 0) => {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  };
  const nullableNumber = value => {
    if (value === '' || value === null || value === undefined) return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? Math.max(0, parsed) : null;
  };

  const WORKSPACES = {
    combat: { label: 'Combat', icon: '✦', sections: ['techniques', 'abilities', 'synergies'] },
    loot: { label: 'Loot', icon: '▦', sections: ['crates', 'items', 'accessories'] },
    encounters: { label: 'Encounters', icon: '♜', sections: ['bosses', 'enemies'] },
    progression: { label: 'Progression & Rewards', icon: '★', sections: ['progression', 'rewards'] },
    operations: { label: 'Raid Tools', icon: '⌁', sections: ['finder', 'simulator', 'competitions'] },
    setup: { label: 'Raid Setup', icon: '⚙', sections: [] },
  };
  const WORKSPACE_ORDER = ['overview', 'combat', 'loot', 'encounters', 'progression', 'operations', 'setup'];
  const WORKSPACE_FOR_SECTION = {
    techniques: 'combat', abilities: 'combat', synergies: 'combat',
    crates: 'loot', items: 'loot', accessories: 'loot',
    bosses: 'encounters', enemies: 'encounters',
    progression: 'progression', rewards: 'progression',
  };
  const LEGACY_WORKSPACE_KEYS = {
    combat: ['techniques', 'abilities', 'synergies'],
    loot: ['crates', 'items', 'accessories'],
    encounters: ['bosses', 'enemies'],
    progression: ['progression'],
  };
  const SECTION_LIB = {
    techniques: 'techniques', abilities: 'abilities', synergies: 'synergies',
    crates: 'crates', items: 'items', accessories: 'accessories',
    bosses: 'bosses', enemies: 'enemies', progression: 'progression', rewards: 'bosses',
  };
  const SECTION_META = {
    techniques: { title: 'Movesets', singular: 'technique', desc: 'A fighting style players can use in raids. Techniques hold abilities and synergies.' },
    abilities: { title: 'Abilities', singular: 'ability', desc: 'Individual moves — attacks, heals, or passive bonuses — attached to a moveset.' },
    synergies: { title: 'Synergies', singular: 'synergy', desc: 'Bonus combinations that trigger when movesets or abilities are used together.' },
    crates: { title: 'Crates', singular: 'crate', desc: 'Reward crates that bosses can drop. Add items, set how likely each one is, and how many are given.' },
    items: { title: 'Items', singular: 'item', desc: 'Rewards players receive from crates and raids.' },
    accessories: { title: 'Accessories', singular: 'accessory', desc: 'Equipment with stats and passive bonuses that players can earn.' },
    bosses: { title: 'Bosses', singular: 'boss', desc: 'Raid bosses. A boss is a complete encounter: health, moveset, time limit, and rewards.' },
    enemies: { title: 'Enemies', singular: 'enemy', desc: 'Regular enemies, elites, and mini-bosses you can attach to encounters.' },
    progression: { title: 'Progression tracks', singular: 'progression track', desc: 'Levels, upgrade paths, unlock requirements, and milestone rewards.' },
    rewards: { title: 'Boss rewards', singular: 'reward', desc: 'What players receive for defeating each boss: coins, XP, unlocks, and crate drops.' },
  };
  const REWARD_FIELDS = ['coin_reward', 'xp_reward', 'reroll_chance_pct', 'unlock_technique', 'crate_drop', 'crate_drop_chance_pct', 'crate_min', 'crate_max'];
  const REWARD_DEFAULTS = { coin_reward: 500, xp_reward: 350, reroll_chance_pct: 35, unlock_technique: '', crate_drop: '', crate_drop_chance_pct: 0, crate_min: 1, crate_max: 2 };
  const GENERIC_ADVANCED = [
    ['abilities', 'Abilities (JSON list)', []],
    ['effects', 'Effects (JSON list)', []],
    ['triggers', 'Triggers (JSON list)', []],
    ['requirements', 'Requirements (JSON object)', {}],
    ['scaling', 'Scaling (JSON object)', {}],
    ['costs', 'Costs (JSON object)', {}],
    ['targeting', 'Targeting (JSON object)', {}],
    ['behavior', 'Behavior (JSON object)', {}],
    ['combination', 'Combination rules (JSON object)', {}],
  ];

  const TECHNIQUE_EFFECTS = {
    '': '💠 None: pure damage', lifesteal: '🩸 Lifesteal: heals you', burn: '🔥 Burn: boosts the next 3 hits',
    crit: '⚡ Critical: chance of double damage', execute: '☠️ Execute: finishes weak bosses',
    shield: '🛡️ Shield: guards you as you strike', party_heal: '🌿 Bloom: heals the party', stun: '❄️ Freeze: boss may miss',
  };
  const preset = (label, damage, effect, rarity) => ({ label, fields: { rarity, weight: '10', ce_bonus: '0', damage: String(damage), effect } });
  const TEMPLATES = {
    techniques: [
      preset('🩸 Blood Pact', 30, 'lifesteal', 'Grade 1'), preset('🔥 Phoenix Flame', 28, 'burn', 'Grade 1'),
      preset('⚡ Storm Step', 32, 'crit', 'Semi-Grade 1'), preset('☠️ Reaper’s Edge', 30, 'execute', 'Special Grade'),
      preset('🛡️ Iron Vow', 24, 'shield', 'Grade 2'), preset('🌿 Verdant Bloom', 20, 'party_heal', 'Grade 2'),
      preset('❄️ Frost Seal', 26, 'stun', 'Grade 1'),
      { label: 'Basic technique', fields: { rarity: 'Grade 1', weight: '15', ce_bonus: '0', damage: '30' } },
      { label: 'Heavy attack technique', fields: { rarity: 'Grade 1', weight: '8', ce_bonus: '0', damage: '55' } },
    ],
    abilities: [
      { label: 'Basic attack', fields: { description: 'A simple attack that deals damage to the target.', type: 'active', damage: '20', healing: '', cooldown: '2' } },
      { label: 'Healing ability', fields: { description: 'Restores health to the user or an ally.', type: 'active', damage: '', healing: '25', cooldown: '3' } },
      { label: 'Passive boost', fields: { description: 'A passive bonus that is always active.', type: 'passive', damage: '', healing: '', cooldown: '0' } },
    ],
    synergies: [
      { label: 'Basic synergy', fields: { description: 'Triggers when both pieces are used together.', bonus_damage: '10' } },
    ],
    crates: [
      { label: 'Starter crate', fields: { description: 'A reward cache awarded for defeating a raid boss.', shop_enabled: false, shop_price: '750', shop_stock: '5' } },
    ],
    items: [
      { label: 'Basic item', fields: { rarity: 'Common', description: 'A useful item received from raid rewards.' } },
    ],
    accessories: [
      { label: 'Basic accessory', fields: { rarity: 'Common', description: 'A piece of equipment with a small stat bonus.' } },
    ],
    bosses: [
      { label: 'Basic boss', fields: { hp: '10000', duration_minutes: '30', damage: '25', manual_only: false } },
      { label: 'Hard boss encounter', fields: { hp: '25000', duration_minutes: '45', damage: '40', manual_only: false } },
    ],
    enemies: [
      { label: 'Basic enemy', fields: { rarity: 'Common', description: 'A regular enemy.', 'stat-health': '100', 'stat-damage': '10', 'stat-defense': '5', 'stat-speed': '1' } },
    ],
    progression: [
      { label: 'Basic progression track', fields: { description: 'A simple level track that grows player stats.', max_level: '50', growth_health: '10', growth_damage: '2' } },
    ],
  };

  const state = {
    me: null,
    guildId: '',
    lockedGuild: '',
    guilds: [],
    cfg: null,
    raid: {},
    lib: emptyLib(),
    perms: { role: 'viewer', workspaces: [], can_delete: false, can_setup: false, can_edit_rewards: false, can_create_resources: false },
    workspace: 'overview',
    section: null,
    editor: null,
    saving: false,
    configUrl: '',
    rewardsBossIndex: 0,
  };

  function emptyLib() {
    return { techniques: {}, crates: {}, bosses: [], accessories: {}, abilities: {}, synergies: {}, items: {}, enemies: {}, progression: {} };
  }
  function genericRecord(extra) {
    return Object.assign({
      name: '', description: '', rarity: 'Common', level_requirement: 0, stats: {},
      abilities: [], effects: [], triggers: [], requirements: {}, scaling: {},
      costs: {}, targeting: {}, behavior: {}, combination: {},
    }, extra || {});
  }
  function defaultRecord(section) {
    switch (section) {
      case 'techniques':
        return { rarity: 'Grade 1', weight: 15, ce_bonus: 0, damage: 30, role_id: null, perk: 'none', moves: [], domain: null };
      case 'abilities':
        return genericRecord({ type: 'active', technique: null, damage: null, healing: null, cooldown: 0 });
      case 'synergies':
        return genericRecord({ techniques: [], abilities: [], bonus: { damage: 0 } });
      case 'crates':
        return { name: '', description: '', shop_enabled: false, shop_price: 750, shop_stock: 5, drops: [] };
      case 'bosses':
        return Object.assign({ name: '', hp: 10000, technique: '', duration_minutes: 30, manual_only: false, damage: 25, image_url: '', enemies: [] }, REWARD_DEFAULTS);
      case 'progression':
        return genericRecord({ milestones: [] });
      default:
        return genericRecord();
    }
  }
  function slugify(text, fallback = 'entry') {
    const base = String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 48);
    return base || fallback;
  }
  function uniqueKey(map, base) {
    let id = base;
    let index = 2;
    while (has(map, id)) { id = base + '_' + index; index++; }
    return id;
  }

  /* ------------------------------------------------------------- elements */
  function fill(node, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child && child.nodeType ? child : document.createTextNode(String(child)));
    }
  }
  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [key, value] of Object.entries(props)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === 'class') node.className = value;
        else if (key === 'text') node.textContent = value;
        else if (key === 'dataset') Object.assign(node.dataset, value);
        else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
        else if (key === 'checked' || key === 'disabled' || key === 'selected' || key === 'hidden' || key === 'multiple' || key === 'readonly') node[key] = !!value;
        else if (key === 'value') node.value = value;
        else node.setAttribute(key, value === true ? '' : String(value));
      }
    }
    fill(node, children);
    return node;
  }
  function field(label, control, hint, cls) {
    const wrapper = el('label', { class: 'rw-field ' + (cls || '') });
    wrapper.append(el('span', { class: 'rw-label', text: label }), control);
    if (hint) wrapper.append(el('span', { class: 'rw-hint', text: hint }));
    return wrapper;
  }
  function rowField(label, cls, control, hint) {
    return field(label, control, hint, cls);
  }
  function fText(label, hint, name, value, attrs = {}) {
    const input = el('input', { type: attrs.type || 'text', 'data-field': name, placeholder: attrs.placeholder || '', maxlength: attrs.maxlength || null, value: value ?? '' });
    if (attrs.readonly) input.readOnly = true;
    return field(label, input, hint, attrs.wide ? 'wide' : '');
  }
  function fNumber(label, hint, name, value, attrs = {}) {
    const input = el('input', { type: 'number', 'data-field': name, value: value ?? '' });
    if (attrs.min !== undefined) input.min = attrs.min;
    if (attrs.max !== undefined) input.max = attrs.max;
    if (attrs.step) input.step = attrs.step;
    return field(label, input, hint, attrs.wide ? 'wide' : '');
  }
  function fTextarea(label, hint, name, value, attrs = {}) {
    const area = el('textarea', { 'data-field': name, class: attrs.json ? 'rw-json' : '', rows: attrs.rows || 3, placeholder: attrs.placeholder || '' });
    area.value = value ?? '';
    return field(label, area, hint, attrs.wide ? 'wide' : '');
  }
  function checkbox(control, label, hint, cls) {
    return el('label', { class: 'rw-check ' + (cls || '') }, control, el('span', {}, label, hint ? el('small', {}, hint) : null));
  }
  function textEl(rowName, value, placeholder) {
    return el('input', { type: 'text', 'data-row-field': rowName, value: value ?? '', placeholder: placeholder || '', maxlength: 120 });
  }
  function numberEl(rowName, value, attrs = {}) {
    const input = el('input', { type: 'number', 'data-row-field': rowName, value: value ?? '' });
    if (attrs.min !== undefined) input.min = attrs.min;
    if (attrs.max !== undefined) input.max = attrs.max;
    if (attrs.step) input.step = attrs.step;
    return input;
  }
  function optionList(options, value, placeholder) {
    const select = el('select', { 'data-nexus-resource-select': '' });
    if (placeholder !== undefined) select.append(el('option', { value: '', text: placeholder }));
    const seen = new Set();
    for (const item of options) {
      const itemValue = String(item && typeof item === 'object' && 'value' in item ? item.value : item);
      if (seen.has(itemValue)) continue;
      seen.add(itemValue);
      const label = item && typeof item === 'object' && 'label' in item ? item.label : itemValue;
      const option = el('option', { value: itemValue, text: label });
      select.append(option);
      if (value !== undefined && value !== null && String(value) === itemValue) option.selected = true;
    }
    if (value !== undefined && value !== null && value !== '' && !seen.has(String(value))) {
      const option = el('option', { value: String(value), text: String(value) + ' (missing)' });
      select.append(option);
      option.selected = true;
    }
    return select;
  }
  function multiOptionList(options, selectedValues, placeholder) {
    const select = el('select', { 'data-nexus-resource-select': '', multiple: true });
    select.dataset.placeholder = placeholder || 'Choose…';
    const selected = new Set((selectedValues || []).map(String));
    const seen = new Set();
    for (const item of options) {
      const itemValue = String(item && typeof item === 'object' && 'value' in item ? item.value : item);
      if (seen.has(itemValue)) continue;
      seen.add(itemValue);
      const label = item && typeof item === 'object' && 'label' in item ? item.label : itemValue;
      const option = el('option', { value: itemValue, text: label });
      select.append(option);
      if (selected.has(itemValue)) option.selected = true;
    }
    for (const missing of selected) {
      if (seen.has(missing)) continue;
      const option = el('option', { value: missing, text: missing + ' (missing)' });
      select.append(option);
      option.selected = true;
    }
    return select;
  }
  function readField(root, name) {
    const control = root.querySelector('[data-field="' + name + '"]');
    if (!control) return undefined;
    if (control.multiple) return [...control.selectedOptions].map(option => option.value);
    if (control.type === 'checkbox') return control.checked;
    if (control.type === 'number') {
      if (control.value === '') return null;
      const parsed = Number(control.value);
      return Number.isFinite(parsed) ? parsed : null;
    }
    return control.value;
  }
  function need(value, message) {
    const text = String(value ?? '').trim();
    if (!text) throw new Error(message);
    return text;
  }
  function clampInt(value, min, max, fallback) {
    const parsed = Math.floor(num(value, fallback));
    return Math.max(min, Math.min(max, parsed));
  }

  /* ------------------------------------------------------------- feedback */
  let toastTimer = null;
  function toast(message, kind = 'ok') {
    const node = $('rw-toast');
    if (!node) return;
    node.textContent = message;
    node.dataset.kind = kind;
    node.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove('show'), 3800);
  }
  function showFatal(message) {
    const node = $('rw-fatal');
    if (!node) return;
    node.replaceChildren(el('h2', { text: 'Moveset Forge could not load' }), el('p', { text: message }));
    node.classList.remove('rw-hidden');
    $('rw-workshop').classList.add('rw-hidden');
  }
  function hideFatal() { $('rw-fatal')?.classList.add('rw-hidden'); }
  function setStatus(text) { const node = $('status'); if (node) node.textContent = text; }

  function confirmModal({ title, lines = [], body, confirmText = 'Confirm', cancelText = 'Cancel', danger = false }) {
    return new Promise(resolve => {
      const root = $('rw-modal-root');
      const previousFocus = document.activeElement;
      const onKey = event => { if (event.key === 'Escape') close(false); };
      function close(result) {
        root.replaceChildren();
        document.removeEventListener('keydown', onKey);
        if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
        resolve(result);
      }
      const backdrop = el('div', { class: 'rw-modal-backdrop' });
      const modal = el('div', { class: 'rw-modal', role: 'dialog', 'aria-modal': 'true' });
      modal.append(el('h3', { text: title }));
      if (body) modal.append(el('p', { text: body }));
      for (const line of lines) if (line) modal.append(el('p', { text: line }));
      const cancel = el('button', { type: 'button', class: 'rw-btn', text: cancelText });
      const confirm = el('button', { type: 'button', class: 'rw-btn ' + (danger ? 'danger' : 'primary'), text: confirmText });
      cancel.addEventListener('click', () => close(false));
      confirm.addEventListener('click', () => close(true));
      backdrop.addEventListener('pointerdown', event => { if (event.target === backdrop) close(false); });
      modal.append(el('div', { class: 'rw-modal-actions' }, cancel, confirm));
      backdrop.append(modal);
      root.replaceChildren(backdrop);
      document.addEventListener('keydown', onKey);
      confirm.focus();
    });
  }

  /* ------------------------------------------------------------- config */
  async function api(url, options = {}) {
    let response;
    try {
      response = await fetch(url, { credentials: 'same-origin', ...options, headers: { 'Content-Type': 'application/json', ...(options.headers || {}) } });
    } catch {
      throw new Error('NEXUS could not reach the dashboard service. Check your connection and try again.');
    }
    if (response.status === 401) {
      location.href = '/auth/discord/login?next=' + encodeURIComponent(location.pathname + location.search);
      throw new Error('Sign in required.');
    }
    let raw = '';
    try { raw = await response.text(); } catch { raw = ''; }
    let data = {};
    if (raw) { try { data = JSON.parse(raw); } catch { data = { detail: raw.slice(0, 200) }; } }
    if (!response.ok) {
      const detail = data && (data.detail || data.error);
      if (typeof detail === 'string' && detail.trim()) throw new Error(detail.trim());
      if (response.status === 403) throw new Error("You don't have permission to do that. Contact a server administrator.");
      if (response.status >= 500) throw new Error('NEXUS could not complete that request right now. Please try again.');
      throw new Error('That request could not be completed. Please try again.');
    }
    return data;
  }

  function applyConfig(data) {
    state.cfg = data;
    const lib = data.raid_library || {};
    state.lib = {
      techniques: isObj(lib.techniques) ? clone(lib.techniques) : {},
      crates: isObj(lib.crates) ? clone(lib.crates) : {},
      bosses: Array.isArray(lib.bosses) ? clone(lib.bosses) : [],
      accessories: isObj(lib.accessories) ? clone(lib.accessories) : {},
      abilities: isObj(lib.abilities) ? clone(lib.abilities) : {},
      synergies: isObj(lib.synergies) ? clone(lib.synergies) : {},
      items: isObj(lib.items) ? clone(lib.items) : {},
      enemies: isObj(lib.enemies) ? clone(lib.enemies) : {},
      progression: isObj(lib.progression) ? clone(lib.progression) : {},
    };
    state.raid = clone((data.games && data.games.raid_config) || {});
    if (data.permissions) state.perms = data.permissions;
    else if (data.games && data.games.raid_config && Object.keys(data.games.raid_config).length) state.perms = { role: 'admin', workspaces: Object.keys(WORKSPACES).filter(key => key !== 'setup'), can_delete: true, can_setup: true, can_edit_rewards: true, can_create_resources: true };
    else state.perms = { role: 'builder', workspaces: [], can_delete: false, can_setup: false, can_edit_rewards: false, can_create_resources: false };
    const serverName = data.guild && data.guild.name ? data.guild.name : 'this server';
    setStatus('Connected to ' + serverName + '.');
  }

  async function loadConfigUrl(url) {
    const data = await api(url);
    state.configUrl = url;
    applyConfig(data);
    return data;
  }
  async function reloadConfig() {
    const data = await api(state.configUrl);
    applyConfig(data);
    return data;
  }

  function canSetup() { return !!state.perms.can_setup; }
  function canDelete() { return !!state.perms.can_delete; }
  function canEditRewards() { return !!state.perms.can_edit_rewards; }
  function canWorkspace(workspace) {
    if (workspace === 'setup') return canSetup();
    // Read-only player tools belong to the Games module and are visible to
    // every signed-in server member who can open this server's Games workspace.
    if (workspace === 'operations') return true;
    return canSetup() || (Array.isArray(state.perms.workspaces) && state.perms.workspaces.includes(workspace));
  }
  function allowedWorkspaces() {
    return WORKSPACE_ORDER.filter(ws => ws === 'overview' || ws === 'setup' ? (ws === 'overview' || canSetup()) : canWorkspace(ws));
  }
  function roleLabel() {
    return { admin: 'Administrator', manager: 'Raid Manager', builder: 'Raid Builder' }[state.perms.role] || 'Viewer';
  }
  function roleHint() {
    if (state.perms.role === 'admin') return 'Full control: content builders, rewards, deletion, and Raid Setup.';
    if (state.perms.role === 'manager') return 'Can create and edit raid content in every workspace. Setup, rewards, and deletion are administrator-only.';
    if (state.perms.role === 'builder') return 'Can create and edit content in your assigned workspaces. Deletion, rewards, and setup are administrator-only.';
    return 'No raid permissions were found for this server.';
  }

  /* ------------------------------------------------------------- dirty state */
  function formSnapshot(root) {
    if (!root) return '';
    return JSON.stringify([...root.querySelectorAll('input,select,textarea')].map(node => ({
      f: node.dataset.field || node.dataset.rowField || node.dataset.rewardField || node.id || '',
      t: node.type || node.tagName,
      v: node.type === 'checkbox' || node.type === 'radio' ? node.checked : (node.multiple ? [...node.selectedOptions].map(option => option.value) : node.value),
    })));
  }
  function isDirty() {
    if (!state.editor) return false;
    const body = $('rw-editor-body');
    if (!body) return false;
    return formSnapshot(body) !== state.editor.baseline;
  }
  async function confirmLeave() {
    if (!isDirty()) return true;
    return confirmModal({ title: 'Discard unsaved changes?', body: 'You have changes in this editor that have not been saved yet. Leaving now will lose them.', confirmText: 'Discard changes', cancelText: 'Keep editing', danger: true });
  }
  async function confirmDiscard() {
    return confirmModal({ title: 'Discard this draft?', body: 'Anything you typed here will be lost.', confirmText: 'Discard draft', cancelText: 'Keep editing', danger: true });
  }

  /* ------------------------------------------------------------- save helpers */
  async function patchBuilder(builderKey, values) {
    await api('/api/dashboard/guilds/' + enc(state.guildId) + '/config', {
      method: 'PATCH', body: JSON.stringify({ section: 'games', builder: builderKey, values }),
    });
  }
  async function finishSave(message = 'Saved.') {
    state.saving = false;
    try {
      await reloadConfig();
      state.editor = null;
      renderShell();
      toast(message);
    } catch {
      state.editor = null;
      renderShell();
      toast('Saved, but the page could not refresh the latest data. Reload the page to verify.', 'err');
    }
  }

  /* ------------------------------------------------------------- shared field groups */
  function advancedFields(record) {
    const details = el('details', { class: 'rw-details' });
    details.append(el('summary', {}, 'Advanced options'));
    const body = el('div', { class: 'rw-details-body' });
    body.append(el('p', { class: 'rw-hint' }, 'Less common settings in JSON format. Leave these alone unless you need them — existing values are kept and validated when you save.'));
    const grid = el('div', { class: 'rw-form-grid' });
    for (const [key, label, fallback] of GENERIC_ADVANCED) {
      const current = record[key] !== undefined ? record[key] : fallback;
      let text = JSON.stringify(fallback);
      try { text = JSON.stringify(current, null, 2); } catch { text = JSON.stringify(fallback); }
      grid.append(fTextarea(label, '', 'adv-' + key, text, { json: true, rows: 4 }));
    }
    body.append(grid);
    details.append(body);
    return details;
  }
  function readAdvanced(root, target) {
    for (const [key, label, fallback] of GENERIC_ADVANCED) {
      const raw = readField(root, 'adv-' + key);
      if (raw === undefined) continue;
      const text = String(raw || '').trim();
      if (!text) { target[key] = clone(fallback); continue; }
      let parsed;
      try { parsed = JSON.parse(text); } catch { throw new Error(label + ' must be valid JSON. Check brackets, quotes, and commas.'); }
      target[key] = parsed;
    }
  }
  function statsSection(record) {
    const stats = isObj(record.stats) ? record.stats : {};
    const grid = el('div', { class: 'rw-form-grid' });
    for (const [key, label] of [['health', 'Health'], ['damage', 'Damage'], ['defense', 'Defense'], ['speed', 'Speed']]) {
      grid.append(fNumber(label, '', 'stat-' + key, stats[key] ?? 0, { min: 0 }));
    }
    return el('div', { class: 'rw-section' },
      el('div', { class: 'rw-section-head' }, el('div', {}, el('h4', {}, 'Base stats'), el('p', {}, 'What this gives the player. Leave a stat at 0 if it does not apply.'))),
      grid);
  }
  function readStats(root, record) {
    const stats = isObj(record.stats) ? Object.assign({}, record.stats) : {};
    for (const key of ['health', 'damage', 'defense', 'speed']) {
      const value = readField(root, 'stat-' + key);
      if (value !== undefined) stats[key] = Number.isFinite(value) ? value : 0;
    }
    return stats;
  }
  function applyGenericBase(root, record) {
    record.name = need(readField(root, 'name'), 'Enter a name.');
    record.description = String(readField(root, 'description') || '').trim();
    record.rarity = String(readField(root, 'rarity') || 'Common').trim() || 'Common';
    record.level_requirement = Math.max(0, Math.floor(num(readField(root, 'level_requirement'), 0)));
  }
  function applyTemplate(root, fields) {
    for (const [name, value] of Object.entries(fields)) {
      const control = root.querySelector('[data-field="' + name + '"]');
      if (!control) continue;
      if (control.type === 'checkbox') control.checked = !!value;
      else control.value = value;
      if (control.tagName === 'SELECT' && window.NexusResourceSelect) window.NexusResourceSelect.refresh(control);
    }
    toast('Template applied. Fill in a name and adjust anything you like.');
  }
  function templateRow(body, section) {
    const row = el('div', { class: 'rw-note rw-inline' });
    row.append(el('span', {}, 'Start from a template: '));
    for (const template of TEMPLATES[section]) {
      const button = el('button', { type: 'button', class: 'rw-btn small', text: template.label });
      button.addEventListener('click', () => applyTemplate(body, template.fields));
      row.append(button);
    }
    return row;
  }
  function renderEditorShell(title, description) {
    const shell = el('section', { class: 'rw-editor', id: 'rw-editor' });
    shell.append(el('div', { class: 'rw-editor-head' }, el('div', {}, el('h3', {}, title), description ? el('p', {}, description) : null)));
    const body = el('div', { id: 'rw-editor-body' });
    shell.append(body);
    return { shell, body };
  }
  function editorActions(onSave, saveLabel) {
    const status = el('span', { class: 'rw-status', id: 'rw-editor-status' });
    const save = el('button', { type: 'button', class: 'rw-btn primary', text: saveLabel });
    const cancel = el('button', { type: 'button', class: 'rw-btn', text: 'Cancel' });
    save.addEventListener('click', async () => {
      if (state.saving) return;
      const root = $('rw-editor-body');
      const statusEl = $('rw-editor-status');
      if (statusEl) { statusEl.className = 'rw-status'; statusEl.textContent = 'Saving…'; }
      const label = save.textContent;
      save.disabled = true;
      save.textContent = 'Saving…';
      state.saving = true;
      try {
        await onSave(root);
      } catch (error) {
        const message = error && error.message ? error.message : 'Your changes could not be saved. Please try again.';
        if (statusEl) { statusEl.className = 'rw-status err'; statusEl.textContent = message; }
        toast(message, 'err');
        save.disabled = false;
        save.textContent = label;
        state.saving = false;
      }
    });
    cancel.addEventListener('click', async () => {
      if (state.saving) return;
      if (await confirmDiscard()) { state.editor = null; renderShell(); }
    });
    return el('div', { class: 'rw-actions' }, save, cancel, status);
  }

  /* ------------------------------------------------------------- technique editor */
  function abilityRow(editor, id, ability) {
    const row = el('div', { class: 'rw-row', 'data-ability-row': '', 'data-ability-id': id || '' });
    row.append(el('div', { class: 'rw-row-title' }, el('span', {}, id ? 'Ability' : 'New ability')));
    row.append(rowField('Ability name', 'c4', textEl('name', ability.name || '', 'e.g. Shadow Strike')));
    const typeSelect = optionList([{ value: 'active', label: 'Active' }, { value: 'passive', label: 'Passive' }], ability.type || 'active');
    typeSelect.dataset.rowField = 'type';
    row.append(rowField('Type', 'c2', typeSelect));
    row.append(rowField('Damage', 'c2', numberEl('damage', ability.damage ?? ''), ''));
    row.append(rowField('Healing', 'c2', numberEl('healing', ability.healing ?? ''), ''));
    row.append(rowField('Cooldown', 'c2', numberEl('cooldown', ability.cooldown ?? 0), ''));
    row.append(rowField('Description', 'c12', textEl('description', ability.description || '', 'What does this ability do?')));
    const actions = el('div', { class: 'rw-row-actions' });
    const remove = el('button', { type: 'button', class: 'rw-btn danger small', text: id ? 'Remove from technique' : 'Remove' });
    remove.addEventListener('click', () => {
      if (id) editor.unlinkedAbilities.add(id);
      row.remove();
    });
    actions.append(remove);
    row.append(actions);
    return row;
  }
  function buildTechniqueAbilitiesSection(editor) {
    const section = el('div', { class: 'rw-section' });
    const head = el('div', { class: 'rw-section-head' });
    const addButton = el('button', { type: 'button', class: 'rw-btn small', text: '＋ Add ability' });
    head.append(el('div', {}, el('h4', {}, 'Abilities'), el('p', {}, 'Add the moves this technique can use. New abilities are saved together with the technique.')), addButton);
    const rows = el('div', { class: 'rw-rows', 'data-ability-rows': '' });
    const emptyHint = el('div', { class: 'rw-hint', text: 'No abilities added yet. Use “Add ability” to create one right here.' });
    rows.append(emptyHint);
    if (editor.mode === 'edit') {
      for (const [id, ability] of Object.entries(state.lib.abilities)) {
        if (isObj(ability) && ability.technique === editor.key) rows.insertBefore(abilityRow(editor, id, ability), emptyHint);
      }
    }
    addButton.addEventListener('click', () => {
      emptyHint.hidden = true;
      const row = abilityRow(editor, '', { name: '', type: 'active', damage: '', healing: '', cooldown: 0, description: '' });
      rows.append(row);
      if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(row);
    });
    const tip = el('p', { class: 'rw-hint', text: 'Tip: a basic attack deals damage; a healing ability restores health; a passive ability is always on.' });
    section.append(head, rows, tip);
    return section;
  }
  function collectTechniqueAbilities(root, techniqueName, abilities) {
    for (const row of root.querySelectorAll('[data-ability-row]')) {
      const id = row.dataset.abilityId || '';
      const get = name => { const node = row.querySelector('[data-row-field="' + name + '"]'); return node ? node.value : ''; };
      const name = String(get('name') || '').trim();
      const description = String(get('description') || '').trim();
      const damage = get('damage');
      const healing = get('healing');
      const cooldown = num(get('cooldown'), 0);
      if (!id && !name && !description && damage === '' && healing === '' && cooldown === 0) continue;
      if (!name) throw new Error('Every ability needs a name, or remove the empty ability row.');
      const base = id && isObj(abilities[id]) ? clone(abilities[id]) : genericRecord();
      base.name = name;
      base.description = description;
      base.type = get('type') || 'active';
      base.damage = nullableNumber(damage);
      base.healing = nullableNumber(healing);
      base.cooldown = Math.max(0, cooldown);
      base.technique = techniqueName;
      const abilityId = id || uniqueKey(abilities, slugify(name, 'ability'));
      abilities[abilityId] = base;
    }
  }
  function synergyRow(editor, id, synergy) {
    const row = el('div', { class: 'rw-row', 'data-synergy-row': '', 'data-synergy-id': id || '' });
    row.append(el('div', { class: 'rw-row-title' }, el('span', {}, id ? 'Synergy' : 'New synergy')));
    row.append(rowField('Synergy name', 'c4', textEl('name', synergy.name || '', 'e.g. Shadow Storm')));
    row.append(rowField('Bonus damage (%)', 'c2', numberEl('bonus_damage', (isObj(synergy.bonus) ? synergy.bonus.damage : 0) ?? 0)));
    row.append(rowField('Description', 'c6', textEl('description', synergy.description || '', 'What happens when this combo triggers?')));
    const actions = el('div', { class: 'rw-row-actions' });
    const remove = el('button', { type: 'button', class: 'rw-btn danger small', text: id ? 'Remove from technique' : 'Remove' });
    remove.addEventListener('click', () => {
      if (id) editor.unlinkedSynergies.add(id);
      row.remove();
    });
    actions.append(remove);
    row.append(actions);
    return row;
  }
  function buildTechniqueSynergiesSection(editor) {
    const section = el('div', { class: 'rw-section' });
    const head = el('div', { class: 'rw-section-head' });
    const addButton = el('button', { type: 'button', class: 'rw-btn small', text: '＋ Add synergy' });
    head.append(el('div', {}, el('h4', {}, 'Synergies'), el('p', {}, 'Bonus combinations that include this technique. You can pick other techniques and abilities for them on the Synergies tab.')), addButton);
    const rows = el('div', { class: 'rw-rows', 'data-synergy-rows': '' });
    const emptyHint = el('div', { class: 'rw-hint', text: 'No synergies use this technique yet.' });
    rows.append(emptyHint);
    if (editor.mode === 'edit') {
      for (const [id, synergy] of Object.entries(state.lib.synergies)) {
        if (isObj(synergy) && Array.isArray(synergy.techniques) && synergy.techniques.includes(editor.key)) rows.insertBefore(synergyRow(editor, id, synergy), emptyHint);
      }
    }
    addButton.addEventListener('click', () => {
      emptyHint.hidden = true;
      rows.append(synergyRow(editor, '', { name: '', description: '', bonus: { damage: 0 } }));
    });
    section.append(head, rows);
    return section;
  }
  function collectTechniqueSynergies(root, techniqueName, synergies, editor) {
    for (const id of editor.unlinkedSynergies) {
      if (isObj(synergies[id])) {
        const remaining = Array.isArray(synergies[id].techniques) ? synergies[id].techniques.filter(name => name !== techniqueName) : [];
        synergies[id] = Object.assign({}, synergies[id], { techniques: remaining });
      }
    }
    for (const row of root.querySelectorAll('[data-synergy-row]')) {
      const id = row.dataset.synergyId || '';
      const get = name => { const node = row.querySelector('[data-row-field="' + name + '"]'); return node ? node.value : ''; };
      const name = String(get('name') || '').trim();
      const description = String(get('description') || '').trim();
      const bonus = Math.max(0, num(get('bonus_damage'), 0));
      if (!id && !name && !description && bonus === 0) continue;
      if (!name) throw new Error('Every synergy needs a name, or remove the empty synergy row.');
      const base = id && isObj(synergies[id]) ? clone(synergies[id]) : genericRecord();
      base.name = name;
      base.description = description;
      base.bonus = Object.assign({}, isObj(base.bonus) ? base.bonus : {}, { damage: bonus });
      base.techniques = [...new Set([...(Array.isArray(base.techniques) ? base.techniques : []), techniqueName])];
      if (!Array.isArray(base.abilities)) base.abilities = [];
      const synergyId = id || uniqueKey(synergies, slugify(name, 'synergy'));
      synergies[synergyId] = base;
    }
  }
  const RULE_WHEN = { '': '(not used)', always: 'Every hit', chance: 'Chance % of the time', boss_below: 'Boss below % health', me_below: 'You below % health', every: 'Every Nth use' };
  const RULE_THEN = { damage: 'Bonus damage %', heal_self: 'Heal yourself (HP)', heal_party: 'Heal the party (HP)', shield: 'Shield yourself', freeze: 'Freeze the boss', burn: 'Burn (number of hits)' };
  const DOMAIN_EFFECTS = { '': 'Power only', heal: 'Allies heal when they hit', shield: 'Allies are shielded when they hit' };
  function choice(label, name, options, value) {
    const select = el('select', { 'data-field': name });
    for (const [key, text] of Object.entries(options)) select.append(el('option', { value: key, text }));
    select.value = value || Object.keys(options)[0];
    return field(label, select, '');
  }
  function forgeSection(record) {
    const box = el('details', { class: 'rw-details' }), inner = el('div', { class: 'rw-details-body' });
    box.append(el('summary', {}, '🌌 Forge: battle cry, your own rules and Domain Expansion'), inner);
    box.open = Boolean(record.statement || (record.rules || []).length || (record.domain && record.domain.name));
    const top = el('div', { class: 'rw-form-grid' });
    top.append(fText('Battle cry', 'Shown in the battle log each time.', 'statement', record.statement || '', { maxlength: 120, placeholder: 'e.g. Shadows, answer me!' }));
    inner.append(top);
    for (let n = 0; n < 5; n++) {
      const rule = (record.rules || [])[n] || {}, row = el('div', { class: 'rw-form-grid' });
      row.append(choice('Rule ' + (n + 1) + ': when', 'r' + n + '-when', RULE_WHEN, rule.when),
        fNumber('When number', '% or N', 'r' + n + '-value', rule.value ?? 25, { min: 0, max: 100 }),
        choice('Then', 'r' + n + '-then', RULE_THEN, rule.then),
        fNumber('How much', 'Damage %, HP or hits', 'r' + n + '-amount', rule.amount ?? 50, { min: 1, max: 500 }),
        fText('Shout', 'Optional line when it triggers', 'r' + n + '-say', rule.say || '', { maxlength: 120 }));
      inner.append(row);
    }
    const domain = record.domain || {}, grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Domain name', 'Leave empty for no Domain.', 'd-name', domain.name || '', { maxlength: 50, placeholder: 'e.g. Chimera Shadow Garden' }),
      fText('Domain chant', 'Spoken as it expands.', 'd-statement', domain.statement || '', { maxlength: 120 }),
      fNumber('Uses to charge', '1 to 10', 'd-charge', domain.charge ?? 3, { min: 1, max: 10 }),
      fNumber('Lasts for hits', '1 to 20', 'd-hits', domain.hits ?? 4, { min: 1, max: 20 }),
      fNumber('Bonus damage %', '0 to 300', 'd-power', domain.power ?? 50, { min: 0, max: 300 }),
      choice('Domain effect', 'd-effect', DOMAIN_EFFECTS, domain.effect));
    inner.append(grid);
    return box;
  }
  function readForge(root, out) {
    const text = name => String(readField(root, name) || '').trim();
    out.statement = text('statement');
    out.rules = [0, 1, 2, 3, 4].filter(n => text('r' + n + '-when')).map(n => ({
      when: text('r' + n + '-when'), value: num(text('r' + n + '-value'), 25), then: text('r' + n + '-then'),
      amount: num(text('r' + n + '-amount'), 20), say: text('r' + n + '-say') }));
    if (text('d-name')) out.domain = { name: text('d-name'), statement: text('d-statement'), charge: num(text('d-charge'), 3),
      hits: num(text('d-hits'), 4), power: num(text('d-power'), 50), effect: text('d-effect') };
    else if (out.domain && out.domain.name) out.domain = null;
  }
  function buildTechniqueEditor(body, editor) {
    const record = editor.record;
    const grid = el('div', { class: 'rw-form-grid' });
    const nameInput = el('input', { type: 'text', 'data-field': 'name', value: editor.mode === 'edit' ? editor.key : '', placeholder: 'e.g. Ten Shadows', maxlength: 50 });
    if (editor.mode === 'edit') nameInput.readOnly = true;
    grid.append(field('Technique name', nameInput,
      editor.mode === 'edit' ? 'Technique names connect this technique to bosses, abilities, and the bot. Create a new technique if you need a different name.' : 'What players will see in their technique list.',
      'wide'));
    grid.append(fText('Grade or rarity', 'How rare or powerful this technique is. Shown next to its name.', 'rarity', record.rarity ?? 'Grade 1', { maxlength: 25, placeholder: 'e.g. Grade 1' }));
    grid.append(fNumber('Drop weight', 'How likely this technique is to appear. Higher numbers are more common than lower ones.', 'weight', record.weight ?? 15, { min: 0, step: '0.1' }));
    grid.append(fNumber('Extra max CE', 'Extra CE this technique adds to a player’s maximum. Leave 0 if it does not add any.', 'ce_bonus', record.ce_bonus ?? 0, { min: 0 }));
    const effectSelect = el('select', { 'data-field': 'effect' });
    for (const [value, label] of Object.entries(TECHNIQUE_EFFECTS)) effectSelect.append(el('option', { value, text: label }));
    effectSelect.value = record.effect || '';
    grid.append(field('Special effect', effectSelect, 'What makes this technique fun in battle.', 'wide'));
    grid.append(fNumber('Base damage per attack', 'How much damage a player deals when attacking a raid boss with this technique. The bot rolls a little above or below this number.', 'damage', record.damage ?? record.base_damage ?? 30, { min: 5, max: 500 }));
    body.append(grid, buildTechniqueAbilitiesSection(editor), buildTechniqueSynergiesSection(editor));

    body.append(forgeSection(record));

    const advanced = el('details', { class: 'rw-details' });
    advanced.append(el('summary', {}, 'Advanced options'));
    const advancedBody = el('div', { class: 'rw-details-body' });
    advancedBody.append(el('p', { class: 'rw-hint' }, 'Optional extras for experienced builders. Leave blank to keep defaults.'));
    const advancedGrid = el('div', { class: 'rw-form-grid' });
    const idInput = el('input', { type: 'text', 'data-field': 'internal-id', value: editor.mode === 'edit' ? editor.key : '(created from the name when you save)', readonly: true });
    advancedGrid.append(field('Internal ID', idInput, 'Used by the bot and connected content.'));
    advancedBody.append(advancedGrid);
    advanced.append(advancedBody);
    body.append(advanced);

    body.append(editorActions(async root => {
      const techniqueName = editor.mode === 'edit' ? editor.key : need(readField(root, 'name'), 'Enter a technique name.');
      if (techniqueName.length > 50) throw new Error('Technique names must be 50 characters or fewer.');
      if (editor.mode === 'new' && has(state.lib.techniques, techniqueName)) throw new Error('A technique with that name already exists. Choose a different name or edit the existing one.');
      const recordOut = editor.mode === 'edit' ? clone(record) : defaultRecord('techniques');
      recordOut.rarity = String(readField(root, 'rarity') || 'Grade 1').trim() || 'Grade 1';
      recordOut.weight = Math.max(0, num(readField(root, 'weight'), 0));
      recordOut.ce_bonus = Math.max(0, num(readField(root, 'ce_bonus'), 0));
      recordOut.damage = clampInt(readField(root, 'damage'), 5, 500, 30);
      recordOut.effect = String(readField(root, 'effect') || '');
      readForge(root, recordOut);
      if (editor.mode === 'new' && !(recordOut.statement && (recordOut.rules || []).length)) {
        throw new Error('Make it yours: add a battle cry and at least one rule (its signature move) in the Forge.');
      }
      const techniques = clone(state.lib.techniques);
      techniques[techniqueName] = recordOut;
      const abilities = clone(state.lib.abilities);
      for (const id of editor.unlinkedAbilities) { if (isObj(abilities[id])) abilities[id] = Object.assign({}, abilities[id], { technique: null }); }
      collectTechniqueAbilities(root, techniqueName, abilities);
      const synergies = clone(state.lib.synergies);
      collectTechniqueSynergies(root, techniqueName, synergies, editor);
      await patchBuilder('combat', { custom_techniques: techniques, custom_abilities: abilities, custom_synergies: synergies });
      await finishSave(editor.mode === 'edit' ? 'Technique saved.' : 'Technique created.');
    }, editor.mode === 'edit' ? 'Save technique' : 'Create technique'));
  }

  /* ------------------------------------------------------------- ability editor */
  function buildAbilityEditor(body, editor) {
    const record = editor.record;
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Ability name', 'A short name players will recognise.', 'name', record.name || '', { placeholder: 'e.g. Shadow Strike', maxlength: 80 }));
    grid.append(fText('Grade or rarity', 'Optional rarity label shown next to the ability.', 'rarity', record.rarity || 'Common', { maxlength: 30 }));
    const techniqueSelect = optionList(Object.keys(state.lib.techniques), record.technique || '', 'No technique');
    techniqueSelect.dataset.field = 'technique';
    grid.append(field('Belongs to technique', techniqueSelect, 'Which technique uses this ability. Pick it here instead of copying IDs.'));
    const typeSelect = optionList([{ value: 'active', label: 'Active — used on a turn' }, { value: 'passive', label: 'Passive — always on' }], record.type || 'active');
    typeSelect.dataset.field = 'type';
    grid.append(field('Ability type', typeSelect, 'Active abilities are triggered by the player. Passive abilities apply automatically.'));
    grid.append(fNumber('Damage', 'How much damage this ability deals. Leave empty if it does not deal damage.', 'damage', record.damage ?? '', { min: 0 }));
    grid.append(fNumber('Healing', 'How much health this ability restores. Leave empty if it does not heal.', 'healing', record.healing ?? '', { min: 0 }));
    grid.append(fNumber('Cooldown (rounds)', 'How many rounds the player must wait before using it again. Use 0 for no cooldown.', 'cooldown', record.cooldown ?? 0, { min: 0 }));
    grid.append(fNumber('Minimum player level', 'The lowest level a player needs before they can use this. Use 0 for no requirement.', 'level_requirement', record.level_requirement ?? 0, { min: 0 }));
    grid.append(fTextarea('Description', 'Explain what this ability does in plain language.', 'description', record.description || '', { wide: true, rows: 2 }));
    body.append(grid, advancedFields(record));
    body.append(editorActions(async root => {
      const name = need(readField(root, 'name'), 'Enter an ability name.');
      const recordOut = editor.mode === 'edit' ? clone(record) : genericRecord({ type: 'active', technique: null, damage: null, healing: null, cooldown: 0 });
      applyGenericBase(root, recordOut);
      recordOut.type = readField(root, 'type') || 'active';
      recordOut.technique = readField(root, 'technique') || null;
      recordOut.damage = nullableNumber(readField(root, 'damage'));
      recordOut.healing = nullableNumber(readField(root, 'healing'));
      recordOut.cooldown = Math.max(0, num(readField(root, 'cooldown'), 0));
      readAdvanced(root, recordOut);
      const library = clone(state.lib.abilities);
      const id = editor.mode === 'edit' ? editor.key : uniqueKey(library, slugify(name, 'ability'));
      library[id] = recordOut;
      await patchBuilder('combat', { custom_abilities: library });
      await finishSave(editor.mode === 'edit' ? 'Ability saved.' : 'Ability created.');
    }, editor.mode === 'edit' ? 'Save ability' : 'Create ability'));
  }

  /* ------------------------------------------------------------- synergy editor */
  function buildSynergyEditor(body, editor) {
    const record = editor.record;
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Synergy name', 'A short name for this combination.', 'name', record.name || '', { placeholder: 'e.g. Shadow Storm', maxlength: 80 }));
    grid.append(fText('Grade or rarity', 'Optional rarity label for this synergy.', 'rarity', record.rarity || 'Common', { maxlength: 30 }));
    const techniqueSelect = multiOptionList(Object.keys(state.lib.techniques), Array.isArray(record.techniques) ? record.techniques : [], 'Choose techniques…');
    techniqueSelect.dataset.field = 'techniques';
    grid.append(field('Techniques used', techniqueSelect, 'Which techniques must be used together for this synergy. Search and tick every technique it applies to.'));
    const abilitySelect = multiOptionList(Object.entries(state.lib.abilities).map(([id, ability]) => ({ value: id, label: (ability && ability.name) || id })), Array.isArray(record.abilities) ? record.abilities : [], 'Choose abilities…');
    abilitySelect.dataset.field = 'abilities';
    grid.append(field('Abilities used', abilitySelect, 'Which abilities also take part in this synergy.'));
    grid.append(fNumber('Bonus damage (%)', 'Extra damage players receive when the synergy triggers. Use 0 for no bonus.', 'bonus_damage', (isObj(record.bonus) ? record.bonus.damage : 0) ?? 0, { min: 0 }));
    grid.append(fTextarea('Description', 'Explain to players what this synergy does and how to trigger it.', 'description', record.description || '', { wide: true, rows: 2 }));
    body.append(grid, advancedFields(record));
    body.append(editorActions(async root => {
      const name = need(readField(root, 'name'), 'Enter a synergy name.');
      const recordOut = editor.mode === 'edit' ? clone(record) : defaultRecord('synergies');
      applyGenericBase(root, recordOut);
      recordOut.techniques = readField(root, 'techniques') || [];
      recordOut.abilities = readField(root, 'abilities') || [];
      recordOut.bonus = Object.assign({}, isObj(recordOut.bonus) ? recordOut.bonus : {}, { damage: Math.max(0, num(readField(root, 'bonus_damage'), 0)) });
      readAdvanced(root, recordOut);
      const library = clone(state.lib.synergies);
      const id = editor.mode === 'edit' ? editor.key : uniqueKey(library, slugify(name, 'synergy'));
      library[id] = recordOut;
      await patchBuilder('combat', { custom_synergies: library });
      await finishSave(editor.mode === 'edit' ? 'Synergy saved.' : 'Synergy created.');
    }, editor.mode === 'edit' ? 'Save synergy' : 'Create synergy'));
  }

  /* ------------------------------------------------------------- crate editor */
  function dropItemName(drop) {
    return String((drop ? (drop.name ?? drop.item ?? drop.item_id ?? drop.id) : '') ?? '');
  }
  function allItemOptions(editor) {
    const items = Object.entries(state.lib.items).map(([id, item]) => ({
      value: (item && item.name) || id,
      label: ((item && item.name) || id) + (item && item.rarity ? ' · ' + item.rarity : ''),
    }));
    for (const created of editor.newItems) items.push({ value: created.record.name, label: created.record.name + ' · ' + created.record.rarity + ' (new)' });
    return items;
  }
  function rebuildSelect(select, options, placeholder, value) {
    const current = value !== undefined ? value : select.value;
    select.replaceChildren();
    if (placeholder !== undefined) select.append(el('option', { value: '', text: placeholder }));
    const seen = new Set();
    for (const item of options) {
      const itemValue = String(item.value);
      if (seen.has(itemValue)) continue;
      seen.add(itemValue);
      const option = el('option', { value: itemValue, text: item.label });
      select.append(option);
      if (String(current) === itemValue) option.selected = true;
    }
    if (current && !seen.has(String(current))) select.value = '';
    else if (current) select.value = String(current);
    if (window.NexusResourceSelect) window.NexusResourceSelect.refresh(select);
  }
  function dropRow(editor, drop) {
    const original = drop ? clone(drop) : null;
    const row = el('div', { class: 'rw-row', 'data-drop-row': '' });
    editor.rowData.set(row, original);
    row.append(el('div', { class: 'rw-row-title' }, el('span', {}, original ? 'Drop' : 'New drop')));
    const itemSelect = optionList(allItemOptions(editor), dropItemName(drop), 'Choose an item…');
    itemSelect.dataset.rowField = 'item';
    row.append(rowField('Item', 'c6', itemSelect));
    row.append(rowField('Chance weight', 'c2', numberEl('weight', drop ? (drop.weight ?? drop.chance ?? 1) : 1), 'Higher = more likely.'));
    row.append(rowField('Minimum amount', 'c2', numberEl('min_quantity', drop ? (drop.min_quantity ?? drop.min ?? drop.quantity ?? 1) : 1)));
    row.append(rowField('Maximum amount', 'c2', numberEl('max_quantity', drop ? (drop.max_quantity ?? drop.max ?? drop.quantity ?? 1) : 1)));
    const actions = el('div', { class: 'rw-row-actions' });
    const remove = el('button', { type: 'button', class: 'rw-btn danger small', text: 'Remove drop' });
    remove.addEventListener('click', () => { editor.rowData.delete(row); row.remove(); });
    actions.append(remove);
    row.append(actions);
    return row;
  }
  function buildCrateEditor(body, editor) {
    const record = editor.record;
    if (!editor.rowData) editor.rowData = new Map();
    if (!Array.isArray(editor.newItems)) editor.newItems = [];
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Crate name', 'What players see when they earn this crate.', 'name', record.name || '', { placeholder: 'e.g. Special Grade Cache', maxlength: 60 }));
    grid.append(fText('Short description', 'Optional sentence shown with the crate.', 'description', record.description || '', { placeholder: 'A rare reward cache', maxlength: 300 }));
    grid.append(fNumber('Shop price', 'How much it costs if you enable shop sales. Leave 0 if not sold.', 'shop_price', record.shop_price ?? 750, { min: 0 }));
    grid.append(fNumber('Shop stock', 'How many the shop keeps in stock when shop sales are enabled.', 'shop_stock', record.shop_stock ?? 5, { min: 0 }));
    grid.append(fNumber('Pity guarantee', 'After this many openings in a row without the rarest item, the next one is guaranteed. 0 turns it off.', 'pity', record.pity ?? 0, { min: 0 }));
    const shopToggle = el('input', { type: 'checkbox', 'data-field': 'shop_enabled' });
    shopToggle.checked = !!record.shop_enabled;
    grid.append(checkbox(shopToggle, 'Can players buy this crate in the shop?', 'Leave off if the crate is only earned from raid bosses.'));
    const idInput = el('input', { type: 'text', 'data-field': 'crate-id', value: editor.mode === 'edit' ? editor.key : '(created from the name when you save)', readonly: true });
    grid.append(field('Internal ID', idInput, 'Used by bosses that drop this crate. Created automatically.', 'wide'));
    body.append(grid);

    const section = el('div', { class: 'rw-section' });
    const addDrop = el('button', { type: 'button', class: 'rw-btn small', text: '＋ Add drop' });
    const newItemButton = el('button', { type: 'button', class: 'rw-btn small', text: '＋ Create new item' });
    const head = el('div', { class: 'rw-section-head' });
    head.append(el('div', {}, el('h4', {}, 'Items in this crate'), el('p', {}, 'Each drop has a chance weight. A weight of 2 is twice as likely as a weight of 1. Players receive between the minimum and maximum amount.')), el('div', { class: 'rw-inline' }, addDrop, newItemButton));
    const rows = el('div', { class: 'rw-rows', 'data-drop-rows': '' });
    const emptyHint = el('div', { class: 'rw-hint', 'data-empty-drops': '', text: 'No items yet. Add existing items or create a new one right here.' });
    rows.append(emptyHint);
    for (const drop of Array.isArray(record.drops) ? record.drops : []) rows.insertBefore(dropRow(editor, drop), emptyHint);
    addDrop.addEventListener('click', () => {
      emptyHint.hidden = true;
      const row = dropRow(editor, null);
      rows.append(row);
      if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(row);
    });

    const newItemForm = el('div', { class: 'rw-row rw-hidden', 'data-new-item-form': '' });
    const niName = el('input', { type: 'text', 'data-new-item-field': 'name', placeholder: 'e.g. Shadow Crystal', maxlength: 80 });
    const niRarity = el('input', { type: 'text', 'data-new-item-field': 'rarity', value: 'Common', maxlength: 30 });
    const niDesc = el('input', { type: 'text', 'data-new-item-field': 'description', placeholder: 'What is this item?', maxlength: 300 });
    const niActions = el('div', { class: 'rw-row-actions' });
    const niAdd = el('button', { type: 'button', class: 'rw-btn primary small', text: 'Add item to crate' });
    const niCancel = el('button', { type: 'button', class: 'rw-btn small', text: 'Cancel' });
    niActions.append(niCancel, niAdd);
    newItemForm.append(
      rowField('New item name', 'c4', niName),
      rowField('Rarity', 'c2', niRarity),
      rowField('Description', 'c6', niDesc),
      niActions);
    niCancel.addEventListener('click', () => { newItemForm.classList.add('rw-hidden'); });
    newItemButton.addEventListener('click', () => { newItemForm.classList.remove('rw-hidden'); niName.focus(); });
    niAdd.addEventListener('click', () => {
      const name = niName.value.trim();
      if (!name) { toast('Enter a name for the new item.', 'err'); niName.focus(); return; }
      const existingNames = new Set([...Object.values(state.lib.items).map(item => (item && item.name) || ''), ...editor.newItems.map(created => created.record.name)].map(x => x.toLowerCase()));
      if (existingNames.has(name.toLowerCase())) { toast('An item with that name already exists. Pick it from the list instead.', 'err'); return; }
      const itemRecord = genericRecord({ name, description: niDesc.value.trim(), rarity: niRarity.value.trim() || 'Common' });
      const id = uniqueKey(state.lib.items, slugify(name, 'item'));
      editor.newItems.push({ id, record: itemRecord });
      toast('Added “' + name + '” — it will be saved with this crate.');
      for (const row of rows.querySelectorAll('[data-drop-row]')) {
        const select = row.querySelector('[data-row-field="item"]');
        if (select) rebuildSelect(select, allItemOptions(editor), 'Choose an item…');
      }
      emptyHint.hidden = true;
      const row = dropRow(editor, { name });
      rows.append(row);
      if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(row);
      niName.value = ''; niDesc.value = ''; niRarity.value = 'Common';
      newItemForm.classList.add('rw-hidden');
      if (editor.newItems.length) {
        pendingNote.hidden = false;
        pendingNote.textContent = 'New items saved with this crate: ' + editor.newItems.map(created => created.record.name).join(', ');
      }
    });
    const pendingNote = el('p', { class: 'rw-hint', 'data-pending-items': '', hidden: editor.newItems.length === 0, text: editor.newItems.length ? 'New items saved with this crate: ' + editor.newItems.map(created => created.record.name).join(', ') : '' });
    section.append(head, rows, newItemForm, pendingNote);
    body.append(section);
    body.append(editorActions(async root => {
      const name = need(readField(root, 'name'), 'Enter a crate name.');
      const dropRows = [...root.querySelectorAll('[data-drop-row]')];
      if (!dropRows.length) throw new Error('Add at least one item to this crate so opening it gives a reward.');
      const drops = [];
      for (const row of dropRows) {
        const itemSelectNode = row.querySelector('[data-row-field="item"]');
        const itemName = itemSelectNode ? itemSelectNode.value : '';
        if (!itemName) throw new Error('Choose an item for every drop row, or remove empty rows.');
        const weight = Math.max(0, num(row.querySelector('[data-row-field="weight"]')?.value, 1));
        const minQty = Math.max(1, Math.floor(num(row.querySelector('[data-row-field="min_quantity"]')?.value, 1)));
        const maxQty = Math.max(minQty, Math.floor(num(row.querySelector('[data-row-field="max_quantity"]')?.value, minQty)));
        const base = clone(editor.rowData.get(row) || {});
        if (has(base, 'name')) base.name = itemName;
        else if (has(base, 'item')) base.item = itemName;
        else if (has(base, 'item_id')) base.item_id = itemName;
        else if (has(base, 'id')) base.id = itemName;
        else base.name = itemName;
        base.weight = weight;
        base.min_quantity = minQty;
        base.max_quantity = maxQty;
        drops.push(base);
      }
      if (!drops.some(drop => drop.weight > 0)) throw new Error('At least one drop needs a chance weight above 0.');
      const crates = clone(state.lib.crates);
      const crateRecord = editor.mode === 'edit' ? clone(record) : { shop_enabled: false, shop_price: 0, shop_stock: 5, drops: [] };
      crateRecord.name = name;
      crateRecord.description = String(readField(root, 'description') || '').trim();
      crateRecord.shop_enabled = !!readField(root, 'shop_enabled');
      crateRecord.shop_price = Math.max(0, num(readField(root, 'shop_price'), 0));
      crateRecord.pity = Math.max(0, Math.floor(num(readField(root, 'pity'), 0)));
      crateRecord.shop_stock = Math.max(0, Math.floor(num(readField(root, 'shop_stock'), 0)));
      crateRecord.drops = drops;
      const crateId = editor.mode === 'edit' ? editor.key : uniqueKey(crates, slugify(name, 'crate'));
      crates[crateId] = crateRecord;
      const values = { custom_crates: crates };
      if (editor.newItems.length) {
        const items = clone(state.lib.items);
        for (const created of editor.newItems) items[created.id] = created.record;
        values.custom_items = items;
      }
      await patchBuilder('loot', values);
      await finishSave(editor.mode === 'edit' ? 'Crate saved.' : 'Crate created.');
    }, editor.mode === 'edit' ? 'Save crate' : 'Create crate'));
  }

  /* ------------------------------------------------------------- items / accessories / enemies */
  const ITEM_LIKE = {
    items: { levelLabel: 'Minimum player level to use', builder: 'loot', levelHint: 'The lowest player level needed before this item can be used. Use 0 for no requirement.' },
    accessories: { levelLabel: 'Minimum player level to equip', builder: 'loot', levelHint: 'The lowest player level needed before this accessory can be worn. Use 0 for no requirement.' },
    enemies: { levelLabel: 'Suggested player level', builder: 'encounters', levelHint: 'Roughly what player level this enemy is designed for. Use 0 if not sure.' },
  };
  function buildItemLikeEditor(body, editor, kind) {
    const record = editor.record;
    const meta = ITEM_LIKE[kind];
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Name', 'What players will see.', 'name', record.name || '', { maxlength: 80 }));
    grid.append(fText('Rarity', 'Optional rarity label, such as Common, Rare, or Epic.', 'rarity', record.rarity || 'Common', { maxlength: 30 }));
    grid.append(fNumber(meta.levelLabel, meta.levelHint, 'level_requirement', record.level_requirement ?? 0, { min: 0 }));
    grid.append(fTextarea('Description', 'Explain in plain language what this is or does.', 'description', record.description || '', { wide: true, rows: 2 }));
    if (editor.mode === 'edit') {
      const idInput = el('input', { type: 'text', value: editor.key, readonly: true });
      grid.append(field('Internal ID', idInput, 'Used by connected content. Created automatically.', 'wide'));
    }
    body.append(grid, statsSection(record), advancedFields(record));
    body.append(editorActions(async root => {
      const name = need(readField(root, 'name'), 'Enter a name.');
      const recordOut = editor.mode === 'edit' ? clone(record) : genericRecord();
      applyGenericBase(root, recordOut);
      recordOut.stats = readStats(root, recordOut);
      readAdvanced(root, recordOut);
      const library = clone(state.lib[kind]);
      const id = editor.mode === 'edit' ? editor.key : uniqueKey(library, slugify(name, kind.replace(/s$/, '') || 'entry'));
      library[id] = recordOut;
      await patchBuilder(meta.builder, { ['custom_' + kind]: library });
      await finishSave(editor.mode === 'edit' ? 'Saved.' : 'Created.');
    }, editor.mode === 'edit' ? 'Save ' + SECTION_META[kind].singular : 'Create ' + SECTION_META[kind].singular));
  }

  /* ------------------------------------------------------------- progression editor */
  function milestoneRow(editor, milestone) {
    const original = milestone ? clone(milestone) : null;
    const row = el('div', { class: 'rw-row', 'data-milestone-row': '' });
    editor.rowData.set(row, original);
    row.append(el('div', { class: 'rw-row-title' }, el('span', {}, original ? 'Milestone' : 'New milestone')));
    row.append(rowField('Unlocks at level', 'c2', numberEl('level', milestone?.level ?? 1, { min: 1 })));
    row.append(rowField('What players must complete first', 'c4', textEl('requirement', milestone?.requirement ?? milestone?.description ?? '', 'e.g. Win 3 raids')));
    row.append(rowField('What players receive', 'c4', textEl('reward_text', milestone?.reward_text ?? milestone?.reward ?? '', 'e.g. 500 coins and a crate')));
    const crateSelect = optionList(Object.entries(state.lib.crates).map(([id, crate]) => ({ value: id, label: (crate && crate.name) || id })), milestone?.crate || '', 'No crate reward');
    crateSelect.dataset.rowField = 'crate';
    row.append(rowField('Reward crate (optional)', 'c2', crateSelect));
    const actions = el('div', { class: 'rw-row-actions' });
    const remove = el('button', { type: 'button', class: 'rw-btn danger small', text: 'Remove milestone' });
    remove.addEventListener('click', () => { editor.rowData.delete(row); row.remove(); });
    actions.append(remove);
    row.append(actions);
    return row;
  }
  function collectMilestones(root, editor) {
    const milestones = [];
    for (const row of root.querySelectorAll('[data-milestone-row]')) {
      const get = name => { const node = row.querySelector('[data-row-field="' + name + '"]'); return node ? node.value : ''; };
      const original = editor.rowData.get(row) || null;
      const level = Math.max(1, Math.floor(num(get('level'), 1)));
      const requirement = String(get('requirement') || '').trim();
      const rewardText = String(get('reward_text') || '').trim();
      const crate = get('crate') || '';
      if (!original && !requirement && !rewardText && !crate) continue;
      const base = original ? clone(original) : {};
      base.level = level;
      base.requirement = requirement;
      base.reward_text = rewardText;
      base.crate = crate || null;
      milestones.push(base);
    }
    return milestones;
  }
  function buildProgressionEditor(body, editor) {
    const record = editor.record;
    const scaling = isObj(record.scaling) ? record.scaling : {};
    const perLevel = isObj(scaling.per_level) ? scaling.per_level : {};
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Track name', 'A short name for this progression track.', 'name', record.name || '', { placeholder: 'e.g. Grade Progression', maxlength: 80 }));
    grid.append(fText('Tier or rarity label', 'Optional label such as Common or Special Grade.', 'rarity', record.rarity || 'Common', { maxlength: 30 }));
    grid.append(fNumber('Starting level requirement', 'The minimum player level before this track is available. Use 0 for none.', 'level_requirement', record.level_requirement ?? 0, { min: 0 }));
    grid.append(fNumber('Highest level in this track', 'The level where this track ends.', 'max_level', scaling.max_level ?? 50, { min: 1 }));
    grid.append(fNumber('Health gained per level', 'How much extra health players gain each time they level up in this track. Use 0 for none.', 'growth_health', perLevel.health ?? 0, { min: 0 }));
    grid.append(fNumber('Damage gained per level', 'How much extra damage players gain each time they level up in this track. Use 0 for none.', 'growth_damage', perLevel.damage ?? 0, { min: 0 }));
    grid.append(fTextarea('Description', 'Explain what this progression track is for in plain language.', 'description', record.description || '', { wide: true, rows: 2 }));
    body.append(el('div', { class: 'rw-note' }, 'Progression tracks and milestones are saved in your server’s raid library. The current raid battle uses techniques, bosses, and crates; this data is stored so it is ready for progression features.'), grid);

    const section = el('div', { class: 'rw-section' });
    const addButton = el('button', { type: 'button', class: 'rw-btn small', text: '＋ Add milestone' });
    section.append(el('div', { class: 'rw-section-head' },
      el('div', {}, el('h4', {}, 'Milestones'), el('p', {}, 'Show players what they must complete and what they will receive at each level.')),
      addButton));
    const rows = el('div', { class: 'rw-rows' });
    const existing = Array.isArray(record.milestones) ? record.milestones : [];
    if (!existing.length) rows.append(el('div', { class: 'rw-hint', text: 'No milestones yet. Add one to describe what players unlock at a level.' }));
    for (const milestone of existing) rows.append(milestoneRow(editor, milestone));
    addButton.addEventListener('click', () => {
      const row = milestoneRow(editor, null);
      rows.append(row);
      if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(row);
    });
    section.append(rows);
    body.append(section, advancedFields(record));
    body.append(editorActions(async root => {
      const name = need(readField(root, 'name'), 'Enter a name for this progression track.');
      const recordOut = editor.mode === 'edit' ? clone(record) : defaultRecord('progression');
      applyGenericBase(root, recordOut);
      const scalingOut = isObj(recordOut.scaling) ? Object.assign({}, recordOut.scaling) : {};
      scalingOut.max_level = Math.max(1, Math.floor(num(readField(root, 'max_level'), 50)));
      scalingOut.per_level = Object.assign({}, isObj(scalingOut.per_level) ? scalingOut.per_level : {}, {
        health: Math.max(0, num(readField(root, 'growth_health'), 0)),
        damage: Math.max(0, num(readField(root, 'growth_damage'), 0)),
      });
      recordOut.scaling = scalingOut;
      recordOut.milestones = collectMilestones(root, editor);
      readAdvanced(root, recordOut);
      const library = clone(state.lib.progression);
      const id = editor.mode === 'edit' ? editor.key : uniqueKey(library, slugify(name, 'progression'));
      library[id] = recordOut;
      await patchBuilder('progression', { custom_progression: library });
      await finishSave(editor.mode === 'edit' ? 'Progression track saved.' : 'Progression track created.');
    }, editor.mode === 'edit' ? 'Save progression track' : 'Create progression track'));
  }

  /* ------------------------------------------------------------- boss editor */
  function crateName(crateId) {
    const crate = state.lib.crates[crateId];
    return crate && crate.name ? crate.name : crateId + ' (missing crate)';
  }
  function bossRewardSummary(boss) {
    const parts = [];
    parts.push(num(boss.coin_reward, 0) + ' coins');
    parts.push(num(boss.xp_reward, 0) + ' XP');
    if (num(boss.reroll_chance_pct, 0) > 0) parts.push(num(boss.reroll_chance_pct, 0) + '% reroll token chance');
    if (boss.unlock_technique) parts.push('unlocks technique “' + boss.unlock_technique + '”');
    if (boss.crate_drop) parts.push(num(boss.crate_drop_chance_pct, 0) + '% chance of ' + num(boss.crate_min, 1) + '–' + num(boss.crate_max, 2) + '× ' + crateName(boss.crate_drop));
    return parts.join(' · ');
  }
  function buildBossEditor(body, editor) {
    const record = editor.record;
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fText('Boss name', 'The name shown to players in the raid and on the raid board.', 'name', record.name || '', { placeholder: 'e.g. The Calamity', maxlength: 80 }));
    grid.append(fNumber('Maximum HP', 'How much health the boss has. Higher values make the fight last longer.', 'hp', record.hp ?? 10000, { min: 100 }));
    grid.append(fNumber('Raid level needed', 'Players below this cannot join.', 'min_level', record.min_level ?? 1, { min: 1, max: 100 }),
      fNumber('Ready countdown (seconds)', 'Starts early if everyone is ready.', 'ready_seconds', record.ready_seconds ?? 60, { min: 15, max: 600 }));
    const techniqueSelect = optionList(Object.keys(state.lib.techniques), record.technique || '', 'Choose a moveset…');
    techniqueSelect.dataset.field = 'technique';
    grid.append(field('Raid technique', techniqueSelect, 'The technique the boss uses when it counterattacks players.', ''));
    grid.append(fNumber('Time limit (minutes)', 'How long players have to defeat the boss once the raid starts.', 'duration_minutes', record.duration_minutes ?? 30, { min: 2, max: 720 }));
    grid.append(fNumber('Boss attack damage', 'How much damage the boss deals back to a player each round.', 'damage', record.damage ?? 25, { min: 5, max: 500 }));
    grid.append(fText('Image URL', 'Optional public https:// link to a picture for the boss.', 'image_url', record.image_url || '', { placeholder: 'https://…', type: 'url' }));
    const manualToggle = el('input', { type: 'checkbox', 'data-field': 'manual_only' });
    manualToggle.checked = !!record.manual_only;
    grid.append(checkbox(manualToggle, 'Manual launch only', 'When ticked, this boss only starts when a Raid Manager uses /raid open. Otherwise automatic raids can choose it.'));
    const enemySelect = multiOptionList(Object.entries(state.lib.enemies).map(([id, enemy]) => ({ value: id, label: (enemy && enemy.name) || id })), Array.isArray(record.enemies) ? record.enemies : [], 'No enemies attached');
    enemySelect.dataset.field = 'enemies';
    grid.append(field('Enemies in this encounter (optional)', enemySelect, 'Pick enemies that belong to this encounter. The current raid battle fights the boss itself; this groups the encounter’s enemies for your records.', 'wide'));
    body.append(grid);

    body.append(el('div', { class: 'rw-section' },
      el('div', { class: 'rw-section-head' }, el('div', {}, el('h4', {}, 'Rewards'), el('p', {}, 'What players receive when this boss is defeated.'))),
      el('div', { class: 'rw-note' }, bossRewardSummary(record)),
      el('div', { class: 'rw-inline' },
        el('span', { class: 'rw-hint', text: canEditRewards() ? 'Edit the exact reward values in the Progression & Rewards workspace.' : 'Rewards are managed by server administrators.' }),
        canEditRewards() ? (() => {
          const button = el('button', { type: 'button', class: 'rw-btn small', text: 'Edit rewards →' });
          button.addEventListener('click', async () => { if (await confirmLeave()) go('progression', 'rewards'); });
          return button;
        })() : null)));

    body.append(editorActions(async root => {
      const name = need(readField(root, 'name'), 'Enter a boss name.');
      const technique = readField(root, 'technique') || '';
      if (!technique) throw new Error('Choose a raid technique for this boss. You can create one in the Combat workspace first.');
      const bosses = clone(state.lib.bosses);
      if (editor.mode === 'new' && bosses.some(boss => String((boss && boss.name) || '').toLowerCase() === name.toLowerCase())) {
        throw new Error('A boss with that name already exists. Edit the existing boss instead, or choose a different name.');
      }
      const recordOut = editor.mode === 'edit' ? clone(record) : defaultRecord('bosses');
      recordOut.name = name;
      recordOut.hp = clampInt(readField(root, 'hp'), 100, 1000000, 10000);
      recordOut.min_level = clampInt(readField(root, 'min_level'), 1, 100, 1);
      recordOut.ready_seconds = clampInt(readField(root, 'ready_seconds'), 15, 600, 60);
      recordOut.technique = technique;
      recordOut.duration_minutes = clampInt(readField(root, 'duration_minutes'), 2, 720, 30);
      recordOut.damage = clampInt(readField(root, 'damage'), 5, 500, 25);
      recordOut.image_url = String(readField(root, 'image_url') || '').trim();
      recordOut.manual_only = !!readField(root, 'manual_only');
      recordOut.enemies = readField(root, 'enemies') || [];
      if (editor.mode === 'new') for (const key of REWARD_FIELDS) if (recordOut[key] === undefined) recordOut[key] = REWARD_DEFAULTS[key];
      if (editor.mode === 'edit') bosses[editor.index] = recordOut;
      else bosses.push(recordOut);
      await patchBuilder('encounters', { custom_bosses: bosses });
      await finishSave(editor.mode === 'edit' ? 'Boss saved.' : 'Boss created.');
    }, editor.mode === 'edit' ? 'Save boss' : 'Create boss'));
  }

  /* ------------------------------------------------------------- editor dispatch */
  function makeEditorState(section, mode, targetKey) {
    const editor = { section, mode, key: undefined, index: undefined, record: null, rowData: new Map(), newItems: [], unlinkedAbilities: new Set(), unlinkedSynergies: new Set(), baseline: '' };
    if (mode === 'edit') {
      if (section === 'bosses') {
        editor.index = Number(targetKey);
        editor.record = clone(state.lib.bosses[editor.index] || {});
      } else {
        editor.key = targetKey;
        editor.record = clone(state.lib[SECTION_LIB[section]][targetKey] || {});
      }
    } else {
      editor.record = defaultRecord(section);
    }
    return editor;
  }
  function buildEditor(section) {
    const editor = state.editor;
    const meta = SECTION_META[section];
    const title = (editor.mode === 'edit' ? 'Edit ' : 'New ') + meta.singular;
    const { shell, body } = renderEditorShell(title, meta.desc);
    if (editor.mode === 'new' && TEMPLATES[section]) body.append(templateRow(body, section));
    switch (section) {
      case 'techniques': buildTechniqueEditor(body, editor); break;
      case 'abilities': buildAbilityEditor(body, editor); break;
      case 'synergies': buildSynergyEditor(body, editor); break;
      case 'crates': buildCrateEditor(body, editor); break;
      case 'items': case 'accessories': case 'enemies': buildItemLikeEditor(body, editor, section); break;
      case 'progression': buildProgressionEditor(body, editor); break;
      case 'bosses': buildBossEditor(body, editor); break;
      default: body.append(el('p', { class: 'rw-hint' }, 'This editor is not available.'));
    }
    return shell;
  }
  function openEditor(section, mode, targetKey) {
    state.editor = makeEditorState(section, mode, targetKey);
    state.workspace = WORKSPACE_FOR_SECTION[section] || state.workspace;
    state.section = section;
    updateUrlParams();
    renderShell();
    requestAnimationFrame(() => { const node = $('rw-editor'); if (node) node.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); });
  }

  /* ------------------------------------------------------------- lists */
  function sectionEntries(section) {
    if (section === 'bosses') {
      return state.lib.bosses.map((boss, index) => ({ key: String(index), name: (boss && boss.name) || ('Boss ' + (index + 1)), data: boss || {} }));
    }
    const library = state.lib[SECTION_LIB[section]] || {};
    return Object.entries(library).map(([key, data]) => ({ key, name: (data && data.name) || key, data: data || {} }));
  }
  function sectionCount(section) {
    if (section === 'bosses' || section === 'rewards') return state.lib.bosses.length;
    const library = state.lib[SECTION_LIB[section]];
    return isObj(library) ? Object.keys(library).length : 0;
  }
  function statLine(data) {
    const stats = isObj(data.stats) ? data.stats : {};
    return [['health', 'HP'], ['damage', 'Damage'], ['defense', 'Defense'], ['speed', 'Speed']]
      .filter(([key]) => num(stats[key], 0) !== 0)
      .map(([key, label]) => label + ' ' + num(stats[key], 0))
      .join(' · ');
  }
  function describeEntry(section, key, data) {
    const lines = [];
    switch (section) {
      case 'techniques': {
        const linked = Object.values(state.lib.abilities).filter(ability => ability && ability.technique === key).length;
        lines.push((data.rarity || 'Grade 1') + ' · drop weight ' + num(data.weight, 0) + ' · base damage ' + num(data.damage ?? data.base_damage, 30) + ' · ' + (TECHNIQUE_EFFECTS[data.effect || ''] || '').split(':')[0] + ' · ' + linked + ' linked abilities');
        break;
      }
      case 'abilities':
        lines.push((data.type || 'active') + (data.technique ? ' · ' + data.technique : ' · not linked to a technique') + (data.damage ? ' · ' + data.damage + ' damage' : '') + (data.healing ? ' · ' + data.healing + ' healing' : '') + ' · cooldown ' + num(data.cooldown, 0));
        break;
      case 'synergies':
        lines.push((Array.isArray(data.techniques) ? data.techniques.length : 0) + ' techniques · ' + (Array.isArray(data.abilities) ? data.abilities.length : 0) + ' abilities · +' + num(isObj(data.bonus) ? data.bonus.damage : 0, 0) + '% bonus damage');
        if (data.description) lines.push(data.description);
        break;
      case 'crates':
        lines.push((Array.isArray(data.drops) ? data.drops.length : 0) + ' drops · price ' + num(data.shop_price, 0) + (data.shop_enabled ? ' · sold in shop' : ' · shop off'));
        if (data.description) lines.push(data.description);
        break;
      case 'items': case 'accessories': case 'enemies': {
        const stats = statLine(data);
        lines.push((data.rarity || 'Common') + ' · level ' + num(data.level_requirement, 0) + (stats ? ' · ' + stats : ''));
        if (data.description) lines.push(data.description);
        break;
      }
      case 'bosses': {
        const enemyCount = Array.isArray(data.enemies) ? data.enemies.length : 0;
        lines.push(num(data.hp, 0) + ' HP · technique ' + (data.technique || 'none') + ' · ' + num(data.duration_minutes, 30) + ' min' + (data.manual_only ? ' · manual only' : '') + (enemyCount ? ' · ' + enemyCount + ' enemies' : ''));
        lines.push('Rewards: ' + bossRewardSummary(data));
        break;
      }
      case 'progression': {
        const scaling = isObj(data.scaling) ? data.scaling : {};
        lines.push('Up to level ' + num(scaling.max_level, 0) + ' · starts at level ' + num(data.level_requirement, 0) + ' · ' + (Array.isArray(data.milestones) ? data.milestones.length : 0) + ' milestones');
        if (data.description) lines.push(data.description);
        break;
      }
    }
    return lines;
  }
  function emptyTextFor(section) {
    const messages = {
      techniques: 'No techniques yet. Create one to give players attacks they can use against raid bosses.',
      abilities: 'No abilities yet. Abilities live inside techniques — add one here or directly from a technique editor.',
      synergies: 'No synergies yet. Create a combo bonus and pick the techniques and abilities it applies to.',
      crates: 'No crates yet. Create a crate and fill it with items that players can win.',
      items: 'No items yet. Items are what players receive from crates. You can also create them from inside a crate editor.',
      accessories: 'No accessories yet. Create equipment with stats and passive bonuses.',
      bosses: 'No bosses yet. Create a boss to make a raid players can fight.',
      enemies: 'No enemies yet. Create regular enemies, elites, or mini-bosses to attach to encounters.',
      progression: 'No progression tracks yet. Create one to describe player levels, requirements, and milestone rewards.',
    };
    return messages[section] || 'Nothing here yet.';
  }
  function deletionWarnings(section, key, value) {
    const lines = [];
    if (section === 'techniques') {
      const name = key;
      const bosses = state.lib.bosses.filter(boss => boss && (boss.technique === name || boss.unlock_technique === name)).map(boss => boss.name || 'Unnamed boss');
      const abilities = Object.entries(state.lib.abilities).filter(([, ability]) => ability && ability.technique === name).map(([id, ability]) => (ability && ability.name) || id);
      const synergies = Object.entries(state.lib.synergies).filter(([, synergy]) => synergy && Array.isArray(synergy.techniques) && synergy.techniques.includes(name)).map(([id, synergy]) => (synergy && synergy.name) || id);
      if (bosses.length) lines.push('Used by boss(es): ' + bosses.join(', ') + '. Those bosses will no longer have a matching technique until you choose another.');
      if (abilities.length) lines.push('Linked abilities: ' + abilities.join(', ') + '. They stay in your library but will no longer point to a technique.');
      if (synergies.length) lines.push('Referenced by synergy(ies): ' + synergies.join(', ') + '.');
    } else if (section === 'crates') {
      const names = state.lib.bosses.filter(boss => boss && boss.crate_drop === key).map(boss => boss.name || 'Unnamed boss');
      if (names.length) lines.push('Dropped as a reward by: ' + names.join(', ') + '. Those bosses will stop giving this crate.');
    } else if (section === 'items') {
      const itemName = (value && value.name) || key;
      const crates = Object.entries(state.lib.crates).filter(([, crate]) => crate && Array.isArray(crate.drops) && crate.drops.some(drop => drop && [dropItemName(drop), drop.item, drop.item_id, drop.id].includes(itemName))).map(([id, crate]) => (crate && crate.name) || id);
      if (crates.length) lines.push('Used as a drop in crate(s): ' + crates.join(', ') + '. Those drop entries will still name this item, but it will no longer exist in your item library.');
    } else if (section === 'abilities') {
      const synergies = Object.entries(state.lib.synergies).filter(([, synergy]) => synergy && Array.isArray(synergy.abilities) && synergy.abilities.includes(key)).map(([id, synergy]) => (synergy && synergy.name) || id);
      if (synergies.length) lines.push('Referenced by synergy(ies): ' + synergies.join(', ') + '.');
    } else if (section === 'enemies') {
      const bosses = state.lib.bosses.filter(boss => boss && Array.isArray(boss.enemies) && boss.enemies.includes(key)).map(boss => boss.name || 'Unnamed boss');
      if (bosses.length) lines.push('Attached to boss encounter(s): ' + bosses.join(', ') + '.');
    }
    return lines;
  }
  async function deleteEntry(section, key) {
    if (!canDelete()) return;
    const meta = SECTION_META[section];
    const entry = sectionEntries(section).find(item => item.key === key);
    const warnings = deletionWarnings(section, key, entry ? entry.data : {});
    const ok = await confirmModal({
      title: 'Delete ' + meta.singular + '?',
      body: 'Delete “' + ((entry && entry.name) || key) + '”? This cannot be undone.',
      lines: warnings,
      confirmText: 'Delete',
      cancelText: 'Keep it',
      danger: true,
    });
    if (!ok) return;
    state.saving = true;
    try {
      const values = {};
      if (section === 'bosses') {
        const bosses = clone(state.lib.bosses);
        bosses.splice(Number(key), 1);
        values.custom_bosses = bosses;
      } else {
        const libraryKey = SECTION_LIB[section];
        const library = clone(state.lib[libraryKey]);
        delete library[key];
        values['custom_' + libraryKey] = library;
      }
      await patchBuilder(WORKSPACE_FOR_SECTION[section], values);
      await finishSave('Deleted.');
    } catch (error) {
      state.saving = false;
      toast(error && error.message ? error.message : 'That could not be deleted. Please try again.', 'err');
    }
  }
  function renderEntitySection(host, section) {
    const meta = SECTION_META[section];
    const panel = el('div', { class: 'rw-panel' });
    const head = el('div', { class: 'rw-panel-head' });
    const titles = el('div', {}, el('h2', {}, meta.title), el('p', { class: 'rw-sub' }, meta.desc));
    const newButton = el('button', { type: 'button', class: 'rw-btn primary', text: '＋ New ' + meta.singular });
    newButton.addEventListener('click', async () => { if (!(await confirmLeave())) return; openEditor(section, 'new'); });
    head.append(titles, el('div', { class: 'rw-inline' }, newButton));
    panel.append(head);
    if (state.editor && state.editor.section === section) panel.append(buildEditor(section));
    const entries = sectionEntries(section);
    if (!entries.length) {
      panel.append(el('div', { class: 'rw-empty' }, emptyTextFor(section)));
    } else {
      const list = el('div', { class: 'rw-list' });
      for (const entry of entries) {
        const card = el('div', { class: 'rw-card' });
        const main = el('div', { class: 'rw-card-main' }, el('strong', {}, entry.name));
        for (const line of describeEntry(section, entry.key, entry.data)) main.append(el('small', {}, line));
        const actions = el('div', { class: 'rw-card-actions' });
        const editButton = el('button', { type: 'button', class: 'rw-btn small', text: 'Edit' });
        editButton.addEventListener('click', async () => { if (!(await confirmLeave())) return; openEditor(section, 'edit', entry.key); });
        actions.append(editButton);
        if (canDelete()) {
          const deleteButton = el('button', { type: 'button', class: 'rw-btn danger small', text: 'Delete' });
          deleteButton.addEventListener('click', () => deleteEntry(section, entry.key));
          actions.append(deleteButton);
        }
        card.append(main, actions);
        list.append(card);
      }
      panel.append(list);
    }
    host.append(panel);
    if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(panel);
    if (state.editor && state.editor.section === section) {
      const editorBody = $('rw-editor-body');
      if (editorBody) state.editor.baseline = formSnapshot(editorBody);
    }
  }

  /* ------------------------------------------------------------- rewards panel */
  function renderRewards(host) {
    const panel = el('div', { class: 'rw-panel' });
    panel.append(el('div', { class: 'rw-panel-head' }, el('div', {}, el('h2', {}, 'Boss rewards'), el('p', { class: 'rw-sub' }, SECTION_META.rewards.desc))));
    const bosses = state.lib.bosses || [];
    if (!bosses.length) {
      panel.append(el('div', { class: 'rw-empty' }, 'No bosses exist yet. Create a boss in the Encounters workspace first.'));
      host.append(panel);
      return;
    }
    const editable = canEditRewards();
    panel.append(el('div', { class: 'rw-note' + (editable ? '' : ' warn') }, editable
      ? 'These rewards are given to every player who dealt damage when the boss is defeated. Changes here do not change the boss’s health or technique.'
      : 'Only server administrators can change boss rewards. Here is what the current rewards are:'));
    const index = Math.min(Math.max(0, Number(state.rewardsBossIndex) || 0), bosses.length - 1);
    state.rewardsBossIndex = index;
    const bossSelect = optionList(bosses.map((boss, i) => ({ value: String(i), label: (boss && boss.name) || ('Boss ' + (i + 1)) })), String(index));
    bossSelect.id = 'rw-reward-boss';
    bossSelect.addEventListener('change', () => { state.rewardsBossIndex = Number(bossSelect.value) || 0; renderShell(); });
    panel.append(field('Boss', bossSelect, editable ? 'Choose which boss to configure.' : ''));
    if (!editable) {
      const list = el('div', { class: 'rw-list' });
      bosses.forEach((boss, i) => {
        list.append(el('div', { class: 'rw-card' }, el('div', { class: 'rw-card-main' }, el('strong', {}, (boss && boss.name) || ('Boss ' + (i + 1))), el('small', {}, bossRewardSummary(boss || {})))));
      });
      panel.append(el('div', { class: 'rw-section' }, el('div', { class: 'rw-section-head' }, el('div', {}, el('h4', {}, 'All boss rewards'))), list));
      host.append(panel);
      if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(host);
      return;
    }
    const boss = bosses[index] || {};
    const grid = el('div', { class: 'rw-form-grid' });
    grid.append(fNumber('Coins rewarded', 'How many coins each player receives.', 'reward-coin_reward', boss.coin_reward ?? 500, { min: 0 }));
    grid.append(fNumber('XP rewarded', 'How much raid XP each player receives.', 'reward-xp_reward', boss.xp_reward ?? 350, { min: 0 }));
    grid.append(fNumber('Reroll token chance (%)', 'The chance each player earns one reroll token. Use 0 for never, 100 for always.', 'reward-reroll_chance_pct', boss.reroll_chance_pct ?? 35, { min: 0, max: 100 }));
    const techniqueSelect = optionList(Object.keys(state.lib.techniques), boss.unlock_technique || '', 'No technique unlock');
    techniqueSelect.dataset.rewardField = 'unlock_technique';
    grid.append(field('Technique unlocked', techniqueSelect, 'If set, players who damage the boss unlock this technique when it is defeated.'));
    const crateSelect = optionList(Object.entries(state.lib.crates).map(([id, crate]) => ({ value: id, label: (crate && crate.name) || id })), boss.crate_drop || '', 'No crate drop');
    crateSelect.dataset.rewardField = 'crate_drop';
    grid.append(field('Crate dropped', crateSelect, 'Which crate players can earn from this boss.'));
    grid.append(fNumber('Crate drop chance (%)', 'How likely the crate drop is for each player. Use 0 for never.', 'reward-crate_drop_chance_pct', boss.crate_drop_chance_pct ?? 0, { min: 0, max: 100 }));
    grid.append(fNumber('Minimum crates', 'The fewest crates a player can receive when the drop happens.', 'reward-crate_min', boss.crate_min ?? 1, { min: 0 }));
    grid.append(fNumber('Maximum crates', 'The most crates a player can receive when the drop happens.', 'reward-crate_max', boss.crate_max ?? 2, { min: 0 }));
    panel.append(grid);

    const status = el('span', { class: 'rw-status' });
    const save = el('button', { type: 'button', class: 'rw-btn primary', text: 'Save boss rewards' });
    save.addEventListener('click', async () => {
      if (state.saving) return;
      state.saving = true;
      save.disabled = true;
      save.textContent = 'Saving…';
      status.className = 'rw-status';
      status.textContent = 'Saving…';
      try {
        const newBosses = clone(state.lib.bosses);
        const target = newBosses[index];
        if (!isObj(target)) throw new Error('That boss no longer exists. Reload the page and try again.');
        const pickerValue = name => { const control = grid.querySelector('[data-reward-field="' + name + '"]'); return control ? control.value : ''; };
        target.coin_reward = Math.max(0, Math.floor(num(readField(grid, 'reward-coin_reward'), 0)));
        target.xp_reward = Math.max(0, Math.floor(num(readField(grid, 'reward-xp_reward'), 0)));
        target.reroll_chance_pct = clampInt(readField(grid, 'reward-reroll_chance_pct'), 0, 100, 0);
        target.unlock_technique = pickerValue('unlock_technique');
        target.crate_drop = pickerValue('crate_drop');
        target.crate_drop_chance_pct = clampInt(readField(grid, 'reward-crate_drop_chance_pct'), 0, 100, 0);
        target.crate_min = Math.max(0, Math.floor(num(readField(grid, 'reward-crate_min'), 1)));
        target.crate_max = Math.max(target.crate_min, Math.floor(num(readField(grid, 'reward-crate_max'), 2)));
        await patchBuilder('rewards', { custom_bosses: newBosses });
        await finishSave('Boss rewards saved.');
      } catch (error) {
        const message = error && error.message ? error.message : 'Your changes could not be saved. Please try again.';
        status.className = 'rw-status err';
        status.textContent = message;
        toast(message, 'err');
        save.disabled = false;
        save.textContent = 'Save boss rewards';
        state.saving = false;
      }
    });
    panel.append(el('div', { class: 'rw-actions' }, save, status));
    host.append(panel);
    if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(host);
  }

  /* ------------------------------------------------------------- workspace rendering */
  function updateUrlParams() {
    try {
      const url = new URL(location.href);
      if (state.workspace) url.searchParams.set('workspace', state.workspace);
      if (state.section) url.searchParams.set('section', state.section);
      else url.searchParams.delete('section');
      history.replaceState({}, '', url);
    } catch { /* URL updates are a convenience only */ }
  }
  async function go(workspace, section) {
    if (!(await confirmLeave())) return;
    state.editor = null;
    state.workspace = workspace;
    const meta = WORKSPACES[workspace];
    state.section = section || (meta && meta.sections.length ? meta.sections[0] : null);
    updateUrlParams();
    renderShell();
  }
  async function switchSection(section) {
    if (!(await confirmLeave())) return;
    state.editor = null;
    state.section = section;
    updateUrlParams();
    renderShell();
  }
  function renderWorkspace() {
    const host = $('rw-content');
    host.replaceChildren();
    if (state.workspace === 'overview') { renderOverview(host); return; }
    if (state.workspace === 'setup') { renderSetup(host); return; }
    if (state.workspace === 'operations') { renderRaidTools(host); return; }
    const meta = WORKSPACES[state.workspace];
    if (!meta) { state.workspace = 'overview'; renderOverview(host); return; }
    if (!canWorkspace(state.workspace)) {
      host.append(el('div', { class: 'rw-panel' }, el('h2', {}, 'No access'), el('p', { class: 'rw-sub' }, "Your role doesn't include this workspace. Ask a server administrator to update your builder access.")));
      return;
    }
    if (!state.section || !meta.sections.includes(state.section)) state.section = meta.sections[0];
    const SECTION_ICONS = { techniques: '✦', abilities: '❖', synergies: '∞', crates: '▦', items: '◆', accessories: '◈', bosses: '♜', enemies: '⚔', progression: '↗', rewards: '★' };
    const tabs = el('div', { class: 'rw-subtabs', role: 'tablist' });
    for (const section of meta.sections) {
      const button = el('button', {
        type: 'button', role: 'tab', class: state.section === section ? 'active' : '',
        'aria-selected': state.section === section ? 'true' : 'false',
      }, el('span', { class: 'rw-subtab-icon', 'aria-hidden': 'true' }, SECTION_ICONS[section] || '✦'), el('span', {}, SECTION_META[section].title), el('span', { class: 'rw-count' }, String(sectionCount(section))));
      button.addEventListener('click', () => switchSection(section));
      tabs.append(button);
    }
    host.append(tabs);
    if (state.section === 'rewards') renderRewards(host);
    else renderEntitySection(host, state.section);
  }

  function renderRaidTools(host) {
    const tools = {
      finder: {
        title: 'Raid Finder',
        description: 'Find a party, post the role or slots you need, and manage an open listing. Discord /raid-finder commands and the public board use the same server-scoped listings.',
        action: 'Open Raid Finder',
        path: '/raid-finder',
      },
      simulator: {
        title: 'Build & Loot Simulator',
        description: 'Try the server’s configured techniques, abilities, accessories, and encounter data in a read-only estimate. Shared builds never change player inventory or progression.',
        action: 'Open Simulator',
        path: '/build-simulator',
      },
      competitions: {
        title: 'Seasons & Weekly Gauntlet',
        description: 'Review quarterly standings, Hall of Fame seasons, and weekly fastest-clear records captured from completed raids.',
        action: 'Open Competition Boards',
        path: '/raid-competitions',
      },
    };
    if (!tools[state.section]) state.section = 'finder';
    const tabs = el('div', { class: 'rw-subtabs', role: 'tablist', 'aria-label': 'Raid tools' });
    for (const [key, tool] of Object.entries(tools)) {
      const button = el('button', {
        type: 'button', role: 'tab', class: state.section === key ? 'active' : '',
        'aria-selected': state.section === key ? 'true' : 'false',
      }, el('span', { class: 'rw-subtab-icon', 'aria-hidden': 'true' }, key === 'finder' ? '⌕' : key === 'simulator' ? '⚒' : '★'), el('span', {}, tool.title));
      button.addEventListener('click', () => switchSection(key));
      tabs.append(button);
    }
    const tool = tools[state.section];
    const panel = el('section', { class: 'rw-panel' });
    panel.append(
      el('div', { class: 'rw-panel-head' }, el('div', {},
        el('h2', {}, tool.title),
        el('p', { class: 'rw-sub' }, tool.description))),
      el('div', { class: 'rw-note' }, 'This tool is part of the Games module. The server selection is locked to the server currently open in this Moveset Forge.'),
    );
    const query = new URLSearchParams({ guild_id: state.guildId });
    const link = el('a', { class: 'rw-btn primary', href: tool.path + '?' + query.toString(), text: tool.action });
    panel.append(el('div', { class: 'rw-inline' }, link));
    host.append(tabs, panel);
  }

  function renderOverview(host) {
    const panel = el('div', { class: 'rw-panel' });
    panel.append(el('div', { class: 'rw-panel-head' }, el('div', {},
      el('h2', {}, 'Your raid workshop'),
      el('p', { class: 'rw-sub' }, 'Everything this server has built so far, and what still needs doing before raids are ready.'))));
    const stats = [
      ['Techniques', sectionCount('techniques'), 'combat'],
      ['Abilities', sectionCount('abilities'), 'combat'],
      ['Synergies', sectionCount('synergies'), 'combat'],
      ['Crates', sectionCount('crates'), 'loot'],
      ['Items', sectionCount('items'), 'loot'],
      ['Accessories', sectionCount('accessories'), 'loot'],
      ['Bosses', state.lib.bosses.length, 'encounters'],
      ['Enemies', sectionCount('enemies'), 'encounters'],
      ['Progression tracks', sectionCount('progression'), 'progression'],
    ];
    const statGrid = el('div', { class: 'rw-overview-grid' });
    for (const [label, count, workspace] of stats) {
      const card = el('div', { class: 'rw-stat' }, el('strong', {}, String(count)), el('small', {}, label));
      if (canWorkspace(workspace)) {
        const open = el('button', { type: 'button', class: 'rw-btn ghost small', text: 'Open →' });
        open.addEventListener('click', () => go(workspace));
        card.append(open);
      }
      statGrid.append(card);
    }
    panel.append(statGrid);

    const checks = [];
    const addCheck = (kindState, title, detail, action) => checks.push({ kindState, title, detail, action });
    const gamesOn = !!(state.cfg && state.cfg.modules && state.cfg.modules.games);
    addCheck(gamesOn ? 'ok' : 'todo', 'Games module', gamesOn ? 'Games is enabled in this server.' : 'Games is turned off. Enable it in the Games dashboard so the bot responds to /raid commands.', gamesOn ? null : { label: 'Open Games', run: () => { location.href = '/games'; } });
    const techniqueCount = sectionCount('techniques');
    addCheck(techniqueCount ? 'ok' : 'todo', 'Technique ready', techniqueCount ? techniqueCount + ' technique(s) available for bosses and players.' : 'Add at least one technique in Combat so bosses have a technique to use.', canWorkspace('combat') ? { label: 'Open Combat', run: () => go('combat', 'techniques') } : null);
    const bossCount = state.lib.bosses.length;
    addCheck(bossCount ? 'ok' : 'todo', 'Boss ready', bossCount ? bossCount + ' boss(es) can be started with /raid open.' : 'Create at least one boss in Encounters — /raid open needs a boss to start.', canWorkspace('encounters') ? { label: 'Open Encounters', run: () => go('encounters', 'bosses') } : null);
    const missingTechnique = state.lib.bosses.filter(boss => !boss || !boss.technique || !has(state.lib.techniques, boss.technique));
    if (missingTechnique.length) addCheck('warn', 'Boss techniques', missingTechnique.map(boss => (boss && boss.name) || 'Unnamed boss').join(', ') + ' — no matching technique was found. Edit the boss to pick one.', canWorkspace('encounters') ? { label: 'Fix bosses', run: () => go('encounters', 'bosses') } : null);
    const crateCount = sectionCount('crates');
    addCheck(crateCount ? 'ok' : 'warn', 'Crate rewards', crateCount ? crateCount + ' crate(s) can drop from bosses.' : 'No crates yet. Create one in Loot so bosses can drop rewards.', canWorkspace('loot') ? { label: 'Open Loot', run: () => go('loot', 'crates') } : null);
    const badCrates = state.lib.bosses.filter(boss => boss && boss.crate_drop && !has(state.lib.crates, boss.crate_drop));
    if (badCrates.length) addCheck('warn', 'Crate drops', 'These bosses point at a crate that no longer exists: ' + badCrates.map(boss => (boss && boss.name) || 'Unnamed boss').join(', ') + '. Update their rewards.', canEditRewards() ? { label: 'Edit rewards', run: () => go('progression', 'rewards') } : null);
    if (canSetup()) {
      const channelReady = !!(state.raid.raid_channel_id || state.raid.announcement_channel_id);
      addCheck(channelReady ? 'ok' : 'warn', 'Raid channels', channelReady ? 'Raid announcements and activity channels are configured.' : 'Choose a raid activity or announcement channel in Raid Setup so raid messages know where to go.', { label: 'Open Raid Setup', run: () => go('setup') });
      const autoOn = !!(state.raid.raid_settings && state.raid.raid_settings.auto_enabled);
      addCheck(autoOn ? 'ok' : 'warn', 'Raid schedule', autoOn ? 'Automatic raid scheduling is on.' : 'Automatic raids are off — raids stay manual until you turn scheduling on in Raid Setup.', { label: 'Open Raid Setup', run: () => go('setup') });
    }
    const checkList = el('div', { class: 'rw-check-list' });
    for (const check of checks) {
      const item = el('div', { class: 'rw-check-item ' + check.kindState });
      const copy = el('div', { class: 'rw-check-copy' });
      copy.append(el('strong', {}, check.title), el('small', {}, check.detail));
      const main = el('div', { class: 'rw-inline rw-inline-top' }, el('span', { class: 'rw-check-mark', 'aria-hidden': 'true' }, check.kindState === 'ok' ? '✓' : '!'), copy);
      item.append(main);
      if (check.action) {
        const button = el('button', { type: 'button', class: 'rw-btn ghost small', text: check.action.label });
        button.addEventListener('click', check.action.run);
        item.append(button);
      }
      checkList.append(item);
    }
    panel.append(el('h3', {}, 'Readiness checklist'), checkList);

    panel.append(el('h3', {}, 'Existing raids'));
    if (!state.lib.bosses.length) {
      panel.append(el('div', { class: 'rw-empty' }, 'No raids yet. Create a boss in the Encounters workspace to get started.'));
    } else {
      const list = el('div', { class: 'rw-list' });
      state.lib.bosses.forEach((boss, index) => {
        const card = el('div', { class: 'rw-card' });
        const main = el('div', { class: 'rw-card-main' }, el('strong', {}, (boss && boss.name) || ('Boss ' + (index + 1))));
        for (const line of describeEntry('bosses', String(index), boss || {})) main.append(el('small', {}, line));
        const actions = el('div', { class: 'rw-card-actions' });
        if (canWorkspace('encounters')) {
          const edit = el('button', { type: 'button', class: 'rw-btn small', text: 'Edit raid' });
          edit.addEventListener('click', async () => { if (!(await confirmLeave())) return; state.editor = makeEditorState('bosses', 'edit', String(index)); state.workspace = 'encounters'; state.section = 'bosses'; updateUrlParams(); renderShell(); requestAnimationFrame(() => { const node = $('rw-editor'); if (node) node.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }); });
          actions.append(edit);
        }
        card.append(main, actions);
        list.append(card);
      });
      panel.append(list);
    }
    host.append(panel);
  }

  /* ------------------------------------------------------------- raid setup (administrators) */
  function renderSetup(host) {
    if (!canSetup()) {
      host.append(el('div', { class: 'rw-panel' }, el('h2', {}, 'Raid Setup'), el('p', { class: 'rw-sub' }, 'Only server administrators can change server-wide raid settings.')));
      return;
    }
    const raid = state.raid || {};
    const channels = (state.cfg.channels || []).filter(channel => channel.type === 'text');
    const channelOptions = channels.map(channel => ({ value: String(channel.id), label: '#' + channel.name + (channel.kind === 'announcement' ? ' (announcements)' : '') }));
    const roleOptions = (state.cfg.roles || []).map(role => ({ value: String(role.id), label: role.name }));
    const intro = el('div', { class: 'rw-panel' });
    intro.append(el('div', { class: 'rw-panel-head' }, el('div', {},
      el('h2', {}, 'Raid Setup'),
      el('p', { class: 'rw-sub' }, 'Server-wide raid settings — kept separate from everyday content building. Only server administrators can see or change this area.'))));
    host.append(intro);

    function makeCard(title, description) {
      const card = el('div', { class: 'rw-panel' });
      card.append(el('div', { class: 'rw-panel-head' }, el('div', {}, el('h2', { class: 'rw-h2-sm' }, title), el('p', { class: 'rw-sub' }, description))));
      const body = el('div');
      const status = el('span', { class: 'rw-status' });
      const button = el('button', { type: 'button', class: 'rw-btn primary', text: 'Save' });
      card.append(body, el('div', { class: 'rw-actions' }, button, status));
      host.append(card);
      return { card, body, status, button };
    }
    function wireSave(button, status, collect, message) {
      button.addEventListener('click', async () => {
        if (state.saving) return;
        state.saving = true;
        const label = button.textContent;
        button.disabled = true;
        button.textContent = 'Saving…';
        status.className = 'rw-status';
        status.textContent = 'Saving…';
        try {
          const values = collect();
          await patchBuilder('manage', values);
          await finishSave(message || 'Raid Setup saved.');
        } catch (error) {
          const text = error && error.message ? error.message : 'Your changes could not be saved. Please try again.';
          status.className = 'rw-status err';
          status.textContent = text;
          toast(text, 'err');
          button.disabled = false;
          button.textContent = label;
          state.saving = false;
        }
      });
    }

    const announcements = makeCard('Announcements', 'Choose where raid openings and activity notices are posted, and whether openings are announced.');
    const announcementGrid = el('div', { class: 'rw-form-grid' });
    const announcementSelect = optionList(channelOptions, raid.announcement_channel_id || '', 'No announcement channel');
    announcementSelect.dataset.field = 'announcement_channel_id';
    announcementGrid.append(field('Announcement channel', announcementSelect, 'Where NEXUS announces new raid lobbies. Leave empty to skip announcements.'));
    const activitySelect = optionList(channelOptions, raid.raid_channel_id || '', 'No specific channel');
    activitySelect.dataset.field = 'raid_channel_id';
    announcementGrid.append(field('Raid activity channel', activitySelect, 'The channel where /raid open, /raid join and /raid attack should be used. Leave empty to allow any channel.'));
    const announceToggle = el('input', { type: 'checkbox', 'data-field': 'announce_raid_openings' });
    announceToggle.checked = raid.announce_raid_openings !== false;
    announcementGrid.append(checkbox(announceToggle, 'Announce when a raid opens', 'Posts a message in the announcement channel when a lobby opens.', 'wide'));
    announcements.body.append(announcementGrid);
    wireSave(announcements.button, announcements.status, () => ({
      announcement_channel_id: readField(announcements.body, 'announcement_channel_id') || null,
      announce_raid_openings: !!readField(announcements.body, 'announce_raid_openings'),
      raid_channel_id: readField(announcements.body, 'raid_channel_id') || null,
    }), 'Announcement settings saved.');

    const managers = makeCard('Raid Managers', 'Raid Managers can run /raid open, /raid start and /raid close in Discord and can create and edit content in every Moveset Forge workspace. They cannot change Raid Setup, edit boss rewards, or delete content.');
    const managerSelect = multiOptionList(roleOptions, raid.raid_manager_role_ids || [], 'Choose roles…');
    managerSelect.dataset.field = 'raid_manager_role_ids';
    managers.body.append(field('Roles that are Raid Managers', managerSelect, 'Members with these roles become Raid Managers for this server.'));
    wireSave(managers.button, managers.status, () => ({ raid_manager_role_ids: readField(managers.body, 'raid_manager_role_ids') || [] }), 'Raid Manager roles saved.');

    const access = makeCard('Builder role', 'One role does the building. Tick what it may create. Deleting, boss rewards and settings stay with administrators.');
    const accessRules = isObj(raid.builder_access) ? raid.builder_access : {};
    const rules = Object.values(accessRules).filter(rule => isObj(rule) && Array.isArray(rule.role_ids));
    const builderSelect = multiOptionList(roleOptions, [...new Set(rules.flatMap(rule => rule.role_ids.map(String)))].slice(0, 1), 'No builder role');
    builderSelect.dataset.field = 'builder-role';
    access.body.append(field('Builder role', builderSelect, 'Choose one role.', 'wide'));
    const boxes = {};
    for (const workspace of ['combat', 'loot', 'encounters', 'progression']) {
      const box = el('input', { type: 'checkbox' });
      box.checked = Boolean((accessRules[workspace]?.role_ids || []).length);
      boxes[workspace] = box;
      access.body.append(el('label', { class: 'feature-row' }, box, el('span', { text: WORKSPACES[workspace].label })));
    }
    wireSave(access.button, access.status, () => {
      const chosen = readField(access.body, 'builder-role') || [];
      if (chosen.length > 1) throw new Error('Choose only one Builder role.');
      return { builder_access: Object.fromEntries(Object.entries(boxes).map(([key, box]) => [key, { mode: 'roles', role_ids: box.checked ? chosen : [] }])) };
    }, 'Builder role saved.');

    const settings = isObj(raid.raid_settings) ? raid.raid_settings : {};
    const schedule = makeCard('Raid schedule & party settings', 'Control automatic raid timing, lobby length, party size, and the default time limit.');
    const scheduleGrid = el('div', { class: 'rw-form-grid' });
    scheduleGrid.append(fNumber('Automatic raid interval (minutes)', 'How often an automatic raid lobby opens while automatic raids are on.', 'sched-interval_minutes', settings.interval_minutes ?? 120, { min: 5, max: 10080 }));
    scheduleGrid.append(fNumber('Lobby duration (seconds)', 'How long players have to join before an automatic raid starts.', 'sched-lobby_seconds', settings.lobby_seconds ?? 60, { min: 15, max: 3600 }));
    scheduleGrid.append(fNumber('Maximum party size', 'The most players that can join one raid.', 'sched-max_players', settings.max_players ?? 3, { min: 1, max: 25 }));
    scheduleGrid.append(fNumber('Default raid time limit (minutes)', 'Used when a boss does not set its own time limit.', 'sched-duration_minutes', settings.duration_minutes ?? 30, { min: 2, max: 720 }));
    const autoToggle = el('input', { type: 'checkbox', 'data-field': 'sched-auto_enabled' });
    autoToggle.checked = !!settings.auto_enabled;
    scheduleGrid.append(checkbox(autoToggle, 'Enable automatic raid scheduling', 'When on, NEXUS opens raid lobbies on a timer in the raid activity channel. Turn off to run raids manually only.', 'wide'));
    schedule.body.append(scheduleGrid);
    wireSave(schedule.button, schedule.status, () => ({
      raid_settings: {
        interval_minutes: clampInt(readField(schedule.body, 'sched-interval_minutes'), 5, 10080, 120),
        lobby_seconds: clampInt(readField(schedule.body, 'sched-lobby_seconds'), 15, 3600, 60),
        max_players: clampInt(readField(schedule.body, 'sched-max_players'), 1, 25, 3),
        duration_minutes: clampInt(readField(schedule.body, 'sched-duration_minutes'), 2, 720, 30),
        auto_enabled: !!readField(schedule.body, 'sched-auto_enabled'),
      },
    }), 'Raid schedule saved.');

    const advanced = el('div', { class: 'rw-panel' });
    const details = el('details', { class: 'rw-details' });
    details.append(el('summary', {}, 'Advanced data & backup'));
    const advancedBody = el('div', { class: 'rw-details-body' });
    advancedBody.append(el('p', { class: 'rw-hint' }, 'For experienced administrators. Edit the raw raid libraries as JSON. Export a backup before making large changes.'));
    const advancedGrid = el('div', { class: 'rw-form-grid' });
    const techniquesArea = el('textarea', { class: 'rw-json', 'data-field': 'json-tech', spellcheck: 'false', rows: 8 });
    techniquesArea.value = JSON.stringify(state.lib.techniques, null, 2);
    const cratesArea = el('textarea', { class: 'rw-json', 'data-field': 'json-crates', spellcheck: 'false', rows: 8 });
    cratesArea.value = JSON.stringify(state.lib.crates, null, 2);
    const bossesArea = el('textarea', { class: 'rw-json', 'data-field': 'json-bosses', spellcheck: 'false', rows: 8 });
    bossesArea.value = JSON.stringify(state.lib.bosses, null, 2);
    advancedGrid.append(
      field('Raid techniques JSON', techniquesArea, '', 'wide'),
      field('Reward crates JSON', cratesArea, '', 'wide'),
      field('Bosses JSON', bossesArea, '', 'wide'));
    advancedBody.append(advancedGrid);
    const advancedStatus = el('span', { class: 'rw-status' });
    const exportButton = el('button', { type: 'button', class: 'rw-btn', text: 'Download backup' });
    exportButton.addEventListener('click', () => {
      try {
        const backup = { techniques: JSON.parse(techniquesArea.value), crates: JSON.parse(cratesArea.value), bosses: JSON.parse(bossesArea.value) };
        const blob = new Blob([JSON.stringify(backup, null, 2)], { type: 'application/json' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'nexus-raid-builder-backup.json';
        link.click();
        URL.revokeObjectURL(link.href);
      } catch (error) {
        toast('Could not export the backup: ' + (error && error.message ? error.message : 'invalid JSON'), 'err');
      }
    });
    const advancedSave = el('button', { type: 'button', class: 'rw-btn primary', text: 'Validate & save builder data' });
    advancedSave.addEventListener('click', async () => {
      if (state.saving) return;
      let techniques; let crates; let bosses;
      try {
        techniques = JSON.parse(techniquesArea.value);
        crates = JSON.parse(cratesArea.value);
        bosses = JSON.parse(bossesArea.value);
        if (!isObj(techniques) || !isObj(crates) || !Array.isArray(bosses)) throw new Error('Techniques and crates must be JSON objects and bosses must be a JSON list.');
        if (bosses.some(boss => !isObj(boss) || !String(boss.name || '').trim())) throw new Error('Every boss needs a name.');
      } catch (error) {
        advancedStatus.className = 'rw-status err';
        advancedStatus.textContent = 'Invalid builder data: ' + (error && error.message ? error.message : 'invalid JSON');
        toast(advancedStatus.textContent, 'err');
        return;
      }
      const confirmed = await confirmModal({
        title: 'Replace the raid library with this JSON?',
        body: 'This overwrites techniques, crates, and bosses with the JSON in these boxes. Anything missing from the JSON will be removed.',
        confirmText: 'Save JSON changes', cancelText: 'Cancel', danger: true,
      });
      if (!confirmed) return;
      state.saving = true;
      advancedSave.disabled = true;
      advancedStatus.className = 'rw-status';
      advancedStatus.textContent = 'Saving…';
      try {
        await patchBuilder('manage', { custom_techniques: techniques, custom_crates: crates, custom_bosses: bosses });
        await finishSave('Builder data saved.');
      } catch (error) {
        const text = error && error.message ? error.message : 'Your changes could not be saved. Please try again.';
        advancedStatus.className = 'rw-status err';
        advancedStatus.textContent = text;
        toast(text, 'err');
        advancedSave.disabled = false;
        state.saving = false;
      }
    });
    advancedBody.append(el('div', { class: 'rw-actions' }, exportButton, advancedSave, advancedStatus));
    details.append(advancedBody);
    advanced.append(details);
    host.append(advanced);
    if (window.NexusResourceSelect) window.NexusResourceSelect.mountAll(host);
  }

  /* ------------------------------------------------------------- shell + init */
  function renderShell() {
    if (window.NexusResourceSelect && window.NexusResourceSelect.closeAll) window.NexusResourceSelect.closeAll();
    const nav = $('rw-nav');
    if (!nav) return;
    const allowed = allowedWorkspaces();
    if (!allowed.includes(state.workspace)) state.workspace = allowed.includes('overview') ? 'overview' : allowed[0];
    nav.replaceChildren();
    for (const workspace of allowed) {
      const meta = workspace === 'overview' ? { label: 'Overview', icon: '⌂' } : WORKSPACES[workspace];
      const button = el('button', {
        type: 'button', class: state.workspace === workspace ? 'active' : '',
        'aria-current': state.workspace === workspace ? 'page' : null,
      }, el('span', { class: 'rw-nav-icon', 'aria-hidden': 'true' }, meta.icon), el('span', {}, meta.label));
      button.addEventListener('click', () => go(workspace));
      nav.append(button);
    }
    const role = $('rw-role');
    if (role) role.replaceChildren(el('strong', {}, roleLabel()), el('span', {}, roleHint()));
    $('rw-workshop').classList.remove('rw-hidden');
    renderWorkspace();
  }

  async function selectGuild(id) {
    if (!id) return;
    state.guildId = id;
    hideFatal();
    setStatus('Loading server raid data…');
    try {
      await loadConfigUrl('/api/dashboard/guilds/' + enc(id) + '/config?admin=games');
      if (state.guildId !== id) return;
      state.editor = null;
      state.workspace = 'overview';
      state.section = null;
      renderShell();
    } catch (error) {
      showFatal(error && error.message ? error.message : 'Could not load this server’s settings.');
    }
  }

  function openInitial(workspaceParam, sectionParam) {
    const params = new URLSearchParams(location.search);
    let workspace = workspaceParam || params.get('workspace') || '';
    const section = sectionParam || params.get('section') || '';
    if (section && SECTION_META[section]) {
      const mapped = WORKSPACE_FOR_SECTION[section];
      if (!workspace) workspace = mapped;
    }
    const allowed = allowedWorkspaces();
    if (!workspace || !allowed.includes(workspace)) {
      workspace = state.perms.role === 'admin' ? 'overview' : (allowed.find(ws => ws !== 'overview') || 'overview');
    }
    if (workspace === 'setup' && !canSetup()) workspace = 'overview';
    state.workspace = workspace;
    if (WORKSPACES[workspace] && WORKSPACES[workspace].sections.length) {
      state.section = section && WORKSPACES[workspace].sections.includes(section) ? section : WORKSPACES[workspace].sections[0];
    } else {
      state.section = null;
    }
    state.editor = null;
    updateUrlParams();
    renderShell();
  }

  async function init() {
    const params = new URLSearchParams(location.search);
    state.lockedGuild = params.get('guild_id') || '';
    $('logout')?.addEventListener('click', async () => {
      try { await api('/auth/discord/logout', { method: 'POST' }); } catch { /* ignore */ }
      location.reload();
    });
    $('guild')?.addEventListener('change', async () => {
      const select = $('guild');
      const next = select.value;
      if (!next || next === state.guildId) return;
      if (!(await confirmLeave())) {
        select.value = state.guildId;
        if (window.NexusResourceSelect) window.NexusResourceSelect.refresh(select);
        return;
      }
      await selectGuild(next);
    });
    try {
      const me = await api('/api/dashboard/me');
      state.me = me.user;
      $('logout')?.classList.remove('hidden');
      if (state.lockedGuild) {
        const legacy = params.get('builder') || '';
        const requestedWorkspace = params.get('workspace') || '';
        const workspaceParam = requestedWorkspace || (WORKSPACE_FOR_SECTION[legacy] || (legacy && legacy !== 'manage' ? legacy : ''));
        const url = '/api/dashboard/guilds/' + enc(state.lockedGuild) + '/config' + (workspaceParam ? '?workspace=' + enc(workspaceParam) : '?admin=games');
        const data = await loadConfigUrl(url);
        state.guildId = state.lockedGuild;
        const select = $('guild');
        select.replaceChildren(el('option', { value: state.guildId, text: (data.guild && data.guild.name ? data.guild.name : 'Originating Discord server') + ' (locked)' }));
        select.disabled = true;
        if (window.NexusResourceSelect) window.NexusResourceSelect.refresh(select);
        openInitial(params.get('workspace') || workspaceParam, params.get('section') || '');
        return;
      }
      const guildData = await api('/api/dashboard/guilds');
      state.guilds = guildData.guilds || [];
      const select = $('guild');
      select.replaceChildren();
      if (!state.guilds.length) {
        setStatus('NEXUS is not installed in a server you can manage. Ask a server administrator, or open the builder link from Discord.');
        if (window.NexusResourceSelect) window.NexusResourceSelect.refresh(select);
        return;
      }
      for (const guild of state.guilds) select.append(el('option', { value: guild.id, text: guild.name }));
      if (window.NexusResourceSelect) window.NexusResourceSelect.refresh(select);
      await selectGuild(state.guilds[0].id);
      openInitial(params.get('workspace') || '', params.get('section') || '');
    } catch (error) {
      showFatal(error && error.message ? error.message : 'Could not load the Moveset Forge.');
    }
  }

  init();
})();
