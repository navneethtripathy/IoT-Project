// Small SVG charts: lines with bands, points, shaded regions and thresholds; and vertical bars.
// Every chart has a crosshair with a tooltip, keyboard stepping, and the same data as a table.
import { esc, num } from './lib.js';

const M = { top: 24, right: 12, bottom: 34, left: 44 };

function ticks(min, max, count) {
  const span = max - min || 1;
  const raw = span / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const out = [];
  for (let v = Math.ceil(min / step - 1e-9) * step; v <= max + step * 1e-6; v += step) out.push(Math.abs(v) < step * 1e-6 ? 0 : v);
  return out;
}

// Decimals needed to write every tick exactly, so that 0.5 and 1 do not both read "1".
const decimals = (values) => Math.max(0, ...values.map((v) => (String(+v.toFixed(4)).split('.')[1] || '').length));

function path(points, x, y) {
  let d = '';
  let pen = false;
  for (const p of points) {
    if (!p || p[1] === null || p[1] === undefined) { pen = false; continue; }
    d += `${pen ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`;
    pen = true;
  }
  return d;
}

function nearest(points, xv, maxDist) {
  let lo = 0;
  let hi = points.length - 1;
  if (hi < 0) return null;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (points[mid][0] < xv) lo = mid; else hi = mid;
  }
  const p = Math.abs(points[lo][0] - xv) <= Math.abs(points[hi][0] - xv) ? points[lo] : points[hi];
  return Math.abs(p[0] - xv) <= maxDist && p[1] !== null ? p : null;
}

const swatch = (s) => {
  if (s.kind === 'bar') return `<svg viewBox="0 0 18 10"><rect x="4" width="10" height="10" fill="${s.color}"/></svg>`;
  if (s.kind === 'dots') return `<svg viewBox="0 0 18 10"><circle cx="9" cy="5" r="2.5" fill="${s.color}"/></svg>`;
  return `<svg viewBox="0 0 18 10"><path d="M0 5H18" stroke="${s.color}" stroke-width="2" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''}/></svg>`;
};

export class Chart {
  // cfg: { label, x: {min,max,label,format,ticks}, y: {min,max,label,digits}, series, bands, regions, refs, vline }
  // series: { name, color, points: [[x, y]], kind: 'line'|'dots'|'bar', dash, width }
  constructor(node, { height = 240 } = {}) {
    this.node = node;
    this.height = height;
    this.hoverX = null;
    this.tableOpen = false;
    node.classList.add('chart');
    node.innerHTML = '<div class="legend"></div><div class="plot" tabindex="0" role="img" style="position:relative"></div><div class="chart-foot"><span class="cap"></span><button type="button" class="text tbl" aria-expanded="false">Show as table</button></div><div class="chart-table" hidden></div>';
    this.plot = node.querySelector('.plot');
    this.table = node.querySelector('.chart-table');
    this.plot.addEventListener('pointermove', (e) => this.onPointer(e));
    this.plot.addEventListener('pointerleave', () => { this.hoverX = null; this.drawHover(); });
    this.plot.addEventListener('keydown', (e) => this.onKey(e));
    this.plot.addEventListener('blur', () => { this.hoverX = null; this.drawHover(); });
    const btn = node.querySelector('.tbl');
    btn.addEventListener('click', () => {
      this.tableOpen = !this.tableOpen;
      btn.textContent = this.tableOpen ? 'Hide table' : 'Show as table';
      btn.setAttribute('aria-expanded', this.tableOpen);
      this.table.hidden = !this.tableOpen;
      this.drawTable();
    });
    this.ro = new ResizeObserver(() => this.cfg && this.draw());
    this.ro.observe(this.plot);
  }

  destroy() { this.ro.disconnect(); }

  update(cfg) {
    this.cfg = cfg;
    const legend = this.node.querySelector('.legend');
    const shown = cfg.series.filter((s) => s.points.length);
    legend.innerHTML = shown.length > 1 || cfg.legendAlways
      ? shown.map((s) => `<span>${swatch(s)}${esc(s.name)}</span>`).join('') : '';
    this.node.querySelector('.cap').textContent = cfg.caption || '';
    this.plot.setAttribute('aria-label', cfg.label);
    this.draw();
    if (this.tableOpen) this.drawTable();
  }

  draw() {
    const { x, y, series, bands = [], regions = [], refs = [], vline } = this.cfg;
    const w = this.plot.clientWidth;
    if (!w) return;
    const h = this.height;
    const X = (v) => M.left + ((v - x.min) / (x.max - x.min || 1)) * (w - M.left - M.right);
    const Y = (v) => h - M.bottom - ((v - y.min) / (y.max - y.min || 1)) * (h - M.top - M.bottom);
    Object.assign(this, { X, Y, w });
    const yt = ticks(y.min, y.max, Math.max(3, Math.round(h / 60)));
    const yd = decimals(yt);
    const xt = x.ticks || ticks(x.min, x.max, Math.max(2, Math.floor(w / 110)));
    const xd = decimals(xt);
    const fx = x.format || ((v) => num(v, xd));
    const clip = (v) => Math.min(Math.max(v, x.min), x.max);
    let s = `<svg height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">`;
    for (const r of regions) {
      if (r.x1 < x.min || r.x0 > x.max) continue;
      const a = X(clip(r.x0));
      const b = X(clip(r.x1));
      s += `<rect class="region" x="${a}" y="${M.top}" width="${Math.max(1, b - a)}" height="${h - M.top - M.bottom}"/>`;
      if (r.label && b - a > 70) s += `<text x="${a + 6}" y="${M.top + 13}">${esc(r.label)}</text>`;
    }
    for (const v of yt) {
      s += `<line class="${v === y.min ? 'axis' : 'grid'}" x1="${M.left}" x2="${w - M.right}" y1="${Y(v)}" y2="${Y(v)}"/>`;
      s += `<text x="${M.left - 8}" y="${Y(v) + 4}" text-anchor="end">${num(v, yd)}</text>`;
    }
    for (const v of xt) {
      const px = X(v);
      const anchor = px < M.left + 24 ? 'start' : px > w - M.right - 24 ? 'end' : 'middle';
      s += `<text x="${px}" y="${h - M.bottom + 17}" text-anchor="${anchor}">${esc(fx(v))}</text>`;
    }
    s += `<text x="${w - M.right}" y="${h - 2}" text-anchor="end">${esc(x.label || '')}</text>`;
    s += `<text x="0" y="10">${esc(y.label || '')}</text>`;
    for (const r of refs) {
      s += `<line x1="${M.left}" x2="${w - M.right}" y1="${Y(r.y)}" y2="${Y(r.y)}" stroke="${r.color}" stroke-width="1" opacity=".75"/>`;
      s += `<text x="${w - M.right}" y="${Y(r.y) - 4}" text-anchor="end">${esc(r.label)}</text>`;
    }
    for (const b of bands) {
      if (b.points.length < 2) continue;
      const up = b.points.map((p) => `${X(p[0]).toFixed(1)} ${Y(p[2]).toFixed(1)}`);
      const lo = b.points.map((p) => `${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).reverse();
      s += `<path d="M${up.join('L')}L${lo.join('L')}Z" fill="${b.color}" opacity=".18"/>`;
    }
    for (const q of series) {
      if (q.kind === 'bar') {
        const bw = Math.max(1, (w - M.left - M.right) / q.points.length - (q.points.length > 60 ? 1 : 2));
        for (const p of q.points) {
          const top = Y(p[1]);
          s += `<rect x="${(X(p[0]) - bw / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0, h - M.bottom - top).toFixed(1)}" fill="${q.color}"/>`;
        }
      } else if (q.kind === 'dots') {
        s += q.points.map((p) => `<circle cx="${X(p[0]).toFixed(1)}" cy="${Y(p[1]).toFixed(1)}" r="1.8" fill="${q.color}"/>`).join('');
      } else {
        s += `<path d="${path(q.points, X, Y)}" fill="none" stroke="${q.color}" stroke-width="${q.width || 2}" stroke-linejoin="round" ${q.dash ? `stroke-dasharray="${q.dash}"` : ''}/>`;
      }
    }
    if (vline) {
      s += `<line class="axis" x1="${X(vline.x)}" x2="${X(vline.x)}" y1="${M.top}" y2="${h - M.bottom}"/>`;
      if (vline.label) s += `<text x="${X(vline.x) + 6}" y="${h - M.bottom - 6}">${esc(vline.label)}</text>`;
    }
    s += '<g class="hover"></g></svg><div class="tip" hidden></div>';
    this.plot.innerHTML = s;
    this.drawHover();
  }

  onPointer(e) {
    if (!this.X) return;
    const px = e.clientX - this.plot.getBoundingClientRect().left;
    const { x } = this.cfg;
    const v = x.min + ((px - M.left) / (this.w - M.left - M.right)) * (x.max - x.min);
    this.hoverX = Math.min(Math.max(v, x.min), x.max);
    this.drawHover();
  }

  onKey(e) {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    const { x } = this.cfg;
    const step = (x.max - x.min) / 50;
    const start = this.hoverX ?? (x.min + x.max) / 2;
    this.hoverX = Math.min(Math.max(start + (e.key === 'ArrowRight' ? step : -step), x.min), x.max);
    this.drawHover();
  }

  drawHover() {
    const g = this.plot.querySelector('.hover');
    const tip = this.plot.querySelector('.tip');
    if (!g) return;
    if (this.hoverX === null) { g.innerHTML = ''; tip.hidden = true; return; }
    const { x, y, series } = this.cfg;
    const reach = (x.max - x.min) / 40;
    const hits = series.map((s) => ({ s, p: nearest(s.points, this.hoverX, reach) })).filter((h) => h.p);
    if (!hits.length) { g.innerHTML = ''; tip.hidden = true; return; }
    const at = hits[0].p[0];
    const px = this.X(at);
    g.innerHTML = `<line class="cross" x1="${px}" x2="${px}" y1="${M.top}" y2="${this.height - M.bottom}"/>${hits
      .filter((h) => h.s.kind !== 'bar')
      .map((h) => `<circle cx="${this.X(h.p[0])}" cy="${this.Y(h.p[1])}" r="4" fill="${h.s.color}" stroke="var(--bg)" stroke-width="2"/>`).join('')}`;
    const fmt = x.tipFormat || x.format || ((v) => num(v, 0));
    tip.innerHTML = `<b>${esc(fmt(at))}</b>${hits.map((h) => `<div><span>${esc(h.s.name)}</span><span>${num(h.p[1], y.digits ?? 1)}${y.unit ? ` ${y.unit}` : ''}</span></div>`).join('')}`;
    tip.hidden = false;
    const tw = tip.offsetWidth;
    tip.style.left = `${px + 14 + tw > this.w ? Math.max(0, px - tw - 14) : px + 14}px`;
  }

  drawTable() {
    if (!this.tableOpen) return;
    const { x, y, series } = this.cfg;
    const live = series.filter((s) => s.points.length);
    const xs = [...new Set(live.flatMap((s) => s.points.map((p) => p[0])))].sort((a, b) => a - b);
    const stride = Math.ceil(xs.length / 200);
    const fmt = x.tipFormat || x.format || ((v) => num(v, 0));
    const maps = live.map((s) => new Map(s.points.map((p) => [p[0], p[1]])));
    this.table.innerHTML = `<table><thead><tr><th>${esc(x.label || 'x')}</th>${live.map((s) => `<th class="num">${esc(s.name)}</th>`).join('')}</tr></thead><tbody>${xs
      .filter((_, i) => i % stride === 0)
      .map((v) => `<tr><td>${esc(fmt(v))}</td>${maps.map((m) => `<td class="num">${m.has(v) && m.get(v) !== null ? num(m.get(v), y.digits ?? 1) : ''}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  }
}
