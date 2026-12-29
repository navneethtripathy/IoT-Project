import { api, esc, num, duration, stamp, poll, sourceName, showError } from '../lib.js';

const STATES = {
  online: ['Running', 'good'], connected: ['Connected', 'good'], active: ['Receiving', 'good'], idle: ['Nothing arriving', 'warn'],
  disabled: ['Switched off', ''], offline: ['Not running', 'warn'], disconnected: ['Disconnected', 'crit'], reachable: ['Up, but this server is not connected', 'crit'],
  starting: ['Starting', ''], catching_up: ['Copying older readings', 'warn'], synced: ['Connected', 'good'], stopped: ['Stopped', 'warn'],
  unauthorized: ['Refuses the token', 'crit'], bucket_missing: ['Bucket missing', 'crit'], unreachable: ['Not reachable', 'warn'], error: ['Error', 'crit'],
};
const FRESH = { fresh: ['Reporting', 'good'], delayed: ['Late', 'warn'], stale: ['Late', 'warn'], offline: ['Offline', 'crit'], invalid: ['Unusable readings', 'warn'], never: ['Not heard yet', ''], unknown: ['Not heard yet', ''] };
const PAGE = 15;

// The parts of the system as a graph. Every state comes from the service and node status endpoints.
function parts(s, nodes, tanks) {
  const st = (k) => { const [text, cls] = STATES[s[k].status] || [s[k].status, '']; return { text, cls }; };
  const node = (id) => {
    const n = nodes.find((x) => x.node_id === id);
    const t = tanks.find((x) => x.node_id === id);
    const [text, cls] = n.age_seconds === null ? FRESH.never : FRESH[n.freshness_state] || [n.freshness_state, ''];
    const m = t.operating_mode;
    return { name: id, text, cls, more: [`${n.source ? `A ${sourceName(n.source)}` : 'Nothing heard from it yet'}, feeding ${t.short_name}.`, n.age_seconds === null ? 'It has not sent a reading since the server started.' : `Last usable reading ${duration(n.age_seconds)} ago, at ${stamp(n.last_valid_timestamp)}.`, m.mode ? `${t.short_name} follows its ${m.mode} node${m.set_aside ? `; ${m.set_aside} readings of the other kind were set aside` : ''}.` : ''] };
  };
  const synced = tanks.filter((t) => t.sync_state === 'synced').length;
  const inf = s.influxdb;
  return {
    n1: { x: 10, y: 60, ...node('node_01') },
    n2: { x: 10, y: 190, ...node('node_02') },
    mqtt: { x: 255, y: 125, name: 'MQTT broker', ...st('mqtt_broker'), more: [`Mosquitto at ${s.mqtt_broker.host}:${s.mqtt_broker.port}. Every node publishes here, and the server subscribes.`, 'Without it no reading can arrive. The twins carry on from their models.'] },
    ing: { x: 500, y: 125, name: 'API server', ...st('fastapi'), more: ['Checks each message, stores it, raises alerts and passes it to the twins.', `${num(s.simulator.valid_messages_ingested, 0)} valid messages since it started.`] },
    twin: { x: 745, y: 20, name: 'Tank twins', text: `${synced} of ${tanks.length} in step`, cls: synced === tanks.length ? 'good' : 'warn', more: tanks.map((t) => `${t.short_name}: ${{ synced: 'tracking readings', estimating: 'running on its model', diverged: 'no longer reliable', unsynced: 'waiting for a first reading' }[t.sync_state]}.`) },
    sql: { x: 745, y: 125, name: 'SQLite', ...st('sqlite'), more: [`The primary store, on this computer: ${num(s.sqlite.records_stored, 0)} readings, ${num(s.sqlite.db_size_kb, 0)} KB.`, 'It holds every reading, whether or not InfluxDB is available.'] },
    inf: { x: 745, y: 230, name: 'InfluxDB', ...st('influxdb'), more: inf.status === 'disabled' ? ['Optional, and switched off in the configuration. SQLite holds everything.'] : [`A copy of the readings in ${inf.bucket}, for InfluxDB tools. ${inf.records_count === null ? 'The number of rows is not known.' : `${num(inf.records_count, 0)} readings there`}${inf.pending ? `, ${num(inf.pending, 0)} waiting to be copied.` : inf.records_count === null ? '' : ', none waiting.'}`, inf.detail || ''] },
    red: { x: 500, y: 335, name: 'Node-RED', ...st('nodered'), ...(s.nodered.status === 'offline' ? { cls: '' } : {}), more: ['An optional dashboard that listens to the same broker. Nothing else depends on it.'] },
    city: { x: 745, y: 335, name: 'Flood model', text: 'Runs on request', cls: '', more: ['The south Chennai simulation. It shares this server with the tanks, but takes no data from them.'] },
    ui: { x: 990, y: 125, name: 'This page', text: 'Connected', cls: 'good', more: ['Everything you see is read from the server on this computer. Pages load nothing from the internet. Only the official alert check, when you ask for it, leaves this computer.'] },
  };
}
const W = 160;
const H = 70;
const LINKS = [['n1', 'mqtt'], ['n2', 'mqtt'], ['mqtt', 'ing'], ['ing', 'twin'], ['ing', 'sql'], ['sql', 'inf'], ['twin', 'ui'], ['sql', 'ui'], ['mqtt', 'red'], ['city', 'ui']];

function graph(p, picked) {
  const fill = { good: 'var(--good)', warn: 'var(--warn)', crit: 'var(--crit)' };
  const link = ([a, b]) => {
    const A = p[a];
    const B = p[b];
    const down = B.x === A.x;
    const x0 = down ? A.x + W / 2 : A.x + W;
    const y0 = down ? A.y + H : A.y + H / 2;
    const x1 = down ? x0 : B.x;
    const y1 = down ? B.y : B.y + H / 2;
    const m = (x0 + x1) / 2;
    const bad = (x) => ['warn', 'crit'].includes(x.cls) && x !== p.twin;
    const off = a === 'city' || ((b === 'inf' || b === 'red') && B.cls === '');
    return `<path class="link ${off ? '' : bad(A) || bad(B) ? 'bad' : 'on'}" d="M${x0} ${y0}C${down ? x0 : m} ${down ? (y0 + y1) / 2 : y0} ${down ? x1 : m} ${down ? (y0 + y1) / 2 : y1} ${x1} ${y1}"/>`;
  };
  return `<svg viewBox="0 0 1160 415" role="group" aria-label="Parts of the system and how data moves between them">${LINKS.map(link).join('')}${Object.entries(p).map(([k, q]) => `<g role="button" tabindex="0" data-part="${k}" aria-pressed="${k === picked}" aria-label="${esc(q.name)}: ${esc(q.text)}"><rect class="box" x="${q.x}" y="${q.y}" width="${W}" height="${H}" rx="5"/><text x="${q.x + 14}" y="${q.y + 29}">${esc(q.name)}</text><circle cx="${q.x + 18}" cy="${q.y + 48}" r="4" fill="${fill[q.cls] || 'var(--ink-3)'}"/><text class="sub" x="${q.x + 29}" y="${q.y + 52}">${esc(q.text.length > 21 ? `${q.text.slice(0, 20)}…` : q.text)}</text></g>`).join('')}</svg>`;
}

export function mount(root) {
  let disposed = false;
  let offset = 0;
  root.innerHTML = `<div class="head"><div><h1>System</h1><p>How a reading travels from a node to this page, and whether each part is working. Select a part to read more.</p></div><a class="button" href="/api/data/export?format=csv">Download all readings, CSV</a></div>
    <section class="topology"><div class="topo"><div class="skeleton"></div></div><div class="topo-more" aria-live="polite"></div></section>
    <section class="block nd"><header><h2>Nodes</h2></header><div class="scroll b"></div></section>
    <section class="block al"><header><div><h2>Alerts</h2><p>Recorded when a level crosses 70 % or 85 % of the tank, or a node drops out.</p></div></header><div class="b"></div></section>
    <section class="block rec eng"><header><h2>Stored readings</h2><div class="row"><button type="button" class="newer">Newer</button><button type="button" class="older">Older</button></div></header><div class="scroll b"></div><p class="small muted pos" style="margin-top:8px" role="status"></p></section>
    <section class="block mq eng"><header><div><h2>Messages arriving</h2><p>The latest MQTT messages as received.</p></div></header><div class="scroll b"></div></section>`;
  const $ = (s) => root.querySelector(s);
  const into = async (sel, fn) => {
    try { const html = await fn(); if (!disposed) $(`${sel} .b`).innerHTML = html; } catch (err) { if (!disposed) showError($(`${sel} .b`), err); }
  };

  let picked = 'ing';
  let known = null;
  function draw() {
    const box = $('.topo');
    const had = box.contains(document.activeElement);
    const html = graph(known, picked);
    if (box.dataset.html !== html) {
      box.dataset.html = html;
      box.innerHTML = html;
      if (had) box.querySelector(`[data-part="${picked}"]`).focus();
    }
    const q = known[picked];
    const more = `<b>${esc(q.name)}: ${esc(q.text)}</b>${q.more.filter(Boolean).map((t) => `<p class="muted">${esc(t)}</p>`).join('')}`;
    if ($('.topo-more').innerHTML !== more) $('.topo-more').innerHTML = more;
  }
  async function services() {
    try {
      const [{ services: s }, n, { tanks }] = await Promise.all([api('/api/services/status'), api('/api/nodes/freshness'), api('/api/twin/state')]);
      if (disposed) return;
      known = parts(s, n, tanks);
      draw();
    } catch (err) {
      if (disposed) return;
      $('.topo').dataset.html = '';
      if (known) { known.ui = { ...known.ui, text: 'Lost the server', cls: 'crit' }; known.ing = { ...known.ing, text: 'Not answering', cls: 'crit' }; draw(); }
      $('.topo-more').innerHTML = `<p class="msg error" role="alert">${esc(err.message)} ${known ? 'The other states are from the last update.' : ''}</p>`;
    }
  }
  const choose = (e) => { const g = e.target.closest('[data-part]'); if (g && known) { picked = g.dataset.part; draw(); } };
  $('.topo').addEventListener('click', choose);
  $('.topo').addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(e); } });
  const state = (n) => { const [t, c] = n.age_seconds === null ? FRESH.never : FRESH[n.freshness_state] || [n.freshness_state, '']; return `<span class="tag"><i class="dot ${c}"></i>${esc(t)}</span>`; };
  const nodes = () => into('.nd', async () => {
    const f = await api('/api/nodes/freshness');
    return `<table><thead><tr><th>Node</th><th>State</th><th class="num">Last reading</th><th class="num">Level</th><th>Source</th></tr></thead><tbody>${f.map((n) => `<tr><th>${esc(n.node_id)}</th><td class="nowrap">${state(n)}</td><td class="num">${n.age_seconds === null ? 'none' : `${duration(n.age_seconds)} ago`}</td><td class="num">${n.water_level_cm === null ? 'n/a' : `${num(n.water_level_cm)} cm`}</td><td class="muted">${n.source ? esc(sourceName(n.source)) : ''}</td></tr>`).join('')}</tbody></table>`;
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
