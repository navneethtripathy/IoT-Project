// Shared helpers: API access, formatting and polling.

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

export async function api(path, { method = 'GET', body, signal } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      signal,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new ApiError('The CivicTwin-R server is not reachable.', 0);
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const d = data && data.detail;
    const text = Array.isArray(d) ? d.map((e) => `${e.loc.slice(1).join('.')}: ${e.msg}`).join('; ') : d;
    throw new ApiError(text || `Request failed with status ${res.status}.`, res.status);
  }
  return data;
}

const ENTITIES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ENTITIES[c]);

const formats = {};
export function num(v, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return 'n/a';
  formats[digits] ??= new Intl.NumberFormat('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const s = formats[digits].format(v);
  return (/^-0(\.0+)?$/.test(s) ? s.slice(1) : s).replace('-', '−');
}

export function duration(sec) {
  if (sec === null || sec === undefined) return 'n/a';
  const s = Math.round(sec);
  if (s < 60) return `${s} s`;
  if (s < 3600) return s % 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s / 60} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  return `${Math.floor(s / 86400)} d ${Math.floor((s % 86400) / 3600)} h`;
}

const clockFmt = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const stampFmt = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
export const clock = (d) => clockFmt.format(new Date(d));
export const stamp = (d) => stampFmt.format(new Date(d));

// A forecast holds the inflow it was made with. Once the tank's inflow or level has moved away from it,
// it describes something that is no longer happening.
export const outdated = (t, f) => Boolean(f?.available) && t.estimated_level_cm !== null
  && (Math.abs(t.inflow_cm3_s - f.assumed_inflow_cm3_s) > Math.max(3, 0.15 * f.assumed_inflow_cm3_s) || Math.abs(t.estimated_level_cm - f.points[0].level_cm) > 2);

export const SOURCES = {
  OBSERVED: 'physical sensor',
  PYTHON_SIMULATED: 'simulated node',
  WOKWI_SIMULATED: 'Wokwi simulation',
  REPLAYED_HISTORICAL: 'historical replay',
  DIGITAL_TWIN: 'model',
  IMPUTED: 'imputed',
};
export const sourceName = (s) => SOURCES[s] || s || 'unknown source';

export function el(html) {
  const t = document.createElement('template');
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

export function showError(node, err) {
  node.innerHTML = `<p class="msg error" role="alert">${esc(err.message)}</p>`;
}

// Runs fn now and then every ms while the page is visible. fn never overlaps itself.
export function poll(fn, ms) {
  let timer = null;
  let stopped = false;
  const tick = async () => {
    clearTimeout(timer);
    if (!document.hidden) await fn();
    if (!stopped) timer = setTimeout(tick, ms);
  };
  const onVisible = () => { if (!document.hidden && !stopped) tick(); };
  document.addEventListener('visibilitychange', onVisible);
  tick();
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener('visibilitychange', onVisible);
  };
}

// Keeps a range input and a number input on one value.
export function slider({ id, label, min, max, step, value }) {
  return `<div class="slider"><span id="${id}-l">${label}</span>
    <input type="range" id="${id}-r" min="${min}" max="${max}" step="${step}" value="${value}" aria-labelledby="${id}-l">
    <input type="number" id="${id}" min="${min}" max="${max}" step="${step}" value="${value}" aria-labelledby="${id}-l"></div>`;
}
export function bindSlider(root, id, onChange = () => {}) {
  const n = root.querySelector(`#${id}`);
  const r = root.querySelector(`#${id}-r`);
  r.addEventListener('input', () => { n.value = r.value; onChange(Number(n.value)); });
  n.addEventListener('input', () => { r.value = n.value; onChange(Number(n.value)); });
  return { get: () => Number(n.value), set: (v) => { n.value = v; r.value = v; } };
}
