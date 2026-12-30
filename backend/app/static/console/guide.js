// The guided tour and the five demonstrations. A guide is a list of steps shown in a dock that stays
// open while the reader moves between pages. Demonstrations act on the simulated bench or run the flood
// model through the same requests as the rest of the interface, and wait for the real state to change.
import { api, esc, num, duration } from './lib.js';

const KEY = 'civictwin_guide';
const store = {
  get() { try { return JSON.parse(sessionStorage.getItem(KEY)); } catch { return null; } },
  set(v) { try { if (v) sessionStorage.setItem(KEY, JSON.stringify(v)); else sessionStorage.removeItem(KEY); } catch { /* the guide then ends with the page */ } },
};
const bench = (name) => async () => { await api(`/api/showcase/scenario/${name}`, { method: 'POST' }); window.dispatchEvent(new Event('benchchange')); };
const node = (id, act) => async () => { await api(`/api/showcase/node/${id}/${act}`, { method: 'POST' }); window.dispatchEvent(new Event('benchchange')); };
const level = (t) => (t.estimated_level_cm === null ? 'no level yet' : `${num(t.estimated_level_cm)} cm ± ${num(1.96 * t.sigma_cm)}`);
const both = (s) => s.map((t) => `${t.short_name}: ${level(t)}`).join('. ');

export const GUIDES = {
  tour: {
    name: 'Guided tour', length: '2 minutes',
    steps: [
      { title: 'What this is', route: '/#home', text: 'CivicTwin-R pairs two things. A bench of two water tanks, each with a live digital twin that follows its sensor. And a flood model of south Chennai that shows where water would collect. They share methods, not data: the tanks do not measure the city.' },
      { title: 'Mission Control', route: '/#home', target: '.mc-tanks', text: 'The two tanks as they are now: level, direction, and when an alarm level would be reached if the inflow stays as it is. The shaded band is the uncertainty.' },
      { title: 'Digital Twin', route: '/#twin', target: '.rig', text: 'The same state in three dimensions. Turn the view, cut the tanks open, or select a part to see what it is and what it reads.' },
      { title: 'Flood Intelligence', route: '/#flood', target: '.result', text: 'Runs of a shallow-water model over the terrain of south Chennai, on a 150 m grid. They compare scenarios. They are not a picture of flooding now, and the depths have not been checked against surveys.' },
      { title: 'Mitigation Studio', route: '/#mitigation', target: '.ms-event', text: 'Pick a storm and see why water stands, then what better drains or more absorbent ground would change. Each answer is a new run of the model.' },
      { title: 'Emergency Preparedness', route: '/#emergency', target: '.em-lines', text: 'Official Chennai emergency numbers and guidance, with sources. This page never uses results from the flood model.' },
      { title: 'Two levels of detail', route: '/#home', target: '.level-switch', text: 'Overview keeps to what matters. Engineering adds parameters, equations, diagnostics and error figures to every page. Switch at any time.' },
    ],
  },
  normal: {
    name: 'Normal operation', length: '1 minute', bench: true,
    about: 'How the twin follows its readings when nothing is wrong.',
    steps: [
      { title: 'Set the bench to design conditions', route: '/#twin', target: '.rig', enter: bench('normal'), after: 15, text: 'Both simulated tanks are set to 30 % full, with design inflow and clear outlets. The next readings carry the new level.', live: both, until: (s) => s.every((t) => t.sync_state === 'synced' && Math.abs(t.estimated_level_pct - 30) < 4 && Math.abs(t.last_innovation_cm ?? 9) < 1.5), wait: 'Waiting for the twins to settle on the new readings' },
      { title: 'The twin follows', route: '/#twin', target: '.hist', text: 'Dots are readings with sensor noise. The blue line is the estimate, which weighs each reading against what the water balance expects. The dashed line is the forecast.', live: (s) => s.map((t) => `${t.short_name}: last reading ${duration(t.reading_age_sec)} ago, off by ${num(Math.abs(t.last_innovation_cm ?? 0), 2)} cm from what the twin expected`).join('. ') },
    ],
  },
  failure: {
    name: 'Sensor failure and recovery', length: '2 minutes', bench: true,
    about: 'The probe of Tank 1 stops answering. The twin carries on, says how unsure it is, and corrects itself afterwards.',
    steps: [
      { title: 'Lose the echo of Tank 1', route: '/#twin', target: '.rig', enter: node('node_01', 'sensor_fault'), text: 'The node keeps reporting, but without a usable distance. The tank itself carries on filling and draining.', live: (s) => `Tank 1: ${s[0].sensor_fault ? `no usable echo for ${duration(s[0].reading_age_sec)}` : 'still measuring'}`, until: (s) => s[0].sensor_fault, wait: 'Waiting for the first failed reading' },
      { title: 'The estimate continues', route: '/#twin', target: '.hist', text: 'With no level to correct it, the twin runs on its water balance. The band widens as errors add up. Give it half a minute.', live: (s) => `Tank 1: ${level(s[0])}, without a reading for ${duration(s[0].reading_age_sec)}`, until: (s) => s[0].reading_age_sec > 30, wait: 'Letting the outage reach 30 seconds' },
      { title: 'The probe returns', route: '/#twin', target: '.gaps', enter: node('node_01', 'reconnect'), text: 'The first new reading shows how far the estimate had drifted. The twin then corrects the gap backwards in time.', extra: async () => { const { gaps } = await api('/api/twin/tank_01/gaps'); return gaps[0] ? `Last outage: ${duration(gaps[0].duration_sec)}. Estimate minus first reading: ${num(gaps[0].terminal_error_cm, 2)} cm.` : ''; }, live: (s) => `Tank 1: ${s[0].sync_state === 'synced' ? 'tracking readings again' : 'still estimating'}`, until: (s) => s[0].sync_state === 'synced', wait: 'Waiting for the first good reading' },
    ],
  },
  overflow: {
    name: 'Rising inflow and overflow', length: '4 minutes', bench: true,
    about: 'Inflow rises to 2.6 times the design rate. Watch the forecast, the two alarms and the overflow.',
    steps: [
      { title: 'Open the inflow', route: '/#home', target: '.mc-tanks', enter: bench('overflow'), text: 'Both tanks start at 62 %, below the warning level, and take in 2.6 times their design inflow. The forecast now shows when each alarm level will be reached.', live: both, until: (s) => s.some((t) => t.estimated_level_pct >= 60 && t.estimated_level_pct < 90), wait: 'Waiting for the readings to show the new level' },
      { title: 'Warning at 70 %', route: '/#home', target: '.mc-tanks', text: 'Compare the time the forecast gave with what happens.', live: both, until: (s) => s.some((t) => t.estimated_level_pct >= 70), wait: 'Waiting for a tank to reach 70 %' },
      { title: 'Critical at 85 %', route: '/#home', target: '.mc-attention', text: 'The alarm is raised by the ingestion service from the readings, and listed under what needs attention.', live: both, until: (s) => s.some((t) => t.estimated_level_pct >= 85), wait: 'Waiting for a tank to reach 85 %' },
      { title: 'Over the rim', route: '/#twin', target: '.rig', text: 'At the rim the level cannot rise further. The surplus leaves as overflow and is counted in the water balance.', live: (s, first) => s.map((t, i) => `${t.short_name}: ${num((spilled(t) - spilled(first[i])) / 1000, 2)} L over the rim in this step`).join('. '), until: (s, first) => s.some((t, i) => spilled(t) - spilled(first[i]) > 100), wait: 'Waiting for the first water over the rim' },
    ],
  },
  michaung: {
    name: 'Cyclone Michaung, December 2023', length: '2 minutes',
    about: 'Rainfall from a weather reanalysis drives the flood model through the worst 24 hours.',
    steps: [
      { title: 'The rain', route: '/#chennai', target: '.view', text: 'Hourly rainfall over Chennai from the ERA5 reanalysis. It is a gridded reconstruction, not a rain gauge, and tends to understate local peaks.' },
      { title: 'The water', route: '/urban-twin?preset=michaung_replay&play=1', target: '#timeline-panel', text: 'The model runs the wettest 24 hours. This takes several seconds the first time, then the hours play in order. Depths are modelled and have not been checked against measurements from the storm.' },
      { title: 'The figures', route: '/#flood?scenario=michaung_replay', target: '.result', text: 'The same run as numbers: how much rain fell, where it went and what stood in water.' },
    ],
  },
  mitigation: {
    name: 'Comparing flood mitigation', length: '2 minutes',
    about: 'A heavy storm, run again with better drains and more absorbent ground.',
    steps: [
      { title: 'One storm', route: '/#mitigation?event=heavy_rainfall', target: '.ms-now', text: '45 mm of rain an hour for four hours. The studio first shows what stands in water and why, from the water balance of the run.' },
      { title: 'Try every measure', route: '/#mitigation?event=heavy_rainfall&run=1', target: '.ms-options', text: 'Each row is a separate run of the flood model with one assumption changed. Nothing is looked up or estimated.' },
      { title: 'Look at the difference', route: '/#mitigation?event=heavy_rainfall&run=1', target: '.ms-compare', text: 'Select a row to see where the water would be shallower. Then read the limits: the model has no pipes, so it cannot say which drain to enlarge.' },
    ],
  },
};
// Counted since the server started, so a step compares it with its own beginning.
const spilled = (t) => t.water_balance?.overflow_cm3 ?? 0;
export const DEMOS = Object.keys(GUIDES).filter((k) => k !== 'tour');

let timer = null;
let turn = 0;
const samePage = (route) => { const u = new URL(route, location.origin); return u.pathname === location.pathname && u.hash === location.hash && u.search === location.search; };

export async function startGuide(id) {
  if (GUIDES[id].bench) {
    const s = await api('/api/showcase/status');
    if (!s.available) throw new Error('This demonstration needs the simulated nodes. No tank follows one at the moment.');
  }
  store.set({ id, step: 0, entered: -1 });
  show();
}
export function resumeGuide() { if (store.get()) show(); }
const goTo = (step) => { store.set({ ...store.get(), step }); show(); };

async function stopGuide() {
  const g = store.get();
  turn++;
  clearTimeout(timer);
  store.set(null);
  document.querySelector('.guide').hidden = true;
  document.body.classList.remove('has-guide');
  mark(null);
  if (g && GUIDES[g.id].bench) { try { await bench('return_to_normal')(); } catch { /* the header shows the condition that is left */ } }
}

function mark(target) {
  document.querySelectorAll('.guide-target').forEach((n) => n.classList.remove('guide-target'));
  if (!target) return false;
  const n = document.querySelector(target);
  if (!n || !n.getClientRects().length) return false;
  n.classList.add('guide-target');
  const r = n.getBoundingClientRect();
  if (r.top < 100 || r.top > innerHeight * 0.6) n.scrollIntoView({ block: r.height > innerHeight * 0.7 ? 'start' : 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  return true;
}

async function show() {
  const g = store.get();
  const guide = g && GUIDES[g.id];
  if (!guide) return;
  const mine = ++turn;
  clearTimeout(timer);
  const s = guide.steps[g.step];
  const last = g.step === guide.steps.length - 1;
  if (s.route && !samePage(s.route)) {
    const u = new URL(s.route, location.origin);
    if (u.pathname !== location.pathname) { location.href = s.route; return; }
    location.hash = u.hash;
  }
  const dock = document.querySelector('.guide');
  dock.hidden = false;
  document.body.classList.add('has-guide');
  dock.innerHTML = `<div class="guide-in"><p class="small muted">${guide.steps.length > 1 ? `${esc(guide.name)}, ${g.step + 1} of ${guide.steps.length}` : esc(guide.name)}${g.id === 'tour' ? '' : guide.bench ? '. Demonstration on the simulated tanks' : '. Demonstration using the flood model'}</p>
    <h2 tabindex="-1">${esc(s.title)}</h2><p>${esc(s.text)}</p><p class="guide-live" aria-live="off"></p><p class="msg error guide-err" role="alert" hidden></p>
    <div class="row"><button type="button" class="back" ${g.step ? '' : 'hidden'}>Back</button><button type="button" class="primary next">${last ? 'Finish' : 'Next'}</button><span class="small muted guide-wait" role="status"></span><button type="button" class="text end">${last ? '' : g.id === 'tour' ? 'Skip the tour' : 'End demonstration'}</button></div></div>`;
  dock.querySelector('h2').focus({ preventScroll: true });
  const fail = (err) => { const p = dock.querySelector('.guide-err'); p.textContent = err.message; p.hidden = false; };
  dock.querySelector('.back').onclick = () => goTo(g.step - 1);
  dock.querySelector('.end').onclick = stopGuide;
  dock.querySelector('.next').onclick = () => (last ? stopGuide() : goTo(g.step + 1));
  // The page may still be loading, or draw itself again, so the target is looked for until the step ends.
  const find = () => {
    if (mine !== turn) return;
    if (!document.querySelector('.guide-target')) mark(s.target);
    setTimeout(find, 300);
  };
  mark(null);
  if (s.target) setTimeout(find, 60);
  if (s.enter && g.entered < g.step) {
    store.set({ ...g, entered: g.step });
    try { await s.enter(); } catch (err) { fail(err); }
  }
  if (!s.live && !s.until) return;
  const next = dock.querySelector('.next');
  const label = next.textContent;
  let done = false;
  const began = Date.now();
  let first = null;
  const tick = async () => {
    try {
      const { tanks } = await api('/api/twin/state');
      first ??= tanks;
      const more = s.extra ? await s.extra() : '';
      if (mine !== turn) return;
      dock.querySelector('.guide-live').textContent = [s.live?.(tanks, first), more].filter(Boolean).join('. ').replace('..', '.');
      // `after`: seconds a new bench level needs to reach the twin, which confirms a jump with three readings.
      done ||= !s.until || (Date.now() - began >= (s.after || 0) * 1000 && s.until(tanks, first));
      dock.querySelector('.guide-wait').textContent = done ? '' : s.wait;
      next.textContent = done ? label : 'Skip ahead';
      next.classList.toggle('primary', done);
    } catch (err) { if (mine === turn) fail(err); }
    if (mine === turn) timer = setTimeout(tick, 1500);
  };
  tick();
}
