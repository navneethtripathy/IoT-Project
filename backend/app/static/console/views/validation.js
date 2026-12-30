import { api, esc, num, stamp, sourceName, showError } from '../lib.js';
import { Chart } from '../chart.js';

const METHODS = [
  ['locf', 'Hold last value', 'past readings'],
  ['causal_trend', 'Extend last trend', 'past readings'],
  ['twin_online', 'Twin, during the outage', 'past readings'],
  ['linear_interpolation', 'Straight line', 'both sides'],
  ['twin_bridged', 'Twin, after recovery', 'both sides'],
];

export function mount(root) {
  let disposed = false;
  const charts = [];
  const chart = (node, o) => { const c = new Chart(node, o); charts.push(c); return c; };
  root.innerHTML = `<div class="head"><div><h1>Accuracy and calibration</h1><p>How far the twin is from the readings, how well it fills gaps, and how to calibrate it to a real outlet.</p></div></div>
    <section class="live" style="margin-top:0"><p class="msg">Loading live accuracy…</p></section>
    <section class="block"><header><div><h2>Model run against stored readings</h2><p>The model starts from one reading and runs freely over the latest unbroken stretch, without seeing the later readings.</p></div><button type="button" class="again">Score again</button></header><div class="two free"></div></section>
    <section class="block bench"><p class="msg">Loading benchmark…</p></section>
    <section class="block"><header><div><h2>Calibrate an outlet</h2><p>Fill the tank, shut the inflow, let it drain, and enter the time and level of each reading. The fit finds the outlet coefficient k. It is used only if it explains at least 95 % of the variation.</p></div></header>
      <div class="split"><form class="stack">
        <label class="field"><span>Tank</span><select id="ct"></select></label>
        <label class="field"><span>Readings: seconds, level in cm, one pair per line</span><textarea id="cr" spellcheck="false" placeholder="0, 40.0&#10;30, 31.4&#10;60, 24.1"></textarea></label>
        <label class="check"><input type="checkbox" id="ca"> Use the result in the live twin</label>
        <div class="row"><button type="submit" class="primary">Fit coefficient</button><button type="button" class="reset">Restore design value</button></div>
        <p class="small muted active-k"></p></form>
        <div><div class="fit"><p class="note">The fitted curve appears here next to your readings.</p></div></div></div></section>`;
  const $ = (s) => root.querySelector(s);
  let tanks = [];

  async function live() {
    try { ({ tanks } = await api('/api/twin/state')); } catch (err) { showError($('.live'), err); return; }
    if (disposed) return;
    $('.live').innerHTML = `<div class="scroll"><table><caption>Next-reading error: each reading compared with what the twin predicted just before it arrived</caption>
      <thead><tr><th>Tank</th><th class="num">Readings</th><th class="num">MAE, cm</th><th class="num">RMSE, cm</th><th class="num">Bias, cm</th><th class="num">Largest, cm</th><th>Readings came from</th></tr></thead><tbody>${tanks.map((t) => {
      const a = t.accuracy;
      return `<tr><th>${esc(t.short_name)}</th><td class="num">${a.sample_count}</td>${['mae_cm', 'rmse_cm', 'bias_cm', 'max_error_cm'].map((k) => `<td class="num">${num(a[k], 3)}</td>`).join('')}<td>${esc(sourceName(t.telemetry_source))}</td></tr>`;
    }).join('')}</tbody></table></div>${tanks.some((t) => t.telemetry_source !== 'OBSERVED') ? '<p class="note small" style="margin-top:10px">These readings are simulated, so this shows that the twin works as built. It is not evidence about the physical tanks.</p>' : ''}`;
    if (!$('#ct').options.length) $('#ct').innerHTML = tanks.map((t) => `<option value="${t.tank_id}">${esc(t.short_name)}</option>`).join('');
    showK();
  }

  async function free() {
    $('.free').innerHTML = tanks.map((t) => `<article data-id="${t.tank_id}"><h3>${esc(t.short_name)}</h3><p class="small muted m"></p><div class="c"></div></article>`).join('');
    await Promise.all(tanks.map(async (t) => {
      const box = $(`.free [data-id="${t.tank_id}"]`);
      try {
        const r = await api(`/api/tank/compare?tank_id=${t.tank_id}&limit=300`);
        if (disposed) return;
        const m = r.multi_step_prediction;
        box.querySelector('.m').textContent = `MAE ${num(m.mae_cm, 3)} cm over ${m.sample_count} ${sourceName(r.data_source)} readings, ending ${stamp(m.segment_end_timestamp)}.${r.discontinuities_isolated ? ` Starts after the last of ${r.discontinuities_isolated} breaks (outage or level reset) in the window.` : ''}`;
        const all = [...r.measured_levels_cm, ...r.predicted_levels_cm];
        const lo = Math.max(0, Math.floor(Math.min(...all) - 1));
        const hi = Math.min(t.max_height_cm, Math.ceil(Math.max(...all) + 1));
        const x = r.times_sec.map((v) => v / 60);
        chart(box.querySelector('.c'), { height: 220 }).update({
          label: `${t.short_name}: free-running model and measured level`,
          x: { min: 0, max: x[x.length - 1], label: 'minutes', tipFormat: (v) => `${num(v, 1)} min` },
          y: { min: lo, max: hi, label: 'cm', unit: 'cm', digits: 2 },
          series: [{ name: 'Model', color: 'var(--water)', points: x.map((v, i) => [v, r.predicted_levels_cm[i]]) }, { name: 'Measured', kind: 'dots', color: 'var(--ink-2)', points: x.map((v, i) => [v, r.measured_levels_cm[i]]) }],
          caption: `Axis from ${lo} to ${hi} cm`,
        });
      } catch (err) { if (!disposed) showError(box.querySelector('.c'), err); }
    }));
  }

  async function bench() {
    let d;
    try { d = await api('/api/experiments/validation'); } catch (err) { showError($('.bench'), err); return; }
    if (disposed) return;
    const v = d.twin;
    if (!v) { $('.bench').innerHTML = '<h2>Gap reconstruction benchmark</h2><p class="note">No results stored. Run <code>python experiments/run_twin_validation.py</code>.</p>'; return; }
    const ref = v.reference;
    $('.bench').innerHTML = `<header><div><h2>Gap reconstruction benchmark</h2><p>A simulated tank with known truth, ${num(ref.sensor_noise_std_cm)} cm sensor noise, an outlet up to ${num(100 * Math.max(...ref.outlet_coefficient_errors), 0)} % off its calibration, and inflow changes the twin is not told about. Readings are removed for a while and each method fills the gap.</p></div>
      <div class="seg" role="group" aria-label="Inflow meter"><button type="button" data-i="metered" aria-pressed="true">Inflow metered</button><button type="button" data-i="not_metered" aria-pressed="false">No inflow meter</button></div></header>
      <div class="scroll tbl"></div><p class="note small" style="margin-top:12px"></p>`;
    const draw = (kind) => {
      const rows = v.gap_reconstruction.filter((g) => g.inflow.replace(' ', '_') === kind);
      const best = (g, side) => Math.min(...METHODS.filter((m) => m[2] === side).map(([k]) => g.methods[k].mae_cm));
      $('.bench .tbl').innerHTML = `<table><caption>Mean absolute error in cm. Bold is the best in its group.</caption><thead><tr><th>Method</th><th>Uses</th>${rows.map((g) => `<th class="num">${g.gap_sec} s gap</th>`).join('')}</tr></thead><tbody>${METHODS.map(([k, n, side]) => `<tr><th>${n}</th><td class="muted">${side}</td>${rows.map((g) => { const m = g.methods[k].mae_cm; return `<td class="num ${m === best(g, side) ? 'best' : ''}">${num(m, 3)}</td>`; }).join('')}</tr>`).join('')}</tbody></table>`;
      const t = v.tracking[kind];
      $('.bench .note').textContent = `While readings arrive, the twin's error is ${num(t.twin.mae_cm, 3)} cm against ${num(t.raw_sensor.mae_cm, 3)} cm for the raw sensor, and its 95 % range contains the true level ${num(t.interval_95_coverage_pct)} % of the time.`;
    };
    $('.bench').addEventListener('click', (e) => {
      const b = e.target.closest('[data-i]');
      if (!b) return;
      root.querySelectorAll('[data-i]').forEach((q) => q.setAttribute('aria-pressed', q === b));
      draw(b.dataset.i);
    });
    draw('metered');
  }

  async function showK() {
    try {
      const c = await api(`/api/twin/${$('#ct').value}/calibration`);
      if (!disposed) { $('.active-k').textContent = c.is_calibrated ? `In use: k = ${num(c.active_k, 3)} from calibration. Design value: ${num(c.design_k, 3)}.` : `In use: the design value, k = ${num(c.design_k, 3)}.`; $('.reset').disabled = !c.is_calibrated; }
    } catch { /* shown by the live table */ }
  }

  $('#ct').addEventListener('change', showK);
  $('.again').addEventListener('click', free);
  $('.reset').addEventListener('click', async () => {
    try { await api(`/api/twin/${$('#ct').value}/calibration`, { method: 'DELETE' }); showK(); } catch (err) { showError($('.fit'), err); }
  });
  root.querySelector('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const rows = $('#cr').value.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => l.split(/[\s,;]+/).map(Number));
    if (rows.length < 3 || rows.some((r) => r.length !== 2 || r.some(Number.isNaN))) {
      $('.fit').innerHTML = '<p class="msg error" role="alert">Enter at least three lines, each with a time in seconds and a level in cm, such as “30, 31.4”.</p>';
      return;
    }
    try {
      const r = await api('/api/tank/calibrate', { method: 'POST', body: { tank_id: $('#ct').value, times_sec: rows.map((x) => x[0]), levels_cm: rows.map((x) => x[1]), apply: $('#ca').checked } });
      if (disposed) return;
      $('.fit').innerHTML = `<p style="margin-bottom:12px">k = ${num(r.calibrated_k, 3)}, explaining ${num(100 * r.r_squared, 1)} % of the variation with an RMSE of ${num(r.rmse_cm, 2)} cm. ${r.applied ? '<span class="s-good">Now used by the live twin.</span>' : esc(r.rejected_reason || 'Not applied to the live twin.')}</p><div class="c"></div>`;
      const xm = Math.max(...r.times_sec);
      chart($('.fit .c'), { height: 260 }).update({
        label: 'Drain test: readings and fitted curve',
        x: { min: 0, max: xm, label: 'seconds' },
        y: { min: 0, max: Math.ceil(Math.max(...r.measured_levels_cm, ...r.fitted_levels_cm) / 5) * 5, label: 'cm', unit: 'cm', digits: 2 },
        series: [{ name: 'Fitted curve', color: 'var(--water)', points: r.times_sec.map((v, i) => [v, r.fitted_levels_cm[i]]) }, { name: 'Your readings', kind: 'dots', color: 'var(--ink)', points: r.times_sec.map((v, i) => [v, r.measured_levels_cm[i]]) }],
      });
      showK();
    } catch (err) { showError($('.fit'), err); }
  });

  live().then(() => { if (!disposed && tanks.length) free(); });
  bench();
  return () => { disposed = true; charts.forEach((c) => c.destroy()); };
}
