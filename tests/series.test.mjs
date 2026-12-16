import test from 'node:test';
import assert from 'node:assert/strict';
import { clock, path, pointAt, size, ticks } from '../web/series.js';

test('ticks are round numbers inside the range', () => {
  assert.deepEqual(ticks(0, 4), [0, 1, 2, 3, 4]);
  assert.deepEqual(ticks(0, 0.5), [0, 0.2, 0.4]);
  assert.deepEqual(ticks(-3, 12), [0, 5, 10]);
  assert.deepEqual(ticks(2, 2), [2]);
});

test('a value is not shown once its data has stopped', () => {
  const points = [[1, 10], [2, 20]];
  assert.equal(pointAt(points, 0.5), null);
  assert.equal(pointAt(points, 2.5)[1], 20);
  assert.equal(pointAt(points, 9), null);
});

test('lines break where data is missing', () => {
  const d = path([[0, 0], [1, 1], [9, 2], [10, 3]], p => p[0], p => p[1]);
  assert.equal(d, 'M0.0 0.0L1.0 1.0M9.0 2.0L10.0 3.0');
});

test('times and sizes read naturally', () => {
  assert.deepEqual([clock(5), clock(125.9), clock(3700)], ['0:05', '2:05', '1:01:40']);
  assert.deepEqual([size(1500), size(2.5e6), size(17e9)], ['2 kB', '2.5 MB', '17.0 GB']);
});
