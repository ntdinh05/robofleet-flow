// The live data strip: what is being asked of the robot, what reaches the motors, what it senses.
import { path } from './series.js';

const SVG = 'http://www.w3.org/2000/svg';
const $ = id => document.getElementById(id);
const SPAN = 30; // seconds of history in the small chart

// Readable facts from one controller/sensor state.
export function facts(pad) {
  const wanted = pad.chosen ?? pad.asked ?? pad.nav;
  const idle = pad.asked && !pad.asked[0] && !pad.asked[1];
  // While the e-stop is on, the motors ignore whatever is still being sent.
  const real = v => (v == null ? null : pad.stopped ? 0 : v);
  const seen = Object.values(pad.range).filter(v => v != null), near = seen.filter(v => v !== 'clear');
  return {
    asked: wanted?.[0] ?? null, sent: real(pad.sent?.[0]), turn: real(pad.sent?.[1]),
    control: pad.asked ? 'Controller' : pad.nav ? 'Navigation' : 'Nobody',
    controlNote: pad.asked && pad.nav && idle ? 'Idle, but overrides navigation'
      : pad.asked ? (idle ? 'Connected, idle' : 'Driving') : pad.nav ? 'Driving itself' : 'No commands arriving',
    braking: !pad.stopped && (pad.chosen?.[0] ?? 0) > 0.02 && pad.sent != null && Math.abs(pad.sent[0]) < 0.001,
    nearest: near.length ? `${Math.min(...near).toFixed(2)} m` : seen.length ? 'Clear' : 'No data',
  };
}

const tiles = {};
let history = [], drawn = 0;

function tile(name, title) {
  const box = document.createElement('div'), head = document.createElement('span');
  const value = document.createElement('strong'), note = document.createElement('small');
  box.className = 'tile';
  head.textContent = title;
  box.append(head, value, note);
  tiles[name] = { box, value, note };
  return box;
}

function set(name, value, note = '', mood = '') {
  const t = tiles[name];
  if (t.value.textContent !== value) t.value.textContent = value;
  if (t.note.textContent !== note) t.note.textContent = note;
  t.note.title = note;
  t.box.className = `tile ${mood}`;
}

export function setUpLive() {
  const chart = document.createElement('figure');
  chart.id = 'speed-chart';
  const caption = document.createElement('figcaption');
  for (const [name, n] of [['Asked', 1], ['Sent to motors', 2]]) {
    const item = document.createElement('span'), key = document.createElement('i');
    key.style.background = `var(--series-${n})`;
    item.append(key, name);
    caption.append(item);
  }
  caption.append('30 s');
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Speed asked for and sent to the motors, last 30 seconds');
  chart.append(caption, svg);
  $('live').replaceChildren(tile('sent', 'Speed to motors'), chart, tile('turn', 'Turning'), tile('setting', 'Speed setting'),
    tile('control', 'In control'), tile('front', 'In front'), tile('distance', 'Beacon'), tile('warning', 'Latest warning'));
  tiles.warning.box.id = 'warning-tile';
  showLive(null);
}

const num = (v, unit) => (v == null ? '–' : `${Math.abs(v).toFixed(2)} ${unit}`);

export function showLive(pad, { replay = false } = {}) {
  $('live').classList.toggle('replay', replay);
  if (!pad?.range) { // not connected, or an older server
    for (const name of Object.keys(tiles)) set(name, '–');
    tiles.distance.box.hidden = true;
    remember(null, null);
    return;
  }
  const f = facts(pad), [speed, turn] = pad.setting, warning = pad.warnings[0];
  set('sent', num(f.sent, 'm/s'), pad.stopped ? 'E-stop is on' : pad.fault ? 'Motor fault' : f.braking ? 'Obstacle brake is on'
    : f.sent > 0 ? 'Forward' : f.sent < 0 ? 'Backward' : f.sent === 0 ? 'Standing still' : 'No commands', pad.fault ? 'bad' : f.braking ? 'warn' : '');
  set('turn', num(f.turn, 'rad/s'), f.turn > 0 ? 'Left' : f.turn < 0 ? 'Right' : f.turn === 0 ? 'Straight' : '');
  set('setting', num(speed, 'm/s'), speed == null && turn == null ? (replay ? 'Not known here' : 'Shown once you drive') : `Turn ${num(turn, 'rad/s')}`);
  set('control', f.control, f.controlNote, f.controlNote.includes('overrides') ? 'warn' : '');
  const side = v => (v == null ? '–' : v === 'clear' ? 'clear' : v.toFixed(2));
  set('front', f.nearest, f.nearest === 'No data' ? 'Distance sensors are silent'
    : `L ${side(pad.range.left)}  C ${side(pad.range.center)}  R ${side(pad.range.right)}`, f.nearest === 'No data' || f.braking ? 'warn' : '');
  set('distance', pad.distance == null ? '–' : `${pad.distance.toFixed(1)} m`, 'By GPS');
  tiles.distance.box.hidden = pad.distance == null;
  if (warning) set('warning', warning.text, `${warning.time}, ${warning.node}${warning.count > 1 ? `, ${warning.count} times` : ''}`, warning.bad ? 'bad' : 'warn');
  else set('warning', 'None', replay ? 'So far in this run' : 'Since this page started watching');
  if (!replay) remember(f.asked, f.sent);
}

function remember(asked, sent) {
  const now = performance.now() / 1000;
  history.push([now, asked, sent]);
  history = history.filter(p => p[0] > now - SPAN - 1);
  if (now - drawn < 0.2) return;
  drawn = now;
  drawHistory(now);
}

function drawHistory(now) {
  const svg = $('speed-chart').querySelector('svg'), w = svg.clientWidth, h = svg.clientHeight;
  if (!w || !h) return;
  const values = history.flatMap(p => [p[1], p[2]]).filter(v => v != null);
  const high = Math.max(1, ...values) * 1.08, low = Math.min(0, ...values) * 1.08;
  const x = p => 24 + (p[0] - now + SPAN) / SPAN * (w - 26), y = v => h - 3 - (v - low) / (high - low) * (h - 8);
  const make = (tag, attrs, text) => {
    const e = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    return e;
  };
  const marks = low < 0 ? [low / 1.08, 0, high / 1.08] : [0, high / 1.08];
  svg.replaceChildren(...marks.flatMap(v => [make('line', { class: 'grid', x1: 24, x2: w, y1: y(v), y2: y(v) }),
    make('text', { x: 20, y: y(v) + (v === marks.at(-1) ? 7 : 1), 'text-anchor': 'end' }, +v.toFixed(1))]),
  ...[1, 2].map(i => make('path', { class: i === 1 ? 'series under' : 'series', stroke: `var(--series-${i})`,
    d: path(history.filter(p => p[i] != null && p[0] >= now - SPAN), x, p => y(p[i]), 2) })));
}
