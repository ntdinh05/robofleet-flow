// Layered left-to-right layout. Pure: same input, same picture.
const GAP_X = 46, GAP_DOWN = 34, GAP_Y = 16, GAP_BEND = 5, MARGIN = 30;

// Positions are box centres. With down, signals run top to bottom instead.
export function layout(ids, edges, size, { down = false } = {}) {
  const linked = new Set(edges.flat());
  const sizeAlong = down ? id => { const s = size(id); return { w: s.h, h: s.w }; } : size;
  const main = arrange(ids, linked, edges, sizeAlong, down ? GAP_DOWN : GAP_X);
  if (down) {
    Object.values(main.at).forEach(b => Object.assign(b, { x: b.y, y: b.x, w: b.h, h: b.w }));
    main.paths.forEach(p => p.points.forEach(q => Object.assign(q, { x: q.y, y: q.x })));
  }
  const edge = side => Math.max(0, ...Object.values(main.at).map(
    b => side === 'x' ? b.x + b.w / 2 : b.y + b.h / 2), ...main.paths.flatMap(p => p.points.map(q => q[side])));
  const width = Math.max(edge('x') + MARGIN, 600);
  let bottom = edge('y');

  const lonely = ids.filter(id => !linked.has(id));
  let x = MARGIN, y = bottom ? bottom + 70 : MARGIN + 20;
  const lonelyTop = lonely.length ? y : null;
  for (const id of lonely) {
    const s = size(id);
    if (x > MARGIN && x + s.w > width - MARGIN) { x = MARGIN; y += s.h + GAP_Y; }
    main.at[id] = { x: x + s.w / 2, y: y + s.h / 2, ...s };
    x += s.w + GAP_Y;
    bottom = y + s.h;
  }
  return { ...main, width, height: bottom + MARGIN, lonelyTop };
}

function arrange(ids, linked, edges, size, gap) {
  const vertices = ids.filter(id => linked.has(id));
  const forward = breakCycles(vertices, edges);
  const rank = assignRanks(vertices, forward);

  // Split edges that span several columns so they get routed between boxes.
  const columns = [];
  const put = (id, r) => (columns[r] ??= []).push(id);
  vertices.forEach(id => put(id, rank[id]));
  const dims = Object.fromEntries(vertices.map(id => [id, size(id)]));
  const before = {}, after = {};
  const connect = (a, b) => { (after[a] ??= []).push(b); (before[b] ??= []).push(a); };
  const chains = forward.map(({ from, to, flipped }, i) => {
    const chain = [from];
    for (let r = rank[from] + 1; r < rank[to]; r++) {
      const bend = `bend:${i}:${r}`;
      dims[bend] = { w: 0, h: 1 };
      put(bend, r);
      chain.push(bend);
    }
    chain.push(to);
    chain.slice(1).forEach((b, k) => connect(chain[k], b));
    return { chain, flipped };
  });

  orderColumns(columns, before, after);

  const x = [];
  let left = MARGIN;
  columns.forEach((column, r) => {
    const w = Math.max(...column.map(id => dims[id].w));
    x[r] = left + w / 2;
    left += w + gap;
  });
  const y = placeRows(columns, dims, before, after);

  const at = {};
  columns.forEach((column, r) => column.forEach(id => {
    if (!isBend(id)) at[id] = { x: x[r], y: y[id], ...dims[id] };
  }));
  const rowOf = Object.fromEntries(columns.flatMap((c, r) => c.map(id => [id, r])));

  const paths = chains.map(({ chain, flipped }) => {
    const points = chain.map((id, i) => {
      const side = i === 0 ? 1 : i === chain.length - 1 ? -1 : 0;
      return { x: x[rowOf[id]] + side * dims[id].w / 2, y: y[id] };
    });
    if (flipped) points.reverse();
    return { from: flipped ? chain.at(-1) : chain[0], to: flipped ? chain[0] : chain.at(-1), points };
  });

  return { at, paths };
}

// Feedback loops are real in a robot. Flip the edge that closes each loop, for layout only.
function breakCycles(vertices, edges) {
  const out = {}, incoming = {};
  edges.forEach(([a, b]) => { (out[a] ??= []).push(b); incoming[b] = (incoming[b] ?? 0) + 1; });
  const state = {}, closing = new Set();
  const visit = v => {
    state[v] = 'open';
    for (const w of out[v] ?? []) {
      if (state[w] === 'open') closing.add(`${v}\n${w}`);
      else if (!state[w]) visit(w);
    }
    state[v] = 'done';
  };
  const sources = vertices.filter(v => !incoming[v]);
  [...sources, ...vertices].forEach(v => state[v] || visit(v));
  return edges.map(([a, b]) => closing.has(`${a}\n${b}`)
    ? { from: b, to: a, flipped: true } : { from: a, to: b, flipped: false });
}

function assignRanks(vertices, edges) {
  const out = {}, degree = Object.fromEntries(vertices.map(v => [v, 0]));
  edges.forEach(({ from, to }) => { (out[from] ??= []).push(to); degree[to]++; });
  const rank = Object.fromEntries(vertices.map(v => [v, 0]));
  const roots = vertices.filter(v => !degree[v]);
  const queue = [...roots];
  while (queue.length) {
    const v = queue.shift();
    for (const w of out[v] ?? []) {
      rank[w] = Math.max(rank[w], rank[v] + 1);
      if (--degree[w] === 0) queue.push(w);
    }
  }
  // Pull sources next to what they feed, to avoid long empty lines.
  roots.forEach(v => { rank[v] = Math.max(0, Math.min(...out[v].map(w => rank[w])) - 1); });
  return rank;
}

function orderColumns(columns, before, after) {
  const index = {};
  const note = () => columns.forEach(c => c.forEach((id, i) => { index[id] = (i + 0.5) / c.length; }));
  const sort = (column, near) => {
    const weight = {};
    column.forEach(id => {
      const n = near[id];
      weight[id] = n ? n.reduce((s, m) => s + index[m], 0) / n.length : index[id];
    });
    column.sort((a, b) => weight[a] - weight[b]);
    column.forEach((id, i) => { index[id] = (i + 0.5) / column.length; });
  };
  note();
  for (let sweep = 0; sweep < 16; sweep++) {
    if (sweep % 2) columns.slice().reverse().forEach(c => sort(c, after));
    else columns.forEach(c => sort(c, before));
  }
}

function placeRows(columns, dims, before, after) {
  const y = {};
  columns.forEach(column => {
    let top = 0;
    column.forEach(id => { y[id] = top + dims[id].h / 2; top += dims[id].h + GAP_Y; });
    column.forEach(id => { y[id] -= top / 2; });
  });
  for (let sweep = 0; sweep < 30; sweep++) {
    const order = sweep % 2 ? columns.slice().reverse() : columns;
    for (const column of order) {
      const wanted = column.map(id => {
        const near = [...(before[id] ?? []), ...(after[id] ?? [])];
        return near.reduce((s, m) => s + y[m], 0) / near.length;
      });
      spread(column, wanted, dims).forEach((v, i) => { y[column[i]] = v; });
    }
  }
  const top = Math.min(...columns.flat().map(id => y[id] - dims[id].h / 2));
  Object.keys(y).forEach(id => { y[id] += MARGIN - top; });
  return y;
}

const isBend = id => id.startsWith('bend:');

// Positions closest to the wanted ones that keep the order and never overlap.
function spread(column, wanted, dims) {
  const offset = [0];
  for (let i = 1; i < column.length; i++) {
    offset[i] = offset[i - 1] + (dims[column[i - 1]].h + dims[column[i]].h) / 2
      + (isBend(column[i - 1]) && isBend(column[i]) ? GAP_BEND : GAP_Y);
  }
  const blocks = [];
  wanted.forEach((w, i) => {
    blocks.push({ sum: w - offset[i], n: 1 });
    while (blocks.length > 1) {
      const [a, b] = blocks.slice(-2);
      if (a.sum / a.n <= b.sum / b.n) break;
      blocks.splice(-2, 2, { sum: a.sum + b.sum, n: a.n + b.n });
    }
  });
  return blocks.flatMap(b => Array(b.n).fill(b.sum / b.n)).map((v, i) => v + offset[i]);
}
