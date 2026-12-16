import test from 'node:test';
import assert from 'node:assert/strict';
import { facts } from '../web/live.js';

const base = { joy: {}, stopped: false, asked: [0.5, 0], nav: null, chosen: [0.5, 0], sent: [0.5, 0],
  range: { left: null, center: null, right: null }, distance: null, setting: [0.5, 1], fault: null, warnings: [] };
const of = (extra = {}) => facts({ ...base, ...extra });

test('speed sent to the motors is zero while the e-stop is on', () => {
  assert.equal(of().sent, 0.5);
  assert.equal(of({ stopped: true }).sent, 0);
  assert.equal(of({ sent: null }).sent, null);
});

test('who is in control', () => {
  assert.equal(of().control, 'Controller');
  assert.equal(of({ asked: null, nav: [0.4, 0] }).control, 'Navigation');
  assert.equal(of({ asked: null }).control, 'Nobody');
  // An idle controller still beats navigation in twist_mux, which looks like a broken robot.
  assert.match(of({ asked: [0, 0], nav: [0.4, 0] }).controlNote, /overrides navigation/);
});

test('the obstacle brake is noticed', () => {
  assert.equal(of({ sent: [0, 0] }).braking, true);
  assert.equal(of().braking, false);
  assert.equal(of({ stopped: true, sent: [0, 0] }).braking, false);
});

test('nearest obstacle in front', () => {
  assert.equal(of({ range: { left: 0.4, center: 'clear', right: 1.2 } }).nearest, '0.40 m');
  assert.equal(of({ range: { left: 'clear', center: 'clear', right: 'clear' } }).nearest, 'Clear');
  assert.equal(of().nearest, 'No data');
});
