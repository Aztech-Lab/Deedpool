'use strict';
/* RSI explorer ("market" view) and the overview's run cards + hero chart.
   Uses helpers from app.js ($, h, api, tok, letterOf, toast), loaded after this file. */

const R = { runs: [], data: null, lineage: null, sel: null, ind: 'bid_x', diff: true, cache: {} };
const vlabel = (v) => `v${String(v).padStart(3, '0')}`;
const IND_KEYS = ['bid_x', 'ask_x', 'lost_score', 'edge', 'deal_rate', 'concession', 'hedge_share'];
const IND_FMT = {
  bid_x: (v) => `${(+v).toFixed(2)}×`, ask_x: (v) => `${(+v).toFixed(2)}×`,
  lost_score: (v) => String(Math.round(v)), edge: (v) => `${v >= 0 ? '+' : ''}${(+v).toFixed(2)}`,
  deal_rate: (v) => `${Math.round(v * 100)}%`, concession: (v) => `${Math.round(v * 100)}%`,
  hedge_share: (v) => `${Math.round(v * 100)}%`,
};
const IND_REF = { bid_x: [1, 'refList'], ask_x: [1, 'refList'], edge: [0, 'refEven'] };

/* candles for one lineage from per-generation stats [{gen, v, mean, high, low}] */
function lineageCandles(stats, tableByGen, changedByV) {
  const out = [];
  stats.forEach((s, i) => {
    const open = i === 0 ? (tableByGen[s.gen] ?? s.mean) : stats[i - 1].mean;
    out.push({ label: vlabel(s.v), v: s.v, gen: s.gen, n: s.n, o: open, c: s.mean,
      h: Math.max(s.high, open, s.mean), l: Math.min(s.low, open, s.mean), hi: s.high, lo: s.low,
      vol: changedByV ? changedByV[s.v] || 0 : 0, avg: tableByGen[s.gen] });
  });
  return out;
}
function tableMeans(summary) { const m = {}; (summary.index || []).forEach((x) => { m[x.gen] = x.mean; }); return m; }
function candleTip(it, name) {
  const d = it.c - it.o;
  const rows = [
    { key: null, value: Math.round(it.c).toLocaleString('en-US'), label: t('tipClose') },
    { key: null, value: Math.round(it.o).toLocaleString('en-US'), label: t('tipOpen') },
    { key: null, value: `${d >= 0 ? '▲ +' : '▼ −'}${Math.abs(Math.round(d))}`, label: t('oChg') },
    { key: null, value: String(it.hi), label: t('tipHigh') },
    { key: null, value: String(it.lo), label: t('tipLow') },
  ];
  if (it.avg != null) rows.push({ key: null, value: Math.round(it.avg).toLocaleString('en-US'), label: t('tipAvg') });
  if (it.vol) rows.push({ key: null, value: String(it.vol), label: t('tipVol') });
  return { title: `${name} · ${it.label} · ${t('games', { n: it.n })}`, rows };
}
function ticker(name) { return `AGT·${letterOf(name)}`; }
function chgNode(now, start) {
  const d = now - start, pct = start ? (d / start) * 100 : 0;
  const s = h('span', `chg ${d >= 0 ? 'up' : 'down'}`, `${d >= 0 ? '▲' : '▼'} ${Math.abs(Math.round(d))} (${d >= 0 ? '+' : '−'}${Math.abs(pct).toFixed(1)}%)`);
  return s;
}

/* ================================================================ overview: runs + hero */
async function loadRuns() {
  try { R.runs = (await api('/api/runs')).runs; } catch (e) { R.runs = []; }
  renderRunCards();
  renderHero();
}
function featuredRun() {
  const real = R.runs.filter((r) => !r.dry_run && r.generations >= 2);
  return real.length ? [...real].sort((a, b) => b.generations * b.turns - a.generations * a.turns || b.mtime - a.mtime)[0] : R.runs[0];
}
function renderRunCards() {
  const box = $('#runCards'); box.innerHTML = '';
  if (!R.runs.length) { box.appendChild(h('div', 'empty', t('noRuns'))); return; }
  for (const run of R.runs) {
    const card = h('a', 'run-card'); card.href = `#run=${encodeURIComponent(run.id)}`;
    const top = h('div', 'run-card-top');
    const title = h('div');
    title.appendChild(h('div', 'run-name', run.label));
    title.appendChild(h('div', 'muted small', `${run.started || ''} · ${run.model || t('bots')}`));
    top.appendChild(title);
    if (run.dry_run) top.appendChild(h('span', 'pill', t('dryRun')));
    top.appendChild(h('span', 'pill', run.board || ''));
    card.appendChild(top);
    card.appendChild(h('div', 'run-meta', t('runMeta', { g: run.generations, n: run.games_per_gen ?? '?', r: run.turns ?? '?' })));
    const grid = h('div', 'mini-grid');
    const tm = tableMeans(run);
    (run.lineages || []).forEach((name) => {
      const stats = (run.per_lineage || {})[name] || [];
      if (!stats.length) return;
      const items = lineageCandles(stats, tm);
      const cell = h('div', 'mini-cell');
      const head = h('div', 'mini-head');
      const dot = tok(h('i', 'dot'), name);
      head.append(dot, h('span', 'tick', ticker(name)), h('b', null, String(Math.round(items[items.length - 1].c))));
      cell.appendChild(head);
      const chart = h('div', 'mini-chart'); cell.appendChild(chart);
      grid.appendChild(cell);
      requestAnimationFrame(() => miniCandles(chart, items, { height: 38, baseline: tm[stats[0].gen] }));
    });
    card.appendChild(grid);
    card.appendChild(h('div', 'run-foot muted small', `${t('games', { n: run.game_count })} · ${t('tokensN', { n: fmtTokens(run.tokens || 0) })}`));
    box.appendChild(card);
  }
}
async function renderHero() {
  const box = $('#heroChart');
  const run = featuredRun();
  box.hidden = !run;
  if (!run) return;
  $('#ctaRun').href = `#run=${encodeURIComponent(run.id)}`;
  document.querySelector('.nav a[data-nav="market"]').href = `#run=${encodeURIComponent(run.id)}`;
  const data = await getRun(run.id).catch(() => null);
  if (!data) return;
  const tm = tableMeans(data.summary);
  const best = [...data.summary.lineages].filter((n) => data.summary.per_lineage[n])
    .sort((a, b) => lastMean(data, b) - lastMean(data, a))[0];
  if (!best) return;
  const items = lineageCandles(data.summary.per_lineage[best], tm, changedMap(data, best));
  const head = $('#heroHead'); head.innerHTML = '';
  const dot = tok(h('i', 'dot'), best);
  const left = h('div', 'hero-tick');
  left.append(dot, h('span', 'tick', ticker(best)), h('span', 'muted', `${best} · ${run.label}`));
  const right = h('div', 'hero-price');
  right.append(h('b', null, String(Math.round(items[items.length - 1].c))), chgNode(items[items.length - 1].c, items[0].o));
  head.append(left, right);
  $('#heroSub2').textContent = t('heroSub2', { n: data.summary.games_per_gen || '?' });
  $('#heroCap').textContent = t('capHero', { run: run.label });
  candleChart($('#heroK'), {
    items, height: 250, lastTag: true, volLabel: (u) => t('volRung', { u }),
    baseline: { values: items.map((it) => it.avg), label: t('tableAvg', { v: Math.round(items[0].avg) }) },
    tip: (i) => candleTip(items[i], best),
    onPick: (i) => { location.hash = `run=${encodeURIComponent(run.id)}&l=${encodeURIComponent(letterOf(best))}&v=${items[i].v}`; },
  });
}
function lastMean(data, name) { const s = data.summary.per_lineage[name]; return s && s.length ? s[s.length - 1].mean : -Infinity; }
function changedMap(data, name) { const m = {}; (data.lineages[name] || []).forEach((x) => { m[x.v] = x.changed; }); return m; }
async function getRun(id) {
  if (!R.cache[id]) R.cache[id] = api(`/api/run?id=${encodeURIComponent(id)}`);
  try { return await R.cache[id]; } catch (e) { delete R.cache[id]; throw e; }
}

/* ================================================================ explorer */
async function openRun(id, opts = {}) {
  showView('runView');
  let data;
  try { data = await getRun(id); } catch (e) { toast(t('runError', { msg: e.message })); location.hash = ''; return; }
  R.data = data;
  const names = data.summary.lineages.filter((n) => data.summary.per_lineage[n]);
  const fromHash = opts.l && names.find((n) => letterOf(n) === opts.l);
  R.lineage = fromHash || (names.includes(R.lineage) ? R.lineage : names[0]);
  const items = currentItems();
  R.sel = opts.v != null && items.some((it) => it.v === +opts.v) ? items.findIndex((it) => it.v === +opts.v) : items.length - 1;
  renderRun();
}
function currentItems() {
  const d = R.data;
  return lineageCandles(d.summary.per_lineage[R.lineage] || [], tableMeans(d.summary), changedMap(d, R.lineage));
}
function renderRun() {
  const d = R.data, s = d.summary;
  $('#runTitle').textContent = s.label;
  const chips = $('#runChips'); chips.innerHTML = '';
  [s.model || t('bots'), s.board, t('runMeta', { g: s.generations, n: s.games_per_gen ?? '?', r: s.turns ?? '?' }),
    d.config.thinking ? `thinking ${d.config.thinking}` : null, t('tokensN', { n: fmtTokens(s.tokens || 0) }), s.started]
    .filter(Boolean).forEach((c) => chips.appendChild(h('span', 'pill', c)));
  if (s.dry_run) chips.appendChild(h('span', 'pill warn', t('dryRun')));
  renderHow(); renderKpis(); renderWatch(); renderK(); renderIndicators(); renderInspector(); renderEval();
}
function renderHow() {
  const box = $('#howRead'); box.innerHTML = '';
  const ul = h('ul');
  ['how1', 'how2', 'how3', 'how4', 'how5', 'how6'].forEach((k) => ul.appendChild(h('li', null,
    t(k, { n: R.data.summary.games_per_gen || '?' }))));
  box.appendChild(ul);
}
// delta: {text, good} -> a signed change, teal when it is an improvement, coral when not
function kpi(label, value, sub, delta) {
  const k = h('div', 'kpi');
  const subEl = h('div', 'kpi-sub', sub);
  const valEl = h('div', 'kpi-value', value);
  if (delta) valEl.appendChild(h('span', `kpi-delta ${delta.good ? 'good' : 'bad'}`, delta.text));
  k.append(h('div', 'kpi-label', label), valEl, subEl);
  return k;
}
function kpiDelta(a, b, fmt, lowerIsBetter) {
  const d = b - a; if (!d) return null;
  return { text: `${d < 0 ? '▼' : '▲'} ${fmt(Math.abs(d))}`, good: lowerIsBetter ? d < 0 : d > 0 };
}
function renderKpis() {
  const d = R.data, s = d.summary, box = $('#runKpis'); box.innerHTML = '';
  const g0 = s.index[0];
  if (g0) box.appendChild(kpi(t('kpiAvg'), Math.round(g0.mean).toLocaleString('en-US'), t('kpiAvgSub')));
  const firstMeans = s.lineages.map((n) => (s.per_lineage[n] || [])[0]).filter(Boolean).map((x) => x.mean);
  if (firstMeans.length > 1) box.appendChild(kpi(t('kpiLuck'), `${Math.round(Math.max(...firstMeans) - Math.min(...firstMeans))}`, t('kpiLuckSub')));
  const all = d.decisions.filter((r) => r.lineage === 'all').sort((a, b) => a.generation - b.generation);
  if (all.length > 1) {
    const a = all[0], b = all[all.length - 1];
    if (a.bid_x != null && b.bid_x != null) box.appendChild(kpi(t('kpiBid'), IND_FMT.bid_x(b.bid_x), t('kpiBidSub', { a: IND_FMT.bid_x(a.bid_x), b: IND_FMT.bid_x(b.bid_x) }), kpiDelta(a.bid_x, b.bid_x, (v) => `${v.toFixed(2)}×`, true)));
    if (a.lost_score != null && b.lost_score != null) box.appendChild(kpi(t('kpiBad'), String(b.lost_score), t('kpiBadSub', { a: a.lost_score, b: b.lost_score }), kpiDelta(a.lost_score, b.lost_score, (v) => String(v), true)));
  }
}
function renderWatch() {
  const d = R.data, s = d.summary, box = $('#watchList'); box.innerHTML = '';
  box.appendChild(h('div', 'watch-head', t('agents')));
  const tm = tableMeans(s);
  s.lineages.filter((n) => s.per_lineage[n]).forEach((name) => {
    const items = lineageCandles(s.per_lineage[name], tm, changedMap(d, name));
    const last = items[items.length - 1];
    const row = h('button', `watch-row${name === R.lineage ? ' on' : ''}`); row.type = 'button';
    const top = h('div', 'watch-top');
    const dot = tok(h('i', 'dot'), name);
    top.append(dot, h('span', 'tick', ticker(name)), h('b', 'price', String(Math.round(last.c))));
    const sub = h('div', 'watch-sub');
    sub.append(h('span', 'muted', name), chgNode(last.c, items[0].o));
    const chart = h('div', 'watch-chart');
    row.append(top, sub, chart);
    row.onclick = () => {
      R.lineage = name;
      const its = currentItems();
      R.sel = Math.min(R.sel ?? its.length - 1, its.length - 1);
      renderWatch(); renderK(); renderIndicators(); renderInspector(); syncHash();
    };
    box.appendChild(row);
    requestAnimationFrame(() => miniCandles(chart, items, { height: 30, baseline: tm[s.per_lineage[name][0].gen] }));
  });
}
function pick(i) {
  R.sel = i;
  renderK(); renderIndicators(); renderInspector(); syncHash();
}
function syncHash() {
  const it = currentItems()[R.sel];
  const hash = `#run=${encodeURIComponent(R.data.summary.id)}&l=${letterOf(R.lineage)}${it ? `&v=${it.v}` : ''}`;
  if (location.hash !== hash) history.replaceState(null, '', hash);
}
function renderK() {
  const items = currentItems(), name = R.lineage;
  const it = items[R.sel] || items[items.length - 1];
  $('#chartTicker').innerHTML = '';
  const dot = tok(h('i', 'dot'), name);
  $('#chartTicker').append(dot, h('span', 'tick', ticker(name)), h('span', null, name));
  $('#chartSub').textContent = t('chartSub', { n: R.data.summary.games_per_gen || '?' });
  const o = $('#ohlc'); o.innerHTML = '';
  if (it) {
    [['oO', it.o], ['oH', it.hi], ['oL', it.lo], ['oC', it.c]].forEach(([k, v]) => {
      const cell = h('span', 'o-cell'); cell.append(h('small', null, t(k)), h('b', null, String(Math.round(v)))); o.appendChild(cell);
    });
    o.appendChild(chgNode(it.c, it.o));
  }
  candleChart($('#kChart'), {
    items, height: 340, selected: R.sel, lastTag: true, volLabel: (u) => t('volRung', { u }),
    baseline: { values: items.map((x) => x.avg), label: items.length ? t('tableAvg', { v: Math.round(items[items.length - 1].avg) }) : '' },
    tip: (i) => candleTip(items[i], name), onPick: pick, aria: `${name} score per playbook version`,
  });
}
function indicatorList() {
  const d = R.data;
  const list = IND_KEYS.filter((k) => d.decisions.some((r) => r.lineage !== 'all' && r[k] != null))
    .map((k) => ({ key: k, label: t(`ind_${k}`), desc: t(`ind_${k}_d`), ai: false }));
  (d.analyst || []).forEach((m) => list.push({ key: `ai:${m.name}`, label: m.name, desc: m.meaning, ai: true, metric: m }));
  return list;
}
function renderIndicators() {
  const d = R.data, list = indicatorList();
  if (!list.find((x) => x.key === R.ind)) R.ind = list.length ? list[0].key : null;
  const tabs = $('#indTabs'); tabs.innerHTML = '';
  let aiShown = false;
  list.forEach((ind) => {
    if (ind.ai && !aiShown) { tabs.appendChild(h('span', 'tab-sep', t('indAI'))); aiShown = true; }
    const b = h('button', `tab${ind.key === R.ind ? ' on' : ''}${ind.ai ? ' ai' : ''}`, ind.label); b.type = 'button';
    b.onclick = () => { R.ind = ind.key; renderIndicators(); };
    tabs.appendChild(b);
  });
  const cur = list.find((x) => x.key === R.ind);
  $('#indDesc').textContent = cur ? (cur.ai ? `${t('indAINote')} ${cur.desc}` : cur.desc) : '';
  if (!cur) { $('#indChart').innerHTML = ''; return; }
  const gens = d.summary.index.map((x) => x.gen);
  const labels = gens.map((g) => vlabel(((d.summary.per_lineage[R.lineage] || []).find((s) => s.gen === g) || { v: g }).v));
  const names = d.summary.lineages.filter((n) => d.summary.per_lineage[n]);
  // ink wash: the lineage in focus is ink, the others step down the gray ladder (told apart by lightness)
  const others = names.filter((n) => n !== R.lineage);
  const shade = (n) => (n === R.lineage ? 'var(--ink)' : INK_LADDER[Math.min(others.indexOf(n), INK_LADDER.length - 1)]);
  const series = names.map((name) => ({
    name, short: letterOf(name), color: shade(name), emph: name === R.lineage,
    values: gens.map((g) => {
      if (cur.ai) { const row = cur.metric.values[String(g)]; return row && row[name] != null ? row[name] : null; }
      const row = d.decisions.find((r) => r.lineage === name && r.generation === g);
      return row ? row[cur.key] : null;
    }),
  }));
  const fmt = IND_FMT[cur.key] || ((v) => (Math.abs(v) < 10 ? (+v).toFixed(2) : String(Math.round(v))));
  const ref = IND_REF[cur.key] ? { value: IND_REF[cur.key][0], label: t(IND_REF[cur.key][1]) } : null;
  const legend = $('#indLegend'); legend.innerHTML = '';
  names.forEach((n) => {
    const k = h('span', `lg${n === R.lineage ? ' on' : ''}`); const line = h('i'); line.style.background = shade(n);
    k.append(line, document.createTextNode(letterOf(n))); legend.appendChild(k);
  });
  lineChart($('#indChart'), {
    labels, series, ref, height: 180, selected: R.sel, yFmt: (v) => fmt(v), tipFmt: fmt, onPick: pick,
    aria: `${cur.label} per version`,
  });
}

/* word-level diff: tokens keep their whitespace so the notes keep their layout */
function wordDiff(a, b) {
  const A = (a || '').split(/(\s+)/).filter((x) => x !== ''), B = (b || '').split(/(\s+)/).filter((x) => x !== '');
  const n = A.length, m = B.length;
  if (n * m > 4e6) return [{ op: 'add', text: b }];
  const L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = []; let i = 0, j = 0;
  const push = (op, text) => { const last = out[out.length - 1]; if (last && last.op === op) last.text += text; else out.push({ op, text }); };
  while (i < n && j < m) {
    if (A[i] === B[j]) { push('eq', A[i]); i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) { push('del', A[i]); i++; } else { push('add', B[j]); j++; }
  }
  while (i < n) push('del', A[i++]);
  while (j < m) push('add', B[j++]);
  return out;
}
function renderInspector() {
  const d = R.data, name = R.lineage, items = currentItems();
  const it = items[R.sel]; if (!it) return;
  const versions = d.lineages[name] || [];
  const ver = versions.find((x) => x.v === it.v);
  const prev = versions.find((x) => x.v === it.v - 1);
  $('#inspTitle').textContent = t('inspTitle', { p: name, v: vlabel(it.v) });
  const steps = $('#verSteps'); steps.innerHTML = '';
  items.forEach((x, i) => {
    const b = h('button', `step${i === R.sel ? ' on' : ''} ${x.c >= x.o ? 'up' : 'down'}`, x.label); b.type = 'button';
    b.onclick = () => pick(i); steps.appendChild(b);
  });
  $('#saidText').textContent = it.v === 0 ? t('rootNote') : (ver && ver.change) || '–';
  const meta = $('#notesMeta'); meta.textContent = ver ? `${t('wordsN', { n: ver.words })}${ver.changed ? ` · ${t('changedN', { n: ver.changed })}` : ''}` : '';
  const box = $('#notesBox'); box.innerHTML = '';
  if (!ver || !ver.notes) { box.appendChild(h('span', 'muted', t('emptyNotes'))); }
  else if (R.diff && prev) {
    wordDiff(prev.notes, ver.notes).forEach((p) => box.appendChild(p.op === 'eq' ? document.createTextNode(p.text) : h(p.op === 'add' ? 'ins' : 'del', null, p.text)));
  } else box.textContent = ver.notes;
  const gl = $('#verGames'); gl.innerHTML = '';
  const games = d.games.filter((g) => g.gen === it.gen);
  if (!games.length) gl.appendChild(h('div', 'muted', t('noGamesGen')));
  games.forEach((g) => gl.appendChild(gameCard(g, name)));
}
function gameCard(g, focus) {
  const row = h('a', 'vg-row'); row.href = `#replay=${encodeURIComponent(g.id)}`;
  const names = Object.keys(g.scores);
  const sorted = [...names].sort((a, b) => g.scores[b] - g.scores[a]);
  const rank = 1 + sorted.filter((n) => g.scores[n] > g.scores[focus]).length;
  const left = h('div', 'vg-left');
  left.appendChild(h('div', 'vg-title', `${t('seedS', { s: g.seed })} · ${t('seatN', { n: (g.order || []).indexOf(focus) + 1 })}`));
  left.appendChild(h('div', 'muted small', `${t('rankOf', { r: rank, n: names.length })} · ${g.deals} ${LANG === 'zh' ? '笔成交' : 'deals'}`));
  const bars = h('div', 'vg-bars');
  const max = Math.max(...names.map((n) => g.scores[n])), min = Math.min(...names.map((n) => g.scores[n]));
  sorted.forEach((n) => {
    const line = h('div', `vg-bar${n === focus ? ' focus' : ''}`);
    const lab = h('span', 'vg-name', letterOf(n));
    const track = h('span', 'vg-track'); const fill = h('i');
    fill.style.width = `${max === min ? 100 : 30 + 70 * ((g.scores[n] - min) / (max - min))}%`; track.appendChild(fill);
    line.append(lab, track, h('b', null, String(g.scores[n])));
    if (n === g.winner) line.appendChild(h('span', 'crown', '★'));
    bars.appendChild(line);
  });
  row.append(left, bars, h('span', 'ghost small watch-btn', `${t('watch')} ▸`));
  return row;
}
function renderEval() {
  const d = R.data, box = $('#evalBox'); box.innerHTML = '';
  box.hidden = !d.eval.length;
  if (!d.eval.length) return;
  const det = h('details', 'eval');
  const sum = h('summary');
  sum.append(h('b', null, t('evalTitle')), h('span', 'muted small', ` ${t('evalSub', { n: d.eval.length })}`));
  det.appendChild(sum);
  const grid = h('div', 'eval-grid');
  d.eval.forEach((g) => {
    const a = h('a', 'eval-cell'); a.href = `#replay=${encodeURIComponent(g.id)}`;
    a.appendChild(h('div', 'small strong', `${g.cond} · ${g.game}`));
    const sc = h('div', 'scores');
    Object.entries(g.scores).forEach(([n, s]) => {
      const chip = h('span', `chip-score${n === g.winner ? ' win' : ''}`); const dot = tok(h('i'), n);
      chip.append(dot, document.createTextNode(`${letterOf(n)} ${s}`)); sc.appendChild(chip);
    });
    a.appendChild(sc); grid.appendChild(a);
  });
  det.appendChild(grid); box.appendChild(det);
}
function initRunView() {
  $('#howBtn').onclick = () => { const b = $('#howRead'); b.hidden = !b.hidden; $('#howBtn').classList.toggle('on', !b.hidden); };
  $('#diffToggle').onchange = () => { R.diff = $('#diffToggle').checked; renderInspector(); };
}
