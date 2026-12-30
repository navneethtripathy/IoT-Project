import { api, esc, stamp } from '../lib.js';

const day = (iso) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }).format(new Date(`${iso}T00:00:00`));
const out = (s, text) => `<a class="inline" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(text || s.title)}</a>`;

export function mount(root) {
  let disposed = false;
  root.innerHTML = '<div class="head"><div><h1>Emergency Preparedness</h1><p>Official numbers, warnings and guidance for Chennai. Nothing on this page comes from the flood model or the tanks.</p></div></div><div class="skeleton"></div>';
  (async () => {
    let d;
    try { d = await api('/api/emergency'); } catch (err) {
      if (!disposed) root.querySelector('.skeleton').outerHTML = `<p class="em-first">In danger? Call <a href="tel:112">112</a>.</p><p class="msg error" role="alert">${esc(err.message)}</p>`;
      return;
    }
    if (disposed) return;
    const src = Object.fromEntries(d.sources.map((s) => [s.id, s]));
    root.querySelector('.skeleton').outerHTML = `
      <div class="em-lines">${d.lines.map((l) => `<div class="em-line"><p class="em-num">${esc(l.number)}</p><div><h2>${esc(l.name)}</h2><p class="muted">${esc(l.use)}</p>
        <div class="row"><a class="button" href="tel:${esc(l.number)}">Call ${esc(l.number)}</a><button type="button" data-copy="${esc(l.number)}">Copy</button></div>
        <p class="small muted" style="margin-top:10px">${l.sources.map((s) => out(src[s])).join(', ')}</p></div></div>`).join('')}</div>
      <p class="msg copied" role="status"></p>
      <p class="limits">Checked on ${day(d.checked_on)}. ${esc(d.check_note)}${d.check_overdue ? ` <strong class="s-warn">That is ${d.days_since_check} days ago. Confirm a number with its source before you rely on it.</strong>` : ''} CivicTwin-R never calls anyone. A call starts only when you press the button, on a device that can make calls.</p>
      <section class="block"><header><div><h2>Official warnings</h2><p>The flood results in CivicTwin-R are simulations and must never be taken for a warning.</p></div></header>
        <div class="row"><button type="button" class="check">Check official alerts for Chennai</button><span class="small muted">Asks NDMA SACHET once, over the internet. Nothing is checked until you press this.</span></div>
        <div class="alerts" aria-live="polite"></div>
        <dl class="mode-list">${d.warnings.map((w) => `<dt>${out(w)}</dt><dd>${esc(w.use)}</dd>`).join('')}</dl></section>
      <section class="block"><header><div><h2>Before, during and after a flood</h2><p>${esc(d.guidance_note)}</p></div></header>
        <div class="em-guide">${d.guidance.map((g) => `<div><h3>${esc(g.phase)}</h3><ul>${g.points.map((p) => `<li>${esc(p.text)}</li>`).join('')}</ul><p class="small muted" style="margin-top:14px">From ${[...new Set(g.points.flatMap((p) => p.sources))].map((s) => out(src[s])).join(', ')}</p></div>`).join('')}</div></section>
      <section class="block"><header><h2>What this page leaves out</h2></header><p class="note">${esc(d.not_provided)}</p></section>`;
  })();
  const show = (r) => {
    const when = `Checked ${stamp(r.checked_at)}, latest ${r.alerts_in_feed} alerts for all of India`;
    return `${r.stale ? `<p class="msg error">${esc(r.problem)} This is the result of an earlier check and may be out of date.</p>` : ''}
      ${r.alerts.length ? r.alerts.map((a) => `<article class="panel alert"><h3>${esc(a.event)}, ${esc(a.severity.toLowerCase())}</h3><p>${esc(a.headline)}</p>${a.instruction && a.instruction !== a.headline ? `<p>${esc(a.instruction)}</p>` : ''}
        <p class="small muted">Issued by ${esc(a.sender.replaceAll('-', ' '))}, ${stamp(a.sent)}. Valid until ${stamp(a.expires)}. ${out(a, 'Original alert')}</p></article>`).join('')
        : '<p style="margin-top:14px">No alert in the feed is valid for Chennai at the moment. That does not mean there is no danger: check IMD Chennai and local news too.</p>'}
      <p class="small muted" style="margin-top:12px">${when}. ${out({ url: r.source_url }, r.source)}</p>`;
  };
  root.addEventListener('click', async (e) => {
    const check = e.target.closest('.check');
    if (check) {
      const box = root.querySelector('.alerts');
      check.disabled = true;
      box.innerHTML = '<p class="msg">Asking SACHET. This can take half a minute.</p>';
      try { box.innerHTML = show(await api('/api/emergency/alerts/check', { method: 'POST' })); } catch (err) { box.innerHTML = `<p class="msg error" role="alert">${esc(err.message)}</p>`; }
      check.disabled = false;
      return;
    }
    const n = e.target.closest('[data-copy]')?.dataset.copy;
    if (!n) return;
    try { await navigator.clipboard.writeText(n); root.querySelector('.copied').textContent = `${n} copied.`; } catch { root.querySelector('.copied').textContent = `Copying is not available here. The number is ${n}.`; }
  });
  return () => { disposed = true; };
}
