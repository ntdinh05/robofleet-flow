import test from 'node:test';
import assert from 'node:assert/strict';
import { layout } from '../web/layout.js';

const size = () => ({ w: 100, h: 40 });
const run = (edges, ids = [...new Set(edges.flat())]) => layout(ids, edges, size);

test('signals run left to right', () => {
  const { at } = run([['a', 'b'], ['b', 'c'], ['a', 'c']]);
  assert.ok(at.a.x < at.b.x && at.b.x < at.c.x);
});

test('a feedback loop still gets a layout with every edge', () => {
  const { at, paths } = run([['a', 'b'], ['b', 'c'], ['c', 'a']]);
  assert.equal(Object.keys(at).length, 3);
  assert.equal(paths.length, 3);
  assert.ok(paths.every(p => p.points.every(q => Number.isFinite(q.x) && Number.isFinite(q.y))));
});

test('boxes never overlap', () => {
  const edges = [];
  for (let i = 0; i < 12; i++) edges.push([`s${i % 5}`, `t${i}`], [`t${i}`, `d${i % 4}`]);
  const { at } = run(edges);
  const boxes = Object.values(at);
  boxes.forEach((p, i) => boxes.slice(i + 1).forEach(q =>
    assert.ok(Math.abs(p.x - q.x) >= 100 || Math.abs(p.y - q.y) >= 40, JSON.stringify([p, q]))));
});

test('paths keep the direction of the signal, even in loops', () => {
  const { at, paths } = run([['a', 'b'], ['b', 'a']]);
  for (const p of paths) {
    assert.equal(p.points[0].y, at[p.from].y);
    assert.equal(p.points.at(-1).y, at[p.to].y);
  }
});

test('unconnected boxes go in a row below the rest', () => {
  const { at } = run([['a', 'b']], ['a', 'b', 'lonely', 'alone']);
  assert.ok(at.lonely.y > at.a.y && at.lonely.y === at.alone.y && at.lonely.x !== at.alone.x);
});

test('the same input gives the same layout', () => {
  const edges = [['a', 'x'], ['b', 'x'], ['x', 'c'], ['x', 'd']];
  assert.deepEqual(run(edges), run(edges));
});

test('top-down: signals run downwards and boxes do not overlap', () => {
  const edges = [['a', 'b'], ['b', 'c'], ['a', 'd'], ['a', 'e'], ['a', 'c']];
  const { at, paths } = layout(['a', 'b', 'c', 'd', 'e', 'lonely'], edges, size, { down: true });
  assert.ok(at.a.y < at.b.y && at.b.y < at.c.y);
  assert.ok(at.lonely.y > at.c.y);
  const boxes = Object.values(at);
  boxes.forEach((p, i) => boxes.slice(i + 1).forEach(q =>
    assert.ok(Math.abs(p.x - q.x) >= 100 || Math.abs(p.y - q.y) >= 40)));
  const direct = paths.find(p => p.from === 'a' && p.to === 'b');
  assert.equal(direct.points[0].y, at.a.y + 20);
  assert.equal(direct.points.at(-1).y, at.b.y - 20);
});
