// A small, fixed map of the flood model's area: official waterways and lakes, with one depth picture on
// top. Drawn as SVG so that a page can show the city without loading the full map.
import { api, esc } from './lib.js';

export const DEPTHS = [['3 to 15 cm', '#1c5796'], ['15 to 30 cm', '#338ced'], ['30 to 60 cm', '#7eb6f5'], ['over 60 cm', '#d6e8fc']];
export const depthKey = () => `<div class="depth-key">${DEPTHS.map(([n, c]) => `<span><i style="background:${c}"></i>${n}</span>`).join('')}</div>`;

const W = 900;
let base = null;
const PLACES = [['Velachery', 80.218, 12.9815], ['Pallikaranai marsh', 80.2137, 12.9349], ['Saidapet', 80.2231, 13.0213], ['Porur', 80.1565, 13.0382], ['Tambaram', 80.1, 12.9249]];

async function load() {
  const [meta, ways, lakes] = await Promise.all(['dem_metadata', 'waterways', 'waterbodies'].map((l) => api(`/api/urban/geo/${l}`)));
  const quad = meta.bounds_wgs84_quad;
  const x0 = Math.min(...quad.map((p) => p[0]));
  const x1 = Math.max(...quad.map((p) => p[0]));
  const y0 = Math.min(...quad.map((p) => p[1]));
  const y1 = Math.max(...quad.map((p) => p[1]));
  const sx = W / (x1 - x0);
  const sy = sx / Math.cos((((y0 + y1) / 2) * Math.PI) / 180);
  const H = Math.round((y1 - y0) * sy);
  const at = ([x, y]) => [((x - x0) * sx), ((y1 - y) * sy)];
  const ring = (r) => `M${r.map((p) => at(p).map((v) => v.toFixed(1)).join(' ')).join('L')}`;
  const shape = (g) => ({
    Polygon: () => g.coordinates.map(ring).join(''), MultiPolygon: () => g.coordinates.flat().map(ring).join(''),
    LineString: () => ring(g.coordinates), MultiLineString: () => g.coordinates.map(ring).join(''),
  }[g.type]?.() || '');
  const d = (gj) => gj.features.map((f) => shape(f.geometry)).join('');
  return { H, at, km: sy / 111.32, ways: d(ways), lakes: d(lakes) };
}

export class CityMap {
  constructor(node, { labels = true } = {}) { this.node = node; this.labels = labels; node.classList.add('cmap'); node.innerHTML = '<div class="skeleton"></div>'; }

  // image is a picture of the grid, stretched over the model's area. label describes it to screen readers.
  async update(image, label) {
    base ??= load().catch((err) => { base = null; throw err; });
    const b = await base;
    const bar = 5 * b.km;
    this.node.innerHTML = `<svg viewBox="0 0 ${W} ${b.H}" role="img" aria-label="${esc(label)}">
      <image href="/api/urban/geo/hillshade" width="${W}" height="${b.H}" preserveAspectRatio="none" opacity=".55"/>
      <path d="${b.lakes}" fill="#16324a"/><path d="${b.ways}" fill="#16324a" stroke="#24506f" stroke-width=".8"/>
      ${image ? `<image href="${image}" width="${W}" height="${b.H}" preserveAspectRatio="none" style="image-rendering:pixelated"/>` : ''}
      ${this.labels ? PLACES.map(([n, x, y]) => { const [px, py] = b.at([x, y]); return `<text x="${px}" y="${py}" text-anchor="middle" style="font-size:19px">${n}</text>`; }).join('') : ''}
      <path d="M20 ${b.H - 20}h${bar}" stroke="var(--ink-2)" stroke-width="3"/><text x="${28 + bar}" y="${b.H - 14}" style="font-size:19px">5 km</text></svg>`;
  }
}
