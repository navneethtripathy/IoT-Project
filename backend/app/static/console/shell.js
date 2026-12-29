// Header, navigation, detail level and guide dock, shared by the console and the city map.
import { api, esc, poll, el } from './lib.js';
import { resumeGuide } from './guide.js';

// [title, [[page title, href, id]]]. The first page of a section is where the section link leads.
export const SECTIONS = {
  home: ['Mission Control', [['Mission Control', '/#home', 'home']]],
  twin: ['Digital Twin', [['Live twin', '/#twin', 'twin'], ['What if', '/#scenarios', 'scenarios'], ['Accuracy and calibration', '/#validation', 'validation']]],
  flood: ['Flood Intelligence', [['City map', '/urban-twin', 'map'], ['Model results', '/#flood', 'flood'], ['Rainfall and reservoirs', '/#chennai', 'chennai']]],
  mitigation: ['Mitigation Studio', [['Mitigation Studio', '/#mitigation', 'mitigation']]],
  emergency: ['Emergency Preparedness', [['Emergency Preparedness', '/#emergency', 'emergency']]],
  system: ['System', [['System', '/#system', 'system']]],
};
const sectionOf = (page) => Object.keys(SECTIONS).find((s) => SECTIONS[s][1].some((p) => p[2] === page));

const LEVEL = 'civictwin_level';
export const level = () => document.documentElement.dataset.level;
export function setLevel(v) {
  document.documentElement.dataset.level = v;
  try { localStorage.setItem(LEVEL, v); } catch { /* private window: the choice lasts for this page */ }
  document.querySelectorAll('.level-switch [data-level-set]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.levelSet === v));
  window.dispatchEvent(new CustomEvent('levelchange', { detail: v }));
}

let bar = null;
let here = null;
// The flood pages take nothing from the tanks, so an arranged bench condition is not announced there.
const usesTanks = () => ['home', 'twin', 'system'].includes(sectionOf(here));

export function setPage(page) {
  here = page;
  showBench(lastBench);
  const current = sectionOf(page);
  bar.querySelectorAll('.nav a').forEach((a) => {
    if (a.dataset.section === current) { a.setAttribute('aria-current', SECTIONS[current][1].length > 1 ? 'true' : 'page'); a.scrollIntoView({ block: 'nearest', inline: 'center' }); } else a.removeAttribute('aria-current');
  });
  const pages = SECTIONS[current][1];
  const sub = bar.querySelector('.subnav');
  sub.hidden = pages.length < 2;
  sub.innerHTML = pages.length < 2 ? '' : `<div class="bar-in">${pages.map(([n, href, id]) => `<a href="${href}" ${id === page ? 'aria-current="page"' : ''}>${esc(n)}</a>`).join('')}</div>`;
}

const FAULT = { sensor_fault: 'has lost its echo', disconnect: 'has no power', network_down: 'has no network' };
const CONDITION = {
  heavy_surge: 'inflow surge', drainage_obstruction: 'partly blocked outlets', warning_breach: 'level above warning',
  critical_inundation: 'level above critical', overflow: 'overflow test', missing_data_recovery: 'recovery', rapid_reconnect: 'reconnection',
};

let lastBench = null;
function showBench(b) {
  lastBench = b;
  const strip = bar.querySelector('.bench-strip');
  strip.hidden = !b?.active || !usesTanks();
  if (strip.hidden) return;
  const parts = [b.condition && CONDITION[b.condition], ...Object.entries(b.faults).map(([n, f]) => `${n} ${FAULT[f] || f}`)].filter(Boolean);
  strip.querySelector('span').innerHTML = `<b>Demonstration.</b> The simulated tanks are in an arranged condition: ${esc(parts.join(', '))}.`;
}

export function mountShell(page) {
  bar = document.querySelector('header.bar');
  bar.innerHTML = `<div class="bar-in"><a class="brand" href="/#home"><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M4 3v18h16V3" fill="none" stroke="var(--ink-2)" stroke-width="2"/><path d="M6 12h12v7H6z" fill="var(--water)"/></svg>CivicTwin-R</a>
    <nav class="nav" aria-label="Main">${Object.entries(SECTIONS).map(([id, [name, pages]]) => `<a href="${pages[0][1]}" data-section="${id}">${esc(name)}</a>`).join('')}</nav>
    <div class="bar-end"><div class="seg level-switch" role="group" aria-label="Detail level"><button type="button" data-level-set="overview">Overview</button><button type="button" data-level-set="engineering">Engineering</button></div>
    <a class="link-state" href="/#system" role="status"></a></div></div>
    <nav class="subnav" aria-label="Section" hidden></nav>
    <div class="bench-strip" role="status" hidden><div class="bar-in"><span></span><button type="button" class="text">Return to normal</button></div></div>`;
  setPage(page);
  setLevel(level() || 'overview');
  bar.querySelector('.level-switch').addEventListener('click', (e) => { const v = e.target.closest('button')?.dataset.levelSet; if (v) setLevel(v); });
  bar.querySelector('.bench-strip button').addEventListener('click', async () => {
    try { await api('/api/showcase/scenario/return_to_normal', { method: 'POST' }); refresh(); } catch { /* the link state reports a lost server */ }
  });
  const link = bar.querySelector('.link-state');
  async function refresh() {
    try {
      const [nodes, bench] = await Promise.all([api('/api/nodes/freshness'), api('/api/showcase/status')]);
      const mine = nodes.filter((n) => n.node_id.startsWith('node_'));
      const live = mine.filter((n) => n.freshness_state === 'fresh').length;
      link.innerHTML = `<i class="dot ${live === mine.length ? 'good' : 'warn'}"></i>${live} of ${mine.length} nodes reporting`;
      showBench(bench);
    } catch {
      link.innerHTML = '<i class="dot crit"></i>Server not reachable';
    }
  }
  poll(refresh, 5000);
  window.addEventListener('benchchange', refresh);
  document.body.append(el('<div class="guide" role="region" aria-label="Guide" hidden></div>'));
  resumeGuide();
}
