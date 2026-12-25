import { api, esc, num, duration, stamp, poll, sourceName, showError } from '../lib.js';

const NAMES = { fastapi: 'API server', mqtt_broker: 'MQTT broker', sqlite: 'SQLite store', influxdb: 'InfluxDB', nodered: 'Node-RED', simulator: 'Telemetry input' };
const STATES = { online: ['Running', 's-good'], connected: ['Connected', 's-good'], active: ['Receiving', 's-good'], disabled: ['Switched off', 'muted'], offline: ['Not running', 's-warn'], disconnected: ['Disconnected', 's-crit'] };
const PAGE = 15;

function detail(k, s) {
  if (k === 'mqtt_broker') return `${s.host}:${s.port}`;
  if (k === 'sqlite') return `${num(s.records_stored, 0)} readings, ${num(s.db_size_kb, 0)} KB`;
  if (k === 'influxdb') return s.connected ? `${num(s.records_count, 0)} readings in ${s.bucket}` : 'optional; SQLite is the primary store';
  if (k === 'nodered') return 'optional dashboard';
  if (k === 'simulator') return `${num(s.valid_messages_ingested, 0)} valid messages since start`;
  return s.url || '';
}

export function mount(root) {
  let disposed = false;
  let offset = 0;
  root.innerHTML = `<div class="head"><div><h1>System</h1><p>Whether each part is running, what has been stored, and what is arriving now.</p></div><a class="button" href="/api/data/export?format=csv">Download all readings, CSV</a></div>
    <div class="two"><section class="sv"><h2>Services</h2><div class="scroll b"></div></section><section class="nd"><h2>Nodes</h2><div class="scroll b"></div></section></div>
    <section class="block al"><header><div><h2>Alerts</h2><p>Recorded when a level crosses 70 % or 85 % of the tank, or a node drops out.</p></div></header><div class="b"></div></section>
    <section class="block rec"><header><h2>Stored readings</h2><div class="row"><button type="button" class="newer">Newer</button><button type="button" class="older">Older</button></div></header><div class="scroll b"></div><p class="small muted pos" style="margin-top:8px" role="status"></p></section>
    <section class="block mq"><header><div><h2>Messages arriving</h2><p>The latest MQTT messages as received.</p></div></header><div class="scroll b"></div></section>`;
  const $ = (s) => root.querySelector(s);
  const into = async (sel, fn) => {
    try { const html = await fn(); if (!disposed) $(`${sel} .b`).innerHTML = html; } catch (err) { if (!disposed) showError($(`${sel} .b`), err); }
  };

  const services = () => into('.sv', async () => {
    const { services: s } = await api('/api/services/status');
    return `<table><tbody>${Object.entries(s).map(([k, v]) => { const [n, c] = STATES[v.status] || [v.status, 'muted']; return `<tr><th>${NAMES[k] || esc(k)}</th><td class="${c}">${esc(n)}</td><td class="muted">${esc(detail(k, v))}</td></tr>`; }).join('')}</tbody></table>`;
  });
  const nodes = () => into('.nd', async () => {
    const f = await api('/api/nodes/freshness');
    return `<table><thead><tr><th>Node</th><th>State</th><th class="num">Last reading</th><th class="num">Level</th><th>Source</th></tr></thead><tbody>${f.map((n) => `<tr><th>${esc(n.node_id)}</th><td class="${n.freshness_state === 'fresh' ? 's-good' : 's-warn'}">${{ fresh: 'Reporting', stale: 'Late', offline: 'Offline' }[n.freshness_state] || esc(n.freshness_state)}</td><td class="num">${n.age_seconds === null ? 'none' : `${duration(n.age_seconds)} ago`}</td><td class="num">${n.water_level_cm === null ? 'n/a' : `${num(n.water_level_cm)} cm`}</td><td class="muted">${esc(sourceName(n.source))}</td></tr>`).join('')}</tbody></table>`;
  });
  const alerts = () => into('.al', async () => {
    const { alerts: a } = await api('/api/alerts?limit=20');
    if (!a.length) return '<p class="note">No alerts recorded.</p>';
    return `<div class="scroll"><table><thead><tr><th>Time</th><th>Where</th><th>Level</th><th>What happened</th></tr></thead><tbody>${a.map((x) => { const l = x.alert_level || x.level || ''; return `<tr><td class="nowrap">${stamp(x.timestamp)}</td><td>${esc(x.zone_id || x.device_id)}</td><td class="${l === 'critical' ? 's-crit' : l === 'warning' ? 's-warn' : 'muted'}">${esc(l)}</td><td>${esc(x.message)}</td></tr>`; }).join('')}</tbody></table></div>`;
  });
  const messages = () => into('.mq', async () => {
    const m = await api('/api/mqtt/recent-messages?limit=8');
    if (!m.length) return '<p class="note">No messages since the server started.</p>';
    return `<table><thead><tr><th>Received</th><th>Topic</th><th>Payload</th></tr></thead><tbody>${m.map((x) => `<tr><td class="nowrap">${stamp(x.timestamp)}</td><td><code>${esc(x.topic)}</code></td><td class="code" style="min-width:320px">${esc(x.payload)}</td></tr>`).join('')}</tbody></table>`;
  });
  const records = () => into('.rec', async () => {
    const r = await api(`/api/database/records?limit=${PAGE}&offset=${offset}`);
    if (disposed) return '';
    $('.newer').disabled = offset === 0;
    $('.older').disabled = offset + PAGE >= r.total;
    $('.pos').textContent = r.total ? `${num(offset + 1, 0)} to ${num(Math.min(offset + PAGE, r.total), 0)} of ${num(r.total, 0)}` : '';
    if (!r.rows.length) return '<p class="note">Nothing stored yet.</p>';
    return `<table><thead><tr><th>Measured at</th><th>Node</th><th class="num">Echo, cm</th><th class="num">Level, cm</th><th class="num">Inflow, cm³/s</th><th>Quality</th><th>Source</th></tr></thead><tbody>${r.rows.map((x) => { const flags = JSON.parse(x.quality_flags || '[]'); return `<tr><td class="nowrap">${stamp(x.event_timestamp)}</td><td>${esc(x.device_id)}</td><td class="num">${num(x.distance_cm)}</td><td class="num">${num(x.water_level_cm)}</td><td class="num">${num(x.inflow_cm3_s)}</td><td class="${x.sensor_status === 'valid' ? 'muted' : 's-warn'}">${esc([x.sensor_status, ...flags].join(', '))}</td><td class="muted">${esc(sourceName(x.source))}</td></tr>`; }).join('')}</tbody></table>`;
  });
  $('.newer').addEventListener('click', () => { offset = Math.max(0, offset - PAGE); records(); });
  $('.older').addEventListener('click', () => { offset += PAGE; records(); });
  const stops = [poll(() => Promise.all([services(), nodes()]), 5000), poll(messages, 4000), poll(alerts, 10000), poll(() => (offset === 0 ? records() : null), 10000)];
  return () => { disposed = true; stops.forEach((s) => s()); };
}
