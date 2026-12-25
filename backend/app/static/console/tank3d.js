// Optional 3D view of one tank. Three.js is loaded only when the view is opened.
let loading = null;
function script(src) {
  return new Promise((ok, fail) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = ok;
    s.onerror = () => fail(new Error(`could not load ${src}`));
    document.head.append(s);
  });
}
const load = () => (loading ??= script('/static/vendor/three.min.js').then(() => script('/static/vendor/OrbitControls.js')));

export class Tank3D {
  static async create(node, tank) { await load(); return new Tank3D(node, tank); }

  constructor(node, tank) {
    const T = window.THREE;
    this.node = node;
    this.target = 0;
    this.level = 0;
    const R = tank.diameter_cm / 2;
    const H = tank.max_height_cm;
    this.H = H;
    this.renderer = new T.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    node.replaceChildren(this.renderer.domElement);
    this.scene = new T.Scene();
    // Same framing for both tanks, so relative size stays true.
    this.camera = new T.PerspectiveCamera(32, 300 / 408, 1, 1000);
    this.camera.position.set(108, 92, 162);
    this.controls = new T.OrbitControls(this.camera, this.renderer.domElement);
    this.controls.target.set(0, 41, 0);
    this.controls.update();
    this.controls.enableZoom = false;
    this.controls.enablePan = false;
    this.controls.maxPolarAngle = Math.PI / 2;
    this.controls.addEventListener('change', () => this.draw());
    this.scene.add(new T.HemisphereLight(0xdfe9f2, 0x1a232d, 0.75));
    const sun = new T.DirectionalLight(0xffffff, 0.6);
    sun.position.set(60, 120, 80);
    this.scene.add(sun);
    const add = (geo, mat, y0) => { const m = new T.Mesh(geo, mat); m.position.y = y0; this.scene.add(m); return m; };
    add(new T.CylinderGeometry(R, R, H, 64, 1, true), new T.MeshStandardMaterial({ color: 0x9fb3c6, transparent: true, opacity: 0.16, side: T.DoubleSide, depthWrite: false }), H / 2);
    add(new T.CylinderGeometry(R + 1.5, R + 1.5, 1.2, 64), new T.MeshStandardMaterial({ color: 0x374556 }), -0.6);
    this.water = add(new T.CylinderGeometry(R - 0.4, R - 0.4, 1, 64), new T.MeshStandardMaterial({ color: 0x2266b0, transparent: true, opacity: 0.82, roughness: 0.6 }), 0);
    const ring = (y0, color, r = R + 0.15) => { const m = add(new T.TorusGeometry(r, 0.22, 8, 72), new T.MeshBasicMaterial({ color }), y0); m.rotation.x = Math.PI / 2; };
    ring(H, 0x7d8b99);
    ring(tank.warn_threshold_cm, 0xdfa338);
    ring(tank.crit_threshold_cm, 0xeb6263);
    add(new T.CylinderGeometry(1.6, 1.6, 4, 24), new T.MeshStandardMaterial({ color: 0xa3b0bd }), tank.sensor_mount_height_cm + 2);
    this.ro = new ResizeObserver(() => { const w = node.clientWidth; if (!w) return; this.renderer.setSize(w, (w * 408) / 300, false); this.draw(); });
    this.ro.observe(node);
  }

  update({ level }) {
    this.target = Math.max(0.05, level ?? 0.05);
    if (!this.raf) this.raf = requestAnimationFrame(() => this.step());
  }

  step() {
    this.raf = null;
    const d = this.target - this.level;
    this.level += Math.abs(d) < 0.02 || matchMedia('(prefers-reduced-motion: reduce)').matches ? d : d * 0.12;
    this.water.scale.y = Math.max(0.05, this.level);
    this.water.position.y = this.water.scale.y / 2;
    this.draw();
    if (this.level !== this.target) this.raf = requestAnimationFrame(() => this.step());
  }

  draw() { this.renderer.render(this.scene, this.camera); }

  destroy() { cancelAnimationFrame(this.raf); this.ro.disconnect(); this.controls.dispose(); this.renderer.dispose(); }
}
