import { api, esc, num, duration, slider, bindSlider } from '../lib.js';
import { Chart } from '../chart.js';
import { TankDrawing } from '../tank.js';

export function mount(root) {
  let disposed = false;
  const charts = [];
  root.innerHTML = '<p class="msg">Loading scenarios…</p>';

  (async () => {
    let opts;
    let tanks;
    try {
      [opts, { tanks }] = await Promise.all([api('/api/twin/scenarios'), api('/api/twin/state')]);
    } catch (err) { if (!disposed) root.innerHTML = `<p class="msg error" role="alert">${esc(err.message)}</p>`; return; }
    if (!disposed) build(opts, tanks);
  })();

  function build(opts, tanks) {
    const rd = opts.rainfall_defaults;
    root.innerHTML = `<div class="head"><div><h1>What if</h1><p>A scenario simulation, separate from the live twin. Change the water supply, the outlets or the rain and see what both tanks would do. The dashed line is the same start at design inflow with clear outlets. Nothing here changes the bench or the live estimate.</p></div></div>
      <div class="split"><form class="stack">
        <label class="field"><span>Start from</span><select id="preset">${opts.presets.map((p) => `<option value="${esc(p.id)}" ${p.id === 'surge' ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}<option value="custom">Custom</option></select></label>
        <p class="small muted preset-note"></p>
        ${tanks.map((t) => `<fieldset data-id="${t.tank_id}"><legend>${esc(t.short_name)}</legend>
          <label class="field"><span>Starting level</span><select class="start"><option value="live">Current level of the twin</option><option value="level">Set by hand</option>${opts.reservoirs.map((r) => `<option value="res:${esc(r.name)}">${esc(r.name)} reservoir, ${num(r.fill_pct, 0)} % full</option>`).join('')}</select></label>
          ${slider({ id: `${t.tank_id}-lv`, label: 'Level, cm', min: 0, max: t.max_height_cm, step: 0.5, value: (t.estimated_level_cm ?? 0).toFixed(1) })}
          ${slider({ id: `${t.tank_id}-q`, label: 'Inflow, cm³/s', min: 0, max: 100, step: 0.5, value: t.design_inflow_cm3_s })}
          ${slider({ id: `${t.tank_id}-o`, label: 'Outlet opening, %', min: 0, max: 100, step: 1, value: 100 })}</fieldset>`).join('')}
        <fieldset><legend>Rain</legend><label class="check"><input type="checkbox" id="rain"> Add Cyclone Michaung rainfall</label>
          <div class="stack rain-opts" hidden><p class="small muted">${num(opts.rainfall.total_mm)} mm over six days, from ERA5 reanalysis rather than a rain gauge.</p>
          ${slider({ id: 'area', label: 'Catchment feeding each tank, cm²', min: 50, max: 2000, step: 10, value: rd.catchment_area_cm2 })}
          ${slider({ id: 'coef', label: 'Share of rain that runs off, %', min: 0, max: 100, step: 5, value: rd.runoff_coefficient * 100 })}
          ${slider({ id: 'comp', label: 'Storm time compressed by', min: 60, max: 1440, step: 30, value: rd.time_compression })}</div></fieldset>
        <fieldset><legend>Run</legend>
          ${slider({ id: 'cascade', label: 'Share of Tank 1 outflow piped into Tank 2, %', min: 0, max: 100, step: 5, value: 0 })}
          ${slider({ id: 'dur', label: 'Duration, minutes', min: 2, max: 120, step: 1, value: 20 })}</fieldset>
      </form>
      <div class="out"><p class="msg error run-err" role="alert" hidden></p>
        <div class="row" style="margin-bottom:16px"><button type="button" class="primary play">Play</button><input type="range" class="scrub" min="0" max="600" value="0" aria-label="Scenario time" style="flex:1;min-width:160px"><span class="now-t nowrap" style="min-width:90px;text-align:right"></span></div>
        <div class="two">${tanks.map((t) => `<article data-out="${t.tank_id}"><h2>${esc(t.short_name)}</h2><div class="sec" style="max-width:280px"></div><div class="c"></div></article>`).join('')}</div>
        <div class="scroll sum" style="margin-top:24px"></div><p class="small muted foot" style="margin-top:12px"></p></div></div>`;
    const $ = (s) => root.querySelector(s);
    const ctl = {};
    let result = null;
    let time = 0;
    let playing = null;
    let timer = null;
    let seq = 0;

    const custom = () => { $('#preset').value = 'custom'; describe(); };
    const later = () => { clearTimeout(timer); timer = setTimeout(run, 180); };
    for (const t of tanks) {
      const box = $(`fieldset[data-id="${t.tank_id}"]`);
      const start = box.querySelector('.start');
      const setStart = (v) => { ctl[t.tank_id].level.set(v); start.value = 'level'; later(); };
      ctl[t.tank_id] = {
        start,
        level: bindSlider(root, `${t.tank_id}-lv`, () => { start.value = 'level'; later(); }),
        q: bindSlider(root, `${t.tank_id}-q`, () => { custom(); later(); }),
        o: bindSlider(root, `${t.tank_id}-o`, () => { custom(); later(); }),
        drawing: new TankDrawing($(`[data-out="${t.tank_id}"] .sec`), t, { onDrag: (v) => { stop(); seek(0); setStart(v); } }),
        chart: new Chart($(`[data-out="${t.tank_id}"] .c`), { height: 220 }),
      };
      charts.push(ctl[t.tank_id].chart);
      start.addEventListener('change', later);
    }
    const shared = Object.fromEntries(['area', 'coef', 'comp', 'cascade', 'dur'].map((k) => [k, bindSlider(root, k, later)]));
    $('#rain').addEventListener('change', () => { $('.rain-opts').hidden = !$('#rain').checked; custom(); later(); });
    $('form').addEventListener('submit', (e) => e.preventDefault());
    $('#preset').addEventListener('change', () => { applyPreset(); later(); });

    function describe() {
      const p = opts.presets.find((q) => q.id === $('#preset').value);
      $('.preset-note').textContent = p ? p.description : 'Your own combination of settings.';
    }
    function applyPreset() {
      const p = opts.presets.find((q) => q.id === $('#preset').value);
      describe();
      if (!p) return;
      for (const t of tanks) {
        ctl[t.tank_id].q.set(+(t.design_inflow_cm3_s * p.inflow_factor).toFixed(1));
        ctl[t.tank_id].o.set(Math.round(p.outlet_factor * 100));
      }
      $('#rain').checked = Boolean(p.rainfall);
      $('.rain-opts').hidden = !p.rainfall;
      shared.dur.set(p.duration_sec / 60);
    }

    async function run() {
      const mine = ++seq;
      const body = { duration_sec: shared.dur.get() * 60, cascade_fraction: shared.cascade.get() / 100, tanks: {} };
      for (const t of tanks) {
        const c = ctl[t.tank_id];
        const v = { inflow_cm3_s: c.q.get(), outlet_factor: c.o.get() / 100 };
        if (c.start.value === 'level') v.initial_level_cm = c.level.get();
        if (c.start.value.startsWith('res:')) v.reservoir = c.start.value.slice(4);
        if ($('#rain').checked) v.rainfall = { catchment_area_cm2: shared.area.get(), runoff_coefficient: shared.coef.get() / 100, time_compression: shared.comp.get() };
        body.tanks[t.tank_id] = v;
      }
      $('.out').classList.add('busy');
      try {
        const r = await api('/api/twin/scenario', { method: 'POST', body });
        if (disposed || mine !== seq) return;
        result = r;
        $('.run-err').hidden = true;
        show();
      } catch (err) {
        if (disposed || mine !== seq) return;
        $('.run-err').textContent = err.message;
        $('.run-err').hidden = false;
      } finally { if (!disposed && mine === seq) $('.out').classList.remove('busy'); }
    }

    function show() {
      const { scenario: s, baseline: b } = result;
      const thin = Math.max(1, Math.floor(s.times_sec.length / 400));
      const pts = (r, id) => r.times_sec.map((x, i) => [x / 60, r.tanks[id].series.level_cm[i]]).filter((_, i, a) => i % thin === 0 || i === a.length - 1);
      for (const t of tanks) {
        const c = ctl[t.tank_id];
        if (c.start.value !== 'level') c.level.set(s.tanks[t.tank_id].summary.initial_level_cm.toFixed(1));
        c.chart.update({
          label: `${t.short_name} level in the scenario compared with design conditions`,
          x: { min: 0, max: s.duration_sec / 60, label: 'minutes', tipFormat: (v) => `${num(v, 1)} min` },
          y: { min: 0, max: t.max_height_cm, label: 'cm', unit: 'cm' },
          series: [{ name: 'Scenario', color: 'var(--water)', points: pts(s, t.tank_id) }, { name: 'Design conditions', color: 'var(--ink-3)', dash: '5 4', points: pts(b, t.tank_id) }],
          refs: [{ y: t.crit_threshold_cm, color: 'var(--crit)', label: 'critical' }, { y: t.warn_threshold_cm, color: 'var(--warn)', label: 'warning' }],
          vline: { x: Math.min(time, s.duration_sec) / 60 },
        });
      }
      const when = (v) => (v === null ? 'not reached' : v === 0 ? 'at the start' : duration(v));
      const rows = [
        ['Peak level', (q) => `${num(q.summary.peak_level_cm)} cm`],
        ['Level at the end', (q) => `${num(q.summary.final_level_cm)} cm`],
        ['Reaches warning', (q) => when(q.summary.time_to_warning_sec)],
        ['Reaches critical', (q) => when(q.summary.time_to_critical_sec)],
        ['Overflows', (q) => when(q.summary.time_to_overflow_sec)],
        ['Water spilled', (q) => `${num(q.water_balance.overflow_cm3 / 1000, 2)} L`],
        ['Water in', (q) => `${num(q.water_balance.inflow_cm3 / 1000, 2)} L`],
        ['Water out', (q) => `${num(q.water_balance.outflow_cm3 / 1000, 2)} L`],
        ['Balance error', (q) => `${num(q.water_balance.residual_pct_of_throughput, 3)} %`],
      ];
      $('.sum').innerHTML = `<table><thead><tr><th></th>${tanks.map((t) => `<th class="num">${esc(t.short_name)}</th><th class="num">at design</th>`).join('')}</tr></thead><tbody>${rows.map(([n, f]) => `<tr><th>${n}</th>${tanks.map((t) => `<td class="num">${f(s.tanks[t.tank_id])}</td><td class="num muted">${f(b.tanks[t.tank_id])}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
      $('.foot').textContent = result.note + (result.rainfall_source ? ` Rainfall: ${result.rainfall_source}.` : '');
      seek(Math.min(time, s.duration_sec));
    }

    function seek(sec) {
      time = sec;
      if (!result) return;
      const s = result.scenario;
      const i = Math.min(s.times_sec.length - 1, Math.round(sec / s.dt_sec));
      for (const t of tanks) {
        const q = s.tanks[t.tank_id].series;
        ctl[t.tank_id].drawing.update({ level: q.level_cm[i], inflow: q.inflow_cm3_s[i], outflow: q.outflow_cm3_s[i], overflowing: i > 0 && q.overflow_cm3[i] > q.overflow_cm3[i - 1] });
        const ch = ctl[t.tank_id].chart;
        if (ch.cfg) { ch.cfg.vline = { x: sec / 60 }; ch.draw(); }
      }
      $('.scrub').value = (600 * sec) / s.duration_sec;
      $('.now-t').textContent = duration(sec);
    }
    function stop() { cancelAnimationFrame(playing); playing = null; $('.play').textContent = 'Play'; }
    $('.play').addEventListener('click', () => {
      if (playing) { stop(); return; }
      if (!result) return;
      const total = result.scenario.duration_sec;
      const from = time >= total ? 0 : time;
      const t0 = performance.now();
      $('.play').textContent = 'Pause';
      const frame = (now) => {
        const at = Math.min(total, from + ((now - t0) / 15000) * total);
        seek(at);
        if (at < total) playing = requestAnimationFrame(frame); else stop();
      };
      playing = requestAnimationFrame(frame);
    });
    $('.scrub').addEventListener('input', () => { stop(); if (result) seek((Number($('.scrub').value) / 600) * result.scenario.duration_sec); });
    root.stop = () => { cancelAnimationFrame(playing); clearTimeout(timer); };

    applyPreset();
    run();
  }
  return () => { disposed = true; root.stop?.(); charts.forEach((c) => c.destroy()); };
}
