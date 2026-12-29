import { api, esc, num, duration, poll, sourceName, stamp, outdated } from '../lib.js';
import { Chart } from '../chart.js';
import { TankDrawing } from '../tank.js';
import { CityMap, depthKey } from '../citymap.js';
import { chartConfig } from './twin.js';
import { DEMOS, GUIDES, startGuide } from '../guide.js';

const WINDOW_MIN = 10;
const AHEAD_SEC = 1800;
const STEADY = 0.15; // cm/min; slower than this is within what sensor noise can produce

const trend = (r) => (r === null ? '' : Math.abs(r) < STEADY ? 'Steady' : `${r > 0 ? 'Rising' : 'Falling'} ${num(Math.abs(r))} cm a minute`);
const about = (sec) => (sec < 60 ? 'less than a minute' : sec < 5400 ? `about ${Math.round(sec / 60)} min` : `about ${num(sec / 3600)} h`);

// The next level the forecast crosses, as { sec, name } or null.
function nextCrossing(t, f) {
  if (!f?.available || t.estimated_level_cm === null) return null;
  const c = f.time_to_threshold_sec;
  const all = [['warning', 'the warning level', t.warn_threshold_cm], ['critical', 'the critical level', t.crit_threshold_cm], ['overflow', 'the rim', t.max_height_cm]];
  const hit = all.find(([k, , cm]) => c[k] !== null && c[k] > 0 && t.estimated_level_cm < cm);
  return hit ? { sec: c[hit[0]], name: hit[1], key: hit[0] } : null;
}
const spilling = (t) => t.estimated_level_cm !== null && t.estimated_level_cm >= t.max_height_cm - 0.05 && t.inflow_cm3_s > t.outflow_cm3_s;

function concerns(tanks, forecasts, nodes, services) {
  const out = [];
  const add = (sev, text, href, link) => out.push({ sev, text, href, link });
  for (const t of tanks) {
    const f = forecasts[t.tank_id];
    const h = t.estimated_level_cm;
    if (h !== null) {
      if (spilling(t)) add(2, `${t.short_name} is overflowing.`, '#twin', 'Look at the tank');
      else if (h >= t.crit_threshold_cm) add(2, `${t.short_name} is above its critical level.`, '#twin', 'Look at the tank');
      else if (h >= t.warn_threshold_cm) add(1, `${t.short_name} is above its warning level.`, '#twin', 'Look at the tank');
      const n = nextCrossing(t, f);
      if (n && n.sec < 600) add(1, `${t.short_name} reaches ${n.name} in ${about(n.sec)} if the inflow stays as it is.`, '#scenarios', 'Try a change');
    }
    if (t.sync_state === 'diverged') add(2, `${t.short_name} has had no reading for ${duration(t.reading_age_sec)}. Its estimate is no longer reliable.`, '#system', 'Check the node');
    else if (t.sync_state === 'estimating') add(1, `${t.short_name} ${t.sensor_fault ? 'has a sensor that returns no usable echo' : `has sent no reading for ${duration(t.reading_age_sec)}`}. The level shown comes from the model.`, '#twin', 'See the estimate');
    else if (t.sync_state === 'unsynced') add(1, `${t.short_name} has not reported yet.`, '#system', 'Check the node');
    if (t.diagnosis.code === 'outlet_restricted') add(1, `${t.short_name} drains more slowly than its calibration predicts. The outlet may be blocked, or water enters past the meter.`, '#twin', 'See the diagnosis');
    if (t.diagnosis.code === 'unexplained_loss') add(1, `${t.short_name} loses more water than its calibration predicts. It may leak.`, '#twin', 'See the diagnosis');
    const m = t.operating_mode;
    if (m.set_aside && Date.now() - new Date(m.set_aside_last) < 60000) add(1, `A simulated node is also reporting as ${t.short_name}. Its readings are set aside, because the tank follows a physical node.`, '#twin', 'Operating mode');
  }
  for (const n of nodes.filter((x) => x.freshness_state === 'invalid' && !tanks.some((t) => t.node_id === x.node_id))) add(1, `${n.node_id} sends unusable readings.`, '#system', 'Check the node');
  const s = services?.services;
  if (s?.mqtt_broker && s.mqtt_broker.status !== 'connected') add(2, 'The MQTT broker is not connected, so no reading can arrive.', '#system', 'See the system');
  if (s?.influxdb && !['disabled', 'connected', 'starting'].includes(s.influxdb.status)) add(1, `${s.influxdb.detail || 'InfluxDB is not in use'}. Readings are kept in SQLite.`, '#system', 'See the system');
  return out.sort((a, b) => b.sev - a.sev);
}

function sentence(tanks, forecasts) {
  const say = (list, one, two) => (list.length === tanks.length ? `Both tanks ${two}` : `${list[0].short_name} ${one}`);
  const known = tanks.filter((t) => t.estimated_level_cm !== null);
  if (!known.length) return 'Waiting for the first readings.';
  const over = known.filter(spilling);
  if (over.length) return `${say(over, 'is overflowing', 'are overflowing')}.`;
  const crit = known.filter((t) => t.estimated_level_cm >= t.crit_threshold_cm);
  if (crit.length) return `${say(crit, 'is above its critical level', 'are above their critical levels')}.`;
  const warn = known.filter((t) => t.estimated_level_cm >= t.warn_threshold_cm);
  if (warn.length) return `${say(warn, 'is above its warning level', 'are above their warning levels')}.`;
  const lost = tanks.filter((t) => t.sync_state !== 'synced');
  if (lost.length) return `Levels are below the alarms, but ${lost.length === tanks.length ? 'no sensor is' : `the sensor of ${lost[0].short_name} is not`} reporting.`;
  const soon = known.map((t) => ({ t, n: nextCrossing(t, forecasts[t.tank_id]) })).filter((x) => x.n).sort((a, b) => a.n.sec - b.n.sec)[0];
  if (soon) return `Both tanks are below their alarm levels. ${soon.t.short_name} is on course for ${soon.n.name}.`;
  return 'Both tanks are below their alarm levels, and on course to stay there.';
}

const MODE = { simulated: 'Simulated nodes', physical: 'Physical sensor nodes' };

export function mount(root) {
  let disposed = false;
  let panels = null;
  let services = null;
  const forecasts = {};
  root.innerHTML = `<div class="mc-head"><div><h1>Mission Control</h1><p class="mc-say" role="status">Reading the tanks…</p><p class="mc-sub"></p></div>
    <div class="row"><button type="button" class="tour">Take the tour</button><button type="button" class="to-demos">Demonstrations</button></div></div>
    <p class="msg error offline" role="alert" hidden></p>
    <section class="mc-tanks" aria-label="Tanks"><div class="skeleton"></div><div class="skeleton"></div></section>
    <div class="mc-lower"><section class="mc-attention"><h2>Needs attention</h2><ul class="attn now"></ul><h3 style="margin-top:28px">Recorded alerts</h3><ul class="attn past"></ul></section>
    <section class="mc-city"><h2>South Chennai, flood model</h2><p class="muted">A simulation of one storm, not the state of the city. The tanks above are not connected to it.</p>
      <div class="city"><div><div class="map"></div>${depthKey()}</div><div class="facts"><div class="skeleton"></div></div></div></section></div>
    <section class="block demos-block"><header><div><h2>Demonstrations</h2><p>Each one runs the real system: it changes the simulated tanks or starts a flood model run, then waits for the result. You can stop at any step.</p></div></header><div class="demos">${DEMOS.map((id) => `<button type="button" data-demo="${id}"><b>${esc(GUIDES[id].name)}</b><span>${esc(GUIDES[id].about)} ${esc(GUIDES[id].length)}.</span></button>`).join('')}</div><p class="msg error demo-err" role="alert" hidden></p></section>`;
  const $ = (s) => root.querySelector(s);

  function build(tanks) {
    $('.mc-tanks').innerHTML = tanks.map((t) => `<article class="panel mc-tank" data-id="${t.tank_id}"><header><h2>${esc(t.short_name)}</h2><span class="tag link"></span></header>
      <div class="sec"></div><div class="mc-read"><p class="level"></p><p class="level-sub" style="margin-bottom:0"></p><p class="mc-trend"></p><p class="mc-next"></p>
      <dl class="kv eng" style="margin-top:14px"></dl>
      <div class="links"><a href="#twin">Look inside</a><a href="#scenarios">Try a change</a></div></div><div class="hist"></div></article>`).join('');
    panels = tanks.map((t) => {
      const node = $(`[data-id="${t.tank_id}"]`);
      return { id: t.tank_id, node, drawing: new TankDrawing(node.querySelector('.sec'), t), chart: new Chart(node.querySelector('.hist'), { height: 210 }) };
    });
  }

  function render(tanks, nodes) {
    for (const t of tanks) {
      const p = panels.find((x) => x.id === t.tank_id);
      const q = (s) => p.node.querySelector(s);
      const known = t.estimated_level_cm !== null;
      const f = forecasts[t.tank_id];
      const cls = !known ? '' : t.estimated_level_cm >= t.crit_threshold_cm ? 's-crit' : t.estimated_level_cm >= t.warn_threshold_cm ? 's-warn' : '';
      q('.level').innerHTML = known ? `<span class="${cls}">${num(t.estimated_level_cm)}</span> <small>cm</small>` : '<small>no level yet</small>';
      q('.level-sub').textContent = known ? `${num(t.estimated_level_pct, 0)} % full, give or take ${num(1.96 * t.sigma_cm)} cm` : '';
      q('.mc-trend').textContent = trend(t.net_rate_cm_min);
      const n = nextCrossing(t, f);
      q('.mc-next').innerHTML = !known ? '' : spilling(t) ? '<strong class="s-crit">Water is going over the rim.</strong>'
        : n ? `Reaches <strong>${n.name}</strong> in <strong>${about(n.sec)}</strong> if the inflow stays as it is.`
          : f?.available ? `${t.estimated_level_cm >= t.warn_threshold_cm ? 'Stays in the alarm range' : 'Reaches no alarm level'} in the next ${AHEAD_SEC / 60} minutes at this inflow.` : '';
      const [dot, word] = { synced: ['good', 'Reporting'], estimating: ['warn', 'No reading'], diverged: ['crit', 'Silent'], unsynced: ['', 'Waiting'] }[t.sync_state];
      q('.link').innerHTML = `<i class="dot ${dot}"></i>${word}${t.reading_age_sec === null ? '' : t.sync_state === 'synced' ? `, ${duration(t.reading_age_sec)} ago` : ` for ${duration(t.reading_age_sec)}`} · ${esc(sourceName(t.telemetry_source))}`;
      q('.kv').innerHTML = known ? [['Measured', t.measured_level_cm === null ? 'no reading' : `${num(t.measured_level_cm, 2)} cm`], [`Inflow, ${t.inflow_basis}`, `${num(t.inflow_cm3_s)} cm³/s`], ['Outflow, modelled', `${num(t.outflow_cm3_s)} cm³/s`], ['Standard deviation', `${num(t.sigma_cm, 2)} cm`]].map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('') : '';
      p.drawing.update({ level: t.estimated_level_cm, sigma: t.sigma_cm || 0, measured: t.measured_level_cm, inflow: t.inflow_cm3_s, outflow: t.outflow_cm3_s, overflowing: spilling(t) });
    }
    const say = sentence(tanks, forecasts);
    if ($('.mc-say').textContent !== say) $('.mc-say').textContent = say;
    const modes = [...new Set(tanks.map((t) => MODE[t.operating_mode.mode]).filter(Boolean))];
    $('.mc-sub').textContent = modes.length === 1 ? `${modes[0]}. ${modes[0] === MODE.simulated ? 'No hardware is connected; the readings come from software that behaves like the bench.' : ''}` : modes.length ? tanks.map((t) => `${t.short_name}: ${(MODE[t.operating_mode.mode] || 'no feed yet').toLowerCase()}`).join('. ') : '';
    const c = concerns(tanks, forecasts, nodes, services);
    const html = c.length ? c.map((x) => `<li><i class="dot ${x.sev === 2 ? 'crit' : 'warn'}"></i><span>${esc(x.text)}</span><a href="${x.href}">${esc(x.link)}</a></li>`).join('') : '<li><i class="dot good"></i><span>Nothing at the moment.</span></li>';
    if ($('.now').innerHTML !== html) $('.now').innerHTML = html;
  }

  async function refresh() {
    try {
      const [{ tanks }, nodes] = await Promise.all([api('/api/twin/state'), api('/api/nodes/freshness')]);
      if (disposed) return;
      const first = !panels;
      if (first) build(tanks);
      root.latest = tanks;
      if (first || tanks.some((t) => outdated(t, forecasts[t.tank_id]))) await charts();
      if (disposed) return;
      render(tanks, nodes);
      $('.offline').hidden = true;
    } catch (err) {
      if (disposed) return;
      $('.offline').hidden = false;
      $('.offline').textContent = `${err.message} ${panels ? 'What you see is from the last update.' : 'Trying again.'}`;
      if (!panels) $('.mc-say').textContent = 'The state of the tanks is unknown.';
    }
  }

  async function charts() {
    if (!root.latest) return;
    await Promise.all(root.latest.map(async (t) => {
      try {
        const [h, f] = await Promise.all([api(`/api/twin/${t.tank_id}/history?minutes=${WINDOW_MIN}`), api(`/api/twin/${t.tank_id}/forecast?horizon_sec=${AHEAD_SEC}`)]);
        if (disposed) return;
        forecasts[t.tank_id] = f;
        const near = { ...f, points: (f.points || []).filter((p) => p.t_sec <= (WINDOW_MIN * 60) / 2) };
        panels.find((x) => x.id === t.tank_id).chart.update(chartConfig(t, h, near, WINDOW_MIN, new Date(), WINDOW_MIN / 2));
      } catch { /* the state poll reports connection problems */ }
    }));
  }

  async function alerts() {
    try {
      const { alerts: a } = await api('/api/alerts?limit=6');
      if (disposed) return;
      $('.past').innerHTML = a.length ? a.slice().reverse().slice(0, 5).map((x) => `<li><i class="dot ${{ critical: 'crit', warning: 'warn' }[x.alert_level] || 'good'}"></i><span>${esc(x.message)}</span><span class="small muted nowrap">${stamp(x.timestamp)}</span></li>`).join('') : '<li><i class="dot"></i><span class="muted">None since the server started.</span></li>';
      services = await api('/api/services/status');
    } catch { /* reported by the state poll */ }
  }

  async function city() {
    const map = new CityMap($('.map'));
    let id = 'heavy_rainfall';
    try { id = localStorage.getItem('civictwin_scenario') || id; } catch { /* default */ }
    try {
      const [list] = await Promise.all([api('/api/urban/scenarios/list'), map.update(null, 'Map of south Chennai')]);
      if (disposed) return;
      if (!list.some((s) => s.id === id)) id = 'heavy_rainfall';
      $('.facts').innerHTML = `<label class="field"><span>Storm</span><select>${list.map((s) => `<option value="${esc(s.id)}" ${s.id === id ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label><div class="res" role="status" style="margin-top:14px"></div>`;
      let turn = 0;
      const run = async () => {
        const mine = ++turn;
        const pick = $('.facts select').value;
        $('.res').innerHTML = '<p class="msg">Running the flood model…</p>';
        try {
          const r = await api('/api/urban/scenario', { method: 'POST', body: { scenario_id: pick } });
          const e = await api(`/api/urban/exposure?scenario_id=${encodeURIComponent(pick)}&threshold_m=0.15&include_geojson=false`);
          if (disposed || mine !== turn) return;
          const s = r.summary;
          await map.update(r.raster_png_data_url, `Modelled water depth for ${r.scenario.name}`);
          $('.res').innerHTML = `<dl class="kv"><dt>Built-up land in water</dt><dd>${num(s.urban_inundated_area_km2)} km²</dd><dt>Mean depth there</dt><dd>${num(s.mean_flooded_urban_depth_m, 2)} m</dd><dt>Mapped buildings in more than 15 cm</dt><dd>${num(e.buildings.exposed_count, 0)}</dd></dl>
            <div class="links" style="margin-top:14px"><a href="/urban-twin?preset=${encodeURIComponent(pick)}">Open the map</a><a href="#mitigation">What could help</a></div><p class="small muted" style="margin-top:14px">150 m grid. Depths have not been checked against surveyed floods.</p>`;
        } catch (err) { if (!disposed && mine === turn) $('.res').innerHTML = `<p class="msg error" role="alert">${esc(err.message)}</p>`; }
      };
      $('.facts select').addEventListener('change', () => { try { localStorage.setItem('civictwin_scenario', $('.facts select').value); } catch { /* not remembered */ } run(); });
      run();
    } catch (err) { if (!disposed) $('.facts').innerHTML = `<p class="msg error" role="alert">${esc(err.message)}</p>`; }
  }

  const begin = async (id) => {
    try { $('.demo-err').hidden = true; await startGuide(id); } catch (err) { $('.demo-err').textContent = err.message; $('.demo-err').hidden = false; }
  };
  $('.tour').addEventListener('click', () => begin('tour'));
  $('.to-demos').addEventListener('click', () => { $('.demos-block').scrollIntoView({ behavior: 'smooth' }); $('.demos button').focus({ preventScroll: true }); });
  $('.demos').addEventListener('click', (e) => { const id = e.target.closest('[data-demo]')?.dataset.demo; if (id) begin(id); });

  city();
  const stops = [poll(refresh, 2000), poll(charts, 5000), poll(alerts, 6000)];
  return () => { disposed = true; stops.forEach((s) => s()); (panels || []).forEach((p) => p.chart.destroy()); };
}
