// The follow charts: distance to the beacon, speed, and both GPS tracks.
import { clock, path, pointAt, ticks } from './series.js';

const SVG = 'http://www.w3.org/2000/svg';
const COLORS = { GPS: 1, "Robot's own estimate": 2, 'Asked for': 1, 'Sent to motors': 2, Robot: 1, Beacon: 2 };
const PAD = { left: 38, right: 12, top: 8, bottom: 20 };

function make(tag, attrs = {}, text) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}

const color = name => `var(--series-${COLORS[name]})`;

// A titled box with a legend that always shows the values at the current moment.
function frame(title, names) {
  const box = document.createElement('figure');
  const head = document.createElement('figcaption');
  const strong = document.createElement('strong');
  strong.textContent = title;
  head.append(strong);
  const values = {};
  for (const name of names) {
    const item = document.createElement('span'), key = document.createElement('i');
    key.style.background = color(name);
    values[name] = document.createElement('b');
    item.append(key, name, ' ', values[name]);
    head.append(item);
  }
  const svg = make('svg', { role: 'img', 'aria-label': title });
  box.append(head, svg);
  return { box, svg, values };
}

// One chart over time. jump(t) is called when a moment is clicked.
function timeChart(title, unit, series, duration, jump) {
  const names = Object.keys(series), { box, svg, values } = frame(title, names);
  const all = names.flatMap(n => series[n].map(p => p[1]));
  let cursor = null, guide = null, now = 0, hover = null, w = 0;
  const top = Math.max(...all, 0), low = Math.min(...all, 0);
  const marks = ticks(low, top > low ? top * 1.05 : 1, 3);
  const high = Math.max(top * 1.05, marks.at(-1), low + 0.1);
  const span = Math.max(duration, 1);
  const x = t => PAD.left + t / span * (w - PAD.left - PAD.right);
  const readout = () => {
    const t = hover ?? now;
    for (const n of names) {
      const p = pointAt(series[n], t);
      values[n].textContent = p ? `${p[1].toFixed(unit === 'm' ? 1 : 2)} ${unit}` : '–';
    }
  };
  const place = (line, t) => { line.setAttribute('x1', x(t)); line.setAttribute('x2', x(t)); };
  const draw = () => {
    w = svg.clientWidth;
    const h = svg.clientHeight;
    if (!w || !h) return;
    const y = v => h - PAD.bottom - (v - low) / (high - low) * (h - PAD.top - PAD.bottom);
    svg.replaceChildren();
    for (const v of marks) {
      svg.append(make('line', { class: 'grid', x1: PAD.left, x2: w - PAD.right, y1: y(v), y2: y(v) }),
        make('text', { x: PAD.left - 6, y: y(v) + 4, 'text-anchor': 'end' }, v));
    }
    for (const t of timeTicks(span, w)) {
      svg.append(make('text', { x: x(t), y: h - 5, 'text-anchor': t ? 'middle' : 'start' }, clock(t)));
    }
    for (const n of names) {
      // The first line is drawn wide, so it still shows where the second one covers it.
      svg.append(make('path', { class: names.length > 1 && n === names[0] ? 'series under' : 'series', stroke: color(n),
        d: path(series[n], p => x(p[0]), p => y(p[1])) }));
    }
    guide = make('line', { class: 'guide', y1: PAD.top, y2: h - PAD.bottom, visibility: 'hidden' });
    cursor = make('line', { class: 'cursor', y1: PAD.top, y2: h - PAD.bottom });
    svg.append(guide, cursor);
    place(cursor, now);
  };
  const timeOf = e => {
    const left = svg.getBoundingClientRect().left;
    return Math.min(duration, Math.max(0, (e.clientX - left - PAD.left) / (w - PAD.left - PAD.right) * span));
  };
  svg.addEventListener('pointermove', e => {
    if (!guide) return;
    hover = timeOf(e);
    guide.setAttribute('visibility', 'visible');
    place(guide, hover);
    readout();
  });
  svg.addEventListener('pointerleave', () => {
    hover = null;
    guide?.setAttribute('visibility', 'hidden');
    readout();
  });
  svg.addEventListener('click', e => jump(timeOf(e)));
  return { box, draw, at(t) { now = t; if (cursor) place(cursor, t); readout(); } };
}

function timeTicks(span, w) {
  const step = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200]
    .find(s => span / s <= Math.max(2, w / 90)) ?? 14400;
  return Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => i * step);
}

// Both tracks seen from above, north up, with the same scale both ways.
function map(tracks, jump) {
  const names = Object.keys(tracks), { box, svg } = frame('Map from GPS, north up', names);
  const points = names.flatMap(n => tracks[n]);
  const [x0, x1, y0, y1] = [1, 2].flatMap(i => [Math.min(...points.map(p => p[i])), Math.max(...points.map(p => p[i]))]);
  let dots = {}, now = 0, toScreen = null;
  const at = t => {
    now = t;
    for (const n of names) {
      const p = pointAt(tracks[n], t);
      dots[n]?.setAttribute('visibility', p ? 'visible' : 'hidden');
      if (!p || !dots[n]) continue;
      dots[n].setAttribute('transform', `translate(${toScreen.x(p)} ${toScreen.y(p)})`);
      // Robot on the left and beacon on the right, unless that runs off the edge.
      const left = n === 'Robot' ? toScreen.x(p) > 50 : toScreen.x(p) > svg.clientWidth - 55;
      const label = dots[n].querySelector('text');
      label.setAttribute('x', left ? -10 : 10);
      label.setAttribute('y', n === 'Robot' && !left ? -8 : 4);
      label.setAttribute('text-anchor', left ? 'end' : 'start');
    }
  };
  const draw = () => {
    const w = svg.clientWidth, h = svg.clientHeight;
    if (!w || !h) return;
    const k = Math.min((w - 40) / Math.max(x1 - x0, 4), (h - 44) / Math.max(y1 - y0, 4));
    toScreen = { x: p => w / 2 + (p[1] - (x0 + x1) / 2) * k, y: p => (h - 14) / 2 - (p[2] - (y0 + y1) / 2) * k };
    svg.replaceChildren();
    dots = {};
    for (const n of names) {
      svg.append(make('path', { class: 'series track', stroke: color(n), d: path(tracks[n], toScreen.x, toScreen.y) }));
    }
    for (const n of names) {
      dots[n] = make('g', {});
      dots[n].append(make('circle', { r: 6, fill: color(n), class: 'dot' }),
        make('text', { class: 'name' }, n));
      svg.append(dots[n]);
    }
    const bar = [1, 2, 5, 10, 20, 50, 100, 200, 500].filter(m => m * k <= w / 3).at(-1) ?? 1;
    svg.append(make('line', { class: 'scale', x1: 10, x2: 10 + bar * k, y1: h - 8, y2: h - 8 }),
      make('text', { x: 16 + bar * k, y: h - 4 }, `${bar} m`));
    at(now);
  };
  svg.addEventListener('click', e => {
    if (!toScreen) return;
    const r = svg.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
    let best = null, distance = 25;
    for (const p of points) {
      const d = Math.hypot(toScreen.x(p) - px, toScreen.y(p) - py);
      if (d < distance) [best, distance] = [p, d];
    }
    if (best) jump(best[0]);
  });
  return { box, draw, at };
}

// Fill the holder with whatever this run has data for. Returns { at(t), close() }.
export function charts(holder, series, duration, jump) {
  const list = [];
  if (Object.keys(series.distance).length) list.push(timeChart('Distance to the beacon', 'm', series.distance, duration, jump));
  if (Object.keys(series.speed).length) list.push(timeChart('Forward speed', 'm/s', series.speed, duration, jump));
  if (Object.keys(series.tracks).length) list.push(map(series.tracks, jump));
  const note = document.createElement('p');
  note.className = 'muted';
  note.textContent = 'This run has no GPS or speed data to chart.';
  holder.replaceChildren(...(list.length ? list.map(c => c.box) : [note]));
  // Also runs once at the start, and when a legend wraps or the panel is shown again.
  const sizes = new ResizeObserver(() => list.forEach(c => c.draw()));
  list.forEach(c => sizes.observe(c.box.querySelector('svg')));
  return { close: () => sizes.disconnect(), at: t => list.forEach(c => c.at(t)) };
}
