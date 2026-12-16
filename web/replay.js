// The replay panel: time slider, event list and charts for one recorded run.
import { charts } from './charts.js';
import { clock, size } from './series.js';

const $ = id => document.getElementById(id);
const ICON = { info: '•', warn: '⚠', bad: '✕' };
const run = { id: null, data: null, t: 0, playing: false, asked: null, busy: false, charts: null, last: 0 };
let hooks;

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`the viewer answered ${r.status}`);
  return r.json();
}

export function runTitle(r) {
  const when = new Date(r.start * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  return `${when}, ${r.reason === 'follow' ? 'follow mode' : 'button'}, ${size(r.bytes)}`;
}

export const listRuns = () => json('/api/runs');

// hooks: moment(data) draws one moment; scenario() says which setup to compare with.
export function setUpReplay(given) {
  hooks = given;
  $('time').oninput = () => { pause(); jump(Number($('time').value)); };
  $('play').onclick = () => (run.playing ? pause() : play());
  $('events-filter').onchange = showEvents;
  $('fold').onclick = () => {
    const folded = $('replay').classList.toggle('folded');
    $('fold').textContent = folded ? 'Show events and charts' : 'Hide events and charts';
    hooks.resized();
  };
}

export async function openRun(id) {
  closeRun();
  run.id = id;
  $('replay').hidden = false;
  $('events').replaceChildren(Object.assign(document.createElement('li'), { className: 'muted', textContent: 'Opening the run…' }));
  const data = await json(`/api/run?id=${encodeURIComponent(id)}`);
  if (run.id !== id) return;
  run.data = data;
  $('time').max = data.duration;
  $('run-info').textContent = [new Date(data.meta.start * 1000).toLocaleString(),
    data.meta.commit && `code ${data.meta.commit}`].filter(Boolean).join(', ');
  showTicks();
  showEvents();
  run.charts = charts($('charts'), data.series, data.duration, t => { pause(); jump(t); });
  jump(0);
}

export function closeRun() {
  pause();
  run.charts?.close();
  Object.assign(run, { id: null, data: null, t: 0, asked: null, charts: null });
  $('replay').hidden = true;
  $('charts').replaceChildren();
  $('ticks').replaceChildren();
}

function jump(t) {
  if (!run.data) return;
  run.t = Math.min(Math.max(0, t), run.data.duration);
  $('time').value = run.t;
  $('time').setAttribute('aria-valuetext', clock(run.t));
  $('clock').textContent = `${clock(run.t)} / ${clock(run.data.duration)}`;
  run.charts?.at(run.t);
  markEvent();
  run.asked = run.t;
  load();
}

// One request at a time; while it runs, only the newest wanted moment is remembered.
async function load() {
  if (run.busy || run.asked === null) return;
  const { id, asked } = run;
  run.busy = true;
  run.asked = null;
  try {
    const query = new URLSearchParams({ id, t: asked, scenario: hooks.scenario() });
    const moment = await json('/api/at?' + query);
    if (run.id === id) hooks.moment(moment, asked);
  } catch (e) {
    if (run.id === id) hooks.failed(e);
  } finally {
    run.busy = false;
    if (run.asked !== null) load();
  }
}

export const reload = () => jump(run.t);

function play() {
  if (!run.data) return;
  if (run.t >= run.data.duration) run.t = 0;
  run.playing = true;
  run.last = performance.now();
  $('play').textContent = 'Pause';
  run.timer = setInterval(() => {
    const now = performance.now();
    jump(run.t + (now - run.last) / 1000 * Number($('speed').value));
    run.last = now;
    if (run.t >= run.data.duration) pause();
  }, 250);
}

function pause() {
  clearInterval(run.timer);
  run.playing = false;
  $('play').textContent = 'Play';
}

const wanted = () => run.data.events.filter(e => $('events-filter').checked ? e.level !== 'info' : true);

function showTicks() {
  $('ticks').replaceChildren(...run.data.events.filter(e => e.level !== 'info').map(e => {
    const tick = document.createElement('i');
    tick.className = e.level;
    tick.style.left = `${100 * e.t / Math.max(run.data.duration, 0.001)}%`;
    return tick;
  }));
}

function showEvents() {
  if (!run.data) return;
  const items = wanted().map(e => {
    const li = document.createElement('li'), button = document.createElement('button');
    button.type = 'button';
    button.className = e.level;
    button.dataset.t = e.t;
    const time = document.createElement('time'), icon = document.createElement('span'), text = document.createElement('span');
    time.textContent = clock(e.t);
    icon.textContent = ICON[e.level];
    icon.className = 'icon';
    text.textContent = e.text + (e.count > 1 ? ` (${e.count} times)` : '');
    button.append(time, icon, text);
    button.onclick = () => { pause(); jump(e.t); };
    li.append(button);
    return li;
  });
  if (!items.length) {
    items.push(Object.assign(document.createElement('li'), { className: 'muted',
      textContent: run.data.events.length ? 'No problems found. Untick the box to see everything.' : 'Nothing notable happened.' }));
  }
  $('events').replaceChildren(...items);
  markEvent();
}

// Highlight the latest event at this moment, and keep it in view.
function markEvent() {
  let current = null;
  for (const b of $('events').querySelectorAll('button')) {
    b.classList.remove('current');
    if (Number(b.dataset.t) <= run.t + 0.01) current = b;
  }
  if (!current) return;
  current.classList.add('current');
  const list = $('events'), top = current.offsetTop - list.offsetTop;
  if (top < list.scrollTop || top + current.offsetHeight > list.scrollTop + list.clientHeight) {
    list.scrollTop = top - list.clientHeight / 2;
  }
}
