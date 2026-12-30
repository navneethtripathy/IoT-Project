import { api, esc, num, showError, slider, bindSlider } from '../lib.js';
import { Chart } from '../chart.js';

const SWEEPS = {
  rainfall_intensity_mm_hr: ['Rainfall, mm/h', 10, 110],
  drainage_efficiency_pct: ['Drainage efficiency, %', 0, 200],
  infiltration_rate_mm_hr: ['Infiltration, mm/h', 0, 30],
  initial_depth_m: ['Water already standing, m', 0, 1],
};

export function mount(root, params) {
  let disposed = false;
  const charts = [];
  root.innerHTML = '<p class="msg">Loading scenarios…</p>';
  (async () => {
    let list;
    try { list = await api('/api/urban/scenarios/list'); } catch (err) { if (!disposed) showError(root, err); return; }
    if (!disposed) build(list);
  })();

  function build(list) {
    root.innerHTML = `<div class="head"><div><h1>Model results</h1><p>Shallow-water runs over the terrain of south Chennai on a 150 m grid. Good for comparing scenarios and spotting low ground; not for the depth at one building. The depths have not been checked against surveyed floods, and nothing here shows flooding now.</p></div><div class="row"><a class="button help" href="#mitigation">What could help</a><a class="button map" href="/urban-twin">Open on the map</a></div></div>
      <div class="scroll"><table class="pickable"><caption>Select a scenario to run it</caption><thead><tr><th>Scenario</th><th class="num">Rain, mm/h</th><th class="num">Hours</th><th class="num">Drainage, %</th><th class="num">Reservoir release, cusecs</th></tr></thead><tbody>${list.map((s) => `<tr class="pick" data-id="${esc(s.id)}" aria-selected="false"><th><button type="button" class="text" style="color:var(--ink);text-align:left;white-space:normal">${esc(s.name)}</button></th><td class="num">${s.id === 'michaung_replay' ? 'as recorded' : num(s.rainfall_intensity_mm_hr, 0)}</td><td class="num">${num(s.duration_hours, 0)}</td><td class="num">${num(s.drainage_efficiency_pct, 0)}</td><td class="num">${num(s.chembarambakkam_discharge_cusecs, 0)}</td></tr>`).join('')}</tbody></table></div>
      <section class="block result"><p class="msg">Running the model…</p></section>
      <section class="block regions"><header><div><h2>By area</h2><p>Area under water deeper than the chosen depth, with the mapped buildings and roads in it.</p></div>
        <div class="row"><label class="sr" for="bt">Areas</label><select id="bt" style="width:auto"><option value="watersheds">Watersheds</option><option value="wards">Wards</option><option value="places">Known flooding spots</option></select><label class="sr" for="th">Depth threshold</label><select id="th" style="width:auto"><option value="0.05">Deeper than 5 cm</option><option value="0.15" selected>Deeper than 15 cm</option><option value="0.3">Deeper than 30 cm</option><option value="0.6">Deeper than 60 cm</option></select></div></header><div class="scroll areas"></div><button type="button" class="text more" style="margin-top:12px" hidden></button></section>
      <section class="block eng"><header><div><h2>Sensitivity</h2><p>Runs the model several times, changing one input and holding the rest at the selected scenario.</p></div></header>
        <div class="split"><form class="stack sens"><label class="field"><span>Input to vary</span><select id="sp">${Object.entries(SWEEPS).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join('')}</select></label>
          <div class="row" style="flex-wrap:nowrap"><label class="field"><span>From</span><input type="number" id="s0" step="any"></label><label class="field"><span>To</span><input type="number" id="s1" step="any"></label></div>
          ${slider({ id: 'sn', label: 'Runs', min: 3, max: 9, step: 1, value: 5 })}<button type="submit" class="primary">Run sweep</button></form><div class="sens-out"><p class="note">Each run takes a second or more.</p></div></div></section>
      <section class="block"><header><div><h2>Reports</h2><p>The selected scenario, exposure and areas at the threshold chosen above.</p></div></header><div class="row dl"></div></section>`;
    const $ = (s) => root.querySelector(s);
    let current = null;
    let turn = 0;
    let places = [];
    const boundary = () => ($('#bt').value === 'wards' ? 'wards' : 'watersheds');
    const steps = bindSlider(root, 'sn');

    async function run(id) {
      current = id;
      try { localStorage.setItem('civictwin_scenario', id); } catch { /* not remembered */ }
      const mine = ++turn;
      root.querySelectorAll('.pick').forEach((r) => r.setAttribute('aria-selected', r.dataset.id === id));
      $('.result').classList.add('busy');
      $('.help').href = `#mitigation?event=${encodeURIComponent(id)}`;
      $('.map').href = `/urban-twin?preset=${encodeURIComponent(id)}`;
      links();
      try {
        const r = await api('/api/urban/scenario', { method: 'POST', body: { scenario_id: id } });
        if (disposed || mine !== turn) return;
        places = r.location_impacts;
        const s = r.summary;
        const mb = s.mass_balance;
        const v = (k) => `${num(mb[k] / 1e6, 2)}`;
        $('.result').innerHTML = `<header><div><h2>${esc(r.scenario.name)}</h2><p>${esc(r.scenario.description)}</p></div></header><div class="two"><div><dl class="kv">
          <dt>Built-up land flooded</dt><dd>${num(s.urban_inundated_area_km2)} km²</dd><dt>Mean depth there</dt><dd>${num(s.mean_flooded_urban_depth_m, 2)} m</dd><dt>Deepest</dt><dd>${num(s.max_urban_depth_m, 2)} m</dd><dt>Water left on the ground</dt><dd>${num(s.stored_water_volume_mcm)} million m³</dd></dl><div class="exp"></div></div>
          <div><h3>Where the water went, million m³</h3><dl class="kv" style="margin-top:8px"><dt>Rain</dt><dd>${v('v_rain_m3')}</dd><dt>Released upstream</dt><dd>${v('v_upstream_m3')}</dd><dt>Standing at the start</dt><dd>${v('v_init_m3')}</dd><dt>Soaked in</dt><dd>${v('v_infil_m3')}</dd><dt>Drained</dt><dd>${v('v_drain_m3')}</dd><dt>Flowed out of the area</dt><dd>${v('v_outflow_m3')}</dd><dt>Left on the ground</dt><dd>${v('v_final_m3')}</dd><dt>Not accounted for</dt><dd>${num(mb.residual_m3, 1)} m³</dd></dl></div></div><p class="small muted" style="margin-top:14px">${esc(r.uncertainty_note || '')}</p>`;
        $('.result').classList.remove('busy');
        await areas();
      } catch (err) {
        if (disposed || mine !== turn) return;
        $('.result').classList.remove('busy');
        showError($('.result'), err);
      }
    }

    async function areas() {
      const mine = turn;
      const q = `scenario_id=${encodeURIComponent(current)}&threshold_m=${$('#th').value}`;
      links();
      $('.areas').classList.add('busy');
      try {
        const [e, a] = await Promise.all([api(`/api/urban/exposure?${q}&include_geojson=false`), api(`/api/urban/neighbourhoods?${q}&boundary_type=${boundary()}`)]);
        if (disposed || mine !== turn) return;
        const cm = num(e.depth_threshold_m * 100, 0);
        if ($('.exp')) $('.exp').innerHTML = `<h3 style="margin-top:20px">Mapped features in water deeper than ${cm} cm</h3><dl class="kv" style="margin-top:8px"><dt>Buildings</dt><dd>${num(e.buildings.exposed_count, 0)} of ${num(e.coverage.buildings_in_domain, 0)}</dd><dt>Roads</dt><dd>${num(e.roads.exposed_length_km, 0)} km</dd><dt>Bridges over wet cells</dt><dd>${num(e.bridges.intersecting_wet_cells_count, 0)}</dd></dl><p class="small muted" style="margin-top:8px">Buildings are those drawn in OpenStreetMap, which is incomplete here. In modelled water is not the same as damaged or closed.</p>`;
        $('#th').disabled = $('#bt').value === 'places';
        if ($('#bt').value === 'places') {
          $('.more').hidden = true;
          $('.areas').innerHTML = `<table><caption>Deepest modelled water around places with a record of flooding</caption><thead><tr><th>Place</th><th class="num">Ground level, m</th><th class="num">Flooded, km²</th><th class="num">Mean depth, m</th><th class="num">Deepest, m</th><th>Why it floods</th></tr></thead><tbody>${[...places].sort((x, y) => y.modeled_max_depth_m - x.modeled_max_depth_m).map((p) => `<tr><th>${esc(p.name)}</th><td class="num">${num(p.dsm_elevation_m)}</td><td class="num">${num(p.inundated_area_km2, 2)}</td><td class="num">${num(p.modeled_mean_depth_m, 2)}</td><td class="num">${num(p.modeled_max_depth_m, 2)}</td><td class="muted" style="min-width:240px">${esc(p.primary_hazard)}</td></tr>`).join('')}</tbody></table>`;
          return;
        }
        const rows = a.regions.filter((r) => r.in_computational_domain).sort((x, y) => y.inundated_area_km2 - x.inundated_area_km2);
        const draw = (n) => {
          $('.areas').innerHTML = `<table><thead><tr><th>Area</th><th class="num">Flooded, km²</th><th class="num">Share of area, %</th><th class="num">Mean depth, m</th><th class="num">Deepest, m</th><th class="num">Buildings</th><th class="num">Roads, km</th></tr></thead><tbody>${rows.slice(0, n).map((r) => `<tr><th>${esc(r.name)}</th><td class="num">${num(r.inundated_area_km2, 2)}</td><td class="num">${num(r.inundated_pct_of_in_domain)}</td><td class="num">${num(r.mean_depth_m, 2)}</td><td class="num">${num(r.max_depth_m, 2)}</td><td class="num">${num(r.exposed_buildings_count, 0)}</td><td class="num">${num(r.exposed_roads_km)}</td></tr>`).join('')}</tbody></table>`;
          $('.more').hidden = rows.length <= 10;
          $('.more').textContent = n > 10 ? 'Show the first 10' : `Show all ${rows.length}`;
          $('.more').onclick = () => draw(n > 10 ? 10 : rows.length);
        };
        draw(10);
      } catch (err) { if (!disposed && mine === turn) showError($('.areas'), err); } finally { if (!disposed && mine === turn) $('.areas').classList.remove('busy'); }
    }

    function links() {
      const id = encodeURIComponent(current);
      const q = `scenario_id=${id}&boundary_type=${boundary()}&threshold_m=${$('#th').value}`;
      $('.dl').innerHTML = `<a class="button" href="/api/urban/report/pdf?${q}">PDF report</a><a class="button" href="/api/urban/report/csv?${q}">CSV tables</a><a class="button" href="/api/urban/scenario/${id}/export?fmt=geojson">Flood outline, GeoJSON</a><a class="button" href="/api/urban/scenario/${id}/export?fmt=summary">Summary, JSON</a>`;
    }

    const range = () => { const [, a, b] = SWEEPS[$('#sp').value]; $('#s0').value = a; $('#s1').value = b; };
    $('#sp').addEventListener('change', range);
    range();
    $('.sens').addEventListener('submit', async (e) => {
      e.preventDefault();
      const p = $('#sp').value;
      const btn = $('.sens button[type=submit]');
      btn.disabled = true;
      $('.sens-out').innerHTML = '<p class="msg" role="status">Running the model…</p>';
      try {
        const r = await api('/api/urban/sensitivity', { method: 'POST', body: { parameter: p, min_val: Number($('#s0').value), max_val: Number($('#s1').value), steps: steps.get(), base_scenario_id: current, threshold_m: Number($('#th').value) } });
        if (disposed) return;
        $('.sens-out').innerHTML = '<div class="two"><div class="a"></div><div class="b"></div></div>';
        const xs = r.points.map((q) => q.parameter_value);
        const mk = (sel, key, cap, unit) => {
          const vals = r.points.map((q) => q[key]);
          const c = new Chart($(sel), { height: 220 });
          charts.push(c);
          c.update({ label: cap, caption: cap, x: { min: xs[0], max: xs[xs.length - 1], label: SWEEPS[p][0], format: (v) => num(v, Number.isInteger(v) ? 0 : 1) }, y: { min: 0, max: Math.max(...vals) * 1.1 || 1, label: unit, unit }, series: [{ name: cap, color: 'var(--water)', points: xs.map((v, i) => [v, vals[i]]) }] });
        };
        mk('.a', 'urban_inundated_area_km2', 'Built-up land flooded', 'km²');
        mk('.b', 'max_urban_depth_m', 'Deepest water', 'm');
      } catch (err) { if (!disposed) showError($('.sens-out'), err); } finally { if (!disposed) btn.disabled = false; }
    });
    root.querySelector('.pickable').addEventListener('click', (e) => { const id = e.target.closest('.pick')?.dataset.id; if (id) run(id); });
    $('#bt').addEventListener('change', areas);
    $('#th').addEventListener('change', areas);
    let want = params.get('scenario');
    try { want ??= localStorage.getItem('civictwin_scenario'); } catch { /* default */ }
    run((list.find((s) => s.id === want) || list.find((s) => s.id === 'heavy_rainfall') || list[0]).id);
  }
  return () => { disposed = true; charts.forEach((c) => c.destroy()); };
}
