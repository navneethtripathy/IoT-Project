// The bench in three dimensions, in centimetres. Tank and probe geometry comes from tanks.json through
// the API. Every level, band and flow drawn here is a value the backend sent: between two updates the
// water only moves from the last value to the new one. Pipe runs are schematic, because no document
// gives their size, and the parts list says so.
let loading = null;
const script = (src) => new Promise((ok, fail) => {
  const s = document.createElement('script');
  s.src = src;
  s.onload = ok;
  s.onerror = () => fail(new Error(`could not load ${src}`));
  document.head.append(s);
});
const load = () => (loading ??= script('/static/vendor/three.min.js').then(() => script('/static/vendor/OrbitControls.js')));

const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const C = { water: 0x1f74d1, surface: 0x5fa8f2, ink: 0xedf2f6, warn: 0xdfa338, crit: 0xeb6263, steel: 0xb9c4ce, dark: 0x27323d };
const CUT = { start: -Math.PI * 0.08, open: Math.PI * 0.58 }; // the wedge removed faces the default camera
const G = 981;

export class Rig3D {
  static async create(node, tanks, opts) { if (!document.createElement('canvas').getContext('webgl')) throw new Error('no WebGL'); await load(); return new Rig3D(node, tanks, opts); }

  constructor(node, tanks, { onSelect = () => {}, onLost = () => {} } = {}) {
    const T = window.THREE;
    this.T = T;
    this.node = node;
    this.onSelect = onSelect;
    this.cut = false;
    this.view = 'both';
    this.renderer = new T.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    Object.assign(this.renderer, { outputEncoding: T.sRGBEncoding, toneMapping: T.ACESFilmicToneMapping, toneMappingExposure: 1.05 });
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = T.PCFSoftShadowMap;
    this.renderer.shadowMap.autoUpdate = false;
    this.ratio = Math.min(devicePixelRatio, 2);
    this.canvas = this.renderer.domElement;
    node.replaceChildren(this.canvas);
    this.labels = document.createElement('div');
    this.labels.className = 'rig-labels';
    this.labels.setAttribute('aria-hidden', 'true');
    node.append(this.labels);
    this.scene = new T.Scene();
    this.room();
    this.camera = new T.PerspectiveCamera(30, 1, 5, 1500);
    this.controls = new T.OrbitControls(this.camera, this.canvas);
    Object.assign(this.controls, { enablePan: false, enableZoom: false, minDistance: 70, maxDistance: 420, maxPolarAngle: Math.PI * 0.52, minPolarAngle: 0.15, rotateSpeed: 0.7 });
    this.canvas.style.touchAction = 'pan-y';
    this.controls.addEventListener('change', () => this.wake());
    // The wheel scrolls the page until the scene has been clicked, so that it is never a trap.
    this.canvas.addEventListener('pointerdown', (e) => { this.down = [e.clientX, e.clientY]; if (e.pointerType === 'mouse') this.controls.enableZoom = true; });
    this.canvas.addEventListener('pointerleave', () => { this.controls.enableZoom = false; });
    this.canvas.addEventListener('pointerup', (e) => { if (this.down && Math.hypot(e.clientX - this.down[0], e.clientY - this.down[1]) < 5) this.pick(e); });
    this.canvas.addEventListener('pointermove', (e) => { if (!e.buttons) this.canvas.style.cursor = this.hit(e) ? 'pointer' : 'grab'; });
    this.canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); this.dead = true; onLost(); });

    const gap = 46;
    const total = tanks.reduce((s, t) => s + t.diameter_cm, 0) + gap * (tanks.length - 1);
    let x = -total / 2;
    this.tanks = {};
    tanks.forEach((t) => { this.tanks[t.tank_id] = this.build(t, x + t.diameter_cm / 2); x += t.diameter_cm + gap; });
    this.bench(total);
    // This version of Three.js takes hex colours as linear light, so they are converted once here.
    const done = new Set();
    this.scene.traverse((o) => [].concat(o.material || []).forEach((m) => { if (m.color && !done.has(m)) { done.add(m); m.color.convertSRGBToLinear(); if (m.map) m.map.encoding = T.sRGBEncoding; } }));
    this.visible = true;
    this.io = new IntersectionObserver(([e]) => { this.visible = e.isIntersecting; this.wake(); });
    this.io.observe(node);
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(node);
    this.resize();
    this.look('both', true);
  }

  // A plain studio: bright panels in a dark room, used only for reflections.
  room() {
    const T = this.T;
    const s = new T.Scene();
    s.background = new T.Color(0x1a232c);
    const panel = (w, h, x, y, z, i) => { const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ toneMapped: false, color: new T.Color(i, i, i * 1.04), side: T.DoubleSide })); m.position.set(x, y, z); m.lookAt(0, 0, 0); s.add(m); };
    panel(6, 9, -9, 3, 5, 5);
    panel(4, 9, 10, 2, 2, 2.4);
    panel(10, 5, 0, 10, 0, 3);
    panel(3, 8, 4, 2, -10, 1.6);
    const pm = new T.PMREMGenerator(this.renderer);
    this.env = pm.fromScene(s, 0.03);
    this.scene.environment = this.env.texture;
    pm.dispose();
    this.scene.add(new T.HemisphereLight(0xdfeaf5, 0x1a2430, 0.35));
    const key = new T.DirectionalLight(0xffffff, 1.5);
    key.position.set(-70, 150, 95);
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    key.shadow.radius = 5;
    key.shadow.bias = -0.0006;
    Object.assign(key.shadow.camera, { left: -90, right: 90, top: 110, bottom: -40, near: 20, far: 360 });
    this.scene.add(key);
  }

  mesh(geo, mat, parent, pos, { cast = false, receive = false, part = null } = {}) {
    const m = new this.T.Mesh(geo, mat);
    if (pos) m.position.set(...pos);
    m.castShadow = cast;
    m.receiveShadow = receive;
    if (part) m.userData.part = part;
    parent.add(m);
    return m;
  }

  bench(total) {
    const T = this.T;
    const w = total + 58;
    this.mesh(new T.BoxGeometry(w, 3, 54), new T.MeshStandardMaterial({ color: 0x2a343e, roughness: 0.7, metalness: 0.25 }), this.scene, [0, -5.2, -3], { receive: true });
    this.mesh(new T.BoxGeometry(w, 0.5, 0.4), new T.MeshStandardMaterial({ color: 0x4b5a69, roughness: 0.4, metalness: 0.7 }), this.scene, [0, -3.9, 24]);
    const floor = this.mesh(new T.PlaneGeometry(900, 900), new T.ShadowMaterial({ opacity: 0.35 }), this.scene, [0, -6.8, 0], { receive: true });
    floor.rotation.x = -Math.PI / 2;
  }

  build(t, x) {
    const T = this.T;
    const g = new T.Group();
    g.position.x = x;
    g.userData.tank = t.tank_id;
    this.scene.add(g);
    const R = t.diameter_cm / 2;
    const H = t.max_height_cm;
    const probeY = t.sensor_mount_height_cm;
    const steel = new T.MeshStandardMaterial({ color: C.steel, roughness: 0.32, metalness: 0.85 });
    const black = new T.MeshStandardMaterial({ color: C.dark, roughness: 0.55, metalness: 0.3 });
    const k = { t, g, R, H, x, level: null, target: null, parts: {} };

    // Foot, tank walls and rim.
    this.mesh(new T.CylinderGeometry(R + 2.2, R + 2.6, 2.4, 72), black, g, [0, -2.5, 0], { cast: true, receive: true });
    this.mesh(new T.CylinderGeometry(R + 0.4, R + 0.4, 0.8, 72), black, g, [0, -0.8, 0], { receive: true });
    k.glass = new T.MeshPhysicalMaterial({ color: 0xdcecf8, roughness: 0.06, metalness: 0, transparent: true, opacity: 0.1, side: T.DoubleSide, depthWrite: false, clearcoat: 1, envMapIntensity: 0.9 });
    k.wall = this.mesh(new T.BufferGeometry(), k.glass, g, [0, H / 2, 0], { part: 'walls' });
    k.wall.renderOrder = 6;
    k.rim = this.mesh(new T.BufferGeometry(), new T.MeshPhysicalMaterial({ color: 0xcfe0ee, roughness: 0.2, transparent: true, opacity: 0.75 }), g, [0, H, 0], { part: 'walls' });

    // Depth scale on a strip beside the tank, every 5 cm, numbered every 10.
    const strip = new T.Group();
    strip.position.set(-(R + 1.6), 0, 0);
    g.add(strip);
    this.mesh(new T.BoxGeometry(1.5, H, 0.3), new T.MeshStandardMaterial({ color: 0x10171e, roughness: 0.7 }), strip, [0, H / 2, 0], { part: 'walls' });
    const tick = new T.MeshBasicMaterial({ toneMapped: false, color: 0xa9b7c4 });
    for (let c = 0; c <= H; c += 5) this.mesh(new T.BoxGeometry(c % 10 ? 0.6 : 1.1, 0.14, 0.1), tick, strip, [0.1, c, 0.2]);
    for (let c = 0; c <= H; c += 10) strip.add(this.number(String(c), -2.3, c));
    const alarm = (y, color) => this.mesh(new T.TorusGeometry(R + 0.55, 0.16, 8, 96), new T.MeshBasicMaterial({ toneMapped: false, color }), g, [0, y, 0], { part: 'walls' }).rotateX(Math.PI / 2);
    alarm(t.warn_threshold_cm, C.warn);
    alarm(t.crit_threshold_cm, C.crit);

    // Water: a body and its surface. Rebuilt only when the tank is opened or closed.
    k.waterMat = new T.MeshPhysicalMaterial({ color: C.water, roughness: 0.12, transparent: true, opacity: 0.8, envMapIntensity: 0.35, depthWrite: false, side: T.DoubleSide });
    k.surfaceMat = new T.MeshPhysicalMaterial({ color: C.surface, roughness: 0.08, transparent: true, opacity: 0.6, envMapIntensity: 0.8, side: T.DoubleSide, depthWrite: false });
    k.water = this.mesh(new T.BufferGeometry(), k.waterMat, g, null, { part: 'water' });
    k.water.renderOrder = 2;
    k.surface = this.mesh(new T.BufferGeometry(), k.surfaceMat, g, null, { part: 'water' });
    k.surface.renderOrder = 3;

    // 95 % range of the estimate, the last measurement, and the forecast.
    k.band = this.mesh(new T.CylinderGeometry(R + 0.75, R + 0.75, 1, 72, 1, true), new T.MeshBasicMaterial({ toneMapped: false, color: 0x7eb6f5, transparent: true, opacity: 0.42, side: T.DoubleSide, depthWrite: false }), g, null, { part: 'water' });
    k.band.renderOrder = 7;
    k.meas = this.mesh(new T.TorusGeometry(R + 1, 0.2, 8, 96), new T.MeshBasicMaterial({ toneMapped: false, color: C.ink }), g, null, { part: 'probe' });
    k.meas.rotation.x = Math.PI / 2;
    k.ahead = new T.Group();
    g.add(k.ahead);
    k.aheadBand = this.mesh(new T.CylinderGeometry(R + 1.5, R + 1.5, 1, 72, 1, true), new T.MeshBasicMaterial({ toneMapped: false, color: 0x7eb6f5, transparent: true, opacity: 0.13, side: T.DoubleSide, depthWrite: false }), k.ahead);
    k.aheadBand.renderOrder = 8;
    k.aheadLine = new T.LineLoop(new T.BufferGeometry().setFromPoints(Array.from({ length: 96 }, (_, i) => new T.Vector3(Math.cos((i / 48) * Math.PI) * (R + 1.5), 0, Math.sin((i / 48) * Math.PI) * (R + 1.5)))), new T.LineDashedMaterial({ toneMapped: false, color: 0x7eb6f5, dashSize: 1.6, gapSize: 1.1 }));
    k.aheadLine.computeLineDistances();
    k.ahead.add(k.aheadLine);

    // Probe on its stand, at the documented height above the tank floor.
    const back = -(R + 5);
    this.mesh(new T.CylinderGeometry(0.7, 0.7, probeY + 8, 20), steel, g, [0, (probeY + 8) / 2 - 3.7, back], { cast: true, part: 'probe' });
    this.mesh(new T.BoxGeometry(1.3, 1.1, R + 6), steel, g, [0, probeY + 3.4, back / 2], { cast: true, part: 'probe' });
    k.probeMat = new T.MeshStandardMaterial({ color: 0x3a4855, roughness: 0.45, metalness: 0.4 });
    this.mesh(new T.CylinderGeometry(1.25, 1.25, 3, 32), k.probeMat, g, [0, probeY + 1.5, 0], { cast: true, part: 'probe' });
    k.faceMat = new T.MeshStandardMaterial({ color: 0xd9e2ea, roughness: 0.3, metalness: 0.6 });
    this.mesh(new T.CylinderGeometry(1, 1, 0.25, 32), k.faceMat, g, [0, probeY + 0.05, 0], { part: 'probe' });
    k.beamMat = new T.MeshBasicMaterial({ toneMapped: false, color: C.ink, transparent: true, opacity: 0.075, side: T.DoubleSide, depthWrite: false });
    k.beam = this.mesh(new T.CylinderGeometry(1, 3.4, 1, 40, 1, true), k.beamMat, g, null, {});
    k.beam.renderOrder = 5;

    // Inlet over the rim, outlet at the foot. The runs are schematic.
    const pipe = (points, r, part) => this.mesh(new T.TubeGeometry(new T.CatmullRomCurve3(points.map((p) => new T.Vector3(...p)), false, 'catmullrom', 0.05), 60, r, 20), steel, g, null, { cast: true, part });
    const ix = R * 0.52;
    k.inletY = H + 5;
    pipe([[R + 13, -3.6, -6], [R + 13, H + 5, -6], [R + 12.4, H + 9, -5.6], [R + 9, H + 9.6, -4.4], [ix + 1.6, H + 9.6, -1.6], [ix, H + 8.6, -1], [ix, k.inletY, -1]], 0.95, 'inlet');
    k.inletX = ix;
    pipe([[R - 0.3, 1.6, 0], [R + 6.5, 1.6, 0]], 0.8, 'outlet');
    this.mesh(new T.BoxGeometry(2.2, 2.8, 2.8), new T.MeshStandardMaterial({ color: 0x55636f, roughness: 0.4, metalness: 0.7 }), g, [R + 3, 1.6, 0], { cast: true, part: 'outlet' });
    this.mesh(new T.CylinderGeometry(0.25, 0.25, 3, 12), steel, g, [R + 3, 4, 0], { part: 'outlet' });

    // Streams. Their width follows from flow and falling speed; the texture runs at that speed.
    k.stream = this.streamMesh(g, 'inlet');
    k.jet = this.streamMesh(g, 'outlet');
    k.spill = new T.Group();
    g.add(k.spill);
    k.spillMat = new T.MeshPhysicalMaterial({ color: C.surface, map: this.streaks(), transparent: true, opacity: 0.5, roughness: 0.1, depthWrite: false, side: T.DoubleSide });
    this.mesh(new T.CylinderGeometry(R + 0.35, R + 0.6, H + 0.6, 72, 1, true), k.spillMat, k.spill, [0, H / 2, 0], { part: 'water' }).renderOrder = 9;
    k.spill.visible = false;

    k.tag = document.createElement('div');
    k.tag.className = 'rig-tag';
    this.labels.append(k.tag);
    this.carve(k);
    return k;
  }

  number(text, x, y) {
    const T = this.T;
    const c = document.createElement('canvas');
    c.width = 96;
    c.height = 64;
    const q = c.getContext('2d');
    q.font = '500 46px Plex, sans-serif';
    q.fillStyle = '#a9b7c4';
    q.textAlign = 'right';
    q.textBaseline = 'middle';
    q.fillText(text, 92, 34);
    const s = new T.Sprite(new T.SpriteMaterial({ map: new T.CanvasTexture(c), transparent: true, depthWrite: false }));
    s.scale.set(3.6, 2.4, 1);
    s.position.set(x, y, 0);
    return s;
  }

  streaks() {
    const T = this.T;
    const c = document.createElement('canvas');
    c.width = 64;
    c.height = 128;
    const q = c.getContext('2d');
    q.fillStyle = '#7fa9cf';
    q.fillRect(0, 0, 64, 128);
    for (let i = 0; i < 26; i++) { // fixed pattern, repeated along the stream
      q.fillStyle = i % 3 ? 'rgba(255,255,255,.5)' : 'rgba(30,70,120,.35)';
      q.fillRect((i * 23) % 64, (i * 47) % 128, 3 + (i % 4), 22 + ((i * 7) % 30));
    }
    const t = new T.CanvasTexture(c);
    t.wrapS = t.wrapT = T.RepeatWrapping;
    t.repeat.set(1, 2);
    return t;
  }

  streamMesh(g, part) {
    const T = this.T;
    const map = this.streaks();
    const m = this.mesh(new T.BufferGeometry(), new T.MeshPhysicalMaterial({ color: 0xbfe0ff, map, transparent: true, opacity: 0.85, roughness: 0.05 }), g, null, { part });
    m.renderOrder = 4;
    m.visible = false;
    return m;
  }

  // Builds walls and water either whole or with a wedge removed.
  carve(k) {
    const T = this.T;
    const { R, H } = k;
    const s = this.cut ? CUT.start + CUT.open : 0;
    const len = this.cut ? Math.PI * 2 - CUT.open : Math.PI * 2;
    const swap = (m, geo) => { m.geometry.dispose(); m.geometry = geo; };
    swap(k.wall, new T.CylinderGeometry(R + 0.35, R + 0.35, H, 96, 1, true, s, len));
    swap(k.rim, new T.TorusGeometry(R + 0.2, 0.32, 10, 96, len));
    k.rim.rotation.set(-Math.PI / 2, 0, s - Math.PI / 2);
    const side = new T.CylinderGeometry(R, R, 1, 96, 1, true, s, len);
    if (this.cut) {
      // Two flat faces close the opening, so the water reads as a solid section.
      const a = [side];
      for (const th of [s, s + len]) {
        const p = new T.PlaneGeometry(R, 1);
        p.translate(R / 2, 0, 0);
        p.rotateY(th - Math.PI / 2);
        a.push(p);
      }
      swap(k.water, this.join(a));
    } else swap(k.water, side);
    const top = new T.CircleGeometry(R, 96, s - Math.PI / 2, len);
    top.rotateX(-Math.PI / 2);
    swap(k.surface, top);
    k.glass.opacity = this.cut ? 0.14 : 0.1;
  }

  join(list) {
    const T = this.T;
    const flat = list.map((q) => q.toNonIndexed());
    const out = new T.BufferGeometry();
    for (const name of ['position', 'normal', 'uv']) {
      const size = name === 'uv' ? 2 : 3;
      const data = new Float32Array(flat.reduce((n, f) => n + f.attributes[name].array.length, 0));
      let at = 0;
      for (const f of flat) { data.set(f.attributes[name].array, at); at += f.attributes[name].array.length; }
      out.setAttribute(name, new T.BufferAttribute(data, size));
    }
    list.forEach((q) => q.dispose());
    return out;
  }

  setCut(on) { this.cut = on; Object.values(this.tanks).forEach((k) => { this.carve(k); this.pose(k); }); this.shadows(); this.wake(); }

  // s: { level, sigma, measured, inflow, outflow, overflowing, fault, silent, forecast: {level, lower, upper} | null, title }
  update(id, s) {
    const k = this.tanks[id];
    k.s = s;
    k.target = s.level;
    if (k.level === null || s.level === null || calm()) k.level = s.level;
    k.tag.innerHTML = s.title;
    k.faceMat.color.set(s.fault || s.silent ? C.warn : 0xd9e2ea).convertSRGBToLinear();
    k.beamMat.color.set(s.fault ? C.warn : C.ink).convertSRGBToLinear();
    k.beam.visible = !s.silent;
    k.beamMat.opacity = s.fault ? 0.16 : 0.075;
    this.pose(k);
    this.shadows();
    this.wake();
  }

  pose(k) {
    const { s, R, H } = k;
    if (!s) return;
    const known = k.level !== null;
    const h = Math.max(0.02, k.level ?? 0.02);
    k.water.visible = k.surface.visible = known;
    k.water.scale.y = h;
    k.water.position.y = h / 2;
    k.surface.position.y = h;
    const lo = Math.max(0, h - 1.96 * s.sigma);
    const hi = Math.min(H, h + 1.96 * s.sigma);
    k.band.visible = known && hi - lo > 0.05;
    k.band.scale.y = Math.max(0.05, hi - lo);
    k.band.position.y = (hi + lo) / 2;
    k.meas.visible = s.measured !== null;
    if (s.measured !== null) k.meas.position.y = s.measured;
    // The beam ends where the probe heard its echo, or fades out above the water when there is none.
    const end = s.measured ?? h;
    const top = k.t.sensor_mount_height_cm;
    k.beam.scale.y = Math.max(1, top - end);
    k.beam.position.y = (top + end) / 2;
    k.ahead.visible = Boolean(s.forecast);
    if (s.forecast) {
      k.aheadBand.scale.y = Math.max(0.05, s.forecast.upper - s.forecast.lower);
      k.aheadBand.position.y = (s.forecast.upper + s.forecast.lower) / 2;
      k.aheadLine.position.y = s.forecast.level;
    }
    this.pour(k.stream, s.inflow, k.inletY - h, (m, r, len) => { m.position.set(k.inletX, k.inletY - len / 2, -1); });
    this.squirt(k, s.outflow, h);
    k.spill.visible = Boolean(s.overflowing);
  }

  pour(m, q, drop, place) {
    m.visible = q > 0.05 && drop > 0.2;
    if (!m.visible) return;
    const v0 = q / (Math.PI * 0.95 ** 2); // as it leaves the pipe
    const v1 = Math.sqrt(v0 * v0 + 2 * G * drop);
    const r = (v) => Math.max(0.12, Math.sqrt(q / (Math.PI * Math.max(v, 1))));
    const key = `${q.toFixed(0)} ${drop.toFixed(0)}`;
    if (m.userData.key !== key) {
      m.userData.key = key;
      m.geometry.dispose();
      m.geometry = new this.T.CylinderGeometry(Math.min(0.9, r(v0)), r(v1), drop, 16, 1, true);
    }
    m.userData.speed = (v0 + v1) / 2 / 60;
    place(m, r, drop);
  }

  squirt(k, q, h) {
    const T = this.T;
    const m = k.jet;
    m.visible = q > 0.05;
    if (!m.visible) return;
    const key = `${q.toFixed(0)} ${h.toFixed(0)}`;
    m.userData.speed = Math.sqrt(2 * G * h) / 60;
    if (m.userData.key === key) return;
    m.userData.key = key;
    // Falls from the pipe mouth on to the bench: 5 cm, whatever the level behind it.
    const v = Math.min(60, Math.sqrt(2 * G * h) * 0.25);
    const x0 = k.R + 6.5;
    const pts = Array.from({ length: 8 }, (_, i) => { const t = (i / 7) * Math.sqrt((2 * 5.1) / G); return new T.Vector3(x0 + v * t, 1.6 - 0.5 * G * t * t, 0); });
    m.geometry.dispose();
    m.geometry = new T.TubeGeometry(new T.CatmullRomCurve3(pts), 20, Math.min(0.75, Math.max(0.15, Math.sqrt(q / (Math.PI * 60)))), 12);
  }

  shadows() { this.renderer.shadowMap.needsUpdate = true; }

  frame(id) {
    const k = this.tanks[id];
    const all = Object.values(this.tanks);
    const top = Math.max(...(k ? [k] : all).map((q) => q.t.sensor_mount_height_cm)) + 12;
    const wide = k ? k.R * 2 + 38 : all.reduce((s, q) => Math.max(s, Math.abs(q.x) + q.R + 16), 0) * (this.node.clientWidth < 480 ? 2.5 : 2); // room for the level labels on a phone
    const half = Math.tan((this.camera.fov * Math.PI) / 360);
    const dist = Math.max((top + 12) / 2 / half, wide / 2 / half / this.camera.aspect) * (k ? 0.97 : 1.02) + (k ? 0 : 14);
    return { target: new this.T.Vector3(k ? k.x + 2 : 0, (top - 8) / 2, 0), dist };
  }

  // view: 'both' or a tank id. Moves the camera there, or jumps when asked or when motion is reduced.
  look(view, jump = false) {
    this.view = view;
    for (const [id, k] of Object.entries(this.tanks)) { k.g.visible = view === 'both' || view === id; k.tag.hidden = !k.g.visible; }
    this.shadows();
    const { target, dist } = this.frame(view);
    const dir = new this.T.Vector3(0.34, 0.2, 1).normalize();
    this.goal = { target, pos: target.clone().add(dir.multiplyScalar(dist)) };
    if (jump || calm()) { this.controls.target.copy(this.goal.target); this.camera.position.copy(this.goal.pos); this.goal = null; this.controls.update(); }
    this.wake();
  }

  zoom(factor) {
    this.goal = null;
    const v = this.camera.position.clone().sub(this.controls.target);
    v.setLength(Math.min(420, Math.max(70, v.length() * factor)));
    this.camera.position.copy(this.controls.target).add(v);
    this.controls.update();
    this.wake();
  }

  turn(angle) {
    this.goal = null;
    const v = this.camera.position.clone().sub(this.controls.target).applyAxisAngle(new this.T.Vector3(0, 1, 0), angle);
    this.camera.position.copy(this.controls.target).add(v);
    this.controls.update();
    this.wake();
  }

  hit(e) {
    const T = this.T;
    const r = this.canvas.getBoundingClientRect();
    this.ray ??= new T.Raycaster();
    this.ray.setFromCamera(new T.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2), this.camera);
    const found = this.ray.intersectObjects(Object.values(this.tanks).map((k) => k.g).filter((g) => g.visible), true).filter((h) => h.object.visible && h.object.userData.part);
    // Glass is in front of everything, so it only counts when nothing else is behind it.
    return found.find((h) => h.object.userData.part !== 'walls') || found[0] || null;
  }

  pick(e) {
    const h = this.hit(e);
    if (!h) return;
    let g = h.object;
    while (g && !g.userData.tank) g = g.parent;
    this.onSelect(g.userData.tank, h.object.userData.part);
  }

  resize() {
    const w = this.node.clientWidth;
    const h = this.node.clientHeight;
    if (!w || !h) return;
    this.renderer.setPixelRatio(this.ratio);
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.look(this.view, true);
    this.shadows();
  }

  wake() { if (!this.raf && this.visible && !this.dead) this.raf = requestAnimationFrame((t) => this.step(t)); }

  step(now) {
    this.raf = null;
    if (this.dead) return;
    const flowing = !calm() && Object.values(this.tanks).some((k) => k.stream.visible || k.jet.visible || k.spill.visible);
    let moving = Boolean(this.goal);
    if (this.last && now - this.last < 30 && !moving) { if (flowing || this.dirty) this.wake(); return; }
    const dt = Math.min(0.4, (now - (this.last || now)) / 1000);
    this.last = now;
    if (this.goal) {
      const f = 1 - Math.exp(-dt * 6);
      this.camera.position.lerp(this.goal.pos, f);
      this.controls.target.lerp(this.goal.target, f);
      if (this.camera.position.distanceTo(this.goal.pos) < 0.3) this.goal = null;
      this.controls.update();
    }
    for (const k of Object.values(this.tanks)) {
      if (k.target !== null && k.level !== null && k.level !== k.target) {
        const d = k.target - k.level;
        k.level = Math.abs(d) < 0.01 ? k.target : k.level + d * (1 - Math.exp(-dt * 3));
        this.pose(k);
        moving = true;
      }
      if (flowing) {
        for (const m of [k.stream, k.jet]) if (m.visible) m.material.map.offset.y = (m.material.map.offset.y + dt * Math.min(3, m.userData.speed)) % 1;
        if (k.spill.visible) k.spillMat.map.offset.y = (k.spillMat.map.offset.y + dt * 0.9) % 1;
      }
    }
    this.dirty = moving;
    const t0 = performance.now();
    this.renderer.render(this.scene, this.camera);
    this.place();
    // A slow graphics card gets fewer pixels rather than fewer updates.
    this.slow = performance.now() - t0 > 45 ? (this.slow || 0) + 1 : 0;
    if (this.slow > 5 && this.ratio > 1) { this.ratio = 1; this.renderer.setPixelRatio(1); this.slow = 0; }
    if (moving || flowing) this.wake();
  }

  place() {
    const w = this.node.clientWidth;
    const h = this.node.clientHeight;
    for (const k of Object.values(this.tanks)) {
      const v = new this.T.Vector3(k.x - k.R - 2, k.level ?? 0, 6).project(this.camera);
      k.tag.hidden = !k.g.visible || v.z > 1 || Math.abs(v.x) > 1.1;
      const x = Math.max(((v.x + 1) / 2) * w, k.tag.offsetWidth + 26);
      k.tag.style.transform = `translate(${x}px, ${((1 - v.y) / 2) * h}px) translate(calc(-100% - 22px), -50%)`;
    }
  }

  destroy() {
    this.dead = true;
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.io.disconnect();
    this.controls.dispose();
    this.scene.traverse((o) => { o.geometry?.dispose(); [].concat(o.material || []).forEach((m) => { m.map?.dispose(); m.dispose(); }); });
    this.env.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.node.replaceChildren();
  }
}
