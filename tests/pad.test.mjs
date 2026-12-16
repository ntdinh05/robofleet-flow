import test from 'node:test';
import assert from 'node:assert/strict';
import { describe } from '../web/pad.js';

const pad = ({ pressed = [], axes = {}, joy = true, ...rest } = {}) => {
  const a = [0, 0, 0, 1, 1, 0, 0, 0];
  Object.entries(axes).forEach(([i, v]) => { a[i] = v; });
  return { joy: joy ? { axes: a, buttons: Array.from({ length: 14 }, (_, i) => +pressed.includes(i)) } : null,
    stopped: false, asked: [0, 0], sent: [0, 0], ...rest };
};

test('never claims a state it does not know', () => {
  for (const p of [null, pad({ stopped: null })]) assert.equal(describe(p).state, 'unknown');
});

test('a stop says how to get out of it', () => {
  const d = describe(pad({ stopped: true }));
  assert.deepEqual([d.state, d.next], ['stopped', ['options']]);
  assert.match(d.hint, /Options/);
});

test('a stop without a controller asks for the controller first', () => {
  const d = describe(pad({ stopped: true, joy: false }));
  assert.match(d.hint, /controller/i);
  assert.deepEqual(d.next, []);
});

test('released and idle explains how to drive and how to stop', () => {
  const d = describe(pad());
  assert.equal(d.state, 'released');
  assert.match(d.hint, /R1/);
  assert.match(d.hint, /Cross/);
});

test('a trigger without R1 says why nothing moves', () => {
  const d = describe(pad({ axes: { 4: -1 } }));
  assert.deepEqual(d.next, ['r1']);
  assert.match(d.hint, /Hold R1/);
});

test('driving is described from the command really sent', () => {
  const say = asked => describe(pad({ pressed: [5], asked })).hint;
  assert.match(say([0.5, 0]), /forward at 0\.5 m\/s/);
  assert.match(say([-0.5, 0]), /backward at 0\.5 m\/s/);
  assert.match(say([0.5, 0.4]), /forward at 0\.5 m\/s, turning left/);
  assert.match(say([0, -0.4]), /Turning right/);
});

test('driving input while stopped still says stopped', () => {
  const d = describe(pad({ stopped: true, pressed: [5], axes: { 4: -1 }, asked: [0.5, 0] }));
  assert.equal(d.state, 'stopped');
  assert.deepEqual(d.next, ['options']);
});

test('R1 held shows what to add', () => {
  assert.deepEqual(describe(pad({ pressed: [5] })).next, ['r2', 'l2', 'steer']);
});

test('presses are named, with what they do', async () => {
  const { pressName } = await import('../web/pad.js');
  assert.equal(pressName(1), 'Cross: stop');
  assert.equal(pressName('up'), 'D-pad ↑: drive faster');
  assert.equal(pressName(2), 'Circle: does nothing');
  assert.equal(pressName(40), 'Button 40: does nothing');
});

test('a motor fault says how to clear it', () => {
  const d = describe(pad({ fault: 'FL motor controller lost' }));
  assert.match(d.hint, /FL motor controller lost.*Cross, then Options/);
  assert.deepEqual(d.next, ['cross']);
  const stopped = describe(pad({ stopped: true, fault: 'FL motor controller lost' }));
  assert.match(stopped.hint, /FL motor controller lost/);
});
