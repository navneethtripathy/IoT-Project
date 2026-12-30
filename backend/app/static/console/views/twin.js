import { api, esc, num, duration, poll, sourceName, stamp, outdated } from '../lib.js';
import { Chart } from '../chart.js';
import { TankDrawing } from '../tank.js';

const WINDOWS = [5, 15, 60];
const CONDITIONS = [
  ['normal', 'Design inflow, 30 % full'],
  ['heavy_surge', 'Inflow surge'],
  ['drainage_obstruction', 'Partly blocked outlets'],
  ['warning_breach', 'Start above the warning level'],
  ['critical_inundation', 'Start above the critical level'],
  ['return_to_normal', 'Design inflow, keep levels'],
];

function stateText(t) {
  const age = t.reading_age_sec;
  if (t.sync_state === 'unsynced') return '<strong>Waiting for the first reading.</strong> Nothing has arrived from this node yet.';
  if (t.sync_state === 'synced') return `<strong>Tracking live readings.</strong> Last one ${duration(age)} ago from a ${esc(sourceName(t.telemetry_source))}.`;
  const why = t.sensor_fault ? `The probe has returned no usable echo for ${duration(age)}.` : `No reading for ${duration(age)}.`;
  if (t.sync_state === 'estimating') return `<strong class="s-warn">Estimating.</strong> ${why} The level shown comes from the model.`;
  return `<strong class="s-crit">Estimate no longer reliable.</strong> ${why} The uncertainty is now too wide to act on.`;
}

function alarm(t) {
  const h = t.estimated_level_cm;
  if (h === null) return '';
  if (h >= t.crit_threshold_cm) return ' <span class="s-crit">above critical</span>';
  if (h >= t.warn_threshold_cm) return ' <span class="s-warn">above warning</span>';
  return '';
}

function kv(t, all) {
  const q = (v) => (v === null ? 'n/a' : `${num(v)} cm³/s`);
  const rows = [
    ['Measured by the probe', t.measured_level_cm === null ? 'no reading' : `${num(t.measured_level_cm, 2)} cm`],
    [t.inflow_basis === 'inferred' ? 'Inflow, inferred' : 'Inflow, metered', q(t.inflow_cm3_s)],
    ['Outflow, modelled', q(t.outflow_cm3_s)],
    ['Level change', t.net_rate_cm_min === null ? 'n/a' : `${t.net_rate_cm_min > 0 ? '+' : ''}${num(t.net_rate_cm_min, 2)} cm/min`],
    ['Settles at', t.equilibrium_level_cm === null ? 'n/a' : t.equilibrium_level_cm > t.max_height_cm ? 'overflows' : `${num(t.equilibrium_level_cm)} cm`],
    ['Stored', t.volume_cm3 === null ? 'n/a' : `${num(t.volume_cm3 / 1000, 2)} of ${num(t.capacity_cm3 / 1000, 1)} L`],
  ];
  return (all ? rows : rows.slice(0, 3)).map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('');
}

const minutes = (iso, now) => (new Date(iso) - now) / 60000;

export function chartConfig(t, history, forecast, windowMin, now, ahead = windowMin / 3) {
  const pts = history.points.map((p) => ({ ...p, x: minutes(p.t, now) }));
  const lim = 2.5 * Math.max(10, t.reporting_interval_sec) / 60;
  const est = [];
  const band = [];
  const regions = [];
  pts.forEach((p, i) => {
    if (i && p.x - pts[i - 1].x > lim * 1.5) est.push(null);
    est.push([p.x, p.estimated_cm]);
    band.push([p.x, Math.max(0, p.estimated_cm - 1.96 * p.sigma_cm), Math.min(t.max_height_cm, p.estimated_cm + 1.96 * p.sigma_cm)]);
    if (p.kind === 'gap_estimate') {
      const last = regions[regions.length - 1];
      const from = i ? pts[i - 1].x : p.x;
      if (last && last.x1 >= from - 1e-6) last.x1 = p.x; else regions.push({ x0: from, x1: p.x, label: 'no reading' });
    }
  });
  const series = [
    { name: 'Twin estimate', color: 'var(--water)', points: est },
    { name: 'Measured', color: 'var(--ink-2)', kind: 'dots', points: pts.filter((p) => p.measured_cm !== null).map((p) => [p.x, p.measured_cm]) },
  ];
  const bridged = pts.filter((p) => p.bridged_cm !== undefined).map((p) => [p.x, p.bridged_cm]);
  if (bridged.length) {
    const split = [];
    bridged.forEach((p, i) => { if (i && p[0] - bridged[i - 1][0] > lim) split.push(null); split.push(p); });
    series.push({ name: 'Recovered after the gap', color: 'var(--compare)', points: split });
  }
  const bands = [{ color: 'var(--water)', points: band }];
  if (forecast.available) {
    const f = forecast.points.map((p) => ({ ...p, x: p.t_sec / 60 }));
    series.push({ name: 'Forecast', color: 'var(--water)', dash: '4 4', points: f.map((p) => [p.x, p.level_cm]) });
    bands.push({ color: 'var(--water)', points: f.map((p) => [p.x, p.lower_cm, p.upper_cm]) });
  }
  return {
    label: `${t.short_name}: water level over the last ${windowMin} minutes with forecast`,
    x: {
      min: -windowMin, max: ahead, label: 'minutes from now',
      format: (v) => (v === 0 ? 'now' : `${v > 0 ? '+' : '−'}${num(Math.abs(v), Number.isInteger(+v.toFixed(3)) ? 0 : 1)}`),
      tipFormat: (v) => stamp(now.getTime() + v * 60000),
    },
    y: { min: 0, max: t.max_height_cm, label: 'cm', unit: 'cm', digits: 2 },
    series: series.map((s) => ({ ...s, points: s.points.filter((p) => !p || p[0] >= -windowMin) })),
    bands: bands.map((b) => ({ ...b, points: b.points.filter((p) => p[0] >= -windowMin) })),
    regions,
    refs: [
      { y: t.crit_threshold_cm, color: 'var(--crit)', label: 'critical' },
      { y: t.warn_threshold_cm, color: 'var(--warn)', label: 'warning' },
    ],
    vline: { x: 0 },
  };
}

function forecastText(f, t) {
  if (!f.available) return '';
  const c = f.time_to_threshold_sec;
  const next = [['critical', 'critical level'], ['warning', 'warning level']].filter(([k]) => c[k] !== null && c[k] > 0);
  if (c.overflow !== null) return `At this inflow the tank overflows in ${duration(c.overflow)}.`;
  if (next.length) return `At this inflow it reaches the ${next[0][1]} in ${duration(c[next[0][0]])}.`;
  if (t.estimated_level_cm >= t.warn_threshold_cm) return 'At this inflow the level stays in the alarm range.';
  return 'At this inflow no alarm level is reached in the forecast period.';
}

// What each part of the bench is, and its present value. Shared by the 3D view and the drawing.
const PARTS = {
  water: ['Water', (t) => (t.estimated_level_cm === null ? ['No level yet.'] : [
    `${num(t.estimated_level_cm)} cm deep, ${num(t.volume_cm3 / 1000, 1)} litres. This is the twin's estimate, not the raw reading.`,
    `The pale blue ring on the wall spans the 95 % range, ${num(1.96 * t.sigma_cm)} cm either way.`])],
  probe: ['Ultrasonic probe', (t) => [
    `Hangs ${num(t.sensor_mount_height_cm, 0)} cm above the tank floor and measures the distance down to the water.`,
    t.measured_level_cm !== null ? `Last distance ${num(t.sensor_mount_height_cm - t.measured_level_cm)} cm, so the water stood at ${num(t.measured_level_cm)} cm. The white ring marks it.` : t.sensor_fault ? 'It returns no usable echo at the moment.' : 'There is no current reading.',
    `It cannot measure anything closer than ${num(t.sensor_min_range_cm, 0)} cm, which is why it sits ${num(t.sensor_mount_height_cm - t.max_height_cm, 0)} cm above the rim.`]],
  inlet: ['Inlet pipe', (t) => [
    t.inflow_cm3_s === null ? 'Inflow is not known yet.' : `${num(t.inflow_cm3_s)} cm³/s, ${t.inflow_basis === 'inferred' ? 'worked out from the level record because the node sends no flow' : 'as reported by the flow meter'}.`,
    'Water falls freely from above the rim, so the level does not affect the inflow. The pipe run and its diameter are drawn schematically; the project documents give neither.']],
  outlet: ['Outlet', (t) => [
    t.outflow_cm3_s === null ? 'Outflow is not known yet.' : `${num(t.outflow_cm3_s)} cm³/s, from the model. There is no meter here.`,
    `A sharp-edged opening at the bottom. Outflow grows with the square root of depth: ${num(t.drainage_k, 2)} × √depth. The valve and pipe are drawn schematically, and CivicTwin-R does not control any valve.`]],
  walls: ['Tank', (t) => [
    `${num(t.diameter_cm, 2)} cm wide and ${num(t.max_height_cm, 0)} cm deep, holding ${num(t.capacity_cm3 / 1000, 1)} litres. Drawn to scale.`,
    `The rings mark the warning level at ${num(t.warn_threshold_cm)} cm and the critical level at ${num(t.crit_threshold_cm)} cm.`]],
};

const VIEW3D = 'civictwin_view';

export function mount(root) {
  let windowMin = 15;
  let mode = 'drawing';
  let panels = null;
  let rig = null;
  let disposed = false;
  let picked = ['tank_01', 'water'];
  const forecasts = {};

  root.innerHTML = `<div class="head"><div><h1>Live twin</h1>
    <p>Two virtual tanks, kept in step with the readings of the bench.</p></div></div>
    <div class="rig">
      <div class="rig-bar">
        <div class="seg" role="group" aria-label="View"><button type="button" data-mode="3d">3D</button><button type="button" data-mode="drawing">Drawing</button></div>
        <div class="seg" role="group" aria-label="Tank in view"><button type="button" data-look="both" aria-pressed="true">Both tanks</button><button type="button" data-look="tank_01" aria-pressed="false">Tank 1</button><button type="button" data-look="tank_02" aria-pressed="false">Tank 2</button></div>
        <div class="seg only3d" role="group" aria-label="Tank walls"><button type="button" data-cut="0" aria-pressed="true">Transparent</button><button type="button" data-cut="1" aria-pressed="false">Cut open</button></div>
        <div class="seg only3d" role="group" aria-label="Camera"><button type="button" data-cam="left" aria-label="Turn left">↺</button><button type="button" data-cam="right" aria-label="Turn right">↻</button><button type="button" data-cam="in" aria-label="Zoom in">+</button><button type="button" data-cam="out" aria-label="Zoom out">−</button><button type="button" data-cam="reset">Reset</button></div>
      </div>
      <div class="rig-main"><div class="stage" role="img" aria-label="The two tanks in three dimensions"></div><div class="flat"></div></div>
      <aside class="inspect" aria-label="Part details"></aside>
      <div class="rig-key"><span><i class="k-est"></i>Estimated level</span><span><i class="k-band"></i>95 % range</span><span><i class="k-meas"></i>Measured level</span><span class="only3d"><i class="k-fc"></i>Forecast, <b class="fc-min"></b> min ahead</span><span class="only3d muted">Drag to turn. Select a part to read it.</span></div>
    </div>
    <div class="row" style="justify-content:space-between;margin:36px 0 16px"><h2>Level and forecast</h2><div class="seg" role="group" aria-label="Chart period">${WINDOWS.map((w) => `<button type="button" data-w="${w}" aria-pressed="${w === windowMin}">${w} min</button>`).join('')}</div></div>
    <div class="two tanks"><div class="skeleton"></div><div class="skeleton"></div></div>
    <section class="block"><header><div><h2>Recovered outages</h2><p>When readings return, the estimate made during the outage is compared with the first new reading, then corrected back across the gap.</p></div></header><div class="gaps"></div></section>
    <section class="block modes"><header><div><h2>Where the readings come from</h2><p>Each tank follows one kind of node at a time. Readings of the other kind are stored under their own label and never reach the estimate.</p></div></header><div class="scroll mode-table"></div><p class="msg mode-msg" role="status"></p>
      <dl class="mode-list"><dt>Simulated nodes</dt><dd>Software that behaves like the bench, with sensor noise and faults.</dd><dt>Physical sensor nodes</dt><dd>ESP32 nodes publishing over MQTT. A usable physical reading takes over on its own. No hardware has been validated with this project yet.</dd><dt>Scenario simulation</dt><dd>The <a class="inline" href="#scenarios">What if</a> page starts from the live state and calculates separately. It never writes to the twin.</dd><dt>Historical replay</dt><dd>Cyclone Michaung is replayed in the <a class="inline" href="/urban-twin?preset=michaung_replay">flood model</a>. Replayed records are kept under their own zone and cannot reach a tank.</dd></dl></section>
    <section class="block eng"><header><div><h2>Water balance</h2><p>Volumes since the twin started. The correction is water the readings showed the model had missed; a growing one points to a leak, a blockage or a meter fault.</p></div></header><div class="scroll balance"></div></section>
    <section class="block eng"><header><div><h2>Sensors and filter</h2></div></header><div class="scroll sensors"></div>
      <div class="eqs"><p><code>A · dh/dt = Q_in + b − k · √h</code></p><p class="note">h is the depth, A the tank's cross-section, k the calibrated outlet coefficient and b a flow the meter does not explain. An extended Kalman filter estimates h and b together: it predicts with this equation, then corrects with each reading in proportion to how uncertain both are. During an outage only the prediction runs, so the range widens. Calibrate k under <a class="inline" href="#validation">Accuracy and calibration</a>.</p></div></section>
    <section class="block bench" hidden><header><div><h2>Simulated bench</h2><p>The nodes reporting now are software. These controls change their water supply or break their link, so you can watch the twin respond.</p></div></header>
      <div class="row"><label class="sr" for="cond">Bench condition</label><select id="cond" style="width:auto;min-width:260px">${CONDITIONS.map(([v, n]) => `<option value="${v}">${n}</option>`).join('')}</select><button type="button" class="apply">Apply to both tanks</button></div>
      <div class="scroll" style="margin-top:16px"><table><thead><tr><th>Node</th><th>Fault</th></tr></thead><tbody class="faults"></tbody></table></div>
      <p class="msg bench-msg" role="status"></p></section>`;
  const $ = (s) => root.querySelector(s);

  function build(tanks) {
    $('.flat').innerHTML = tanks.map((t) => `<div data-flat="${t.tank_id}"><h3>${esc(t.short_name)}</h3><div class="sec"></div></div>`).join('');
    $('.tanks').innerHTML = tanks.map((t) => `<article class="panel" data-id="${t.tank_id}"><h2>${esc(t.short_name)}</h2><p class="small muted">${esc(t.context)}</p>
      <div class="readout"><div><p class="level"></p><p class="level-sub"></p><p class="tank-state"></p></div><dl class="kv"></dl></div><p class="small diag"></p>
      <div class="hist"></div><p class="small muted fc"></p></article>`).join('');
    panels = tanks.map((t) => {
      const node = $(`article[data-id="${t.tank_id}"]`);
      return { id: t.tank_id, node, drawing: new TankDrawing($(`[data-flat="${t.tank_id}"] .sec`), t), chart: new Chart(node.querySelector('.hist')) };
    });
    $('.faults').innerHTML = tanks.map((t) => `<tr><td>${esc(t.node_id)}</td><td><div class="row">${[['sensor_fault', 'Lose the echo'], ['disconnect', 'Cut the power'], ['network_down', 'Drop the network'], ['reconnect', 'Restore']]
      .map(([a, n]) => `<button type="button" data-node="${esc(t.node_id)}" data-act="${a}">${n}</button>`).join('')}</div></td></tr>`).join('');
  }

  const paint = (sel, html) => { const n = $(sel); if (n.dataset.html !== html) { n.dataset.html = html; n.innerHTML = html; } };

  function inspect() {
    const t = root.latest?.find((x) => x.tank_id === picked[0]);
    if (!t) return;
    const [name, say] = PARTS[picked[1]];
    // Buttons are kept in place while values change, so that keyboard focus survives an update.
    if (!$('.inspect .part-list')) {
      $('.inspect').innerHTML = `<div class="part-list" role="group" aria-label="Part">${Object.entries(PARTS).map(([k, [n]]) => `<button type="button" data-part="${k}">${n}</button>`).join('')}</div><div class="part-text"></div>`;
    }
    root.querySelectorAll('[data-part]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.part === picked[1]));
    paint('.part-text', `<h3>${name}, ${esc(t.short_name)}</h3>${say(t).map((p) => `<p>${esc(p)}</p>`).join('')}`);
  }

  function render(tanks) {
    const all = document.documentElement.dataset.level === 'engineering';
    for (const t of tanks) {
      const p = panels.find((q) => q.id === t.tank_id);
      const q = (s) => p.node.querySelector(s);
      const known = t.estimated_level_cm !== null;
      q('.level').innerHTML = known ? `${num(t.estimated_level_cm)} <small>cm</small>` : '<small>no level yet</small>';
      q('.level-sub').innerHTML = known ? `± ${num(1.96 * t.sigma_cm)} cm, ${num(t.estimated_level_pct, 0)} % full${alarm(t)}` : '';
      q('.tank-state').innerHTML = stateText(t);
      q('.kv').innerHTML = kv(t, all);
      const d = t.diagnosis;
      const odd = ['outlet_restricted', 'unexplained_loss'].includes(d.code);
      q('.diag').className = `small diag ${odd ? 's-warn' : 'muted eng'}`;
      q('.diag').textContent = d.code === 'no_data' ? '' : `${d.text}${d.code === 'outlet_restricted' && d.effective_k ? ` Outlet behaves like k = ${num(d.effective_k, 2)} instead of ${num(t.drainage_k, 2)}.` : ''}`;
      const f = forecasts[t.tank_id];
      const end = f?.available ? f.points[f.points.length - 1] : null;
      const s = {
        level: t.estimated_level_cm, sigma: t.sigma_cm || 0, measured: t.measured_level_cm, inflow: t.inflow_cm3_s ?? 0, outflow: t.outflow_cm3_s ?? 0,
        overflowing: known && t.estimated_level_cm >= t.max_height_cm - 0.05 && t.inflow_cm3_s > t.outflow_cm3_s,
      };
      p.drawing.update({ ...s, inflow: t.inflow_cm3_s, outflow: t.outflow_cm3_s });
      rig?.update(t.tank_id, {
        ...s, fault: t.sensor_fault, silent: !t.sensor_fault && t.sync_state !== 'synced',
        forecast: end && { level: end.level_cm, lower: end.lower_cm, upper: end.upper_cm },
        title: `<b>${esc(t.short_name)}</b>${known ? `${num(t.estimated_level_cm)} cm` : 'no level'}${s.overflowing ? '<em class="s-crit">overflowing</em>' : t.sensor_fault ? '<em class="s-warn">no echo, estimated</em>' : t.sync_state !== 'synced' ? '<em class="s-warn">no reading, estimated</em>' : odd ? `<em class="s-warn">${d.code === 'outlet_restricted' ? 'drains slowly' : 'loses water'}</em>` : ''}`,
      });
    }
    inspect();
    $('.stage').setAttribute('aria-label', `The two tanks in three dimensions. ${tanks.map((t) => `${t.short_name}: ${t.estimated_level_cm === null ? 'no level' : `${num(t.estimated_level_cm)} cm`}`).join('. ')}`);
    $('.balance').innerHTML = `<table><thead><tr><th>Tank</th><th class="num">In, L</th><th class="num">Out, L</th><th class="num">Overflow, L</th><th class="num">Storage change, L</th><th class="num">Correction, L</th><th class="num">Unaccounted, L</th></tr></thead><tbody>${tanks.map((t) => {
      const w = t.water_balance;
      const c = (k, d = 2) => `<td class="num">${w ? num(w[k] / 1000, d) : 'n/a'}</td>`;
      return `<tr><th>${esc(t.short_name)}</th>${c('inflow_cm3')}${c('outflow_cm3')}${c('overflow_cm3')}${c('storage_change_cm3')}${c('assimilation_correction_cm3')}${c('closure_error_cm3', 3)}</tr>`;
    }).join('')}</tbody></table>`;
    $('.sensors').innerHTML = `<table><thead><tr><th>Tank</th><th>Last reading</th><th class="num">Every</th><th class="num">Used</th><th class="num">No usable echo</th><th class="num">Rejected as outliers</th><th class="num">Out of order</th><th class="num">k in use</th><th class="num">Unexplained flow b, cm³/s</th></tr></thead><tbody>${tanks.map((t) => {
      const c = t.counters;
      return `<tr><th>${esc(t.short_name)}</th><td>${t.last_reading_at ? stamp(t.last_reading_at) : 'none'}</td><td class="num">${duration(t.reporting_interval_sec)}</td><td class="num">${c.assimilated}</td><td class="num">${c.invalid_readings}</td><td class="num">${c.rejected_outliers}</td><td class="num">${c.ignored_out_of_order}</td><td class="num">${num(t.drainage_k, 3)}</td><td class="num">${num(t.diagnosis.unmodelled_flow_cm3_s, 2)}</td></tr>`;
    }).join('')}</tbody></table>`;
    paint('.mode-table', `<table><thead><tr><th>Tank</th><th>Follows</th><th>Since</th><th>Set aside</th></tr></thead><tbody>${tanks.map((t) => {
      const m = t.operating_mode;
      return `<tr><th>${esc(t.short_name)}</th><td><div class="seg" role="group" aria-label="${esc(t.short_name)} follows">${[['simulated', 'Simulated node'], ['physical', 'Physical node']].map(([k, n]) => `<button type="button" data-tank="${t.tank_id}" data-follow="${k}" aria-pressed="${m.mode === k}">${n}</button>`).join('')}</div></td><td>${m.since ? `${stamp(m.since)}<br><span class="small muted">${esc(m.reason)}</span>` : 'No reading yet'}</td><td>${m.set_aside ? `${m.set_aside} from a ${esc(sourceName(m.set_aside_source))}` : 'none'}</td></tr>`;
    }).join('')}</tbody></table>`);
    $('.bench').hidden = !tanks.some((t) => t.telemetry_source === 'PYTHON_SIMULATED');
  }

  async function refreshState() {
    try {
      const { tanks } = await api('/api/twin/state');
      if (disposed) return;
      const first = !panels;
      if (first) build(tanks);
      root.latest = tanks;
      if (first) { let v; try { v = localStorage.getItem(VIEW3D); } catch { /* default */ } show(v || '3d'); refreshCharts(); }
      if (tanks.some((t) => outdated(t, forecasts[t.tank_id]))) await refreshCharts();
      if (disposed) return;
      render(tanks);
      root.querySelector('.offline')?.remove();
    } catch (err) {
      if (disposed) return;
      if (!panels) { $('.tanks').innerHTML = `<p class="msg error" role="alert">${esc(err.message)} Retrying.</p>`; return; }
      if (!$('.offline')) $('.head').insertAdjacentHTML('afterend', `<p class="msg error offline" role="alert">${esc(err.message)} The values below are from the last update.</p>`);
    }
  }

  async function refreshCharts() {
    if (!panels || !root.latest) return;
    const gapRows = [];
    await Promise.all(root.latest.map(async (t) => {
      try {
        const [h, f, g] = await Promise.all([
          api(`/api/twin/${t.tank_id}/history?minutes=${windowMin}`),
          api(`/api/twin/${t.tank_id}/forecast?horizon_sec=${(windowMin / 3) * 60}`),
          api(`/api/twin/${t.tank_id}/gaps`),
        ]);
        if (disposed) return;
        const p = panels.find((q) => q.id === t.tank_id);
        forecasts[t.tank_id] = f;
        p.chart.update(chartConfig(t, h, f, windowMin, new Date()));
        p.node.querySelector('.fc').textContent = forecastText(f, t);
        gapRows.push(...g.gaps.map((x) => ({ ...x, name: t.short_name })));
      } catch { /* the state poll reports connection problems */ }
    }));
    if (disposed) return;
    $('.fc-min').textContent = num(windowMin / 3, windowMin % 3 ? 1 : 0);
    gapRows.sort((a, b) => b.end.localeCompare(a.end));
    $('.gaps').innerHTML = gapRows.length ? `<div class="scroll"><table><thead><tr><th>Tank</th><th>Readings returned</th><th class="num">Outage</th><th class="num">Points estimated</th><th class="num">Estimate minus reading, cm</th></tr></thead><tbody>${gapRows.slice(0, 12)
      .map((g) => `<tr><th>${esc(g.name)}</th><td>${stamp(g.end)}</td><td class="num">${duration(g.duration_sec)}</td><td class="num">${g.estimated_points}</td><td class="num">${num(g.terminal_error_cm, 2)}</td></tr>`).join('')}</tbody></table></div>`
      : '<p class="note">No outages since the server started.</p>';
  }

  // Shows the 3D scene or the drawing. Without WebGL the drawing carries the same values.
  async function show(next) {
    mode = next;
    const box = $('.rig');
    const set = () => { box.dataset.mode = mode; root.querySelectorAll('[data-mode]').forEach((x) => { if (x.tagName === 'BUTTON') x.setAttribute('aria-pressed', x.dataset.mode === mode); }); };
    set();
    const fallback = (why) => {
      if (disposed) return;
      rig = null;
      mode = 'drawing';
      set();
      box.querySelector('[data-mode="3d"]').disabled = true;
      box.insertAdjacentHTML('afterend', `<p class="msg no3d" role="status">The 3D view is not available in this browser (${esc(why)}). The drawing shows the same values.</p>`);
    };
    if (mode === '3d' && !rig) {
      try {
        const { Rig3D } = await import('../rig3d.js');
        const r = await Rig3D.create($('.stage'), root.latest, { onSelect: (tank, part) => { picked = [tank, part]; inspect(); }, onLost: () => fallback('the graphics driver stopped') });
        if (disposed) { r.destroy(); return; }
        rig = r;
        render(root.latest);
      } catch (err) { fallback(err.message); }
    }
  }

  root.addEventListener('click', async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    const press = (sel) => root.querySelectorAll(sel).forEach((x) => x.setAttribute('aria-pressed', x === b));
    const d = b.dataset;
    if (d.w) { windowMin = Number(d.w); press('[data-w]'); refreshCharts().then(() => root.latest && render(root.latest)); }
    if (d.mode && d.mode !== mode) { try { localStorage.setItem(VIEW3D, d.mode); } catch { /* not remembered */ } show(d.mode); }
    if (d.look) {
      press('[data-look]');
      rig?.look(d.look);
      root.querySelectorAll('[data-flat]').forEach((n) => { n.hidden = d.look !== 'both' && n.dataset.flat !== d.look; });
      if (d.look !== 'both') { picked = [d.look, picked[1]]; inspect(); }
    }
    if (d.cut) { press('[data-cut]'); rig?.setCut(d.cut === '1'); }
    if (d.cam && rig) ({ left: () => rig.turn(-0.4), right: () => rig.turn(0.4), in: () => rig.zoom(0.8), out: () => rig.zoom(1.25), reset: () => rig.look(rig.view) })[d.cam]();
    if (d.part) { picked = [picked[0], d.part]; inspect(); }
    if (d.follow) {
      try {
        await api(`/api/twin/${d.tank}/mode`, { method: 'PUT', body: { mode: d.follow } });
        $('.mode-msg').textContent = `Tank ${Number(d.tank.slice(-2))} now follows its ${d.follow} node.${d.follow === 'physical' ? ' The estimate waits for the first physical reading.' : ''}`;
        refreshState();
      } catch (err) { $('.mode-msg').textContent = err.message; }
    }
    const path = d.act ? `/api/showcase/node/${d.node}/${d.act}` : b.classList.contains('apply') ? `/api/showcase/scenario/${$('#cond').value}` : null;
    if (path) {
      try {
        await api(path, { method: 'POST' });
        window.dispatchEvent(new Event('benchchange'));
        $('.bench-msg').textContent = d.act ? `Sent to ${d.node}: ${b.textContent.toLowerCase()}. It takes effect with the next simulated reading.` : 'Condition sent to both simulated nodes.';
      } catch (err) { $('.bench-msg').textContent = err.message; }
    }
  });
  const relevel = () => root.latest && panels && render(root.latest);
  window.addEventListener('levelchange', relevel);

  const stops = [poll(refreshState, 2000), poll(refreshCharts, 5000)];
  return () => { disposed = true; window.removeEventListener('levelchange', relevel); stops.forEach((s) => s()); rig?.destroy(); (panels || []).forEach((p) => p.chart.destroy()); };
}
