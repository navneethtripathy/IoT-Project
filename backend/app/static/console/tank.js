// Side elevation of a tank. Both tanks share one scale, so their sizes compare truthfully.
import { num } from './lib.js';

const S = 4;            // px per cm
const FLOOR = 372;
const CX = 146;
const y = (cm) => FLOOR - cm * S;

export class TankDrawing {
  // onDrag(levelCm) makes the water level adjustable by pointer and keyboard.
  constructor(node, tank, { onDrag } = {}) {
    this.node = node;
    this.t = tank;
    const half = (tank.diameter_cm * S) / 2;
    const L = CX - half;
    const R = CX + half;
    const H = tank.max_height_cm;
    const rim = y(H);
    const probe = y(tank.sensor_mount_height_cm);
    Object.assign(this, { L, R, H });
    let scale = '';
    for (let c = 0; c <= H; c += 10) scale += `<line x1="${L - 10}" x2="${L - 4}" y1="${y(c)}" y2="${y(c)}" stroke="var(--rule-strong)"/><text x="${L - 14}" y="${y(c) + 4}" text-anchor="end">${c}</text>`;
    const mark = (cm, color, label) => `<line x1="${L}" x2="${R + 8}" y1="${y(cm)}" y2="${y(cm)}" stroke="${color}" stroke-width="1"/><text x="${R + 12}" y="${y(cm) + 4}">${label}</text>`;
    node.classList.add('drawing');
    node.innerHTML = `<svg viewBox="0 0 300 408" role="${onDrag ? 'group' : 'img'}" aria-label="">
      <text x="${L - 14}" y="${rim - 12}" text-anchor="end">cm</text>${scale}
      <g class="probe-g">
        <line class="beam" x1="${CX - 3}" x2="${CX - 9}" y1="${probe + 8}" y2="${rim}"/>
        <line class="beam" x1="${CX + 3}" x2="${CX + 9}" y1="${probe + 8}" y2="${rim}"/>
        <rect x="${CX - 9}" y="${probe - 6}" width="18" height="14" rx="2" fill="var(--bg-control)" stroke="var(--rule-strong)"/>
        <text x="${CX + 16}" y="${probe + 5}">probe, ${tank.sensor_mount_height_cm} cm</text>
      </g>
      <rect class="water" x="${L + 1}" width="${R - L - 2}" y="${FLOOR}" height="0"/>
      <rect class="band" x="${L + 1}" width="${R - L - 2}" y="${FLOOR}" height="0"/>
      <line class="surface" x1="${L + 1}" x2="${R - 1}" y1="${FLOOR}" y2="${FLOOR}"/>
      <path class="pipe" d="M${L - 62} ${rim - 34}H${L + 12}V${rim - 14}M${L - 62} ${rim - 22}H${L}V${rim - 14}"/>
      <path class="flow in" d="M${L - 62} ${rim - 28}H${L + 6}V${rim}"/>
      <path class="pipe" d="M${R} ${FLOOR - 14}H${R + 46}M${R} ${FLOOR - 2}H${R + 46}"/>
      <path class="flow out" d="M${R - 4} ${FLOOR - 8}H${R + 46}"/>
      <path class="glass" d="M${L} ${rim}V${FLOOR}H${R}V${rim}"/>
      ${mark(tank.crit_threshold_cm, 'var(--crit)', 'critical')}${mark(tank.warn_threshold_cm, 'var(--warn)', 'warning')}
      <g class="m" hidden><line class="meas" x1="${L - 3}" x2="${R + 3}" y1="0" y2="0"/></g>
      <text class="q-in" x="${L - 62}" y="${rim - 42}" style="fill:var(--ink)"></text>
      <text class="q-out" x="${R + 4}" y="${FLOOR + 18}" style="fill:var(--ink)"></text>
      <text class="spill" x="${CX}" y="${rim - 46}" text-anchor="middle" style="fill:var(--crit)" hidden>overflowing</text>
      ${onDrag ? `<rect class="hit" x="${L - 20}" y="${rim}" width="${R - L + 40}" height="${H * S}" tabindex="0" role="slider" aria-label="Starting level" aria-valuemin="0" aria-valuemax="${H}"/><circle class="handle" cx="${CX}" cy="${FLOOR}" r="6" pointer-events="none"/>` : ''}
    </svg>`;
    this.svg = node.firstElementChild;
    if (onDrag) this.enableDrag(onDrag);
  }

  $(sel) { return this.svg.querySelector(sel); }

  enableDrag(onDrag) {
    const hit = this.$('.hit');
    const at = (e) => {
      const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(this.svg.getScreenCTM().inverse());
      onDrag(Math.round(Math.min(Math.max((FLOOR - p.y) / S, 0), this.H) * 2) / 2);
    };
    hit.addEventListener('pointerdown', (e) => { hit.setPointerCapture(e.pointerId); at(e); });
    hit.addEventListener('pointermove', (e) => { if (hit.hasPointerCapture(e.pointerId)) at(e); });
    hit.addEventListener('keydown', (e) => {
      const d = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 }[e.key];
      if (!d) return;
      e.preventDefault();
      onDrag(Math.min(Math.max((this.level || 0) + d, 0), this.H));
    });
  }

  // state: { level, sigma, measured, inflow, outflow, overflowing }
  update({ level, sigma = 0, measured = null, inflow = null, outflow = null, overflowing = false, summary = '' }) {
    this.level = level;
    const known = level !== null && level !== undefined;
    const lv = known ? level : 0;
    const set = (sel, attrs) => { for (const [k, v] of Object.entries(attrs)) this.$(sel).setAttribute(k, v); };
    set('.water', { y: y(lv), height: lv * S });
    this.$('.surface').style.transform = `translateY(${-lv * S}px)`;
    this.$('.surface').toggleAttribute('hidden', !known);
    const lo = Math.max(0, lv - 1.96 * sigma);
    const hi = Math.min(this.H, lv + 1.96 * sigma);
    set('.band', { y: y(hi), height: known ? (hi - lo) * S : 0 });
    this.$('.m').toggleAttribute('hidden', measured === null);
    if (measured !== null) this.$('.m').setAttribute('transform', `translate(0 ${y(measured)})`);
    for (const [sel, q, text] of [['.in', inflow, 'in'], ['.out', outflow, 'out']]) {
      const on = q !== null && q > 0.05;
      this.$(sel).classList.toggle('on', on);
      this.$(sel).style.strokeWidth = on ? Math.min(9, 2 + q / 10) : 0;
      this.$(`.q-${text}`).textContent = q === null ? '' : `${num(q, 1)} cm³/s ${text}`;
    }
    this.$('.spill').toggleAttribute('hidden', !overflowing);
    if (this.$('.handle')) {
      this.$('.handle').setAttribute('cy', y(lv));
      set('.hit', { 'aria-valuenow': num(lv, 1), 'aria-valuetext': `${num(lv, 1)} centimetres` });
    }
    this.svg.setAttribute('aria-label', summary || (known ? `Water level ${num(lv, 1)} of ${this.H} cm` : 'Water level unknown'));
  }
}
