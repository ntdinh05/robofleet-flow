// Pure chart arithmetic, kept apart from the drawing so it can be tested.

// Round tick values covering [min, max], about `count` of them.
export function ticks(min, max, count = 4) {
  if (!(max > min)) return [min];
  const rough = (max - min) / count, power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map(m => m * power).find(s => s >= rough * 0.999);
  const out = [];
  for (let i = Math.ceil(min / step - 1e-9); i * step <= max + step * 1e-9; i++) out.push(+(i * step).toFixed(10));
  return out;
}

// Index of the last point at or before time t, or -1.
export function indexAt(points, t) {
  let lo = 0, hi = points.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid][0] <= t) lo = mid + 1; else hi = mid;
  }
  return lo - 1;
}

// The point in effect at time t, or null when the data had stopped by then.
export function pointAt(points, t, stale = 3) {
  const p = points[indexAt(points, t)];
  return p && t - p[0] <= stale ? p : null;
}

// SVG path through the points, lifted where the data stopped for a while.
export function path(points, x, y, gap = 3) {
  let d = '', last = null;
  for (const p of points) {
    d += `${last === null || p[0] - last > gap ? 'M' : 'L'}${x(p).toFixed(1)} ${y(p).toFixed(1)}`;
    last = p[0];
  }
  return d;
}

export function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds)), pad = n => String(n).padStart(2, '0');
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

export function size(bytes) {
  return bytes < 1e6 ? `${Math.round(bytes / 1e3)} kB`
    : bytes < 1e9 ? `${(bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB` : `${(bytes / 1e9).toFixed(1)} GB`;
}
