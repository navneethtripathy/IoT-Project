import { api, esc, num, duration, poll, sourceName, stamp } from '../lib.js';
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

function kv(t) {
  const q = (v) => (v === null ? 'n/a' : `${num(v)} cm³/s`);
  const rows = [
    ['Measured', t.measured_level_cm === null ? 'no reading' : `${num(t.measured_level_cm, 2)} cm`],
    [t.inflow_basis === 'inferred' ? 'Inflow, inferred' : 'Inflow, metered', q(t.inflow_cm3_s)],
    ['Outflow, modelled', q(t.outflow_cm3_s)],
    ['Level change', t.net_rate_cm_min === null ? 'n/a' : `${t.net_rate_cm_min > 0 ? '+' : ''}${num(t.net_rate_cm_min, 2)} cm/min`],
    ['Settles at', t.equilibrium_level_cm === null ? 'n/a' : t.equilibrium_level_cm > t.max_height_cm ? 'overflows' : `${num(t.equilibrium_level_cm)} cm`],
    ['Stored', t.volume_cm3 === null ? 'n/a' : `${num(t.volume_cm3 / 1000, 2)} of ${num(t.capacity_cm3 / 1000, 1)} L`],
  ];
  return rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('');
}

const minutes = (iso, now) => (new Date(iso) - now) / 60000;

export function chartConfig(t, history, forecast, windowMin, now) {
  const pts = history.points.map((p) => ({ ...p, x: minutes(p.t, now) }));
  const ahead = windowMin / 3;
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

export function mount(root) {
  let windowMin = 15;
  let mode = 'drawing';
  let panels = null;
  let stop3d = [];
  let disposed = false;

  root.innerHTML = `<div class="head"><div><h1>Tank twin</h1>
    <p>Two virtual tanks kept in step with the bench. Blue is the twin's estimate; the white line is what the probe measured.</p></div>
    <div class="row"><div class="seg" role="group" aria-label="Tank view"><button type="button" data-mode="drawing" aria-pressed="true">Section</button><button type="button" data-mode="3d" aria-pressed="false">3D</button></div>
    <div class="seg" role="group" aria-label="Chart period">${WINDOWS.map((w) => `<button type="button" data-w="${w}" aria-pressed="${w === windowMin}">${w} min</button>`).join('')}</div></div></div>
    <div class="two tanks"><p class="msg">Loading tank state…</p></div>
    <section class="block"><header><div><h2>Water balance</h2><p>Volumes since the twin started. The correction is water the readings showed the model had missed; a growing one points to a leak, a blockage or a meter fault.</p></div></header><div class="scroll balance"></div></section>
    <section class="block"><header><div><h2>Recovered outages</h2><p>When readings return, the estimate made during the outage is compared with the first new reading, then corrected back across the gap.</p></div></header><div class="gaps"></div></section>
    <section class="block bench" hidden><header><div><h2>Simulated bench</h2><p>The nodes reporting now are software. These controls change their water supply or break their link, so you can watch the twin respond.</p></div></header>
      <div class="row"><label class="sr" for="cond">Bench condition</label><select id="cond" style="width:auto;min-width:260px">${CONDITIONS.map(([v, n]) => `<option value="${v}">${n}</option>`).join('')}</select><button type="button" class="apply">Apply to both tanks</button></div>
      <div class="scroll" style="margin-top:16px"><table><thead><tr><th>Node</th><th>Fault</th></tr></thead><tbody class="faults"></tbody></table></div>
      <p class="msg bench-msg" role="status"></p></section>`;
  const $ = (s) => root.querySelector(s);

  function build(tanks) {
    $('.tanks').innerHTML = tanks.map((t) => `<article data-id="${t.tank_id}"><h2>${esc(t.short_name)}</h2><p class="small muted">${esc(t.context)}. ${t.diameter_cm} cm wide, ${t.max_height_cm} cm deep.</p>
      <div class="tank-top"><div><div class="sec"></div><div class="stage3d" hidden></div></div><div><p class="level"></p><p class="level-sub"></p><p class="tank-state"></p><dl class="kv"></dl><p class="small diag" style="margin-top:12px"></p></div></div>
      <div class="hist"></div><p class="small muted fc"></p></article>`).join('');
    panels = tanks.map((t) => {
      const node = $(`article[data-id="${t.tank_id}"]`);
      return { id: t.tank_id, node, drawing: new TankDrawing(node.querySelector('.sec'), t), chart: new Chart(node.querySelector('.hist')), three: null };
    });
    $('.faults').innerHTML = tanks.map((t) => `<tr><td>${esc(t.node_id)}</td><td><div class="row">${[['sensor_fault', 'Lose the echo'], ['disconnect', 'Cut the power'], ['network_down', 'Drop the network'], ['reconnect', 'Restore']]
      .map(([a, n]) => `<button type="button" data-node="${esc(t.node_id)}" data-act="${a}">${n}</button>`).join('')}</div></td></tr>`).join('');
  }

  function render(tanks) {
    for (const t of tanks) {
      const p = panels.find((q) => q.id === t.tank_id);
      const q = (s) => p.node.querySelector(s);
      const known = t.estimated_level_cm !== null;
      q('.level').innerHTML = known ? `${num(t.estimated_level_cm)} <small>cm</small>` : '<small>no level yet</small>';
      q('.level-sub').innerHTML = known ? `± ${num(1.96 * t.sigma_cm)} cm, ${num(t.estimated_level_pct, 0)} % full${alarm(t)}` : '';
      q('.tank-state').innerHTML = stateText(t);
      q('.kv').innerHTML = kv(t);
      const d = t.diagnosis;
      q('.diag').className = `small diag ${['outlet_restricted', 'unexplained_loss'].includes(d.code) ? 's-warn' : 'muted'}`;
      q('.diag').textContent = d.code === 'no_data' ? '' : `${d.text}${d.code === 'outlet_restricted' && d.effective_k ? ` Outlet behaves like k = ${num(d.effective_k, 2)} instead of ${num(t.drainage_k, 2)}.` : ''}`;
      const s = {
        level: t.estimated_level_cm, sigma: t.sigma_cm || 0, measured: t.measured_level_cm, inflow: t.inflow_cm3_s, outflow: t.outflow_cm3_s,
        overflowing: known && t.estimated_level_cm >= t.max_height_cm - 0.05 && t.inflow_cm3_s > t.outflow_cm3_s,
      };
      p.drawing.update(s);
      if (p.three) p.three.update(s);
    }
    $('.balance').innerHTML = `<table><thead><tr><th>Tank</th><th class="num">In, L</th><th class="num">Out, L</th><th class="num">Overflow, L</th><th class="num">Storage change, L</th><th class="num">Correction, L</th><th class="num">Unaccounted, L</th></tr></thead><tbody>${tanks.map((t) => {
      const w = t.water_balance;
      const c = (k, d = 2) => `<td class="num">${w ? num(w[k] / 1000, d) : 'n/a'}</td>`;
      return `<tr><th>${esc(t.short_name)}</th>${c('inflow_cm3')}${c('outflow_cm3')}${c('overflow_cm3')}${c('storage_change_cm3')}${c('assimilation_correction_cm3')}${c('closure_error_cm3', 3)}</tr>`;
    }).join('')}</tbody></table>`;
    $('.bench').hidden = !tanks.some((t) => t.telemetry_source === 'PYTHON_SIMULATED');
  }

  async function refreshState() {
    try {
      const { tanks } = await api('/api/twin/state');
      if (disposed) return;
      const first = !panels;
      if (first) build(tanks);
      root.latest = tanks;
      render(tanks);
      root.querySelector('.offline')?.remove();
      if (first) refreshCharts();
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
        p.chart.update(chartConfig(t, h, f, windowMin, new Date()));
        p.node.querySelector('.fc').textContent = forecastText(f, t);
        gapRows.push(...g.gaps.map((x) => ({ ...x, name: t.short_name })));
      } catch { /* the state poll reports connection problems */ }
    }));
    if (disposed) return;
    gapRows.sort((a, b) => b.end.localeCompare(a.end));
    $('.gaps').innerHTML = gapRows.length ? `<div class="scroll"><table><thead><tr><th>Tank</th><th>Readings returned</th><th class="num">Outage</th><th class="num">Points estimated</th><th class="num">Estimate minus reading, cm</th></tr></thead><tbody>${gapRows.slice(0, 12)
      .map((g) => `<tr><th>${esc(g.name)}</th><td>${stamp(g.end)}</td><td class="num">${duration(g.duration_sec)}</td><td class="num">${g.estimated_points}</td><td class="num">${num(g.terminal_error_cm, 2)}</td></tr>`).join('')}</tbody></table></div>`
      : '<p class="note">No outages since the server started.</p>';
  }

  async function show3d(on) {
    for (const p of panels || []) {
      p.node.querySelector('.sec').hidden = on;
      const stage = p.node.querySelector('.stage3d');
      stage.hidden = !on;
      if (on && !p.three) {
        try {
          const { Tank3D } = await import('../tank3d.js');
          p.three = await Tank3D.create(stage, root.latest.find((t) => t.tank_id === p.id));
          stop3d.push(() => p.three.destroy());
        } catch (err) { stage.innerHTML = `<p class="msg">3D view unavailable: ${esc(err.message)}</p>`; }
      }
    }
    if (panels && root.latest) render(root.latest);
  }

  root.addEventListener('click', async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    const press = (sel) => root.querySelectorAll(sel).forEach((x) => x.setAttribute('aria-pressed', x === b));
    if (b.dataset.w) { windowMin = Number(b.dataset.w); press('[data-w]'); refreshCharts(); }
    if (b.dataset.mode && b.dataset.mode !== mode) { mode = b.dataset.mode; press('[data-mode]'); show3d(mode === '3d'); }
    const path = b.dataset.act ? `/api/showcase/node/${b.dataset.node}/${b.dataset.act}` : b.classList.contains('apply') ? `/api/showcase/scenario/${$('#cond').value}` : null;
    if (path) {
      try {
        await api(path, { method: 'POST' });
        $('.bench-msg').textContent = b.dataset.act ? `Sent to ${b.dataset.node}: ${b.textContent.toLowerCase()}. It takes effect with the next simulated reading.` : 'Condition sent to both simulated nodes.';
      } catch (err) { $('.bench-msg').textContent = err.message; }
    }
  });

  const stops = [poll(refreshState, 2000), poll(refreshCharts, 5000)];
  return () => { disposed = true; stops.forEach((s) => s()); stop3d.forEach((s) => s()); (panels || []).forEach((p) => p.chart.destroy()); };
}
