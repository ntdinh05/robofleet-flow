import { layout } from './layout.js';
import { closeRun, listRuns, openRun, reload, runTitle, setUpReplay } from './replay.js';
import { setUpPad, showPad } from './pad.js';
import { clock, size } from './series.js';

const $ = id => document.getElementById(id);
const SVG = 'http://www.w3.org/2000/svg';
const MODEL_TOPICS = new Set(['/tf', '/tf_static', '/robot_description', '/joint_states']);
const state = {
  meta: null, graph: null, stats: {}, connected: false, analysing: true, lost: false,
  change: null, fresh: new Set(), pinned: null, hovered: null,
  view: { x: 0, y: 0, k: 1 }, source: null, shown: null, moved: false, warningsSeen: '',
  recorder: null, replaying: false, problem: null,
};

// ---------------------------------------------------------------- small helpers

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  e.append(...children.filter(c => c != null));
  return e;
}

function svg(tag, attrs = {}, ...children) {
  const e = document.createElementNS(SVG, tag);
  Object.entries(attrs).forEach(([k, v]) => e.setAttribute(k, v));
  e.append(...children);
  return e;
}

const measure = document.createElement('canvas').getContext('2d');
function textWidth(text, font) {
  measure.font = font;
  return measure.measureText(text).width;
}

const roleName = role => state.meta.roles[role] ?? role;
const hz = n => (n >= 10 ? Math.round(n) : n) + ' Hz';
const bytes = n => n < 1000 ? `${n} B/s` : n < 1e6 ? `${(n / 1000).toFixed(1)} kB/s` : `${(n / 1e6).toFixed(1)} MB/s`;

function isFlowing(topic) {
  const s = state.stats[topic];
  return Boolean(s && (s.hz > 0 || (s.age != null && s.age < 3)));
}

function topicLine(topic) {
  const s = state.stats[topic.name];
  if (topic.family === 'service') return 'service';
  if (topic.family === 'action') return isFlowing(topic.name) ? 'action, in progress' : 'action';
  if (!state.connected || !s) return topic.type.split('/').pop();
  if (s.hz > 0) return hz(s.hz);
  return s.age == null ? 'no messages yet' : `quiet for ${Math.round(s.age)} s`;
}

// ---------------------------------------------------------------- what to draw

function visibleTopics() {
  const all = Object.values(state.graph.topics);
  const wanted = all.filter(t => $('show-tf').checked || !MODEL_TOPICS.has(t.name));
  const open = wanted.filter(t => !t.pubs.length || !t.subs.length);
  $('open-label').textContent = `Unconnected signals (${open.length})`;
  return $('show-open').checked ? wanted : wanted.filter(t => t.pubs.length && t.subs.length);
}

// Left to right, or top to bottom if that lets everything be drawn clearly larger.
function bestLayout(ids, edges, size) {
  const across = layout(ids, edges, size), down = { ...layout(ids, edges, size, { down: true }), down: true };
  return fitScale(down) > fitScale(across) * 1.15 ? down : across;
}

function fitScale(plan) {
  return Math.min(1.25, $('canvas').clientWidth / plan.width, $('canvas').clientHeight / plan.height);
}

function draw(refit) {
  const { nodes } = state.graph;
  const topics = visibleTopics();
  const boxes = {};
  for (const n of Object.values(nodes)) {
    const label = n.name.replace(/^\//, '');
    const longest = Math.max(textWidth(label, '600 12.5px system-ui'), textWidth(nodeLine(n), '11px system-ui'));
    boxes['n:' + n.name] = { w: Math.max(100, longest + 28), h: 42, label };
  }
  for (const t of topics) {
    boxes['t:' + t.name] = { w: Math.max(112, textWidth(t.name, '12.5px system-ui') + 24), h: 36, label: t.name };
  }
  const edges = topics.flatMap(t => [
    ...t.pubs.map(n => ['n:' + n, 't:' + t.name]), ...t.subs.map(n => ['t:' + t.name, 'n:' + n])]);
  const plan = bestLayout(Object.keys(boxes), edges, id => ({ w: boxes[id].w, h: boxes[id].h }));
  state.shown = plan;

  const view = $('view');
  view.replaceChildren(svg('defs', {}, svg('marker', {
    id: 'arrow', viewBox: '0 0 8 8', refX: 7, refY: 4, markerWidth: 7, markerHeight: 7,
    orient: 'auto', markerUnits: 'userSpaceOnUse' }, svg('path', { d: 'M0 0.5 L8 4 L0 7.5z' }))));
  for (const p of plan.paths) {
    const d = curve(p.points, plan.down);
    const topic = (p.from.startsWith('t:') ? p.from : p.to).slice(2);
    const g = svg('g', { class: 'edge' },
      svg('path', { class: 'line', d, 'marker-end': 'url(#arrow)' }), svg('path', { class: 'dots', d }));
    Object.assign(g.dataset, { from: p.from, to: p.to, topic });
    view.append(g);
  }
  for (const [id, box] of Object.entries(boxes)) view.append(drawBox(id, box, plan.at[id]));
  if (plan.lonelyTop != null) {
    const text = svg('text', { class: 'caption', x: 30, y: plan.lonelyTop - 12 });
    text.textContent = 'No connections shown';
    view.append(text);
  }
  if (refit || !state.moved) fit();
  updateLive();
  highlight();
}

function drawBox(id, box, at) {
  const isNode = id[0] === 'n', name = id.slice(2);
  const item = isNode ? state.graph.nodes[name] : state.graph.topics[name];
  const g = svg('g', {
    class: `box ${isNode ? 'node ' + item.state : 'topic ' + item.family}`,
    transform: `translate(${at.x - box.w / 2} ${at.y - box.h / 2})`,
    tabindex: 0, role: 'button', 'aria-label': `${isNode ? 'Node' : 'Signal'} ${name}` });
  g.dataset.id = id;
  if (state.fresh.has(id)) g.classList.add('new');
  g.append(svg('rect', { class: 'body', width: box.w, height: box.h, rx: isNode ? 6 : box.h / 2 }));
  if (isNode) g.append(svg('rect', { x: 0, y: 6, width: 4, height: box.h - 12, fill: `var(--${item.role})` }));
  const x = isNode ? 14 : box.w / 2, anchor = isNode ? 'start' : 'middle';
  const title = svg('text', { class: isNode ? 'title' : '', x, y: 16, 'text-anchor': anchor });
  title.textContent = box.label;
  const sub = svg('text', { class: 'sub', x, y: isNode ? 32 : 29, 'text-anchor': anchor });
  if (isNode) sub.textContent = nodeLine(item);
  g.append(title, sub);
  g.addEventListener('mouseenter', () => { state.hovered = id; highlight(); });
  g.addEventListener('mouseleave', () => { state.hovered = null; highlight(); });
  g.addEventListener('focus', () => { state.hovered = id; highlight(); });
  g.addEventListener('blur', () => { state.hovered = null; highlight(); });
  g.addEventListener('click', () => { if (!state.dragged) select(state.pinned === id ? null : id); });
  g.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(id); }
  });
  return g;
}

function nodeLine(node) {
  const role = roleName(node.role);
  if (node.state === 'missing') return 'not running';
  if (node.state === 'extra') return 'running, not in this setup';
  return node.state === 'running' ? `${role}, running` : role;
}

function curve(points, down) {
  let d = `M${points[0].x} ${points[0].y}`;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i], mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    d += down ? ` C${a.x} ${my} ${b.x} ${my} ${b.x} ${b.y}` : ` C${mx} ${a.y} ${mx} ${b.y} ${b.x} ${b.y}`;
  }
  return d;
}

// ---------------------------------------------------------------- live numbers

function updateLive() {
  for (const g of document.querySelectorAll('.topic')) {
    const topic = state.graph.topics[g.dataset.id.slice(2)];
    g.querySelector('.sub').textContent = topicLine(topic);
    g.classList.toggle('flowing', isFlowing(topic.name));
  }
  for (const g of document.querySelectorAll('.edge')) {
    const s = state.stats[g.dataset.topic];
    const node = (g.dataset.from[0] === 'n' ? g.dataset.from : g.dataset.to).slice(2);
    const running = ['running', 'extra'].includes(state.graph.nodes[node]?.state);
    g.classList.toggle('flowing', running && isFlowing(g.dataset.topic));
    // Faster topics move faster, within limits the eye can follow.
    const pace = Math.min(3, Math.max(0.35, 2.4 / Math.sqrt(Math.max(s?.hz ?? 1, 0.5)))).toFixed(2) + 's';
    if (g.style.getPropertyValue('--pace') !== pace) g.style.setProperty('--pace', pace);
  }
  const all = Object.values(state.graph.nodes);
  const up = all.filter(n => n.state === 'running').length;
  const extra = all.filter(n => n.state === 'extra').length;
  const planned = all.length - extra;
  const status = $('status');
  if (state.replaying) {
    status.classList.remove('on');
    status.textContent = `Replay: ${up} of ${planned} nodes were running` + (extra ? `, ${extra} more not in this setup` : '');
    return;
  }
  status.classList.toggle('on', state.connected && up > 0);
  status.textContent = state.lost ? 'Lost the connection to the robot. Reconnecting…'
    : state.analysing ? 'Reading the code…'
    : $('domain').value === 'off' ? 'Showing the code only'
    : !state.connected ? 'Connecting to ROS…'
    : up + extra === 0 ? 'Nothing is running here'
    : `Live: ${up} of ${planned} nodes running` + (extra ? `, ${extra} more not in this setup` : '');
}

function refreshNumbers() {
  updateLive();
  // Leave the panel alone while text in it is being selected.
  if (String(window.getSelection()) === '') showDetails(state.hovered ?? state.pinned);
}

// ---------------------------------------------------------------- details panel

function highlight() {
  const id = state.hovered ?? state.pinned;
  const canvas = $('canvas');
  const exists = id && canvas.querySelector(`[data-id="${CSS.escape(id)}"]`);
  canvas.classList.toggle('focus', Boolean(exists));
  const near = new Set([id]);
  const edges = [...canvas.querySelectorAll('.edge')];
  // Around a node, go one step further so you see who is on the other side of each signal.
  const touched = e => near.has(e.dataset.from) || near.has(e.dataset.to);
  const first = edges.filter(e => e.dataset.from === id || e.dataset.to === id);
  first.forEach(e => { near.add(e.dataset.from); near.add(e.dataset.to); });
  const lit = new Set(first);
  if (id?.startsWith('n:')) {
    const signals = new Set([...near].filter(x => x.startsWith('t:')));
    edges.filter(touched).forEach(e => {
      const out = signals.has(e.dataset.from) && first.some(f => f.dataset.from === id && f.dataset.to === e.dataset.from);
      const into = signals.has(e.dataset.to) && first.some(f => f.dataset.to === id && f.dataset.from === e.dataset.to);
      if (out || into) { lit.add(e); near.add(e.dataset.from); near.add(e.dataset.to); }
    });
  }
  edges.forEach(e => e.classList.toggle('near', lit.has(e)));
  canvas.querySelectorAll('.box').forEach(b => {
    b.classList.toggle('near', near.has(b.dataset.id));
    b.classList.toggle('selected', b.dataset.id === state.pinned);
  });
  showDetails(id);
}

function select(id) {
  state.pinned = id;
  saveHash();
  highlight();
}

const link = (id, text) => el('button', { className: 'link', type: 'button', textContent: text, onclick: () => {
  state.hovered = null;
  select(id);
  center(id);
} });

function section(title, items) {
  return items.length ? [el('h3', { textContent: title }), el('ul', {}, ...items)] : [];
}

function facts(pairs) {
  return el('dl', {}, ...pairs.filter(([, v]) => v != null && v !== '').flatMap(([k, v]) =>
    [el('dt', { textContent: k }), el('dd', {}, v)]));
}

function showDetails(id) {
  const panel = $('details');
  if (!state.graph) return;
  const name = id?.slice(2);
  const item = id && (id[0] === 'n' ? state.graph.nodes[name] : state.graph.topics[name]);
  const openParams = panel.dataset.id === id && panel.querySelector('details')?.open;
  const scroll = panel.dataset.id === id ? panel.scrollTop : 0;
  panel.dataset.id = id ?? '';
  $('side').classList.toggle('detailed', Boolean(item));
  panel.replaceChildren(...(!item ? intro() : id[0] === 'n' ? nodeDetails(item) : topicDetails(item)));
  if (openParams) panel.querySelector('details').open = true;
  panel.scrollTop = scroll;
}

function intro() {
  return [
    el('h2', { textContent: 'How to read this' }),
    el('p', { textContent: 'Boxes are nodes (programs). Rounded labels are the signals they send to each other. Follow the arrows from sensors and controls to the motors.' }),
    el('p', { textContent: 'Point at anything to see what it does. Click to keep it selected. Drag to move, scroll to zoom.' }),
    el('p', { textContent: 'Moving dots mean messages are arriving right now. Services and actions are requests, so only an action’s progress can be seen live.' }),
  ];
}

function rate(topic) {
  const s = state.stats[topic];
  return s && state.connected ? el('span', { className: 'rate', textContent: s.hz > 0 ? hz(s.hz) : 'quiet' }) : null;
}

// Join hard-wrapped docstring lines, but keep lists and indented tables as written.
function reflow(doc) {
  return doc.split(/\n\s*\n/).map(part =>
    /\n(\s|[-*=]|\w+[:.)] )/.test('\n' + part) ? part : part.replace(/\n/g, ' ')).join('\n\n');
}

function nodeDetails(n) {
  const row = e => {
    const type = [e.type, e.remapped_from && `renamed from ${e.remapped_from}`,
      e.live_only && 'seen live, not found in the code'].filter(Boolean).join(', ');
    const missing = n.unseen.includes(e.topic);
    return el('li', {}, rate(e.topic), link('t:' + e.topic, e.topic), el('small', { textContent: type }),
      e.note ? el('small', { textContent: e.note }) : null,
      e.file ? el('small', { textContent: `${e.file}:${e.line}` }) : null,
      missing ? el('small', { className: 'warntext', textContent: '⚠ In the code, but the running node doesn’t have it' }) : null);
  };
  const of = (...kinds) => n.endpoints.filter(e => kinds.includes(e.kind)).map(row);
  const params = Object.entries(n.params);
  const noDoc = n.file ? `No description yet. Add a docstring or comment above the class in ${n.file}.` : 'No description available.';
  return [
    el('h2', { textContent: n.name }),
    el('div', { className: 'muted' }, el('span', { className: 'swatch', style: `background:var(--${n.role})` }),
      n.state === 'running' ? `${roleName(n.role)}, running` : nodeLine(n)),
    el('p', { textContent: n.doc ? reflow(n.doc) : noDoc }),
    ...section('Receives', of('sub')), ...section('Sends', of('pub')),
    ...section('Answers requests', of('srv', 'act_srv')), ...section('Makes requests', of('cli', 'act_cli')),
    ...section('Runs on a timer', n.timers.map(t => el('li', {}, t.callback,
      el('small', { textContent: typeof t.period === 'number' ? `every ${t.period} s` : `period: ${t.period}` })))),
    el('h3', { textContent: 'Where it comes from' }),
    facts([['Program', n.package ? `${n.package} / ${n.executable}` : 'not known'],
      ['Source', n.file ? `${n.file}:${n.line}` : n.package ? 'installed package, not in this workspace' : null],
      ['Started by', n.launched_by]]),
    params.length ? el('details', {}, el('summary', { textContent: `Parameters (${params.length})` }),
      el('pre', { textContent: params.map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`).join('\n') })) : null,
  ].filter(Boolean);
}

function topicDetails(t) {
  const s = state.connected ? state.stats[t.name] : null;
  const kind = { topic: 'Topic', service: 'Service', action: 'Action' }[t.family];
  const user = side => n => {
    const kinds = side === 'pubs' ? ['pub', 'cli', 'act_cli'] : ['sub', 'srv', 'act_srv'];
    const e = state.graph.nodes[n].endpoints.find(x => x.topic === t.name && kinds.includes(x.kind));
    return el('li', {}, link('n:' + n, n),
      e?.qos ? el('small', { textContent: `Queue / QoS: ${e.qos}` }) : null,
      e?.file ? el('small', { textContent: `${e.file}:${e.line}` }) : null);
  };
  const request = t.family !== 'topic';
  return [
    el('h2', { textContent: t.name }),
    el('div', { className: 'muted', textContent: kind }),
    t.doc ? el('p', { textContent: t.doc }) : null,
    facts([['Message type', t.type],
      ['Rate', s && !request ? (s.hz > 0 ? hz(s.hz) : s.age == null ? 'no messages since watching' : 'quiet') : null],
      ['Data', s && s.bps > 0 ? bytes(s.bps) : null],
      ['Last message', s?.age != null ? `${s.age} s ago` : null]]),
    ...section(request ? 'Asked by' : 'Sent by', t.pubs.map(user('pubs'))),
    t.pubs.length ? null : el('p', { className: 'muted', textContent: request ? 'No node in this setup calls it.' : 'No node in this setup sends it.' }),
    ...section(request ? 'Answered by' : 'Received by', t.subs.map(user('subs'))),
    t.subs.length ? null : el('p', { className: 'muted', textContent: request ? 'No node in this setup answers it.' : 'No node in this setup receives it.' }),
    ...(s?.value ? [el('h3', { textContent: 'Latest message' }), el('pre', { textContent: s.value })] : []),
  ].filter(Boolean);
}

// ---------------------------------------------------------------- notices

function notice(kind, text, onclose) {
  return el('div', { className: 'notice ' + kind }, el('div', { textContent: text }),
    onclose ? el('button', { type: 'button', textContent: 'Dismiss', onclick: onclose }) : null);
}

function showNotices() {
  const { error, warnings } = state.graph ?? { warnings: [] };
  const items = [];
  if (state.problem) items.push(notice('bad', `✕ ${state.problem}`, () => { state.problem = null; showNotices(); }));
  if (state.recorder?.error) items.push(notice('warn', `⚠ ${state.recorder.error}`));
  if (error) items.push(notice('bad', `✕ The code has an error, so this may be out of date:\n${error}`));
  const text = warnings.join('\n');
  if (text && text !== state.warningsSeen) {
    items.push(notice('warn', '⚠ ' + text, () => { state.warningsSeen = text; showNotices(); }));
  }
  if (state.change) {
    const c = state.change, parts = [];
    const list = (label, xs) => xs.length && parts.push(`${label}: ${xs.slice(0, 8).join(', ')}${xs.length > 8 ? ` and ${xs.length - 8} more` : ''}`);
    list('Added nodes', c.added_nodes); list('Removed nodes', c.removed_nodes);
    list('New connections', c.added_links); list('Removed connections', c.removed_links);
    if (!parts.length) list('Updated', c.edited_nodes);
    items.push(notice('change', `Code changed at ${c.time}\n${parts.join('\n')}`, () => {
      state.change = null; state.fresh.clear(); showNotices(); draw();
    }));
  }
  $('notices').replaceChildren(...items);
}

// ---------------------------------------------------------------- moving around

function applyView() {
  const { x, y, k } = state.view;
  $('view').setAttribute('transform', `translate(${x} ${y}) scale(${k})`);
}

function fit() {
  if (!state.shown) return;
  const { clientWidth: w, clientHeight: h } = $('canvas');
  const k = fitScale(state.shown);
  state.view = { k, x: (w - state.shown.width * k) / 2, y: (h - state.shown.height * k) / 2 };
  state.moved = false;
  applyView();
}

function center(id) {
  const at = state.shown?.at[id];
  if (!at) return;
  const { clientWidth: w, clientHeight: h } = $('canvas'), { k } = state.view;
  const sx = at.x * k + state.view.x, sy = at.y * k + state.view.y;
  if (sx > 60 && sx < w - 60 && sy > 40 && sy < h - 40) return;
  Object.assign(state.view, { x: w / 2 - at.x * k, y: h / 2 - at.y * k });
  state.moved = true;
  applyView();
}

function setUpMovement() {
  const canvas = $('canvas');
  canvas.addEventListener('wheel', e => {
    e.preventDefault();
    const box = canvas.getBoundingClientRect(), v = state.view;
    const k = Math.min(3, Math.max(0.1, v.k * Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0015))));
    const px = e.clientX - box.left, py = e.clientY - box.top;
    state.view = { k, x: px - (px - v.x) * k / v.k, y: py - (py - v.y) * k / v.k };
    state.moved = true;
    applyView();
  }, { passive: false });
  let from = null;
  canvas.addEventListener('pointerdown', e => {
    from = { x: e.clientX, y: e.clientY, view: { ...state.view } };
    state.dragged = false;
  });
  window.addEventListener('pointermove', e => {
    if (!from) return;
    const dx = e.clientX - from.x, dy = e.clientY - from.y;
    if (!state.dragged && Math.hypot(dx, dy) < 4) return;
    state.dragged = state.moved = true;
    canvas.classList.add('dragging');
    Object.assign(state.view, { x: from.view.x + dx, y: from.view.y + dy });
    applyView();
  });
  window.addEventListener('pointerup', () => { from = null; canvas.classList.remove('dragging'); });
  canvas.addEventListener('click', e => { if (!e.target.closest('.box') && !state.dragged) select(null); });
  window.addEventListener('resize', () => { if (!state.moved) fit(); });
  $('fit').onclick = fit;
  $('view-menu').addEventListener('toggle', () => {
    // Opens towards the left, unless the button has wrapped to where that runs off the page.
    const menu = $('view-menu').querySelector('div');
    menu.style.left = menu.style.right = '';
    if (menu.getBoundingClientRect().left < 8) Object.assign(menu.style, { left: '0', right: 'auto' });
  });
  document.addEventListener('click', e => { if (!e.target.closest('#view-menu')) $('view-menu').open = false; });
}

// ---------------------------------------------------------------- recording

async function post(path, body) {
  const r = await fetch(path, { method: 'POST', body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', 'X-Flow': '1' } });
  if (!r.ok) throw new Error(`the viewer answered ${r.status}`);
  return (await r.json()).error;
}

function report(text) {
  state.problem = text;
  showNotices();
}

function showRecorder() {
  const r = state.recorder, button = $('record'), was = button.dataset.on === '1';
  const on = Boolean(r?.recording);
  button.disabled = !r?.ready || state.replaying;
  button.dataset.on = on ? '1' : '';
  button.classList.toggle('recording', on);
  button.textContent = on ? `Stop recording ${clock(Date.now() / 1000 - r.since)}, ${size(r.bytes)}` : 'Record';
  button.title = r?.free ? `${size(r.free)} of disk space left` : '';
  if (was !== on) fillRuns();
  const error = r?.error ?? null;
  if (error !== state.recorderError) { state.recorderError = error; showNotices(); }
}

async function toggleRecording() {
  const action = state.recorder?.recording ? 'stop' : 'start';
  $('record').disabled = true;
  try { await post('/api/record', { action, domain: Number($('domain').value) }); }
  catch (e) { report(`Could not ${action} recording: ${e.message}`); }
}

// ---------------------------------------------------------------- replay

async function fillRuns() {
  const runs = await listRuns().catch(() => []), select = $('runs'), chosen = select.value;
  const option = (value, text) => el('option', { value, textContent: text });
  select.replaceChildren(option('', runs.length ? 'Live, no replay' : 'No recordings yet'),
    ...runs.map(r => option(r.id, runTitle(r))));
  select.value = runs.some(r => r.id === chosen) ? chosen : '';
}

async function startReplay(id) {
  state.source?.close();
  Object.assign(state, { replaying: true, graph: null, stats: {}, connected: false, change: null, problem: null });
  state.fresh.clear();
  showPad(null, { replay: true });
  $('domain').disabled = true;
  $('status').classList.remove('on');
  $('status').textContent = 'Opening the run…';
  showRecorder();
  saveHash();
  try { await openRun(id); } catch (e) { report(`Could not open this run: ${e.message}`); }
}

function stopReplay() {
  state.replaying = false;
  state.problem = null;
  closeRun();
  $('domain').disabled = false;
  connect();
}

// Redraw only when which nodes were running changed; otherwise just the numbers.
function showMoment({ graph, stats, pad }) {
  showPad(pad, { replay: true });
  const key = JSON.stringify(graph), first = !state.graph;
  Object.assign(state, { stats, connected: true, analysing: false, lost: false });
  if (first || key !== state.momentKey) {
    state.graph = graph;
    state.momentKey = key;
    if (first) state.moved = false;
    showNotices();
    draw(first);
  } else refreshNumbers();
}

// ---------------------------------------------------------------- WiFi

async function openWifi() {
  const dialog = $('wifi-dialog');
  const close = el('button', { type: 'button', textContent: 'Close', onclick: () => dialog.close() });
  let now;
  try { now = await (await fetch('/api/network')).json(); }
  catch { now = { mode: 'none', name: null, ready: false }; }
  showWifi(now);
  const { user, host, port } = state.meta;
  const forward = `ssh -L ${port}:localhost:${port} ${user}@`;
  const message = el('p', { className: 'muted' });
  const choice = (target, title, text, command, current) => {
    const button = el('button', { type: 'button', textContent: current ? 'In use' : 'Switch to this',
      disabled: current || !now.ready });
    button.onclick = async () => {
      dialog.querySelectorAll('button').forEach(b => { b.disabled = b !== close; });
      let error;
      try { error = await post('/api/network', { target }); } catch (e) { error = e.message; }
      message.textContent = error ? `Not switched: ${error}`
        : 'Switching now. This page will lose its connection. Join the other network, then run the command above.';
    };
    return el('section', {}, el('h3', { textContent: title }), el('p', { textContent: text }),
      el('pre', { textContent: command }), button);
  };
  dialog.replaceChildren(el('h2', { textContent: 'Robot WiFi' }),
    el('p', { textContent: now.name ? `The robot is on ${now.name === 'robofleet-hotspot' ? 'its own hotspot' : now.name}.` : 'The robot is not on any WiFi.' }),
    now.ready ? el('p', { className: 'warntext', textContent: '⚠ Stop the robot before switching: you lose this page and SSH for a minute. Recording carries on.' })
      : el('p', { className: 'warntext', textContent: '⚠ Switching is not set up yet. Run this on the robot once: sudo ~/robofleet-flow/field/setup.sh' }),
    choice('hotspot', 'Field: the robot’s own hotspot', 'No internet. Join the robot’s WiFi from your laptop, then:',
      `${forward}10.42.0.1`, now.mode === 'hotspot'),
    choice('campus', 'Campus: eduroam', 'Has internet, so Claude works. If it can’t connect, the hotspot comes back by itself within about 2 minutes. Then:',
      `${forward}${host}`, now.mode === 'wifi' && /^eduroam/i.test(now.name)),
    message, close);
  if (!dialog.open) dialog.showModal();
}

function showWifi(now) {
  $('wifi').textContent = now.mode === 'hotspot' ? 'WiFi: hotspot' : now.name ? `WiFi: ${now.name.replace(/ \[.*\]$/, '')}` : 'WiFi: none';
}

// ---------------------------------------------------------------- server connection

function saveHash() {
  const p = new URLSearchParams({ setup: $('scenario').value, watch: $('domain').value });
  if (state.pinned) p.set('select', state.pinned);
  if (state.replaying) p.set('run', $('runs').value);
  history.replaceState(null, '', '#' + p);
}

// When WiFi drops, the connection hangs without an error. Say so instead of showing old news.
let heard = 0;
setInterval(() => {
  if (heard && !state.replaying && $('domain').value !== 'off' && Date.now() - heard > 3000) {
    heard = 0;
    Object.assign(state, { lost: true, connected: false });
    showPad(null, { lost: true });
    if (state.graph) updateLive();
  }
}, 500);

function connect() {
  heard = 0;
  state.source?.close();
  Object.assign(state, { stats: {}, connected: false, analysing: true, graph: null, change: null, recorder: null });
  showRecorder();
  state.fresh.clear();
  saveHash();
  $('status').textContent = 'Reading the code…';
  const query = new URLSearchParams({ scenario: $('scenario').value, domain: $('domain').value });
  showPad(null);
  const source = state.source = new EventSource('/api/events?' + query);
  source.addEventListener('graph', e => {
    const { graph, change } = JSON.parse(e.data);
    const first = !state.graph;
    Object.assign(state, { graph, analysing: false, lost: false });
    if (change) {
      state.change = { ...change, time: new Date().toLocaleTimeString() };
      state.fresh = new Set([...change.added_nodes, ...change.edited_nodes].map(n => 'n:' + n));
      change.added_links.flatMap(l => l.split(' → ')).filter(n => graph.topics[n] && !graph.nodes[n])
        .forEach(n => state.fresh.add('t:' + n));
    }
    if (first) state.moved = false;
    showNotices();
    draw(first);
  });
  source.addEventListener('live', e => {
    const { connected, stats, recorder } = JSON.parse(e.data);
    Object.assign(state, { connected, stats, recorder, analysing: false, lost: false });
    showRecorder();
    if ($('domain').value !== 'off' && ++withoutPad > 3) showPad(null, { old: true });
    if (!state.graph) return;
    refreshNumbers();
  });
  let withoutPad = 0; // the page's files can be newer than the running server
  source.addEventListener('pad', e => {
    heard = Date.now();
    withoutPad = 0;
    showPad(JSON.parse(e.data));
  });
  source.addEventListener('status', () => { state.analysing = true; if (state.graph) updateLive(); });
  source.onerror = () => {
    showPad(null, { lost: true });
    state.lost = true;
    state.connected = false;
    $('status').classList.remove('on');
    $('status').textContent = 'Lost the connection to the robot. Reconnecting…';
  };
}

async function start() {
  state.meta = await (await fetch('/api/meta')).json();
  const { scenarios, domains, roles } = state.meta;
  const option = (value, text) => el('option', { value, textContent: text });
  const other = el('optgroup', { label: 'Other launch files' });
  for (const s of scenarios) (s.other ? other : $('scenario')).append(option(s.id, s.title));
  if (other.children.length) $('scenario').append(other);
  $('domain').append(...domains.map(d => option(String(d.id), d.title)), option('off', 'Nothing, just the code'),
    option('ask', 'Another domain…'));
  const hash = new URLSearchParams(location.hash.slice(1));
  const choose = (select, value) => {
    if (value && ![...select.options].some(o => o.value === value) && select.id === 'domain' && /^\d+$/.test(value)) {
      select.prepend(option(value, `Domain ${value}`));
    }
    if ([...select.options].some(o => o.value === value)) select.value = value;
  };
  choose($('scenario'), hash.get('setup'));
  choose($('domain'), hash.get('watch') ?? '0');
  state.pinned = hash.get('select');
  let domain = $('domain').value;
  $('scenario').onchange = () => {
    state.pinned = null;
    if (!state.replaying) { connect(); return; }
    state.graph = null;
    saveHash();
    reload();
  };
  setUpReplay({ scenario: () => $('scenario').value, moment: showMoment,
    resized: () => { if (state.graph && !state.moved) draw(true); },
    failed: e => report(`Could not show this moment: ${e.message}`) });
  $('runs').onchange = () => ($('runs').value ? startReplay($('runs').value) : stopReplay());
  $('runs').onfocus = fillRuns;
  $('record').onclick = toggleRecording;
  $('wifi').onclick = openWifi;
  fetch('/api/network').then(r => r.json()).then(showWifi).catch(() => {});
  $('domain').onchange = () => {
    if ($('domain').value === 'ask') {
      const answer = prompt('ROS domain number (0 to 232):');
      $('domain').value = domain;
      if (!/^\d+$/.test(answer ?? '') || Number(answer) > 232) return;
      choose($('domain'), String(Number(answer)));
    }
    domain = $('domain').value;
    connect();
  };
  for (const id of ['show-tf', 'show-open']) $(id).onchange = () => state.graph && draw(true);
  $('legend').append(...Object.entries(roles).map(([id, title]) =>
    el('span', {}, el('span', { className: 'swatch', style: `background:var(--${id})` }), title)),
    el('span', { className: 'spacer' }), el('span', { textContent: `Reading ${state.meta.workspace}` }));
  setUpPad();
  setUpMovement();
  await fillRuns();
  if (hash.get('run')) $('runs').value = hash.get('run');
  if ($('runs').value) startReplay($('runs').value); else connect();
}

start().catch(e => { $('status').textContent = `Could not start: ${e.message}`; });
