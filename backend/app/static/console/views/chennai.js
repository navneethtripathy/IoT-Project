import { api, esc, num, poll, showError } from '../lib.js';
import { Chart } from '../chart.js';

export function mount(root) {
  let disposed = false;
  let charts = [];
  root.innerHTML = `<div class="head"><div><h1>Rainfall and reservoirs</h1><p>The Chennai records behind the scenarios. These are historical data, not live feeds.</p></div></div>
    <section class="storm"><p class="msg">Loading rainfall…</p></section>
    <section class="block res"><p class="msg">Loading reservoirs…</p></section>
    <section class="block arg"><p class="msg">Loading rain gauges…</p></section>`;
  const $ = (s) => root.querySelector(s);
  let stop = () => {};

  async function storm() {
    try {
      const d = await api('/api/urban/historical/michaung');
      if (disposed) return;
      const day = (i) => { const [, m, dd] = d.records[Math.min(d.records.length - 1, Math.max(0, Math.round(i)))].timestamp_local.slice(0, 10).split('-'); return `${+dd} ${m === '12' ? 'Dec' : m}`; };
      const when = (i) => `${day(i)}, ${d.records[Math.min(d.records.length - 1, Math.max(0, Math.round(i)))].timestamp_local.slice(11, 16)}`;
      const n = d.records.length;
      $('.storm').innerHTML = `<header style="margin-bottom:16px"><h2>${esc(d.event_name)}</h2><p class="muted">${num(d.cumulative_mm)} mm in ${n} hours, peaking at ${num(d.peak_hourly_mm_hr)} mm in one hour. ${esc(d.provenance)}.</p></header>
        <div class="two"><div class="h"></div><div class="t"></div></div>
        <div class="row" style="margin-top:20px"><a class="button" href="/urban-twin?preset=michaung_replay&play=1">Watch the storm in the flood model</a></div>
        <div class="eng"><h3 style="margin-top:28px">Replay into the telemetry pipeline</h3><p class="note">Sends the storm hour by hour through ingestion as its own zone, marked as historical replay. It does not touch the tank readings.</p>
        <div class="row" style="margin-top:12px"><button type="button" data-r="start?interval_sec=0.5">Start</button><button type="button" data-r="step">One hour</button><button type="button" data-r="stop">Stop</button><button type="button" data-r="reset">Reset</button><span class="muted rs" role="status"></span></div></div>`;
      const x = (label) => ({ min: -0.5, max: n - 0.5, label, ticks: [0, 24, 48, 72, 96, 120], format: day, tipFormat: when });
      const a = new Chart($('.h'), { height: 220 });
      a.update({ label: 'Hourly rainfall', caption: 'Rain per hour', x: x('local time'), y: { min: 0, max: 30, label: 'mm', unit: 'mm' }, series: [{ name: 'Rain in the hour', kind: 'bar', color: 'var(--water)', points: d.records.map((r, i) => [i, r.hourly_precipitation_mm]) }] });
      const b = new Chart($('.t'), { height: 220 });
      b.update({ label: 'Cumulative rainfall', caption: 'Total so far', x: x('local time'), y: { min: 0, max: 400, label: 'mm', unit: 'mm' }, series: [{ name: 'Total rain', color: 'var(--water)', points: d.records.map((r, i) => [i, r.cumulative_rainfall_mm]) }] });
      charts = [a, b];
      const status = async () => {
        try {
          const s = await api('/api/replay/status');
          if (!disposed) $('.rs').textContent = `${s.is_running ? 'Running' : 'Stopped'}, hour ${s.current_index} of ${s.total_records}`;
        } catch (err) { if (!disposed) $('.rs').textContent = err.message; }
      };
      stop = poll(status, 2000);
      $('.storm').addEventListener('click', async (e) => {
        const p = e.target.closest('[data-r]')?.dataset.r;
        if (!p) return;
        try { await api(`/api/replay/${p}`, { method: 'POST' }); await status(); } catch (err) { $('.rs').textContent = err.message; }
      });
    } catch (err) { if (!disposed) showError($('.storm'), err); }
  }

  async function reservoirs() {
    try {
      const d = await api('/api/urban/reservoirs');
      if (disposed) return;
      $('.res').innerHTML = `<header><div><h2>Reservoirs</h2><p>Recorded storage in Chennai's supply reservoirs. A scenario can start a tank at the same percentage. Volumes in million cubic metres.</p></div></header><div class="scroll"><table>
        <thead><tr><th>Reservoir</th><th style="width:40%">Full</th><th class="num">Live storage</th><th class="num">Capacity</th></tr></thead><tbody>${d.reservoirs.map((r) => `<tr><th>${esc(r.reservoir_name)}</th><td><div style="display:flex;align-items:center;gap:12px"><svg width="100%" height="10" aria-hidden="true" style="flex:1"><rect width="100%" height="10" fill="var(--bg-control)"/><rect width="${r.storage_fill_pct}%" height="10" fill="var(--water)"/></svg><span class="num" style="min-width:52px">${num(r.storage_fill_pct)} %</span></div></td><td class="num">${num(r.storage_capacity_live_mcm)}</td><td class="num">${num(r.storage_capacity_gross_mcm)}</td></tr>`).join('')}</tbody></table></div><p class="note small" style="margin-top:10px">Source: ${esc(d.reservoirs[0]?.provenance || 'n/a')}, preserved snapshot.</p>`;
    } catch (err) { if (!disposed) showError($('.res'), err); }
  }

  async function gauges() {
    try {
      const d = await api('/api/urban/historical/arg-analytics');
      if (disposed) return;
      const rows = [...d.subbasins].sort((a, b) => b.max_rainfall_mm - a.max_rainfall_mm);
      $('.arg').innerHTML = `<header><div><h2>Automatic rain gauges by sub-basin</h2><p>${d.total_records} records in ${d.subbasins_count} sub-basins. The source file has no coordinates, so the gauges are not on the map.</p></div></header><div class="scroll"><table><thead><tr><th>Sub-basin</th><th class="num">Gauges</th><th class="num">Mean, mm</th><th class="num">Highest, mm</th><th class="num">Highest in previous record, mm</th></tr></thead><tbody>${rows.map((s) => `<tr><th>${esc(s.subbasin)}</th><td class="num">${s.station_count}</td><td class="num">${num(s.mean_rainfall_mm, 2)}</td><td class="num">${num(s.max_rainfall_mm)}</td><td class="num">${num(s.max_previous_rainfall_mm)}</td></tr>`).join('')}</tbody></table></div>`;
    } catch (err) { if (!disposed) showError($('.arg'), err); }
  }
  storm();
  reservoirs();
  gauges();
  return () => { disposed = true; stop(); charts.forEach((c) => c.destroy()); };
}
