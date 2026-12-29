import { esc, el } from './lib.js';
import { mountShell, setPage } from './shell.js';

const VIEWS = {
  home: ['Mission Control', () => import('./views/home.js')],
  twin: ['Live twin', () => import('./views/twin.js')],
  scenarios: ['What if', () => import('./views/scenarios.js')],
  validation: ['Accuracy and calibration', () => import('./views/validation.js')],
  chennai: ['Rainfall and reservoirs', () => import('./views/chennai.js')],
  flood: ['Model results', () => import('./views/flood.js')],
  mitigation: ['Mitigation Studio', () => import('./views/mitigation.js')],
  emergency: ['Emergency Preparedness', () => import('./views/emergency.js')],
  system: ['System', () => import('./views/system.js')],
};
// Bookmarks from earlier versions.
const OLD = {
  twin3d: 'twin', overview: 'home', urbantwin: 'flood', urbanscenarios: 'mitigation', impact: 'flood', reports: 'flood',
  sensitivity: 'flood', neighbourhoods: 'flood', recon: 'validation', database: 'system', mqtt: 'system',
};

const main = document.querySelector('main');
let dispose = null;
let turn = 0;

// Addresses look like #flood?scenario=michaung_replay.
const parse = () => {
  const [raw, query] = location.hash.slice(1).split('?');
  return { id: VIEWS[raw] ? raw : OLD[raw] || 'home', params: new URLSearchParams(query) };
};

async function route() {
  const { id, params } = parse();
  const mine = ++turn;
  if (dispose) { dispose(); dispose = null; }
  setPage(id);
  document.title = `${VIEWS[id][0]} · CivicTwin-R`;
  try {
    const view = await VIEWS[id][1]();
    if (mine !== turn) return;
    const root = el(`<div class="view view-${id}"></div>`);
    main.replaceChildren(root);
    window.scrollTo({ top: 0, behavior: 'instant' });
    dispose = view.mount(root, params) || null;
  } catch (err) {
    if (mine === turn) main.innerHTML = `<p class="msg error" role="alert">This page could not be loaded. ${esc(err.message)}</p>`;
  }
}

mountShell(parse().id);
window.addEventListener('hashchange', () => { route(); main.focus({ preventScroll: true }); });
route();
