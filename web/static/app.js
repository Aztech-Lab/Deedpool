'use strict';
/* Deedpool: plays back the engine's timeline (saved games) or streams a live game. */

const $ = (s) => document.querySelector(s);
function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

// Mono identity: players are told apart by an ink token (solid ink, graphite, gray, hollow, ...)
// plus their letter, never by hue. Property groups by the band on each tile (CSS [data-g]): an
// ink-wash ladder where lightness = price tier (cheapest group lightest, dearest darkest); with
// color on, the same lightness carries a faint hue of the group's name.
const TOKENS = 6;
const SQUARE_ZH = {
  Start: '起点', 'Rest Stop': '休息站', 'Town Square': '市中心广场', Lookout: '观景台',
  'City Tax': '城市税', 'Toll Road': '过路费', 'Empty Lot': '空地',
};
const GROUP_ZH = {
  Gray: '灰', Teal: '青', Coral: '珊瑚', Amber: '琥珀', Lime: '青柠', Violet: '紫', Station: '车站',
  Brown: '棕', 'Light Blue': '浅蓝', Railroad: '铁路',
};
const groupName = (g) => (LANG === 'zh' && GROUP_ZH[g] ? GROUP_ZH[g] : g);
// line icons for the squares that are not streets (24-unit grid, stroked in the text color)
const ICONS = {
  start: ['M20 12H5', 'M11 6l-6 6 6 6'],
  rest: ['M5 9h11v5a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4z', 'M16 10.5h1.5a2 2 0 0 1 0 4H16', 'M8.5 3.5v2.5', 'M12.5 3.5v2.5'],
  square: ['M6 21V4', 'M6 4.5h11l-2.5 3.75L17 12H6'],
  lookout: ['M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z', 'M12 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z'],
  jail: ['M4 4h16v16H4z', 'M9.3 4v16', 'M14.7 4v16'],
  parking: ['M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z', 'M10 16.5v-9h3a2.6 2.6 0 0 1 0 5.2h-3'],
  station: ['M7.5 3.5h9a2.5 2.5 0 0 1 2.5 2.5v8.5a2.5 2.5 0 0 1-2.5 2.5h-9A2.5 2.5 0 0 1 5 14.5V6a2.5 2.5 0 0 1 2.5-2.5z', 'M5 10.5h14', 'M9 13.8h.01', 'M15 13.8h.01', 'M8.5 20.5l2-3.5', 'M15.5 20.5l-2-3.5'],
  tax: ['M6 3h12v18l-3-2-3 2-3-2-3 2z', 'M9 8h6', 'M9 11.5h6', 'M9 15h3'],
  card: ['M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z', 'M9.6 9.4a2.5 2.5 0 1 1 3.4 2.4c-.6.25-1 .8-1 1.45v.6', 'M12 16.9v.1'],
};
function icon(kind, cls) {
  const svg = svgEl('svg', { viewBox: '0 0 24 24', class: `ico ${cls || ''}`, 'aria-hidden': 'true' });
  (ICONS[kind] || []).forEach((d) => svgEl('path', { d }, svg));
  return svg;
}
// price tier of each street group: 0 (cheapest) .. 5 (dearest), spread over the ink ladder
function computeTiers() {
  const gs = Object.entries(G.board.groups).filter(([, g]) => !sq(g.members[0]).by_count)
    .map(([k, g]) => [k, g.members.reduce((t, m) => t + sq(m).price, 0) / g.members.length])
    .sort((a, b) => a[1] - b[1]);
  const out = {};
  gs.forEach(([k], i) => { out[k] = gs.length === 1 ? 2 : Math.round((i * 5) / (gs.length - 1)); });
  return out;
}
function setGroup(el, g) {
  el.dataset.g = g;
  if (G.tiers && G.tiers[g] !== undefined) el.dataset.tier = String(G.tiers[g]);
  return el;
}
function iconFor(s) {
  if (s.kind === 'property') return s.by_count ? 'station' : null;
  if (s.kind === 'tax') return 'tax';
  if (s.kind === 'card') return 'card';
  if (s.kind === 'start') return 'start';
  if (s.kind !== 'corner') return null;
  const n = s.name.toLowerCase();
  if (n.includes('go to jail') || n.includes('jail')) return 'jail';
  if (n.includes('parking')) return 'parking';
  if (n.includes('rest')) return 'rest';
  if (n.includes('square')) return 'square';
  if (n.includes('lookout')) return 'lookout';
  return null;
}

/* ------------------------------------------------------------------ i18n (strings live in i18n.js) */
function applyI18n() {
  document.documentElement.lang = LANG === 'zh' ? 'zh' : 'en';
  document.documentElement.dataset.lang = LANG;
  document.querySelectorAll('[data-i18n]').forEach((e) => { e.textContent = t(e.dataset.i18n); });
  document.querySelectorAll('[data-i18n-title]').forEach((e) => { e.title = t(e.dataset.i18nTitle); });
  document.querySelectorAll('#langSeg button').forEach((b) => b.classList.toggle('on', b.dataset.lang === LANG));
  document.title = t('title');
  renderBoardLegend();
}
/* accent plugin: coral/teal on top of the mono base, switchable any time (remembered) */
function setColor(on) {
  document.documentElement.dataset.color = on ? 'on' : 'off';
  localStorage.setItem('dealtable.color', on ? 'on' : 'off');
  const b = document.getElementById('colorToggle');
  if (b) b.setAttribute('aria-pressed', on ? 'true' : 'false');
}
function renderBoardLegend() {
  const box = document.getElementById('boardLegend'); if (!box) return;
  box.innerHTML = '';
  const row = () => { const r = h('div', 'lg-row'); box.appendChild(r); return r; };
  const item = (r, swatch, label) => { const s = h('span', 'lg-item'); s.append(swatch, document.createTextNode(label)); r.appendChild(s); };
  if (G.board) {   // row 1: the groups, named (the band color/texture is never the only cue)
    const r1 = row(); r1.classList.add('groups');
    r1.appendChild(h('span', 'lg-key', t('legTier')));
    let station = null; renderBoardLegend.station = null;
    const keys = Object.keys(G.board.groups).sort((a, b) => ((G.tiers || {})[a] ?? 9) - ((G.tiers || {})[b] ?? 9));
    for (const g of keys) {
      const s0 = sq(G.board.groups[g].members[0]);
      if (s0 && s0.by_count) { station = g; continue; }
      const sw = setGroup(h('i', 'lg-band'), g); item(r1, sw, groupName(g));
    }
    renderBoardLegend.station = station;
  }
  const r2 = row();
  if (G.board && renderBoardLegend.station) item(r2, icon('station', 'lg-ico'), groupName(renderBoardLegend.station));
  const ramp = h('span', 'heat-ramp'); [1, 2, 3, 4].forEach((k) => { const c = h('i'); c.dataset.heat = String(k); ramp.appendChild(c); });
  item(r2, ramp, t('legRent'));
  item(r2, h('i', 'm-buy'), t('legBuy'));
  item(r2, h('i', 'm-pay'), t('legPay'));
  item(r2, h('i', 'm-land'), t('legLand'));
}
const money = (n) => `$${n}`;

/* ------------------------------------------------------------------ api */
// Static mode (the public site, web/build_static.py): no server. The server's answers were written
// out as JSON files under data/, the browser does everything else; live games and accounts are off.
const STATIC = !!window.DEEDPOOL_STATIC;
const STATIC_STUBS = { '/api/me': { user: null, signup: false }, '/api/live/current': { id: null },
  '/api/models': { models: [], problem: null } };
// With DEEDPOOL_DATA set (a Hugging Face dataset, web/publish_hf.py) the data comes from there, so new runs and
// generations appear without a rebuild; the copy bundled with the site is the fallback. Index and run files change
// as runs grow, so they carry a per-minute cache buster; game files never change once written.
const DATA_BASE = window.DEEDPOOL_DATA ? String(window.DEEDPOOL_DATA).replace(/\/*$/, '/') : '';
async function fetchData(file) {
  if (DATA_BASE) {
    const bust = /^data\/(runs\.json|games\.json|runs\/)/.test(file) ? `?t=${Math.floor(Date.now() / 60000)}` : '';
    try { const r = await fetch(DATA_BASE + file + bust); if (r.ok) return r; } catch (e) { /* fall back below */ }
  }
  return fetch(file);
}
async function fetchJson(url) {
  try { const r = await fetch(url); return r.ok ? await r.json() : null; } catch (e) { return null; }
}
// The game and run lists: the dataset's entries plus the ones built into the site (the dataset holds the RSI runs;
// older single games live only in the site's own copy).
const LISTS = { '/api/games': ['data/games.json', 'games'], '/api/runs': ['data/runs.json', 'runs'] };
async function mergedList(file, key) {
  const [remote, local] = await Promise.all([fetchJson(`${DATA_BASE}${file}?t=${Math.floor(Date.now() / 60000)}`), fetchJson(file)]);
  if (!remote && !local) { const e = new Error(t('staticMissing')); e.status = 404; throw e; }
  const seen = new Set(), items = [];
  for (const x of [...((remote || {})[key] || []), ...((local || {})[key] || [])]) if (!seen.has(x.id)) { seen.add(x.id); items.push(x); }
  items.sort((a, b) => b.mtime - a.mtime || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return { [key]: items };
}
async function staticApi(path, body) {
  const url = new URL(path, location.origin); const id = url.searchParams.get('id') || '';
  if (STATIC_STUBS[url.pathname] && !body) return STATIC_STUBS[url.pathname];
  if (DATA_BASE && LISTS[url.pathname] && !body) return mergedList(...LISTS[url.pathname]);
  const file = { '/api/boards': 'data/boards.json', '/api/games': 'data/games.json', '/api/runs': 'data/runs.json' }[url.pathname]
    || (url.pathname === '/api/game' && /^[\w./-]+\.json$/.test(id) && !id.includes('..') ? `data/games/${id}` : null)
    || (url.pathname === '/api/run' && /^[\w.-]+$/.test(id) ? `data/runs/${id}.json` : null);
  if (!file || body) { const e = new Error(t('staticOnly')); e.status = 404; throw e; }
  const r = await fetchData(file);
  if (!r.ok) { const e = new Error(r.status === 404 ? t('staticMissing') : r.statusText); e.status = r.status; throw e; }
  return r.json();
}
// Live data on the static site: every minute re-read the run list; when a run grew, reload what is on screen.
let LIVE_SIG = null;
const runSig = (r) => `${r.id}:${r.generations}:${r.game_count}:${r.mtime}`;
async function pollData() {
  if (document.hidden) return;
  let runs;
  try { runs = (await api('/api/runs')).runs; } catch (e) { return; }
  const sig = runs.map(runSig).join('|');
  if (LIVE_SIG === null || sig === LIVE_SIG) { LIVE_SIG = sig; return; }
  const before = new Set(LIVE_SIG.split('|'));
  LIVE_SIG = sig;
  const changed = runs.filter((r) => !before.has(runSig(r))).map((r) => r.id);
  changed.forEach((id) => { delete R.cache[id]; });
  if (!$('#runView').hidden && R.data && changed.includes(R.data.summary.id)) {
    const items = currentItems(), atEnd = R.sel >= items.length - 1;
    await openRun(R.data.summary.id, { l: letterOf(R.lineage), v: atEnd ? undefined : items[R.sel].v });
    toast(t('liveUpdated'));
  } else if ($('#table').hidden && $('#runView').hidden && $('#adminView').hidden) {
    R.runs = runs; renderRunCards(); renderHero(); loadGames();
  }
}
async function api(path, body) {
  if (STATIC) return staticApi(path, body);
  const opts = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {};
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== '/api/login') { ME = null; renderMe(); toast(t('needSignIn')); openLogin(); }
  if (!r.ok) { const e = new Error(data.error || r.statusText); e.status = r.status; e.data = data; throw e; }
  return data;
}
function toast(text, ms = 3500) {
  const e = $('#toast'); e.textContent = text; e.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { e.hidden = true; }, ms);
}

/* ------------------------------------------------------------------ sign-in, register, settings */
// Anyone can watch. Starting or stopping a game needs an account; people register with the team's
// initial password. Admins also get the accounts page (#admin). The server checks every request
// (web/auth.py); the page only hides what someone cannot use.
let ME = null; let MY = { display: null, role: null, signup: false };
const LOCK_SVG = '<svg class="lock-ico" viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="2"/><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"/></svg>';
async function loadMe() {
  try { const r = await api('/api/me'); ME = r.user || null; MY = { display: r.display, role: r.role, signup: !!r.signup }; }
  catch (e) { ME = null; }
  renderMe();
}
function renderMe() {
  document.body.classList.toggle('admin', !!ME);
  document.body.classList.toggle('is-admin', MY.role === 'admin' && !!ME);
  const b = $('#accountBtn');
  if (ME) {
    b.innerHTML = '';
    b.append(h('span', 'acct-dot'), h('span', 'acct-role', MY.role === 'admin' ? t('roleAdmin') : t('roleMember')), h('span', 'acct-name', MY.display || ME));
    b.title = t('setTitle');
  } else {
    b.innerHTML = LOCK_SVG;
    b.append(h('span', null, t('signIn')));
    b.title = t('acctTipOut');
  }
  $('#newLock').hidden = !!ME;
  $('#newFields').disabled = !ME;
  $('.new-game').classList.toggle('locked', !ME);
  if (G.live) $('#stopLive').hidden = !(G.live.running && ME);
}
const loginMode = () => document.querySelector('input[name=lmode]:checked').value;
function openLogin() {
  const d = $('#loginDlg'); const join = !ME && loginMode() === 'join';
  $('#loginError').hidden = true;
  $('#loginTitle').textContent = ME ? t('setTitle') : join ? t('tabJoin') : t('loginTitle');
  $('#loginSub').textContent = ME ? t('setSub', { u: ME }) : join ? (MY.signup ? t('joinSub') : t('joinClosed')) : t('loginSub');
  $('#loginTabs').hidden = !!ME;
  $('#loginFields').hidden = !!ME || (join && !MY.signup);
  $('#loginFields').classList.toggle('join', join);
  $('#lPass').autocomplete = join ? 'new-password' : 'current-password';
  $('#setFields').hidden = !ME;
  if (ME) { $('#sDisplay').value = MY.display || ME; $('#sOld').value = ''; $('#sNew').value = ''; }
  $('#loginGo').textContent = ME ? t('signOut') : join ? t('joinGo') : t('signIn');
  $('#loginGo').hidden = join && !MY.signup;
  if (!d.open) d.showModal();
  if (!ME) setTimeout(() => ($('#lName').value ? $('#lPass') : $('#lName')).focus(), 0);
}
function loginErr(text) { const e = $('#loginError'); e.textContent = text; e.hidden = !text; }
async function submitLogin(ev) {
  ev.preventDefault(); loginErr('');
  if (ME) {
    await api('/api/logout', {}).catch(() => {});
    ME = null; MY.role = null; renderMe(); $('#loginDlg').close(); toast(t('signedOut'));
    if (location.hash === '#admin') location.hash = '';
    return;
  }
  const join = loginMode() === 'join';
  const name = $('#lName').value.trim(); const password = $('#lPass').value; const code = $('#lCode').value;
  if (!name || !password || (join && !code)) { loginErr(join ? t('joinEmpty') : t('loginEmpty')); return; }
  $('#loginGo').disabled = true;
  try {
    await api(join ? '/api/register' : '/api/login', join ? { name, password, code } : { name, password });
    $('#lPass').value = ''; $('#lCode').value = '';
    await loadMe(); $('#loginDlg').close();
    toast(join ? t('joined', { u: MY.display || ME }) : t('signedIn', { u: MY.display || ME }));
  } catch (e) {
    const err = e.data && e.data.error;
    loginErr(e.status === 429 ? t('loginLocked', { m: Math.max(1, Math.ceil(((e.data && e.data.wait) || 60) / 60)) })
      : !join && e.status === 401 ? t('loginBad')
      : ({ code: t('joinCode'), closed: t('joinClosed'), taken: t('joinTaken'), name: t('joinName'), short: t('joinShort') })[err] || t('error', { msg: e.message }));
  } finally { $('#loginGo').disabled = false; }
}
async function saveDisplay() {
  loginErr('');
  try { const r = await api('/api/account', { display: $('#sDisplay').value }); MY.display = r.display; renderMe(); toast(t('setSaved')); }
  catch (e) { if (e.status !== 401) loginErr(t('setBadDisplay')); }
}
async function savePassword() {
  loginErr('');
  try { await api('/api/account/password', { old: $('#sOld').value, new: $('#sNew').value }); $('#sOld').value = ''; $('#sNew').value = ''; toast(t('setPassDone')); }
  catch (e) { if (e.status !== 401) loginErr(e.data && e.data.error === 'short' ? t('joinShort') : t('setBadOld')); }
}

/* ------------------------------------------------------------------ accounts page (admins) */
let ADM = null;
async function openAdmin() {
  showView('adminView'); window.scrollTo(0, 0);
  try { ADM = await api('/api/admin'); }
  catch (e) { ADM = null; if (e.status === 403) toast(t('admDenied')); if (e.status !== 401) location.hash = ''; return; }
  renderAdmin();
}
function renderAdmin() {
  if (!ADM) return;
  const week = Date.now() - 7 * 864e5;
  const active = ADM.accounts.filter((a) => a.last_login && Date.parse(a.last_login.replace(' ', 'T')) > week).length;
  const k = $('#admKpis'); k.innerHTML = '';
  [[t('kAccounts'), ADM.accounts.length], [t('kAdmins'), ADM.accounts.filter((a) => a.role === 'admin').length],
    [t('kActive'), active], [t('kReg'), ADM.invite ? t('admOpen') : t('admClosed')]].forEach(([l, v]) => {
    const c = h('div', 'kpi'); c.append(h('div', 'kpi-label', l), h('div', 'kpi-value', String(v))); k.appendChild(c);
  });
  $('#aCode').value = ADM.invite || '';
  $('#aCodeState').textContent = ADM.invite ? t('admOpen') : t('admClosed');
  $('#aCodeOff').hidden = !ADM.invite;
  const tb = $('#admTable'); tb.innerHTML = '';
  const head = h('div', 'adm-row head');
  [t('colUser'), t('colDisplay'), t('colRole'), t('colCreated'), t('colLast'), t('colLogins'), ''].forEach((x) => head.appendChild(h('div', null, x)));
  tb.appendChild(head);
  ADM.accounts.forEach((a) => {
    const row = h('div', 'adm-row');
    const me = a.name === ADM.me;
    const name = h('div', 'mono', a.name); if (me) name.appendChild(h('span', 'pill', t('you')));
    row.append(name, h('div', null, a.display), h('div', null, a.role === 'admin' ? t('roleAdmin') : t('roleMember')),
      h('div', 'muted', a.created || ''), h('div', 'muted', a.last_login || t('never')), h('div', 'num', String(a.logins || 0)));
    const act = h('div', 'adm-act');
    if (!me) {
      const btn = (label, fn) => { const x = h('button', 'ghost small', label); x.type = 'button'; x.onclick = fn; act.appendChild(x); };
      btn(a.role === 'admin' ? t('admMakeMember') : t('admMakeAdmin'), () => admin({ action: 'role', name: a.name, role: a.role === 'admin' ? 'member' : 'admin' }));
      btn(t('admReset'), async () => {
        if (!confirm(t('admConfirmReset', { u: a.name }))) return;
        const r = await admin({ action: 'reset', name: a.name }); if (r && r.password) alert(t('admResetDone', { u: a.name, p: r.password }));
      });
      btn(t('admRemove'), () => { if (confirm(t('admConfirmRemove', { u: a.name }))) admin({ action: 'remove', name: a.name }); });
    }
    row.appendChild(act); tb.appendChild(row);
  });
  const log = $('#admLog'); log.innerHTML = '';
  ADM.audit.forEach((e) => {
    const li = h('li'); li.append(h('span', 'muted mono', e.time), h('b', null, e.user || '—'), h('span', null, e.action)); log.appendChild(li);
  });
}
async function admin(body) {
  try { const r = await api('/api/admin', body); ADM = await api('/api/admin'); renderAdmin(); return r; }
  catch (e) { if (e.status !== 401) toast(t('error', { msg: e.message })); return null; }
}

/* ------------------------------------------------------------------ state */
const G = {
  boards: null, board: null, players: [], events: [], idx: 0, st: null,
  playing: false, userPaused: false, speed: 1, timer: null, rollIdx: [], totalTurns: null,
  live: null, meta: null, pawnPos: {}, moveTimers: [], tokens: 0, note: null,
};
const sq = (i) => G.board.squares[i];
function tokIdx(name) {
  const m = /([A-Z])$/.exec(name || '');
  const i = m ? m[1].charCodeAt(0) - 65 : [...(name || '')].reduce((x, c) => x + c.charCodeAt(0), 0);
  return ((i % TOKENS) + TOKENS) % TOKENS;
}
function tok(el, name) { el.classList.add('tok', `p${tokIdx(name)}`); return el; }
const letterOf = (name) => { const m = /([A-Z])$/.exec(name || ''); return m ? m[1] : (name || '?')[0]; };
function sqName(i) {
  const s = sq(i);
  return LANG === 'zh' && SQUARE_ZH[s.name] ? SQUARE_ZH[s.name] : s.name;
}
function freshState() {
  const pl = {};
  G.players.forEach((n) => { pl[n] = { cash: 1500, pos: 0, bankrupt: false, props: [] }; });
  // land: per square, one entry per landing ('land' | 'buy' | 'pay' | 'tax'); rent: rent collected per square
  return { pl, owner: {}, land: {}, rent: {}, turn: 0, current: null, thinking: null, winner: undefined, reason: null, over: false };
}
function rebuildOwners() {
  G.st.owner = {};
  for (const [n, p] of Object.entries(G.st.pl)) p.props.forEach((i) => { G.st.owner[i] = n; });
}
function giveProp(i, to) {
  for (const p of Object.values(G.st.pl)) p.props = p.props.filter((x) => x !== i);
  if (to) { G.st.pl[to].props.push(i); G.st.owner[i] = to; } else delete G.st.owner[i];
}
function bonusOf(name) {
  let b = 0;
  for (const g of Object.values(G.board.groups)) if (g.members.every((m) => G.st.owner[m] === name)) b += g.bonus;
  return b;
}
function completeSets(name) {
  return Object.entries(G.board.groups).filter(([, g]) => g.members.every((m) => G.st.owner[m] === name)).map(([k]) => k);
}
function propValue(name) { return G.st.pl[name].props.reduce((a, i) => a + (sq(i).price || 0), 0); }
function scoreOf(name) { return G.st.pl[name].cash + propValue(name) + bonusOf(name); }
function ranks() {
  const sorted = [...G.players].sort((a, b) => scoreOf(b) - scoreOf(a));
  const r = {};
  sorted.forEach((n) => { r[n] = 1 + sorted.filter((m) => scoreOf(m) > scoreOf(n)).length; });
  return r;
}

/* ------------------------------------------------------------------ board */
function gridPos(i) {
  if (i <= 10) return [11, 11 - i];
  if (i < 20) return [11 - (i - 10), 1];
  if (i <= 30) return [1, 1 + (i - 20)];
  return [1 + (i - 30), 11];
}
function sideOf(i) {
  if (i % 10 === 0) return 'corner';
  if (i < 10) return 'bottom';
  if (i < 20) return 'left';
  if (i < 30) return 'top';
  return 'right';
}
function buildBoard() {
  const board = $('#board');
  board.querySelectorAll('.tile, .pawn').forEach((e) => e.remove());
  G.tiers = computeTiers();
  for (const s of G.board.squares) {
    const [r, c] = gridPos(s.i);
    const side = sideOf(s.i);
    const tile = h('div', `tile side-${side === 'corner' ? 'bottom' : side} k-${s.kind}${s.by_count ? ' station' : ''}`);
    tile.style.gridRow = String(r); tile.style.gridColumn = String(c);
    tile.id = `sq${s.i}`;
    if (s.kind === 'property') {
      tile.dataset.grp = s.group;
      if (!s.by_count) tile.appendChild(setGroup(h('div', 'band'), s.group));
    }
    const body = h('div', 'body');
    const ic = iconFor(s); if (ic) body.appendChild(icon(ic));
    if (s.kind !== 'empty') body.appendChild(h('div', `name${sqName(s.i).length > 12 ? ' long' : ''}`, sqName(s.i)));
    if (s.kind === 'property') body.appendChild(h('div', 'price', money(s.price)));
    if (s.kind === 'tax') body.appendChild(h('div', 'price', money(s.amount)));
    if (s.kind === 'start') body.appendChild(h('div', 'price', '+$200'));
    tile.appendChild(body);
    tile.title = describeSquare(s);
    board.appendChild(tile);
  }
  renderBoardLegend();
  for (const n of G.players) {
    const p = h('div', 'pawn', letterOf(n)); p.id = `pawn-${letterOf(n)}`; tok(p, n);
    p.title = n; board.appendChild(p);
  }
}
function describeSquare(s) {
  if (s.kind !== 'property') return s.name;
  const g = G.board.groups[s.group];
  const rent = s.by_count ? `rent ${s.rents.join(' / ')} (by stations owned)` : `rent ${s.rent} (x2 with the whole set)`;
  return `${s.name} · ${groupName(s.group)} · $${s.price} · ${rent} · set bonus +$${g.bonus}`;
}
function renderOwners(popIndex) {
  for (const s of G.board.squares) {
    if (s.kind !== 'property') continue;
    const tile = document.getElementById(`sq${s.i}`);
    const owner = G.st.owner[s.i];
    let badge = tile.querySelector('.owner');
    if (!owner) { if (badge) badge.remove(); tile.classList.remove('owned'); continue; }
    if (!badge) { badge = h('div', 'owner'); tile.appendChild(badge); }
    badge.className = 'owner'; tok(badge, owner); badge.textContent = letterOf(owner);
    tile.classList.add('owned');
    if (popIndex === s.i) { badge.classList.remove('pop'); void badge.offsetWidth; badge.classList.add('pop'); }
  }
  renderBoardMarks();
}
// The board as a record: a tile's tint = rent collected there so far (4 steps, relative to the
// hottest tile; in the group's hue with color on); one small mark per landing, told apart by shape
// (square = bought, dot = paid rent or tax, ring = just landed).
function renderBoardMarks() {
  const st = G.st, maxRent = Math.max(1, ...Object.values(st.rent));
  for (const s of G.board.squares) {
    const tile = document.getElementById(`sq${s.i}`); if (!tile) continue;
    const rent = st.rent[s.i] || 0;
    const heat = rent ? Math.max(1, Math.ceil((4 * rent) / maxRent)) : 0;
    if (tile.dataset.heat !== String(heat)) tile.dataset.heat = String(heat);
    const marks = st.land[s.i] || [];
    const key = marks.join(',');
    let box = tile.querySelector('.marks');
    if (box && box.dataset.key === key) continue;
    if (!marks.length) { if (box) box.remove(); continue; }
    if (!box) { box = h('div', 'marks'); tile.appendChild(box); }
    box.dataset.key = key; box.innerHTML = '';
    const shown = marks.slice(-8);
    shown.forEach((k) => box.appendChild(h('i', `m-${k}`)));
    if (marks.length > shown.length) box.appendChild(h('span', 'more', `+${marks.length - shown.length}`));
    tile.title = `${describeSquare(s)}${rent ? ` · rent collected $${rent}` : ''} · ${marks.length}×`;
  }
}
function markLanding(i, kind) { const a = G.st.land[i]; if (a && a.length) a[a.length - 1] = kind; }
function flashTile(i, cls) {
  const tile = document.getElementById(`sq${i}`); if (!tile) return;
  tile.classList.remove(cls); void tile.offsetWidth; tile.classList.add(cls);
}
// pawns sit on the outer half of a square (names stay readable), spread along its long side
function pawnSpot(pos, k, n) {
  const side = sideOf(+pos);
  const spread = n === 1 ? 0 : (k - (n - 1) / 2) * (0.62 / Math.max(n - 1, 1));
  if (side === 'bottom') return [spread, 0.3];
  if (side === 'top') return [spread, -0.3];
  if (side === 'left') return [-0.28, spread];
  if (side === 'right') return [0.28, spread];
  return [spread, 0.28];
}
function positionPawns(instant) {
  const byTile = {};
  // a pawn's glide must be shorter than one step, or it cuts across the board at high speed
  const glide = instant ? '0ms' : `${Math.round(Math.min(140, 100 / G.speed))}ms`;
  for (const n of G.players) {
    const pos = G.pawnPos[n] !== undefined ? G.pawnPos[n] : G.st.pl[n].pos;
    (byTile[pos] = byTile[pos] || []).push(n);
  }
  for (const [pos, names] of Object.entries(byTile)) {
    const tile = document.getElementById(`sq${pos}`);
    if (!tile) continue;
    names.forEach((n, k) => {
      const pawn = document.getElementById(`pawn-${letterOf(n)}`);
      pawn.style.transitionDuration = `${glide}, ${glide}, 300ms`;
      const [dx, dy] = pawnSpot(pos, k, names.length);
      pawn.style.left = `${tile.offsetLeft + tile.offsetWidth * (0.5 + dx)}px`;
      pawn.style.top = `${tile.offsetTop + tile.offsetHeight * (0.5 + dy)}px`;
      pawn.classList.toggle('active', G.st.current === n && !G.st.over);
      pawn.classList.toggle('out', G.st.pl[n].bankrupt);
    });
  }
}
function animateMove(name, start, steps) {
  const stepMs = Math.max(10, 110 / G.speed);
  for (let k = 1; k <= steps; k++) {
    G.moveTimers.push(setTimeout(() => { G.pawnPos[name] = (start + k) % 40; positionPawns(); }, k * stepMs));
  }
  G.moveTimers.push(setTimeout(() => {
    delete G.pawnPos[name]; positionPawns();
    const tile = document.getElementById(`sq${G.st.pl[name].pos}`);
    if (tile) { tile.classList.remove('landed'); void tile.offsetWidth; tile.classList.add('landed'); }
  }, steps * stepMs + 20));
}
function clearMoves() { G.moveTimers.forEach(clearTimeout); G.moveTimers = []; G.pawnPos = {}; }
const PIPS = { 1: [4], 2: [0, 8], 3: [0, 4, 8], 4: [0, 2, 6, 8], 5: [0, 2, 4, 6, 8], 6: [0, 2, 3, 5, 6, 8] };
function renderDice(dice, total, animate) {
  const box = $('#dice'); box.innerHTML = '';
  const faces = dice && dice.length === 2 ? dice : null;
  if (!faces) {
    const d = h('div', 'die total', total ? String(total) : ''); box.appendChild(d);
  } else {
    for (const v of faces) {
      const d = h('div', 'die');
      for (let c = 0; c < 9; c++) { const cell = h('i'); if (!PIPS[v].includes(c)) cell.style.visibility = 'hidden'; d.appendChild(cell); }
      box.appendChild(d);
    }
  }
  if (animate) { box.classList.remove('rolling'); void box.offsetWidth; box.classList.add('rolling'); }
}

/* ------------------------------------------------------------------ side panel */
function renderPlayers() {
  const box = $('#playerCards'); box.innerHTML = '';
  const r = ranks();
  for (const n of G.players) {
    const p = G.st.pl[n];
    const card = h('div', `pcard${G.st.current === n && !G.st.over ? ' active' : ''}${p.bankrupt ? ' out' : ''}`);
    card.id = `pcard-${letterOf(n)}`;
    const top = h('div', 'pcard-top');
    const av = tok(h('div', 'avatar', letterOf(n)), n);
    const nameBox = h('div');
    nameBox.appendChild(h('div', 'pname', n));
    nameBox.appendChild(h('div', 'rank', p.bankrupt ? '✖' : t('rankN', { n: r[n] })));
    const score = h('div', 'score');
    score.appendChild(h('b', null, String(scoreOf(n))));
    score.appendChild(h('small', null, `${t('cash')} ${money(p.cash)} · ${t('bonusShort')} +${bonusOf(n)}`));
    const spark = h('div', 'pcard-spark');
    top.append(av, nameBox, spark, score);
    card.appendChild(top);
    const items = visibleCandles(n);
    if (items.length) miniCandles(spark, items, { width: 96, height: 30, baseline: 1500, slots: Math.max(G.rollIdx.length, 10) });
    const props = h('div', 'props');
    const sets = completeSets(n);
    [...p.props].sort((a, b) => a - b).forEach((i) => {
      const chip = propChip(i);
      if (sets.includes(sq(i).group)) chip.classList.add('set');
      props.appendChild(chip);
    });
    card.appendChild(props);
    if (sets.length) {
      card.appendChild(h('div', 'sets', `★ ${t('sets', { list: sets.map(groupName).join(', ') })}`));
    }
    if (G.st.thinking === n && G.live && G.idx >= G.events.length) card.appendChild(h('div', 'badge-think', t('thinkingBadge')));
    box.appendChild(card);
  }
}
function floatDelta(name, delta) {
  const card = document.getElementById(`pcard-${letterOf(name)}`);
  if (!card || !delta) return;
  const f = h('div', `delta-float ${delta > 0 ? 'up' : 'down'}`, `${delta > 0 ? '+' : '−'}$${Math.abs(delta)}`);
  card.appendChild(f); setTimeout(() => f.remove(), 1300);
}
function propChip(i) {
  const s = sq(i); const c = h('span', 'prop');
  const sw = setGroup(h('i'), s.group);
  c.append(sw, document.createTextNode(s.name)); c.title = describeSquare(s);
  return c;
}
function sideNodes(props, cash) {
  const frag = document.createDocumentFragment();
  (props || []).forEach((i) => frag.appendChild(propChip(i)));
  if (cash) frag.appendChild(h('span', 'cash', money(cash)));
  if (!(props || []).length && !cash) frag.appendChild(h('span', 'muted', t('nothing')));
  return frag;
}
function logAdd(text, cls, idx, turn) {
  if (G.mode === 'quiet-log') return;
  const li = h('li', cls || '');
  li.appendChild(h('span', 't', turn ? String(turn) : '·'));
  li.appendChild(h('span', null, text));
  li.onclick = () => seekTo(idx + 1);
  $('#log').appendChild(li);
}
function scrollLog() { const l = $('#log'); l.scrollTop = l.scrollHeight; }

/* ------------------------------------------------------------------ feed */
function feedAdd(node) {
  const f = $('#feed');
  f.appendChild(node);
  while (f.children.length > 140) f.removeChild(f.firstChild);
}
function scrollFeed() { const f = $('#feed'); f.scrollTop = f.scrollHeight; }
function avatar(name) { return tok(h('div', 'avatar', letterOf(name)), name); }
function noteLine(parts) {
  const n = h('div', 'note');
  parts.forEach((p) => n.appendChild(typeof p === 'string' ? document.createTextNode(p) : p));
  return n;
}
function who(name) { return h('span', 'who', name); }

function sayNode(ev) {
  const wrap = h('div', 'msg');
  wrap.appendChild(avatar(ev.player));
  const body = h('div', 'msg-body');
  const head = h('div', 'msg-head');
  head.appendChild(h('span', 'who', ev.player));
  head.appendChild(h('span', null, t(`decision_${ev.decision}`)));
  body.appendChild(head);
  if (ev.thought) {
    const th = h('div', 'thought', ev.thought);
    th.appendChild(h('span', 'private', `(${t('private')})`));
    body.appendChild(th);
  }
  if (ev.talk) body.appendChild(h('div', 'talk', ev.talk));
  const act = h('div', 'action');
  const kind = ev.kind;
  const tagKey = kind === 'PASS' ? (ev.decision === 'buy' ? 'act_PASS_buy' : 'act_PASS_open') : `act_${kind}`;
  const cls = { SUBMIT_DEAL: 'offer', FLOAT_IDEA: 'idea', ACCEPT_DEAL: 'accept', REJECT_DEAL: 'reject',
    WALK_AWAY: 'walk', IGNORE: 'ignore', PASS: 'pass', BUY: 'buy' }[kind] || 'pass';
  act.appendChild(h('span', `tag ${cls}`, t(tagKey)));
  if (ev.decision === 'buy') act.appendChild(propChip(G.st.pl[ev.player].pos));
  if (kind === 'SUBMIT_DEAL' && ev.target) act.appendChild(h('span', null, t('toWhom', { p: ev.target })));
  if (kind === 'ACCEPT_DEAL' && ev.target) act.appendChild(h('span', null, t('fromWhom', { p: ev.target })));
  if (ev.fell_back) act.appendChild(h('span', 'tag warn', t('fellBack')));
  else if (ev.capped) act.appendChild(h('span', 'tag warn', t('capped')));
  else if (ev.retried) act.appendChild(h('span', 'muted', `(${t('retried')})`));
  body.appendChild(act);
  if (ev.deal && (kind === 'SUBMIT_DEAL' || kind === 'FLOAT_IDEA')) {
    const d = h('div', 'deal');
    const idea = kind === 'FLOAT_IDEA';
    d.appendChild(h('span', 'k', idea ? t('wants') : t('gives')));
    const a = h('span'); a.appendChild(idea ? sideNodes(ev.deal.get, ev.deal.get_cash) : sideNodes(ev.deal.give, ev.deal.give_cash)); d.appendChild(a);
    d.appendChild(h('span', 'k', idea ? t('offers') : t('gets')));
    const b = h('span'); b.appendChild(idea ? sideNodes(ev.deal.give, ev.deal.give_cash) : sideNodes(ev.deal.get, ev.deal.get_cash)); d.appendChild(b);
    body.appendChild(d);
  }
  wrap.appendChild(body);
  return wrap;
}
function showBanner(ev, ms) {
  const b = $('#banner'); b.innerHTML = '';
  b.appendChild(h('h3', null, t('tradeTitle')));
  const sides = h('div', 'sides');
  const side = (name, props, cash, delta) => {
    const box = h('div');
    const line = h('div'); line.append(who(name), document.createTextNode(` ${t('gainsLabel')}`));
    const items = h('div'); items.appendChild(sideNodes(props, cash));
    const dl = h('div', `delta chg ${delta >= 0 ? 'up' : 'down'}`, `${t('score')} ${delta >= 0 ? '+' : ''}${delta}`);
    box.append(line, items, dl); return box;
  };
  sides.append(side(ev.initiator, ev.get_props, ev.get_cash, ev.initiator_delta), h('div', null, '⇄'),
    side(ev.target, ev.give_props, ev.give_cash, ev.target_delta));
  b.appendChild(sides); b.hidden = false;
  clearTimeout(showBanner.timer); showBanner.timer = setTimeout(() => { b.hidden = true; }, ms);
}
function glow(indices, ms) {
  indices.forEach((i) => {
    const tile = document.getElementById(`sq${i}`); if (!tile) return;
    tile.classList.add('glow'); setTimeout(() => tile.classList.remove('glow'), ms);
  });
}
function renderThinking() {
  const old = document.getElementById('thinkingRow'); if (old) old.remove();
  if (!(G.live && G.live.running && G.st.thinking && G.idx >= G.events.length)) return;
  const row = h('div', 'thinking'); row.id = 'thinkingRow';
  row.append(avatar(G.st.thinking), document.createTextNode(t('thinkingNow', { p: G.st.thinking })));
  const dots = h('span', 'dots'); dots.append(h('i'), h('i'), h('i')); row.appendChild(dots);
  $('#feed').appendChild(row); scrollFeed();
}

/* ------------------------------------------------------------------ events */
// mode: 'anim' (normal playback), 'bulk' (seeking: build the feed, no animation), 'silent' (state + log only)
function applyEvent(ev, idx, mode) {
  const st = G.st;
  const anim = mode === 'anim';
  const feed = mode !== 'silent';
  const turn = ev.turn;
  switch (ev.type) {
    case 'info':
      if (ev.turns) G.totalTurns = ev.turns;
      return 0;
    case 'deal': {
      Object.entries(ev.hands || {}).forEach(([n, props]) => props.forEach((i) => giveProp(i, n)));
      if (feed) {
        feedAdd(h('div', 'divider', t('dealt')));
        Object.entries(ev.hands || {}).forEach(([n, props]) => {
          const line = noteLine([who(n), ' ']); props.forEach((i) => line.appendChild(propChip(i))); feedAdd(line);
        });
      }
      logAdd(t('dealt'), '', idx, 0);
      if (anim) renderOwners();
      return 1800;
    }
    case 'standings':
      for (const p of ev.players || []) {
        const s = st.pl[p.name]; if (!s) continue;
        s.cash = p.cash; s.pos = p.position; s.bankrupt = p.bankrupt; s.props = [...p.properties];
      }
      rebuildOwners();
      if (ev.tokens !== undefined) G.tokens = ev.tokens;
      return 0;
    case 'roll': {
      st.turn = turn; st.current = ev.player;
      const p = st.pl[ev.player];
      const steps = ((ev.end - ev.start) + 40) % 40 || ev.total || 0;
      if (ev.passed_start) p.cash += 200;
      p.pos = ev.end;
      (st.land[ev.end] = st.land[ev.end] || []).push('land');
      const diceText = ev.dice ? `${ev.dice[0]}+${ev.dice[1]}` : String(ev.total);
      if (feed) {
        const title = G.totalTurns ? t('rollOf', { n: turn, total: G.totalTurns }) : t('rollN', { n: turn });
        feedAdd(h('div', 'divider', title));
        const parts = [who(ev.player), ` ${t('rolled', { p: '', dice: diceText }).trim()} → `, propOrName(ev.end)];
        if (ev.passed_start) parts.push(` · ${t('passStart')}`);
        if (ev.double) parts.push(` · ${t('double')}`);
        feedAdd(noteLine(parts));
      }
      logAdd(`${t('rolled', { p: ev.player, dice: diceText })} → ${sqName(ev.end)}`, 'roll', idx, turn);
      if (anim) {
        renderDice(ev.dice, ev.total, true);
        animateMove(ev.player, ev.start, steps);
        if (ev.passed_start) setTimeout(() => floatDelta(ev.player, 200), 200);
        return 650 + steps * 110;
      }
      if (G.mode !== 'quiet-log') renderDice(ev.dice, ev.total, false);
      return 0;
    }
    case 'buy': {
      const p = st.pl[ev.player]; p.cash -= ev.price; giveProp(ev.square, ev.player);
      markLanding(ev.square, 'buy');
      logAdd(t('bought', { p: ev.player, sq: sq(ev.square).name, price: ev.price }), '', idx, turn);
      if (anim) { renderOwners(ev.square); floatDelta(ev.player, -ev.price); flashTile(ev.square, 'flash-buy'); }
      return 600;
    }
    case 'pass_buy':
      logAdd(t('passedBuy', { p: ev.player, sq: sq(ev.square).name }), '', idx, turn);
      return 250;
    case 'cant_afford':
      if (feed) feedAdd(noteLine([t('cantAfford', { p: ev.player, sq: sq(ev.square).name, price: ev.price })]));
      logAdd(t('cantAfford', { p: ev.player, sq: sq(ev.square).name, price: ev.price }), 'bad', idx, turn);
      return 500;
    case 'pay': {
      st.pl[ev.player].cash -= ev.amount;
      if (ev.to && st.pl[ev.to]) st.pl[ev.to].cash += ev.amount;
      const where = st.pl[ev.player].pos;
      if (ev.to) st.rent[where] = (st.rent[where] || 0) + ev.amount;
      markLanding(where, ev.to ? 'pay' : 'tax');
      const text = ev.to ? t('paidRent', { p: ev.player, to: ev.to, amt: ev.amount })
        : t('paidTax', { p: ev.player, reason: LANG === 'zh' && SQUARE_ZH[ev.reason] ? SQUARE_ZH[ev.reason] : ev.reason, amt: ev.amount });
      if (feed) { const n = noteLine([text]); n.classList.add('pay'); feedAdd(n); }
      logAdd(text, '', idx, turn);
      if (anim) { floatDelta(ev.player, -ev.amount); if (ev.to) floatDelta(ev.to, ev.amount); flashTile(where, 'flash-pay'); }
      return 700;
    }
    case 'ask':
      st.thinking = ev.player;
      return 0;
    case 'negotiation':
      return 0;
    case 'say': {
      if (st.thinking === ev.player) st.thinking = null;
      if (feed) {
        if (ev.decision === 'open' && ev.kind !== 'PASS') feedAdd(h('div', 'divider', t('negOpen', { p: ev.player })));
        feedAdd(sayNode(ev));
      }
      const showThought = $('#thoughts').checked;
      const chars = (ev.talk || '').length + (showThought ? (ev.thought || '').length : 0);
      if (ev.decision === 'buy') return 700 + Math.min(chars * 12, 2500);
      if (ev.decision === 'open' && ev.kind === 'PASS') return 700 + Math.min(chars * 12, 2500);
      return 1300 + Math.min(chars * 24, 7000);
    }
    case 'negotiation_end':
      if (ev.outcome === 'declined') return 0;
      if (feed && ev.outcome !== 'deal') feedAdd(h('div', 'outcome', t(`out_${ev.outcome}`)));
      if (ev.outcome !== 'deal') logAdd(`${ev.player}: ${t(`out_${ev.outcome}`)}`, '', idx, turn);
      return 500;
    case 'trade': {
      const a = st.pl[ev.initiator], b = st.pl[ev.target];
      a.cash += ev.get_cash - ev.give_cash; b.cash += ev.give_cash - ev.get_cash;
      ev.give_props.forEach((i) => giveProp(i, ev.target));
      ev.get_props.forEach((i) => giveProp(i, ev.initiator));
      if (feed) feedAdd(h('div', 'outcome deal', `${t('out_deal')} · ${ev.initiator} ${ev.initiator_delta >= 0 ? '+' : ''}${ev.initiator_delta} / ${ev.target} ${ev.target_delta >= 0 ? '+' : ''}${ev.target_delta}`));
      logAdd(t('traded', { a: ev.initiator, b: ev.target }), 'trade', idx, turn);
      if (anim) {
        const ms = 2800 / G.speed + 400;
        showBanner(ev, ms); glow([...ev.give_props, ...ev.get_props], ms); renderOwners();
        floatDelta(ev.initiator, ev.get_cash - ev.give_cash); floatDelta(ev.target, ev.give_cash - ev.get_cash);
      }
      return 3000;
    }
    case 'trade_refused':
      logAdd(`✖ ${ev.reason}`, 'bad', idx, turn);
      return 300;
    case 'bankrupt': {
      const p = st.pl[ev.player];
      (ev.properties || []).forEach((i) => giveProp(i, ev.to || null));
      if (ev.to && st.pl[ev.to]) st.pl[ev.to].cash += ev.cash;
      p.cash = 0; p.bankrupt = true;
      if (feed) feedAdd(h('div', 'outcome', `💥 ${t('bankrupt', { p: ev.player })}`));
      logAdd(t('bankrupt', { p: ev.player }), 'bad', idx, turn);
      return 1600;
    }
    case 'game_over':
      for (const p of ev.players || []) {
        const s = st.pl[p.name]; if (!s) continue;
        s.cash = p.cash; s.bankrupt = p.bankrupt; s.props = [...p.properties];
      }
      rebuildOwners();
      st.winner = ev.winner; st.reason = ev.reason; st.over = true; st.thinking = null;
      logAdd(ev.winner ? t('winner', { p: ev.winner }) : (ev.reason === 'stopped_early' ? t('stoppedEarly') : t('draw')), 'trade', idx, turn);
      if (anim) setTimeout(showOver, 900);
      return 0;
    case 'error':
      logAdd(t('error', { msg: ev.message }), 'bad', idx, turn);
      if (anim) toast(t('error', { msg: ev.message }), 8000);
      st.thinking = null;
      return 0;
    case 'saved':
      logAdd(t('saved', { path: ev.path }), '', idx, turn);
      if (ev.tokens !== undefined) G.tokens = ev.tokens;
      return 0;
    default:
      return 0;
  }
}
function propOrName(i) { return sq(i).kind === 'property' ? propChip(i) : document.createTextNode(sqName(i)); }

/* ------------------------------------------------------------------ score K-lines */
// One candle per dice roll and player: open/close = score before/after the roll, high/low = the
// extremes reached by the events in between. Computed by replaying the timeline on a scratch state.
function computeSeries() {
  const saved = G.st, savedMode = G.mode;
  const series = {}; G.players.forEach((n) => { series[n] = []; });
  G.st = freshState(); G.mode = 'quiet-log';
  try {
    let started = false;
    for (let i = 0; i < G.events.length; i++) {
      const ev = G.events[i];
      if (ev.type === 'roll') {
        G.players.forEach((n) => { const s = scoreOf(n); series[n].push({ o: s, h: s, l: s, c: s }); });
        started = true;
      }
      applyEvent(ev, i, 'silent');
      if (started) {
        G.players.forEach((n) => {
          const c = series[n][series[n].length - 1], s = scoreOf(n);
          c.c = s; if (s > c.h) c.h = s; if (s < c.l) c.l = s;
        });
      }
    }
  } finally { G.st = saved; G.mode = savedMode; }
  G.series = series; G.seriesLen = G.events.length;
}
function rollsDone() { let k = 0; for (const i of G.rollIdx) { if (i < G.idx) k++; else break; } return k; }
// candles up to the playback position: finished rolls as recorded, the roll in progress up to now
function visibleCandles(n) {
  if (!G.series || !G.series[n]) return [];
  const done = rollsDone();
  const out = G.series[n].slice(0, Math.max(0, done - 1));
  const cur = G.series[n][done - 1];
  if (cur) {
    const now = scoreOf(n);
    out.push(G.idx >= (G.rollIdx[done] ?? G.events.length) ? cur : { o: cur.o, c: now, h: Math.max(cur.o, now), l: Math.min(cur.o, now) });
  }
  return out;
}
function renderGameChart(force) {
  if ($('#tabChart').hidden || $('#table').hidden) return;
  const rows = G.players.map((n) => ({ name: n, short: letterOf(n), tok: tokIdx(n), color: 'var(--ink)', items: visibleCandles(n) }));
  const key = `${rollsDone()}|${rows.map((r) => { const l = r.items[r.items.length - 1]; return l ? `${l.c}/${l.h}/${l.l}` : ''; }).join(',')}|${LANG}`;
  if (!force && key === G.chartKey) return;
  G.chartKey = key;
  multiCandles($('#gameChart'), {
    rows, slots: Math.max(G.rollIdx.length, G.totalTurns || 0, 10), start: 1500, rowH: Math.max(40, Math.min(64, Math.floor(260 / Math.max(1, rows.length)))),
    current: rollsDone() - 1, tipTitle: (k) => t('rollN', { n: k + 1 }),
    onPick: (k) => { pause(true); seekRoll(Math.min(k + 1, G.rollIdx.length)); },
  });
}
function setSideTab(tab) {
  document.querySelectorAll('.side-tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
  $('#tabChart').hidden = tab !== 'chart'; $('#tabLog').hidden = tab !== 'log';
  localStorage.setItem('dealtable.tab', tab);
  if (tab === 'chart') renderGameChart(true); else scrollLog();
}

/* ------------------------------------------------------------------ playback */
function afterApply(instant) {
  if (G.seriesLen !== G.events.length) computeSeries();
  renderOwners(); positionPawns(instant); renderPlayers(); updateHead(); updateScrub(); renderThinking(); updateMeta();
  renderGameChart();
  scrollFeed(); scrollLog();
}
function updateHead() {
  const st = G.st;
  const rc = $('#rollCount'); rc.innerHTML = '';
  if (!st.turn) { rc.textContent = t('beforeStart'); return; }
  rc.textContent = G.totalTurns ? t('rollOf', { n: st.turn, total: G.totalTurns }) : t('rollN', { n: st.turn });
  if (st.current) rc.appendChild(h('small', null, st.current));
}
function updateScrub() {
  const s = $('#scrub');
  const done = G.rollIdx.filter((i) => i < G.idx).length;
  s.max = String(G.rollIdx.length); s.value = String(done);
  $('#scrubLabel').textContent = `${done} / ${G.totalTurns || G.rollIdx.length}`;
}
function updatePlayBtn() { $('#playBtn').textContent = G.playing ? '⏸' : '▶'; }
function play() {
  if (G.idx >= G.events.length && !(G.live && G.live.running)) seekTo(0);
  G.playing = true; G.userPaused = false; updatePlayBtn(); $('#overlay').hidden = true; tick();
}
function pause(byUser) { G.playing = false; if (byUser) G.userPaused = true; clearTimeout(G.timer); updatePlayBtn(); }
function tick() {
  clearTimeout(G.timer);
  if (!G.playing) return;
  if (G.idx >= G.events.length) {
    if (G.live && G.live.running) { renderThinking(); renderPlayers(); G.timer = setTimeout(tick, 300); return; }
    G.playing = false; updatePlayBtn(); return;
  }
  const i = G.idx++;
  const d = applyEvent(G.events[i], i, 'anim');
  afterApply();
  G.timer = setTimeout(tick, d ? Math.max(30, d / G.speed) : 0);
}
function stepOnce() {
  pause(true);
  // step to the next event that shows something
  while (G.idx < G.events.length) {
    const i = G.idx++;
    const d = applyEvent(G.events[i], i, 'anim');
    if (d) break;
  }
  afterApply();
}
function resetTable() {
  clearMoves();
  G.st = freshState();
  $('#feed').innerHTML = ''; $('#log').innerHTML = '';
  $('#banner').hidden = true; $('#overlay').hidden = true;
  renderDice(null, null, false);
  if (G.note) { const n = h('div', 'note-banner', `⚠ ${G.note}`); $('#feed').appendChild(n); }
}
function seekTo(target) {
  const wasPlaying = G.playing; pause();
  resetTable();
  const quietUntil = Math.max(0, target - 160);
  for (let i = 0; i < target && i < G.events.length; i++) applyEvent(G.events[i], i, i < quietUntil ? 'silent' : 'bulk');
  G.idx = Math.min(target, G.events.length);
  afterApply(true);
  if (wasPlaying) play();
}
function seekRoll(k) {
  const target = k < G.rollIdx.length ? G.rollIdx[k] : G.events.length;
  seekTo(k === 0 ? (G.rollIdx[0] !== undefined ? G.rollIdx[0] : G.events.length) : target);
}
function addEvents(list) {
  for (const ev of list) {
    if (ev.type === 'roll') G.rollIdx.push(G.events.length);
    if (ev.type === 'info' && ev.turns) G.totalTurns = ev.turns;
    G.events.push(ev);
  }
}
function showOver() {
  if (!G.st.over) return;
  const st = G.st;
  $('#overTitle').textContent = st.winner ? t('winner', { p: st.winner })
    : (st.reason === 'stopped_early' ? t('stoppedEarly') : t('draw'));
  const table = $('#finalTable'); table.innerHTML = '';
  const head = h('tr');
  ['colRank', 'colPlayer', 'colScore', 'colCash', 'colProps', 'colBonus'].forEach((k) => head.appendChild(h('th', null, t(k))));
  table.appendChild(head);
  const r = ranks();
  [...G.players].sort((a, b) => scoreOf(b) - scoreOf(a)).forEach((n) => {
    const tr = h('tr', n === st.winner ? 'win' : '');
    const pc = h('td'); pc.append(avatarInline(n), document.createTextNode(` ${n}`));
    tr.append(h('td', null, String(r[n])), pc, h('td', null, String(scoreOf(n))), h('td', null, money(G.st.pl[n].cash)),
      h('td', null, money(propValue(n))), h('td', null, `+${bonusOf(n)}`));
    table.appendChild(tr);
  });
  $('#overlay').hidden = false;
}
function avatarInline(n) { const a = h('span', 'chip-score'); a.appendChild(tok(h('i'), n)); return a; }

/* ------------------------------------------------------------------ entering a game */
function setupTable(boardName, players) {
  G.board = G.boards[boardName] || G.boards.city20;
  G.players = players;
  G.events = []; G.rollIdx = []; G.idx = 0; G.totalTurns = null; G.tokens = 0; G.note = null;
  G.series = null; G.seriesLen = -1; G.chartKey = null;
  G.st = freshState();
  showView('table');
  buildBoard(); resetTable(); afterApply();
}
async function openReplay(id) {
  stopLivePolling();
  let data;
  try { data = await api(`/api/game?id=${encodeURIComponent(id)}`); } catch (e) { toast(t('error', { msg: e.message })); showLobby(); return; }
  G.live = null;
  G.meta = { kind: 'replay', ...data.meta, settings: data.settings };
  setupTable(data.meta.board, data.meta.players);
  G.note = data.rebuilt || null;
  G.totalTurns = data.settings && data.settings.turns ? data.settings.turns : null;
  addEvents(data.timeline || []);
  if (G.note) resetTable();
  G.tokens = data.meta.tokens || 0;
  $('#liveDot').hidden = true; $('#stopLive').hidden = true;
  afterApply(true);
  if (G.startAt) { seekRoll(Math.min(G.startAt, G.rollIdx.length)); G.startAt = null; }
  play();
}
async function openLive(id, params) {
  stopLivePolling();
  let first;
  try { first = await api(`/api/live?id=${encodeURIComponent(id)}&since=0`); } catch (e) { toast(t('error', { msg: e.message })); showLobby(); return; }
  const p = first.params || params || {};
  const names = Array.from({ length: p.players || 4 }, (_, i) => `Agent ${String.fromCharCode(65 + i)}`);
  G.meta = { kind: 'live', id, ...p };
  setupTable(p.board || 'city20', names);
  G.totalTurns = p.turns || null;
  G.live = { id, next: first.next, running: first.running };
  addEvents(first.events);
  const info = first.events.find((e) => e.type === 'info');
  if (info) Object.assign(G.meta, { model: info.model, seed: info.seed });
  $('#liveDot').hidden = false; $('#stopLive').hidden = !(first.running && ME);
  updateLiveDot();
  play();
  G.live.timer = setTimeout(pollLive, 700);
}
async function pollLive() {
  const live = G.live; if (!live) return;
  try {
    const r = await api(`/api/live?id=${encodeURIComponent(live.id)}&since=${live.next}`);
    if (G.live !== live) return;
    addEvents(r.events); live.next = r.next; live.running = r.running;
    const info = r.events.find((e) => e.type === 'info');
    if (info) Object.assign(G.meta, { model: info.model, seed: info.seed });
    updateLiveDot(); updateScrub();
    if (r.events.length && !G.playing && !G.userPaused) play();
    if (!r.events.length && G.idx >= G.events.length) { renderThinking(); renderPlayers(); }
  } catch (e) { /* the server may be restarting; keep trying */ }
  if (G.live === live && (live.running || G.idx < G.events.length)) live.timer = setTimeout(pollLive, 700);
  else if (G.live === live) { updateLiveDot(); }
}
function stopLivePolling() { if (G.live && G.live.timer) clearTimeout(G.live.timer); }
function updateLiveDot() {
  const d = $('#liveDot');
  if (!G.live) { d.hidden = true; return; }
  d.hidden = false; d.classList.toggle('done', !G.live.running);
  d.textContent = G.live.running ? t('liveLabel') : t('liveDone');
  $('#stopLive').hidden = !(G.live.running && ME);
}
function updateMeta() {
  const m = G.meta; const box = $('#gameMeta'); box.innerHTML = '';
  if (!m || $('#table').hidden) return;
  const parts = [];
  if (m.kind === 'live') parts.push(`<b>${t('live')}</b>`);
  else parts.push(`<b>${esc(m.source)}</b> · ${esc(m.label)}`);
  parts.push(esc(G.board.layout));
  const model = m.model || (m.settings && m.settings.model);
  const isBots = m.kind === 'live' ? m.mode !== 'llm' : (!m.model);
  parts.push(isBots ? t('bots') : esc(t('modelM', { m: model })));
  const seed = m.seed !== undefined && m.seed !== null ? m.seed : (m.settings && m.settings.seed);
  if (seed !== undefined && seed !== null) parts.push(t('seedS', { s: seed }));
  if (G.tokens) parts.push(t('tokensN', { n: fmtTokens(G.tokens) }));
  box.innerHTML = parts.join(' · ');
}
function esc(s) { return String(s === undefined || s === null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

/* ------------------------------------------------------------------ lobby */
// one of the three pages: 'lobby' (overview), 'runView' (RSI market), 'table' (a game)
function showView(name) {
  if (name !== 'table') { pause(); stopLivePolling(); clearMoves(); G.live = null; G.meta = null; $('#overlay').hidden = true; $('#gameMeta').innerHTML = ''; }
  ['lobby', 'runView', 'table', 'adminView'].forEach((v) => { $(`#${v}`).hidden = v !== name; });
  document.body.dataset.view = name;
  document.querySelectorAll('.nav a').forEach((a) => a.classList.toggle('on',
    (a.dataset.nav === 'home' && name === 'lobby' && location.hash !== '#games') || (a.dataset.nav === 'market' && name === 'runView')
    || (a.dataset.nav === 'games' && (name === 'table' || location.hash === '#games'))
    || (a.dataset.nav === 'admin' && name === 'adminView')));
  hideTip();
}
function showLobby(scrollTo) {
  showView('lobby');
  loadGames(); checkLive(); loadRuns();
  if (scrollTo) requestAnimationFrame(() => { const e = document.getElementById(scrollTo); if (e) e.scrollIntoView({ behavior: 'smooth', block: 'start' }); });
  else window.scrollTo(0, 0);
}
let GAMES = [];
async function loadGames() {
  try { GAMES = (await api('/api/games')).games; } catch (e) { GAMES = []; }
  renderGames();
  const latest = GAMES.find((g) => g.has_timeline) || GAMES[0];
  $('#ctaGame').hidden = !latest;
  if (latest) $('#ctaGame').href = `#replay=${encodeURIComponent(latest.id)}`;
}
function renderGames() {
  const box = $('#gameList'); box.innerHTML = '';
  if (!GAMES.length) { box.appendChild(h('div', 'empty', t('noGames'))); return; }
  const groups = {};
  GAMES.forEach((g) => { (groups[g.source] = groups[g.source] || []).push(g); });
  const order = Object.keys(groups).sort((a, b) => Math.max(...groups[b].map((g) => g.mtime)) - Math.max(...groups[a].map((g) => g.mtime)));
  order.forEach((src, k) => {
    const list = groups[src];
    if (src !== 'logs') list.sort((a, b) => a.label.localeCompare(b.label));
    const det = h('details', 'group'); if (k < 2) det.open = true;
    const sum = h('summary');
    sum.append(h('span', 'group-name', src), h('span', 'group-sub', `${t('games', { n: list.length })} · ${list[0].board}`));
    det.appendChild(sum);
    list.forEach((g) => det.appendChild(gameRow(g)));
    box.appendChild(det);
  });
}
function gameRow(g) {
  const row = h('div', 'game-row');
  const a = h('div');
  a.appendChild(h('div', null, g.label));
  a.appendChild(h('div', 'muted', new Date(g.mtime * 1000).toLocaleString(LANG === 'zh' ? 'zh-CN' : 'en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })));
  const b = h('div', 'muted');
  b.appendChild(document.createTextNode(`${g.board} · ${g.players.length}P · ${g.turns ?? '?'} ${t('rollsWord')}`));
  b.appendChild(h('div', null, g.model ? g.model : t('bots')));
  const c = h('div', 'scores');
  Object.entries(g.scores || {}).forEach(([n, s]) => {
    const chip = h('span', `chip-score${n === g.winner ? ' win' : ''}`);
    const dot = tok(h('i'), n);
    chip.append(dot, document.createTextNode(`${letterOf(n)} ${s}`));
    c.appendChild(chip);
  });
  if (!g.has_timeline) { const r = h('span', 'muted', `· ${t('rebuilt')}`); r.title = t('rebuiltTip'); c.appendChild(r); }
  const btn = h('a', 'ghost small', `${t('watch')} ▸`);
  btn.href = `#replay=${encodeURIComponent(g.id)}`;
  row.append(a, b, c, btn);
  return row;
}
async function checkLive() {
  const banner = $('#liveBanner');
  try {
    const r = await api('/api/live/current');
    if (r.id) {
      banner.innerHTML = ''; banner.appendChild(document.createTextNode(t('liveRunning')));
      const btn = h('button', 'ghost small', t('watch'));
      btn.onclick = () => { location.hash = `live=${encodeURIComponent(r.id)}`; };
      banner.appendChild(btn); banner.hidden = false;
    } else banner.hidden = true;
  } catch (e) { banner.hidden = true; }
}
async function loadModels() {
  const sel = $('#fModel'); sel.innerHTML = '';
  const prob = $('#modelProblem');
  try {
    const r = await api('/api/models');
    r.models.forEach((m) => { const o = h('option', null, m); o.value = m; sel.appendChild(o); });
    const pref = r.models.find((m) => m.startsWith('deepseek-v4.1-flash'));
    if (pref) sel.value = pref;
    prob.hidden = !r.problem; prob.textContent = r.problem || '';
  } catch (e) { prob.hidden = false; prob.textContent = e.message; }
}
function formValues() {
  const f = $('#newForm');
  const mode = f.querySelector('input[name=mode]:checked').value;
  return {
    mode, model: $('#fModel').value, players: +$('#fPlayers').value, turns: +$('#fTurns').value,
    board: $('#fBoard').value, deal: $('#fDeal').value === '' ? null : +$('#fDeal').value,
    seed: $('#fSeed').value === '' ? null : +$('#fSeed').value, hide_horizon: !$('#fHorizon').checked,
  };
}
function updateCost() {
  const v = formValues();
  $('.new-game').classList.toggle('bots', v.mode !== 'llm');
  if (v.mode !== 'llm') { $('#cost').textContent = t('costBots'); return; }
  const tokens = Math.round(v.turns * 7500 * Math.max(0.5, v.players / 4));
  const mins = Math.max(1, Math.round(v.turns * 0.09 * Math.max(0.5, v.players / 4)));
  $('#cost').innerHTML = t('costAI', { tokens: fmtTokens(tokens), mins });
}
async function startGame(ev) {
  ev.preventDefault();
  const err = $('#formError'); err.hidden = true;
  const v = formValues();
  try {
    const r = await api('/api/live', v);
    location.hash = `live=${encodeURIComponent(r.id)}`;
  } catch (e) {
    if (e.status === 409 && e.data && e.data.id) { toast(t('busy')); location.hash = `live=${encodeURIComponent(e.data.id)}`; return; }
    if (e.status === 401) return;  // api() already asked to sign in
    err.textContent = t('startFailed', { msg: e.message }); err.hidden = false;
  }
}

/* ------------------------------------------------------------------ routing & wiring */
function route() {
  const hash = location.hash;
  if (hash === '#admin') { if (STATIC) location.hash = ''; else openAdmin(); return; }
  if (STATIC && /^#live=/.test(hash)) { location.hash = '#games'; return; }
  const run = /^#run=([^&]+)(.*)$/.exec(hash);
  if (run) {
    const opts = Object.fromEntries(new URLSearchParams(run[2].replace(/^&/, '')));
    openRun(decodeURIComponent(run[1]), opts);
    return;
  }
  const m = /^#(replay|live)=([^&]+)(.*)$/.exec(hash);
  if (!m) { showLobby(hash === '#games' ? 'gamesSec' : hash === '#runs' ? 'runsSec' : null); return; }
  const id = decodeURIComponent(m[2]);
  const opts = Object.fromEntries(new URLSearchParams(m[3].replace(/^&/, '')));
  if (opts.speed && $(`#speed option[value="${opts.speed}"]`)) { $('#speed').value = opts.speed; G.speed = +opts.speed; }
  G.startAt = opts.at !== undefined ? Math.max(0, +opts.at || 0) : null;
  if (m[1] === 'replay') openReplay(id); else openLive(id);
}
function setLang(lang) {
  if (lang === LANG || !LANGS.includes(lang)) return;
  LANG = lang; localStorage.setItem('dealtable.lang', LANG); applyI18n(); updateCost(); renderMe();
  if ($('#loginDlg').open) openLogin();
  if (!$('#table').hidden) { buildBoard(); seekTo(G.idx); renderGameChart(true); }
  else if (!$('#runView').hidden && R.data) renderRun();
  else if (!$('#adminView').hidden) renderAdmin();
  else { renderGames(); renderRunCards(); renderHero(); checkLive(); }
}
async function init() {
  document.body.classList.toggle('static', STATIC);
  applyI18n();
  G.boards = await api('/api/boards');
  document.querySelectorAll('#langSeg button').forEach((b) => { b.onclick = () => setLang(b.dataset.lang); });
  setColor(localStorage.getItem('dealtable.color') !== 'off');
  $('#colorToggle').onclick = () => setColor(document.documentElement.dataset.color !== 'on');
  $('#refresh').onclick = loadGames;
  $('#newForm').addEventListener('submit', startGame);
  $('#newForm').addEventListener('input', updateCost);
  $('#fBoard').addEventListener('change', () => { $('#fDeal').value = $('#fBoard').value === 'city20' ? '3' : '0'; updateCost(); });
  $('#playBtn').onclick = () => (G.playing ? pause(true) : play());
  $('#stepBtn').onclick = stepOnce;
  $('#restartBtn').onclick = () => { seekTo(0); play(); };
  $('#speed').onchange = () => { G.speed = +$('#speed').value; };
  $('#scrub').oninput = () => { pause(true); seekRoll(+$('#scrub').value); };
  $('#thoughts').onchange = () => { $('#feed').classList.toggle('hide-thoughts', !$('#thoughts').checked); };
  document.querySelectorAll('.side-tabs button').forEach((b) => { b.onclick = () => setSideTab(b.dataset.tab); });
  setSideTab(localStorage.getItem('dealtable.tab') === 'log' ? 'log' : 'chart');
  $('#stopLive').onclick = async () => {
    if (!G.live || !confirm(t('confirmStop'))) return;
    await api(`/api/live/stop?id=${encodeURIComponent(G.live.id)}`, {}).catch(() => {});
  };
  $('#accountBtn').onclick = openLogin;
  $('#lockSignIn').onclick = openLogin;
  $('#loginForm').addEventListener('submit', submitLogin);
  $('#loginCancel').onclick = () => $('#loginDlg').close();
  document.querySelectorAll('input[name=lmode]').forEach((r) => { r.onchange = openLogin; });
  $('#sDisplayGo').onclick = saveDisplay;
  $('#sPassGo').onclick = savePassword;
  $('#aCodeSave').onclick = () => admin({ action: 'invite', code: $('#aCode').value });
  $('#aCodeOff').onclick = () => admin({ action: 'invite-off' });
  $('#loginDlg').addEventListener('click', (e) => { if (e.target === $('#loginDlg')) $('#loginDlg').close(); });
  $('#overClose').onclick = () => { $('#overlay').hidden = true; };
  $('#overReplay').onclick = () => { $('#overlay').hidden = true; seekTo(0); play(); };
  $('#overLobby').onclick = () => { location.hash = ''; };
  initRunView();
  if (STATIC && DATA_BASE) { pollData(); setInterval(pollData, 60000); }
  window.addEventListener('hashchange', () => {
    // the explorer rewrites its own hash (lineage, version) without reloading the run
    if (/^#run=/.test(location.hash) && !$('#runView').hidden && R.data && location.hash.startsWith(`#run=${encodeURIComponent(R.data.summary.id)}`)) return;
    route();
  });
  window.addEventListener('resize', () => { if (!$('#table').hidden) positionPawns(true); });
  document.addEventListener('keydown', (e) => {
    if ($('#table').hidden || $('#loginDlg').open || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
    if (e.code === 'Space') { e.preventDefault(); G.playing ? pause(true) : play(); }
    if (e.code === 'ArrowRight') { e.preventDefault(); stepOnce(); }
    if (e.code === 'ArrowLeft') {
      e.preventDefault(); pause(true);
      seekRoll(Math.max(0, rollsDone() - 1));
    }
  });
  loadModels(); updateCost(); renderMe(); loadMe();
  route();
}
init();
