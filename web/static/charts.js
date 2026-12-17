'use strict';
/* Small SVG chart kit for Deedpool, in a mono editorial style: ink on paper, hairlines,
   countable marks. Candlesticks (K-lines): hollow = up, filled = down, in ink only; the one
   accent color marks the candle in focus. Volume is drawn as rungs (one rung = a fixed number
   of units) so it can be counted. All colors come from CSS variables, so a chart inside a dark
   panel flips automatically. No dependencies. */

const SVGNS = 'http://www.w3.org/2000/svg';
// the skill's gray ladder below ink, for series told apart by lightness (darkest first)
const INK_LADDER = ['var(--l2)', 'var(--l3)', 'var(--l4)', 'var(--l5)'];
function svgEl(tag, attrs, parent) {
  const e = document.createElementNS(SVGNS, tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function svgText(parent, x, y, text, cls, anchor) {
  const e = svgEl('text', { x, y, class: cls || 'ax', 'text-anchor': anchor || 'start' }, parent);
  e.textContent = text;
  return e;
}
function niceStep(range, count) {
  const raw = range / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const f = raw / mag;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
}
function niceDomain(min, max, count) {
  if (!isFinite(min) || !isFinite(max)) { min = 0; max = 1; }
  if (min === max) { min -= 1; max += 1; }
  const step = niceStep(max - min, count);
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(10));
  return { lo, hi, ticks, step };
}
function fmtAxis(v, step) {
  if (Math.abs(v) >= 10000) return `${+(v / 1000).toFixed(1)}K`;
  const digits = step < 0.01 ? 3 : step < 0.1 ? 2 : step < 1 ? 1 : 0;
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
const isUp = (it) => it.c >= it.o;
function refLegend(svg, xRight, y, label) {
  const tx = svgText(svg, xRight, y, label, 'ref-label', 'end');
  const w = tx.getComputedTextLength ? tx.getComputedTextLength() : label.length * 6;
  svgEl('line', { x1: xRight - w - 26, x2: xRight - w - 6, y1: y - 4, y2: y - 4, class: 'ref-line' }, svg);
}

/* one shared tooltip */
function vizTip() {
  let tip = document.getElementById('vizTip');
  if (!tip) { tip = document.createElement('div'); tip.id = 'vizTip'; tip.className = 'viz-tip'; tip.hidden = true; document.body.appendChild(tip); }
  return tip;
}
/* rows: [{key: color|null, cls, value, label}] */
function showTip(evt, title, rows) {
  const tip = vizTip();
  tip.innerHTML = '';
  const head = document.createElement('div'); head.className = 'tip-title'; head.textContent = title; tip.appendChild(head);
  for (const r of rows) {
    const row = document.createElement('div'); row.className = 'tip-row';
    const key = document.createElement('i'); key.className = `tip-key ${r.cls || ''}`;
    if (r.key) key.style.background = r.key; else key.style.visibility = 'hidden';
    const val = document.createElement('b'); val.textContent = r.value;
    const lab = document.createElement('span'); lab.textContent = r.label;
    row.append(key, val, lab); tip.appendChild(row);
  }
  tip.hidden = false;
  const pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + w > innerWidth - 8) x = evt.clientX - w - pad;
  if (y + h > innerHeight - 8) y = evt.clientY - h - pad;
  tip.style.left = `${Math.max(8, x)}px`; tip.style.top = `${Math.max(8, y)}px`;
}
function hideTip() { vizTip().hidden = true; }

/* re-render on resize */
function watchSize(el, draw) {
  if (el._ro) el._ro.disconnect();
  let last = el.clientWidth;
  el._ro = new ResizeObserver(() => { if (Math.abs(el.clientWidth - last) > 2) { last = el.clientWidth; draw(); } });
  el._ro.observe(el);
}

function drawCandle(g, cx, it, bodyW, y, extra) {
  const up = isUp(it);
  const cls = up ? 'k-up' : 'k-down';
  svgEl('line', { x1: cx, x2: cx, y1: y(it.h), y2: y(it.l), class: `wick ${cls}${extra ? ` ${extra}` : ''}` }, g);
  const top = y(Math.max(it.o, it.c)), bot = y(Math.min(it.o, it.c));
  const hgt = Math.max(1.5, bot - top);
  svgEl('rect', { x: cx - bodyW / 2, y: hgt === 1.5 ? (top + bot) / 2 - 0.75 : top, width: bodyW, height: hgt,
    rx: Math.min(2, bodyW / 4), class: `body ${cls}${extra ? ` ${extra}` : ''}` }, g);
}

/* ---------------------------------------------------------------- K-line with volume */
/* opts: items [{label, sub, o,h,l,c, vol}], baseline {values[], label}, volLabel, height,
   selected, onPick(i), tip(i) -> {title, rows}, lastTag (bool) */
function candleChart(el, opts) {
  const draw = () => {
    el.innerHTML = '';
    const items = opts.items || [];
    const W = Math.max(280, el.clientWidth), H = opts.height || 320;
    const hasVol = items.some((it) => it.vol);
    const P = { l: 54, r: opts.lastTag ? 58 : 16, t: opts.baseline && opts.baseline.label ? 28 : 16, b: 28 };
    const volH = hasVol ? Math.round(H * 0.17) : 0, gap = hasVol ? 18 : 0;
    const priceH = H - P.t - P.b - volH - gap;
    const svg = svgEl('svg', { width: W, height: H, class: 'viz', role: 'img', 'aria-label': opts.aria || 'candlestick chart' }, el);
    if (!items.length) return;
    const base = opts.baseline && opts.baseline.values ? opts.baseline.values : null;
    let lo = Math.min(...items.map((it) => it.l)), hi = Math.max(...items.map((it) => it.h));
    if (base) { lo = Math.min(lo, ...base.filter((v) => v != null)); hi = Math.max(hi, ...base.filter((v) => v != null)); }
    const pad = (hi - lo) * 0.06 || 10;
    const dom = niceDomain(lo - pad, hi + pad, 5);
    const y = (v) => P.t + priceH - ((v - dom.lo) / (dom.hi - dom.lo)) * priceH;
    const plotW = W - P.l - P.r, band = plotW / items.length;
    const cx = (i) => P.l + band * (i + 0.5);
    const bodyW = Math.max(5, Math.min(24, band * 0.42));
    // grid + y ticks
    const grid = svgEl('g', { class: 'grid' }, svg);
    dom.ticks.forEach((v) => {
      svgEl('line', { x1: P.l, x2: W - P.r, y1: y(v), y2: y(v) }, grid);
      svgText(svg, P.l - 8, y(v) + 4, fmtAxis(v, dom.step), 'ax', 'end');
    });
    // selection band
    if (opts.selected != null && items[opts.selected]) {
      svgEl('rect', { x: cx(opts.selected) - band / 2 + 1, y: P.t, width: band - 2, height: H - P.t - P.b + 6, class: 'sel-band', rx: 6 }, svg);
    }
    // baseline (reference): dashed, named at its end
    if (base) {
      const pts = base.map((v, i) => (v == null ? null : `${cx(i)},${y(v)}`)).filter(Boolean);
      if (items.length === 1) pts.push(`${W - P.r},${y(base[0])}`), pts.unshift(`${P.l},${y(base[0])}`);
      svgEl('polyline', { points: pts.join(' '), class: 'ref-line' }, svg);
      const lastV = base[base.length - 1];
      if (lastV != null && opts.baseline.label) refLegend(svg, W - P.r, 12, opts.baseline.label);
    }
    // candles
    const g = svgEl('g', {}, svg);
    items.forEach((it, i) => drawCandle(g, cx(i), it, bodyW, y, i === opts.selected ? 'sel' : ''));
    if (opts.selected != null && items[opts.selected]) {
      const it = items[opts.selected];
      svgText(svg, cx(opts.selected), y(it.h) - 8, Math.round(it.c).toLocaleString('en-US'), 'val-label', 'middle');
    }
    // last close tag on the right axis
    if (opts.lastTag) {
      const last = items[items.length - 1];
      const ty = y(last.c);
      svgEl('line', { x1: P.l, x2: W - P.r, y1: ty, y2: ty, class: 'last-line' }, svg);
      svgEl('rect', { x: W - P.r + 4, y: ty - 10, width: P.r - 8, height: 20, rx: 10, class: `last-tag ${isUp(last) ? 'k-up' : 'k-down'}` }, svg);
      svgText(svg, W - P.r / 2, ty + 4, Math.round(last.c).toLocaleString('en-US'), 'last-tag-text', 'middle');
    }
    // volume pane: rungs, one rung = `unit` (a round number), so the bars can be counted
    if (hasVol) {
      const vTop = P.t + priceH + gap, maxV = Math.max(...items.map((it) => it.vol || 0)) || 1;
      const unit = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000].find((u) => maxV / u <= 14) || Math.ceil(maxV / 14);
      const maxR = Math.ceil(maxV / unit), pitch = Math.min(5, volH / Math.max(1, maxR));
      svgEl('line', { x1: P.l, x2: W - P.r, y1: vTop + volH, y2: vTop + volH, class: 'axis' }, svg);
      items.forEach((it, i) => {
        const rungs = Math.round((it.vol || 0) / unit);
        for (let r = 0; r < rungs; r++) {
          const ry = vTop + volH - 2 - r * pitch;
          svgEl('line', { x1: cx(i) - bodyW / 2, x2: cx(i) + bodyW / 2, y1: ry, y2: ry, class: `rung ${isUp(it) ? 'k-up' : 'k-down'}${(r + 1) % 5 === 0 ? ' fifth' : ''}${i === opts.selected ? ' sel' : ''}` }, svg);
        }
        if (rungs) svgText(svg, cx(i) + bodyW / 2 + 5, vTop + volH - 2 - (rungs - 1) * pitch + 3, String(it.vol), 'ax small');
      });
      if (opts.volLabel) svgText(svg, P.l, vTop - 6, typeof opts.volLabel === 'function' ? opts.volLabel(unit) : opts.volLabel, 'cap-text');
    }
    // x labels
    items.forEach((it, i) => {
      if (items.length > 16 && i % Math.ceil(items.length / 12)) return;
      svgText(svg, cx(i), H - 8, it.label, `ax${i === opts.selected ? ' strong' : ''}`, 'middle');
    });
    // hover layer
    const cross = svgEl('line', { x1: 0, x2: 0, y1: P.t, y2: H - P.b, class: 'crosshair', visibility: 'hidden' }, svg);
    const hit = svgEl('rect', { x: P.l, y: 0, width: plotW, height: H, class: 'hit' }, svg);
    const at = (evt) => {
      const r = svg.getBoundingClientRect();
      return Math.max(0, Math.min(items.length - 1, Math.floor((evt.clientX - r.left - P.l) / band)));
    };
    hit.addEventListener('pointermove', (evt) => {
      const i = at(evt);
      cross.setAttribute('x1', cx(i)); cross.setAttribute('x2', cx(i)); cross.setAttribute('visibility', 'visible');
      const t = opts.tip ? opts.tip(i) : { title: items[i].label, rows: [] };
      showTip(evt, t.title, t.rows);
    });
    hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(); });
    if (opts.onPick) {
      hit.style.cursor = 'pointer';
      hit.addEventListener('click', (evt) => opts.onPick(at(evt)));
    }
  };
  draw();
  watchSize(el, draw);
  if (opts.onPick && !el._keys) {
    el._keys = true; el.tabIndex = 0;
    el.addEventListener('keydown', (e) => {
      const cur = el._opts.selected ?? -1;
      if (e.key === 'ArrowRight') { e.preventDefault(); el._opts.onPick(Math.min(el._opts.items.length - 1, cur + 1)); }
      if (e.key === 'ArrowLeft') { e.preventDefault(); el._opts.onPick(Math.max(0, cur - 1)); }
    });
  }
  el._opts = opts;
}

/* ---------------------------------------------------------------- indicator lines */
/* opts: labels[], series [{name, color, values[], emph}], ref {value, label}, yFmt(v), height,
   selected, onPick(i) */
function lineChart(el, opts) {
  const draw = () => {
    el.innerHTML = '';
    const W = Math.max(260, el.clientWidth), H = opts.height || 170;
    const P = { l: 54, r: 28, t: opts.ref && opts.ref.label ? 24 : 14, b: 26 };
    const svg = svgEl('svg', { width: W, height: H, class: 'viz', role: 'img', 'aria-label': opts.aria || 'line chart' }, el);
    const n = opts.labels.length;
    const vals = opts.series.flatMap((s) => s.values).filter((v) => v != null && isFinite(v));
    if (!vals.length) { svgText(svg, W / 2, H / 2, opts.empty || '-', 'ax', 'middle'); return; }
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (opts.ref) { lo = Math.min(lo, opts.ref.value); hi = Math.max(hi, opts.ref.value); }
    const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.1 || 1;
    const dom = niceDomain(lo - pad, hi + pad, 4);
    const plotW = W - P.l - P.r, ph = H - P.t - P.b;
    const x = (i) => P.l + (n === 1 ? plotW / 2 : (i / (n - 1)) * plotW);
    const y = (v) => P.t + ph - ((v - dom.lo) / (dom.hi - dom.lo)) * ph;
    const grid = svgEl('g', { class: 'grid' }, svg);
    dom.ticks.forEach((v) => {
      svgEl('line', { x1: P.l, x2: W - P.r, y1: y(v), y2: y(v) }, grid);
      svgText(svg, P.l - 8, y(v) + 4, opts.yFmt ? opts.yFmt(v, dom.step) : fmtAxis(v, dom.step), 'ax', 'end');
    });
    if (opts.selected != null) svgEl('line', { x1: x(opts.selected), x2: x(opts.selected), y1: P.t, y2: H - P.b, class: 'sel-line' }, svg);
    if (opts.ref) {
      svgEl('line', { x1: P.l, x2: W - P.r, y1: y(opts.ref.value), y2: y(opts.ref.value), class: 'ref-line' }, svg);
      if (opts.ref.label) refLegend(svg, W - P.r, 11, opts.ref.label);
    }
    const order = [...opts.series].sort((a, b) => (a.emph ? 1 : 0) - (b.emph ? 1 : 0));
    for (const s of order) {
      const segs = []; let cur = [];
      s.values.forEach((v, i) => { if (v == null || !isFinite(v)) { if (cur.length) segs.push(cur); cur = []; } else cur.push([x(i), y(v)]); });
      if (cur.length) segs.push(cur);
      for (const seg of segs) {
        svgEl('polyline', { points: seg.map((p) => p.join(',')).join(' '), class: `ln${s.emph ? ' emph' : ''}`,
          style: `stroke:${s.color}` }, svg);
      }
      if (s.emph) s.values.forEach((v, i) => { if (v != null && isFinite(v)) svgEl('circle', { cx: x(i), cy: y(v), r: i === opts.selected ? 4.5 : 3, class: `dot${i === opts.selected ? ' sel' : ''}` }, svg); });
    }
    // name every line at its last point (letters), the emphasized one in ink
    const ends = order.map((s) => {
      let k = s.values.length - 1; while (k >= 0 && (s.values[k] == null || !isFinite(s.values[k]))) k--;
      return k < 0 ? null : { s, x: x(k), y: y(s.values[k]) };
    }).filter(Boolean).sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 11) ends[i].y = ends[i - 1].y + 11;
    ends.forEach((e) => svgText(svg, e.x + 7, e.y + 4, e.s.short || e.s.name, `end-label${e.s.emph ? ' strong' : ''}`));
    opts.labels.forEach((lab, i) => {
      if (n > 14 && i % Math.ceil(n / 10)) return;
      svgText(svg, x(i), H - 8, lab, `ax${i === opts.selected ? ' strong' : ''}`, 'middle');
    });
    const cross = svgEl('line', { x1: 0, x2: 0, y1: P.t, y2: H - P.b, class: 'crosshair', visibility: 'hidden' }, svg);
    const hit = svgEl('rect', { x: P.l - 10, y: 0, width: plotW + 20, height: H, class: 'hit' }, svg);
    const at = (evt) => {
      const r = svg.getBoundingClientRect();
      return n === 1 ? 0 : Math.max(0, Math.min(n - 1, Math.round(((evt.clientX - r.left - P.l) / plotW) * (n - 1))));
    };
    hit.addEventListener('pointermove', (evt) => {
      const i = at(evt);
      cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('visibility', 'visible');
      const rows = [...opts.series].sort((a, b) => (b.values[i] ?? -Infinity) - (a.values[i] ?? -Infinity))
        .map((s) => ({ key: s.color, value: s.values[i] == null ? '–' : (opts.tipFmt ? opts.tipFmt(s.values[i]) : String(s.values[i])), label: s.name }));
      showTip(evt, opts.labels[i], rows);
    });
    hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(); });
    if (opts.onPick) { hit.style.cursor = 'pointer'; hit.addEventListener('click', (evt) => opts.onPick(at(evt))); }
  };
  draw();
  watchSize(el, draw);
}

/* ---------------------------------------------------------------- mini candles (no axes) */
function miniCandles(el, items, opts = {}) {
  const draw = () => {
    el.innerHTML = '';
    const W = Math.max(40, opts.width || el.clientWidth), H = opts.height || 34;
    const svg = svgEl('svg', { width: W, height: H, class: 'viz mini', 'aria-hidden': 'true' }, el);
    if (!items.length) return;
    const slots = Math.max(items.length, opts.slots || 0);
    let lo = Math.min(...items.map((it) => it.l)), hi = Math.max(...items.map((it) => it.h));
    if (opts.baseline != null) { lo = Math.min(lo, opts.baseline); hi = Math.max(hi, opts.baseline); }
    if (hi === lo) { hi += 1; lo -= 1; }
    const y = (v) => 2 + (H - 4) - ((v - lo) / (hi - lo)) * (H - 4);
    const band = W / slots, bodyW = Math.max(1.5, Math.min(10, band * 0.55));
    if (opts.baseline != null) svgEl('line', { x1: 0, x2: W, y1: y(opts.baseline), y2: y(opts.baseline), class: 'ref-line thin' }, svg);
    items.forEach((it, i) => drawCandle(svg, band * (i + 0.5), it, bodyW, y));
  };
  draw();
  if (!opts.width) watchSize(el, draw);
}

/* ---------------------------------------------------------------- per-player candle rows */
/* opts: rows [{name, color, items[]}], slots (total rolls), rowH, start (score at roll 0),
   onPick(k), tipTitle(k), current (index shown as in progress) */
function multiCandles(el, opts) {
  const draw = () => {
    el.innerHTML = '';
    const rows = opts.rows;
    const W = Math.max(240, el.clientWidth), rowH = opts.rowH || 64;
    const P = { l: 46, r: 10, t: 8, b: 24 }, gap = 10;
    const H = P.t + rows.length * rowH + (rows.length - 1) * gap + P.b;
    const svg = svgEl('svg', { width: W, height: H, class: 'viz', role: 'img', 'aria-label': opts.aria || 'score candles per player' }, el);
    const all = rows.flatMap((r) => r.items);
    const slots = Math.max(opts.slots || 0, ...rows.map((r) => r.items.length), 1);
    const plotW = W - P.l - P.r, band = plotW / slots;
    const bodyW = Math.max(1.5, Math.min(12, band * 0.56));
    const cx = (k) => P.l + band * (k + 0.5);
    let lo = all.length ? Math.min(...all.map((it) => it.l)) : 1000, hi = all.length ? Math.max(...all.map((it) => it.h)) : 2000;
    if (opts.start != null) { lo = Math.min(lo, opts.start); hi = Math.max(hi, opts.start); }
    const dom = niceDomain(lo, hi, 4);
    rows.forEach((row, ri) => {
      const top = P.t + ri * (rowH + gap);
      const y = (v) => top + rowH - ((v - dom.lo) / (dom.hi - dom.lo)) * rowH;
      svgEl('rect', { x: P.l, y: top, width: plotW, height: rowH, class: 'pane' }, svg);
      [dom.lo, dom.hi].forEach((v) => svgText(svg, P.l - 6, y(v) + (v === dom.lo ? 0 : 9), fmtAxis(v, dom.step), 'ax small', 'end'));
      if (opts.start != null) svgEl('line', { x1: P.l, x2: W - P.r, y1: y(opts.start), y2: y(opts.start), class: 'ref-line thin' }, svg);
      svgEl('circle', { cx: 8, cy: top + rowH / 2, r: 4, class: `tok-svg p${row.tok ?? ri}` }, svg);
      svgText(svg, 16, top + rowH / 2 + 4, row.short || row.name, 'ax strong');
      row.items.forEach((it, k) => drawCandle(svg, cx(k), it, bodyW, y, k === opts.current ? 'sel' : ''));
    });
    const step = slots > 30 ? 10 : 5;
    for (let k = step - 1; k < slots; k += step) svgText(svg, cx(k), H - 7, String(k + 1), 'ax small', 'middle');
    const cross = svgEl('line', { x1: 0, x2: 0, y1: P.t, y2: H - P.b, class: 'crosshair', visibility: 'hidden' }, svg);
    const hit = svgEl('rect', { x: P.l, y: 0, width: plotW, height: H, class: 'hit' }, svg);
    const at = (evt) => { const r = svg.getBoundingClientRect(); return Math.max(0, Math.min(slots - 1, Math.floor((evt.clientX - r.left - P.l) / band))); };
    hit.addEventListener('pointermove', (evt) => {
      const k = at(evt);
      cross.setAttribute('x1', cx(k)); cross.setAttribute('x2', cx(k)); cross.setAttribute('visibility', 'visible');
      const rws = rows.filter((r) => r.items[k]).map((r) => {
        const it = r.items[k]; const d = Math.round(it.c - it.o);
        return { key: r.color, value: `${Math.round(it.c)}`, label: `${r.name}  ${d >= 0 ? '▲' : '▼'}${Math.abs(d)}` };
      });
      if (!rws.length) { hideTip(); return; }
      showTip(evt, opts.tipTitle ? opts.tipTitle(k) : `#${k + 1}`, rws);
    });
    hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(); });
    if (opts.onPick) { hit.style.cursor = 'pointer'; hit.addEventListener('click', (evt) => opts.onPick(at(evt))); }
  };
  draw();
  watchSize(el, draw);
}
