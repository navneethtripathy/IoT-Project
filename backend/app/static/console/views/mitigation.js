import { api, esc, num, slider, bindSlider } from '../lib.js';
import { CityMap, depthKey } from '../citymap.js';

const NAMES = {
  heavy_rainfall: ['Heavy monsoon rain', '45 mm an hour for four hours'],
  extreme_rainfall: ['Cloudburst', '85 mm an hour for six hours, hypothetical'],
  michaung_replay: ['Cyclone Michaung, 2023', 'the wettest 24 hours, from ERA5 reanalysis'],
  reservoir_discharge: ['Rain with a reservoir release', '25,000 cusecs into the Adyar, a research case'],
};
const OWN = {
  drainage_efficiency_pct: ['Drain capacity, % of 12 mm/h', 5],
  infiltration_rate_mm_hr: ['Soaking into open ground, mm/h', 1],
  rainfall_intensity_mm_hr: ['Rain, mm/h', 1],
  chembarambakkam_discharge_cusecs: ['Release from Chembarambakkam, cusecs', 1000],
};
const DROPS = [['down by 15 cm or more', '#43c59e'], ['down by 3 to 15 cm', '#36c2c9'], ['up by 2 to 15 cm', '#e9b65c'], ['up by 15 cm or more', '#f16d75']];
const FLOWS = [['drained', 'Drained', '#1c5796'], ['soaked_in', 'Soaked in', '#00a888'], ['flowed_out', 'Reached the sea or edge', '#8291a0'], ['left_on_ground', 'Still on the ground', '#7eb6f5']];

const signed = (v, d = 1) => (Math.abs(v) < 0.5 * 10 ** -d ? 'no change' : `${v > 0 ? '+' : ''}${num(v, d)}`);
const MEASURES = [['flooded_area_km2', 'Land in water, km²', 1], ['standing_water_mcm', 'Water on the ground, million m³', 1], ['mean_depth_m', 'Mean depth, cm', 0, 100], ['peak_depth_m', 'Deepest, cm', 0, 100], ['buildings', 'Mapped buildings', 0], ['roads_km', 'Roads, km', 0]];

function flowBar(f) {
  const total = FLOWS.reduce((s, [k]) => s + Math.max(0, f[k]), 0) || 1;
  return `<div class="flowbar" role="img" aria-label="${FLOWS.map(([k, n]) => `${n}: ${num(f[k])} million cubic metres`).join('. ')}">${FLOWS.map(([k, , c]) => `<i style="flex:${Math.max(0, f[k]) / total};background:${c}"></i>`).join('')}</div>
    <div class="depth-key">${FLOWS.map(([k, n, c]) => `<span><i style="background:${c}"></i>${n}, ${num(f[k])}</span>`).join('')}</div>`;
}

export function mount(root, params) {
  let disposed = false;
  let opts = null;
  let event = null;
  let base = null;
  let runs = {};
  let shown = null;
  let ctl = null;
  let maps = null;
  root.innerHTML = `<div class="head"><div><h1>Mitigation Studio</h1><p>Take one storm, see why water stands, and test what would leave less of it. Every figure comes from a run of the flood model on a 150 m grid. The model has not been checked against surveyed floods, so read the results as comparisons between runs.</p></div></div><div class="skeleton"></div>`;
  const $ = (s) => root.querySelector(s);

  (async () => {
    try { opts = await api('/api/mitigation/options'); } catch (err) { if (!disposed) root.querySelector('.skeleton').outerHTML = `<p class="msg error" role="alert">${esc(err.message)}</p>`; return; }
    if (disposed) return;
    build();
    const want = params.get('event');
    await pick(opts.events.some((e) => e.id === want) ? want : 'heavy_rainfall');
    if (params.get('run') === '1' && base) runAll();
  })();

  function build() {
    $('.skeleton').outerHTML = `
      <div class="ms-event" role="group" aria-label="Storm">${opts.events.map((e) => `<button type="button" data-event="${e.id}" aria-pressed="false"><b>${esc(NAMES[e.id]?.[0] || e.scenario_name)}</b><span>${esc(NAMES[e.id]?.[1] || '')}</span></button>`).join('')}</div>
      <section class="ms-now"><div><div class="m0"></div>${depthKey()}</div><div class="ms-facts" aria-live="polite"></div></section>
      <section class="block ms-options"><header><div><h2>What could improve it?</h2><p>Each row changes one assumption and runs the storm again. Less is better in every column.</p></div><div class="row"><span class="muted prog" role="status"></span><button type="button" class="stop" hidden>Cancel</button><button type="button" class="primary all">Run every measure</button></div></header>
        <div class="scroll"><table class="ms-table"></table></div><p class="msg error run-err" role="alert" hidden></p></section>
      <section class="block ms-compare" hidden></section>
      <section class="block own"><header><div><h2>Your own values</h2><p>Set the assumptions yourself. The storm keeps its duration.</p></div></header><form class="own-form"></form></section>
      <section class="block"><header><div><h2>Outside the model</h2><p>These may well help, but this model cannot say how much. No result here should be read as covering them.</p></div></header><dl class="mode-list">${opts.outside_the_model.map((o) => `<dt>${esc(o.name)}</dt><dd>${esc(o.reason)}</dd>`).join('')}</dl></section>
      <section class="block eng"><header><h2>Assumptions and limits of the flood model</h2></header><ul class="plain-list">${opts.limitations.map((l) => `<li>${esc(l)}</li>`).join('')}</ul></section>`;
    root.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.event) pick(b.dataset.event);
      if (b.dataset.run) runOne(b.dataset.run).then((ok) => ok && show(b.dataset.run));
      if (b.dataset.show) show(b.dataset.show);
      if (b.classList.contains('all')) runAll();
      if (b.classList.contains('stop')) job?.abort();
    });
    $('.own-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const values = Object.fromEntries(Object.entries(ctl).map(([k, c]) => [k, c.get()]).filter(([k, v]) => v !== (event[k] ?? 0)));
      if (!Object.keys(values).length) { fail('These are the values the storm already has. Change at least one.'); return; }
      delete runs.own;
      runOne('own', values).then((ok) => ok && show('own'));
    });
  }

  // One request at a time. Choosing another storm or pressing Cancel drops whatever is still running.
  let job = null;
  const fail = (text) => { const p = $('.run-err'); p.textContent = text || ''; p.hidden = !text; };
  async function call(body) {
    const mine = new AbortController();
    job = mine;
    const t0 = Date.now();
    const tick = setInterval(() => { if (Date.now() - t0 > 1500 && job === mine) $('.prog').dataset.sec = `${Math.round((Date.now() - t0) / 1000)} s`; }, 500);
    try { return await api('/api/mitigation/run', { method: 'POST', body, signal: mine.signal }); } finally { clearInterval(tick); if (!disposed) delete $('.prog').dataset.sec; if (job === mine) job = null; }
  }
  function busy(text) {
    $('.prog').textContent = text;
    $('.stop').hidden = !text;
    root.querySelectorAll('.all, [data-run], .own-form button').forEach((b) => { b.disabled = Boolean(text) || !base; });
  }

  async function pick(id) {
    job?.abort();
    event = opts.events.find((e) => e.id === id);
    base = null;
    runs = {};
    shown = null;
    maps = null;
    $('.ms-compare').hidden = true;
    fail('');
    root.querySelectorAll('[data-event]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.event === id));
    const mine = event;
    const map = new CityMap($('.m0'));
    map.update(null, 'Map of south Chennai').catch(() => {});
    $('.ms-facts').innerHTML = '<p class="msg">Running the storm…</p>';
    own();
    table();
    busy('Running the storm as it is…');
    try {
      const r = await call({ event_id: id });
      if (disposed || event !== mine) return;
      base = r;
      await map.update(r.baseline.raster_png_data_url, `Modelled depth of standing water: ${NAMES[id]?.[0]}`);
      if (disposed || event !== mine) return;
      const b = r.baseline;
      $('.ms-facts').innerHTML = `<h2>What is happening?</h2><p class="ms-big"><b>${num(b.flooded_area_km2, 0)} km²</b> of land ends up in water, ${num(b.mean_depth_m * 100, 0)} cm deep on average.</p>
        <dl class="kv"><dt>Mapped buildings in more than ${num(r.threshold_m * 100, 0)} cm</dt><dd>${num(b.buildings, 0)}</dd><dt>Roads in more than ${num(r.threshold_m * 100, 0)} cm</dt><dd>${num(b.roads_km, 0)} km</dd><dt>Deepest water on built-up land</dt><dd>${num(b.peak_depth_m, 1)} m</dd></dl>
        <h2 style="margin-top:26px">Why?</h2>${r.causes.map((c) => `<p class="why">${esc(c)}</p>`).join('')}<h3 style="margin:18px 0 8px">Where the water went, million m³</h3>${flowBar(b.flows_mcm)}
        <div class="links" style="margin-top:18px"><a href="/urban-twin?preset=${encodeURIComponent(id)}">Investigate on the map</a><a href="#flood?scenario=${encodeURIComponent(id)}">All figures</a></div>`;
      busy('');
      table();
    } catch (err) {
      if (disposed || event !== mine) return;
      busy('');
      $('.ms-facts').innerHTML = err.name === 'AbortError' ? '<p class="msg">Cancelled. Select a storm to start again.</p>' : `<p class="msg error" role="alert">${esc(err.message)}</p>`;
    }
  }

  async function runOne(id, values) {
    if (runs[id]) return true;
    const mine = event;
    const c = event.choices.find((x) => x.id === id);
    fail('');
    busy(`Running: ${c ? c.name.toLowerCase() : 'your own values'}…`);
    try {
      const r = await call(values ? { event_id: event.id, values } : { event_id: event.id, choice_id: id });
      if (disposed || event !== mine) return false;
      runs[id] = r;
      return true;
    } catch (err) {
      if (!disposed && event === mine && err.name !== 'AbortError') fail(err.message);
      return false;
    } finally { if (!disposed && event === mine) { busy(''); table(); } }
  }

  async function runAll() {
    const todo = event.choices.filter((c) => c.kind === 'measure');
    const mine = event;
    for (const c of todo) if (!(await runOne(c.id)) || event !== mine) return;
    const best = ranked().find((c) => c.kind === 'measure' && runs[c.id]);
    if (best) show(best.id, false);
  }

  const gain = (r) => r.result.flooded_area_km2 - r.baseline.flooded_area_km2;
  const ranked = () => [...event.choices].sort((a, b) => (runs[a.id] ? gain(runs[a.id]) : 1e9) - (runs[b.id] ? gain(runs[b.id]) : 1e9));

  function table() {
    const cell = (r, [k, , d, f = 1]) => `<td class="num">${r ? signed((r.result[k] - r.baseline[k]) * f, d) : ''}</td>`;
    const row = (c) => {
      const r = runs[c.id];
      return `<tr aria-selected="${shown === c.id}"><th>${esc(c.name)}</th>${MEASURES.map((m) => cell(r, m)).join('')}<td class="num"><button type="button" ${r ? `data-show="${c.id}"` : `data-run="${c.id}" ${base ? '' : 'disabled'}`}>${r ? (shown === c.id ? 'Shown' : 'Show') : 'Run'}</button></td></tr>`;
    };
    const group = (kind, title) => `<tbody><tr class="grp"><th colspan="8">${title}</th></tr>${ranked().filter((c) => c.kind === kind).map(row).join('')}</tbody>`;
    const b = base?.baseline;
    $('.ms-table').innerHTML = `<thead><tr><th>Change</th>${MEASURES.map((m) => `<th class="num">${m[1]}</th>`).join('')}<th></th></tr></thead>
      <tbody><tr class="base"><th>The storm as it is</th>${MEASURES.map(([k, , d, f = 1]) => `<td class="num">${b ? num(b[k] * f, d) : ''}</td>`).join('')}<td></td></tr></tbody>
      ${group('measure', 'Measures, ordered by how much land they keep out of water')}${group('assumption', 'Other assumptions, to see how much the result depends on them')}${runs.own ? `<tbody><tr class="grp"><th colspan="8">Yours</th></tr>${row({ id: 'own', name: 'Your own values' })}</tbody>` : ''}`;
  }

  async function show(id, scroll = true) {
    const r = runs[id];
    const c = event.choices.find((x) => x.id === id);
    shown = id;
    table();
    const box = $('.ms-compare');
    box.hidden = false;
    const name = c ? c.name : 'Your own values';
    const label = (k) => OWN[k]?.[0].split(',')[0] || k;
    const places = r.places.filter((p) => Math.abs(p.delta_max_depth_m) >= 0.005 || Math.abs(p.delta_area_km2) >= 0.005).sort((x, y) => x.delta_max_depth_m - y.delta_max_depth_m);
    if (!maps) {
      box.innerHTML = `<header><div><h2></h2><p class="vals"></p></div><div class="links"><a class="tomap">Compare on the map</a></div></header>
        <div class="ms-maps"><figure><figcaption>As it is</figcaption><div class="ma"></div></figure><figure><figcaption>With the change</figcaption><div class="mb"></div></figure><figure><figcaption>Difference in depth</figcaption><div class="md"></div></figure></div>
        <div class="ms-keys">${depthKey()}<div class="depth-key">${DROPS.map(([n, col]) => `<span><i style="background:${col}"></i>${n}</span>`).join('')}</div></div><div class="two ms-say"></div>`;
      maps = ['.ma', '.mb', '.md'].map((s) => new CityMap(box.querySelector(s), { labels: false }));
    }
    box.querySelector('h2').textContent = name;
    box.querySelector('.vals').textContent = Object.entries(r.values).map(([k, v]) => `${label(k)}: ${num(event[k] ?? 0, 0)} to ${num(v, 0)}`).join('. ');
    box.querySelector('.tomap').href = `/urban-twin?preset=${encodeURIComponent(event.id)}&compare=${encodeURIComponent(r.result.scenario_id)}`;
    box.querySelector('.ms-say').innerHTML = `<div><h3>What changed</h3>${r.explanation.map((t) => `<p class="why">${esc(t)}</p>`).join('') || '<p class="why">Nothing measurable.</p>'}
        ${c ? `<h3 style="margin-top:20px">Why it may help, or not</h3><p class="why">${esc(c.why)}</p><h3 style="margin-top:20px">What the model leaves out</h3><p class="why">${esc(c.limits)}</p>` : ''}</div>
      <div><h3>Known flooding spots</h3>${places.length ? `<div class="scroll"><table><thead><tr><th>Place</th><th class="num">Deepest before, cm</th><th class="num">After</th><th class="num">Change</th></tr></thead><tbody>${places.slice(0, 8).map((p) => `<tr><th>${esc(p.name)}</th><td class="num">${num(p.baseline_max_depth_m * 100, 0)}</td><td class="num">${num(p.alternate_max_depth_m * 100, 0)}</td><td class="num">${signed(p.delta_max_depth_m * 100, 0)}</td></tr>`).join('')}</tbody></table></div>` : '<p class="why">No measurable change at these places.</p>'}</div>`;
    if (scroll) box.scrollIntoView({ behavior: 'smooth', block: 'start' });
    await Promise.all([[r.baseline.raster_png_data_url, 'Modelled depth without the change'], [r.result.raster_png_data_url, `Modelled depth with the change: ${name}`], [r.difference_png_data_url, `Difference in modelled depth: largest fall ${num(-r.largest_drop_m * 100, 0)} cm, largest rise ${num(r.largest_rise_m * 100, 0)} cm`]].map((a, i) => maps[i].update(...a))).catch((err) => fail(err.message));
  }

  function own() {
    const keys = Object.keys(OWN).filter((k) => opts.limits[k] && !(k === 'rainfall_intensity_mm_hr' && event.id === 'michaung_replay'));
    $('.own-form').innerHTML = `<div class="own-grid">${keys.map((k) => slider({ id: `own-${k}`, label: OWN[k][0], min: opts.limits[k][0], max: opts.limits[k][1], step: OWN[k][1], value: event[k] ?? 0 })).join('')}</div>${keys.includes('rainfall_intensity_mm_hr') ? '' : '<p class="small muted">The recorded rain of the cyclone is not adjustable.</p>'}<p class="small muted">Reservoir releases are research assumptions, not advice on operating a reservoir.</p><button type="submit" class="primary" disabled>Run with these values</button>`;
    ctl = Object.fromEntries(keys.map((k) => [k, bindSlider(root, `own-${k}`)]));
  }

  return () => { disposed = true; job?.abort(); };
}
