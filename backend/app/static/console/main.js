import { api, esc, el, poll } from './lib.js';

const VIEWS = {
  twin: ['Tank twin', () => import('./views/twin.js')],
  scenarios: ['Scenarios', () => import('./views/scenarios.js')],
  validation: ['Validation', () => import('./views/validation.js')],
  chennai: ['Rainfall and reservoirs', () => import('./views/chennai.js')],
  flood: ['Flood model', () => import('./views/flood.js')],
  system: ['System', () => import('./views/system.js')],
};
// Bookmarks from the previous console.
const OLD = {
  twin3d: 'twin', overview: 'system', urbantwin: 'flood', urbanscenarios: 'flood', impact: 'flood', reports: 'flood',
  sensitivity: 'flood', neighbourhoods: 'flood', recon: 'validation', database: 'system', mqtt: 'system',
};

const main = document.querySelector('main');
const nav = document.querySelector('.nav');
nav.innerHTML = `${Object.entries(VIEWS).map(([id, [name]]) => `<a href="#${id}">${esc(name)}</a>`).join('')}<a href="/urban-twin">City map</a>`;

let dispose = null;
let turn = 0;

async function route() {
  const raw = location.hash.slice(1);
  const id = VIEWS[raw] ? raw : OLD[raw] || 'twin';
  const mine = ++turn;
  if (dispose) { dispose(); dispose = null; }
  for (const a of nav.querySelectorAll('a')) {
    const on = a.getAttribute('href') === `#${id}`;
    if (on) { a.setAttribute('aria-current', 'page'); a.scrollIntoView({ block: 'nearest', inline: 'center' }); } else a.removeAttribute('aria-current');
  }
  document.title = `${VIEWS[id][0]} · CivicTwin-R`;
  try {
    const view = await VIEWS[id][1]();
    if (mine !== turn) return;
    const root = el('<div class="view"></div>');
    main.replaceChildren(root);
    window.scrollTo({ top: 0, behavior: 'instant' });
    dispose = view.mount(root) || null;
  } catch (err) {
    if (mine === turn) main.innerHTML = `<p class="msg error" role="alert">This page could not be loaded. ${esc(err.message)}</p>`;
  }
}

window.addEventListener('hashchange', () => { route(); main.focus({ preventScroll: true }); });
route();

const link = document.querySelector('.link-state');
poll(async () => {
  try {
    const nodes = await api('/api/nodes/freshness');
    const bench = nodes.filter((n) => n.node_id.startsWith('node_'));
    const live = bench.filter((n) => n.freshness_state === 'fresh').length;
    link.innerHTML = `<span class="${live === bench.length ? '' : 's-warn'}">${live} of ${bench.length} nodes reporting</span>`;
  } catch {
    link.innerHTML = '<span class="s-crit">Server not reachable</span>';
  }
}, 5000);
