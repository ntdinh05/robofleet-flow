// The controller panel: a PS4 pad that mirrors the real one, and what the e-stop is doing.

// Numbering of a PS4 pad under joy_node, as used by ps4_teleop.py and e_stop.py.
const BUTTON = { square: 0, cross: 1, circle: 2, triangle: 3, l1: 4, r1: 5, share: 8, options: 9, l3: 10, r3: 11, ps: 12, touchpad: 13 };
const AXIS = { leftX: 0, leftY: 1, steer: 2, l2: 3, r2: 4, rightY: 5, dpadX: 6, dpadY: 7 };
const TRIGGER_ON = -0.5; // triggers go from 1 (released) to -1; the robot reacts below this

import { setUpLive, showLive } from './live.js';

const SVG = 'http://www.w3.org/2000/svg';
const $ = id => document.getElementById(id);

// { state: stopped | released | unknown, title, hint, next: buttons to press now }
export function describe(pad) {
  if (!pad || pad.stopped == null) {
    return { state: 'unknown', title: 'E-stop: unknown', next: [],
      hint: 'No e-stop signal is arriving, so don’t assume it is safe. The motors should stay off without it.' };
  }
  const { joy, fault } = pad;
  const held = name => joy?.buttons[BUTTON[name]] === 1;
  if (pad.stopped) {
    const title = 'E-stop: STOPPED';
    if (fault) return { state: 'stopped', title, next: ['cross'], hint: `${fault}. Check its cable and power, then press Cross, then Options.` };
    if (!joy) return { state: 'stopped', title, next: [], hint: 'No controller signal. Connect the controller to the robot, then press Options.' };
    if (held('cross')) return { state: 'stopped', title, next: [], hint: 'Cross is pressed. Let go, then press Options to release.' };
    return { state: 'stopped', title, next: ['options'], hint: 'The motors are off. Press Options to release.' };
  }
  const out = (hint, next = []) => ({ state: 'released', title: 'E-stop: RELEASED', hint, next });
  if (fault) return out(`Motors off: ${fault}. Check its cable and power, then press Cross, then Options.`, ['cross']);
  const [speed, turn] = pad.asked ?? [0, 0];
  const turning = Math.abs(turn) > 0.01 && `turning ${turn > 0 ? 'left' : 'right'}`;
  if (Math.abs(speed) > 0.01) {
    return out(`Driving ${speed > 0 ? 'forward' : 'backward'} at ${Math.abs(speed)} m/s${turning ? `, ${turning}` : ''}. Cross stops it.`);
  }
  if (turning) return out(`${turning[0].toUpperCase()}${turning.slice(1)}. Cross stops it.`);
  const trying = joy && (joy.axes[AXIS.r2] < TRIGGER_ON || joy.axes[AXIS.l2] < TRIGGER_ON || Math.abs(joy.axes[AXIS.steer]) > 0.1);
  if (held('r1')) return out('R1 is held. Add R2, L2 or the right stick to move.', ['r2', 'l2', 'steer']);
  if (trying) return out('Hold R1 as well. Nothing moves without it.', ['r1']);
  return out('The robot can move. Hold R1 and press R2 to drive. Cross stops it.');
}

const NAMES = { square: 'Square', cross: 'Cross', circle: 'Circle', triangle: 'Triangle', l1: 'L1', r1: 'R1', l2: 'L2', r2: 'R2',
  share: 'Share', options: 'Options', l3: 'Left stick click', r3: 'Right stick click', ps: 'PS', touchpad: 'Touchpad',
  up: 'D-pad ↑', down: 'D-pad ↓', left: 'D-pad ←', right: 'D-pad →' };
const DOES = { cross: 'stop', options: 'release the e-stop', r1: 'hold to move', r2: 'forward, with R1', l2: 'backward, with R1',
  up: 'drive faster', down: 'drive slower', right: 'turn faster', left: 'turn slower' };
// L2 and R2 are also buttons 6 and 7, which is what a press of them is reported as.
const BY_INDEX = Object.fromEntries([...Object.entries(BUTTON), ['l2', 6], ['r2', 7]].map(([name, i]) => [i, name]));
const keyOf = key => BY_INDEX[key] ?? key;

export function pressName(key) {
  const name = keyOf(key);
  return `${NAMES[name] ?? `Button ${key}`}: ${DOES[name] ?? 'does nothing'}`;
}

// ---------------------------------------------------------------- drawing

function make(tag, attrs = {}, ...children) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.append(...children);
  return e;
}

const parts = {}; // name -> group that lights up
let keys = [];    // rows of the how-to list

function part(name, ...shapes) {
  parts[name] = make('g', { class: 'key', 'data-key': name }, ...shapes);
  return parts[name];
}

const word = (x, y, text, anchor = 'middle') => make('text', { x, y, 'text-anchor': anchor }, text);
const circle = (cx, cy, r, cls = 'face') => make('circle', { cx, cy, r, class: cls });

function trigger(name, x) {
  const fill = make('rect', { x, y: 6, width: 54, height: 0, class: 'pull' });
  const g = part(name, make('rect', { x, y: 6, width: 54, height: 26, rx: 7, class: 'face' }), fill, word(x + 27, 23, name.toUpperCase()));
  g.fill = fill;
  return g;
}

function stick(name, cx) {
  const knob = circle(cx, 152, 14, 'face knob');
  const g = part(name, circle(cx, 152, 23, 'well'), knob);
  g.knob = knob;
  return g;
}

function dpad(name, x, y, arrow) {
  return part(name, make('rect', { x: x - 9, y: y - 9, width: 18, height: 18, rx: 3, class: 'face' }), word(x, y + 4, arrow));
}

function drawPad() {
  const body = 'M92 52 H268 C306 52 322 78 332 124 C342 168 346 214 318 220 C292 226 280 190 262 176 H98 C80 190 68 226 42 220 C14 214 18 168 28 124 C38 78 54 52 92 52 Z';
  const face = (name, x, y, ...shape) => part(name, circle(x, y, 12), ...shape);
  return make('svg', { viewBox: '0 0 360 228', role: 'img', 'aria-label': 'PS4 controller, showing what is pressed' },
    trigger('l2', 60), trigger('r2', 246),
    part('l1', make('rect', { x: 56, y: 36, width: 62, height: 13, rx: 5, class: 'face' }), word(87, 46, 'L1')),
    part('r1', make('rect', { x: 242, y: 36, width: 62, height: 13, rx: 5, class: 'face' }), word(273, 46, 'R1')),
    make('path', { d: body, class: 'body' }),
    part('touchpad', make('rect', { x: 138, y: 62, width: 80, height: 44, rx: 5, class: 'face' })),
    part('share', make('rect', { x: 117, y: 68, width: 9, height: 20, rx: 4, class: 'face' })),
    part('options', make('rect', { x: 234, y: 68, width: 9, height: 20, rx: 4, class: 'face' }), word(239, 63, 'Options')),
    dpad('up', 79, 88, '↑'), dpad('down', 79, 126, '↓'), dpad('left', 60, 107, '←'), dpad('right', 98, 107, '→'),
    face('triangle', 283, 84, make('path', { d: 'M283 78 l6 10 h-12 z', class: 'sign' })),
    face('circle', 306, 107, circle(306, 107, 5.5, 'sign')),
    face('cross', 283, 130, make('path', { d: 'M278 125 l10 10 m0 -10 l-10 10', class: 'sign' })),
    face('square', 260, 107, make('rect', { x: 255, y: 102, width: 10, height: 10, class: 'sign' })),
    stick('leftStick', 132), stick('steer', 228),
    part('ps', circle(180, 150, 8), word(180, 153, 'PS')));
}

const HOW_TO = [
  ['options', 'Options', 'Release the e-stop'], ['cross', 'Cross ✕', 'Stop now (stays stopped)'],
  ['r1', 'R1', 'Keep held to move'], ['r2', 'R1 + R2', 'Forward'], ['l2', 'R1 + L2', 'Backward'],
  ['steer', 'R1 + R stick', 'Turn left or right'], ['up down', 'D-pad ↑ ↓', 'Drive faster or slower'],
  ['right left', 'D-pad → ←', 'Turn faster or slower'],
];

export function setUpPad() {
  const list = document.createElement('dl');
  keys = HOW_TO.map(([names, key, does]) => {
    const row = document.createElement('div'), dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = key;
    dd.textContent = does;
    row.append(dt, dd);
    list.append(row);
    return { row, names: names.split(' ') };
  });
  const note = document.createElement('p');
  note.className = 'muted';
  note.textContent = 'Released but it won’t drive? Press Cross, then Options. That clears a motor fault.';
  const pressed = document.createElement('p');
  pressed.id = 'pad-pressed';
  const tip = document.createElement('p');
  tip.className = 'muted';
  tip.textContent = 'Point at a box in the flowchart to see what it does. Click to keep it selected.';
  const help = document.createElement('div');
  help.id = 'pad-help';
  help.append(list, note, tip);
  $('pad-body').replaceChildren(drawPad(), pressed, help);
  const show = open => {
    $('pad').hidden = !open;
    $('side').classList.toggle('no-pad', !open);
    $('estop').setAttribute('aria-expanded', open);
    try { localStorage.setItem('pad', open ? 'open' : 'closed'); } catch { /* private window */ }
  };
  $('estop').onclick = () => show($('pad').hidden);
  let saved = null;
  try { saved = localStorage.getItem('pad'); } catch { /* private window */ }
  show(saved !== 'closed');
  setUpLive();
  showPad(null);
}

// Light up new presses for a moment even if the button is already let go.
const flashing = new Map();
let seen = null;

function showPressed(recent, connected) {
  const last = recent.at(-1)?.[0] ?? 0;
  if (seen !== null && last >= seen) {
    for (const [n, key] of recent) {
      if (n <= seen) continue;
      const name = { l3: 'leftStick', r3: 'steer' }[keyOf(key)] ?? keyOf(key);
      clearTimeout(flashing.get(name));
      flashing.set(name, setTimeout(() => { flashing.delete(name); parts[name]?.classList.remove('on'); }, 350));
    }
  }
  seen = connected ? last : null;
  const [newest, ...older] = recent.map(([, key]) => key).reverse();
  const text = newest === undefined ? (connected ? 'Press any button to see it here.' : '')
    : `Just pressed ${pressName(newest)}` + (older.length ? `\nBefore that: ${older.map(k => pressName(k).split(':')[0]).join(', ')}` : '');
  if ($('pad-pressed').textContent !== text) $('pad-pressed').textContent = text;
}

const ICON = { stopped: '■', released: '▶', unknown: '?' };

// lost: the page itself stopped hearing from the robot, so nothing on it can be trusted.
// replay: this is a recording, and must not be mistaken for the robot as it is now.
export function showPad(pad, { lost = false, replay = false, old = false } = {}) {
  const now = lost ? { state: 'unknown', title: 'E-stop: unknown', next: [], hint: 'This page lost its connection to the robot. It can’t tell you if the robot is stopped. Use Cross on the controller to stop it.' } : describe(pad);
  if (old) now.hint = 'The viewer program is out of date and sends no controller data. Stop it and start it again.';
  const chip = $('estop'), title = `${ICON[now.state]} ${replay ? 'Replay, ' : ''}${replay ? now.title.replace('E-stop', 'e-stop') : now.title}`;
  if (chip.textContent !== title) chip.textContent = title;
  chip.className = $('pad-state').className = now.state;
  if ($('pad-title').textContent !== title) $('pad-title').textContent = title;
  if ($('pad-hint').textContent !== now.hint) $('pad-hint').textContent = now.hint;

  showLive(lost ? null : pad, { replay });
  const joy = lost ? null : pad?.joy;
  const axis = name => joy?.axes[AXIS[name]] ?? 0;
  const on = Object.fromEntries(Object.entries(BUTTON).map(([name, i]) => [name, joy?.buttons[i] === 1]));
  on.l2 = axis('l2') < TRIGGER_ON;
  on.r2 = axis('r2') < TRIGGER_ON;
  on.up = axis('dpadY') > 0.5;
  on.down = axis('dpadY') < -0.5;
  on.left = axis('dpadX') > 0.5;
  on.right = axis('dpadX') < -0.5;
  on.steer = Math.abs(axis('steer')) > 0.1 || on.r3;
  on.leftStick = Math.hypot(axis('leftX'), axis('leftY')) > 0.1 || on.l3;
  showPressed(lost || replay ? [] : pad?.pressed ?? [], Boolean(joy));
  for (const [name, g] of Object.entries(parts)) {
    g.classList.toggle('on', Boolean(on[name]) || flashing.has(name));
    g.classList.toggle('next', now.next.includes(name));
  }
  for (const { row, names } of keys) {
    row.classList.toggle('on', names.some(n => on[n]));
    row.classList.toggle('next', names.some(n => now.next.includes(n)));
  }
  for (const name of ['l2', 'r2']) {
    const a = axis(name), pulled = a === 0 ? 0 : (1 - a) / 2; // exactly 0 means not touched yet
    parts[name].fill.setAttribute('height', 26 * pulled);
  }
  const move = (name, x, y) => parts[name].knob.setAttribute('transform', `translate(${-9 * x} ${-9 * y})`);
  move('leftStick', axis('leftX'), axis('leftY'));
  move('steer', axis('steer'), axis('rightY'));
  $('pad').classList.toggle('offline', !joy);
  $('pad').classList.toggle('replay', replay);
}
