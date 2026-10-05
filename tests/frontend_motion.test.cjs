const test = require('node:test');
const assert = require('node:assert/strict');
const {VehicleMotion, Camera, FrameGate, advanceGhost} = require('../src/frontend/assets/js/motion.js');
const row = (x, overrides = {}) => ({id: 'car', x, y: 0, speed: 10, ...overrides});
const close = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-8, `${actual} != ${expected}`);

test('idle and hidden views skip work while motion and interaction stay responsive', () => {
  const gate = new FrameGate();
  assert.equal(gate.shouldRender(0, false), true);
  assert.equal(gate.shouldRender(17, false), false);
  assert.equal(gate.shouldRender(17, true), true);
  assert.equal(gate.shouldRender(34, true), true);
  assert.equal(gate.shouldRender(400, false), false);
  assert.equal(gate.shouldRender(534, false), true);
  gate.invalidate();
  assert.equal(gate.shouldRender(535, false, true), false);
  assert.equal(gate.shouldRender(536, false), true);
});

test('stationary cars and settled samples stop requesting animation frames', () => {
  const motion = new VehicleMotion();
  motion.update([row(0)], 0, 0);
  assert.equal(motion.isAnimating(0), false);
  motion.update([row(0)], 1, 1000);
  assert.equal(motion.isAnimating(1000), false);
  motion.update([row(10)], 2, 2000);
  assert.equal(motion.isAnimating(2200), true);
  assert.equal(motion.isAnimating(3000), false);
  motion.update([row(10)], 2, 3200);
  assert.equal(motion.isAnimating(3200), false);
});

test('late and early snapshots continue from the displayed position without a jump', () => {
  const motion = new VehicleMotion();
  motion.update([row(0)], 0, 0);
  motion.update([row(10)], 1, 1000);
  close(motion.get('car', 1500).x, 5);
  motion.update([row(20)], 2, 1600);
  close(motion.get('car', 1600).x, 6);
  close(motion.get('car', 1900).x, 13);
  close(motion.get('car', 9000).x, 20); // No extrapolation beyond observed traffic.
});

test('duplicate simulator ticks do not restart motion or reset its timing', () => {
  const motion = new VehicleMotion();
  motion.update([row(0)], 0, 0);
  motion.update([row(10)], 1, 1000);
  motion.update([row(10)], 1, 1400);
  close(motion.get('car', 1500).x, 5);
  close(motion.get('car', 2000).x, 10);
});

test('viewport culling retains motion crossing the screen and skips distant cars', () => {
  const motion = new VehicleMotion();
  motion.update([row(-20), row(1000, {id: 'distant'})], 0, 0);
  motion.update([row(20), row(1010, {id: 'distant'})], 1, 1000);
  const seen = [];
  motion.forEachVisible(1500, {x: 0, y: 0, scale: 1, w: 10, h: 10}, (vehicle, id) => seen.push([id, vehicle.x]));
  assert.deepEqual(seen, [['car', 0]]);
});

test('speed stays between measured samples and settles without overshoot', () => {
  const motion = new VehicleMotion();
  motion.update([row(0)], 0, 0);
  motion.update([row(10, {speed: 0})], 1, 1000);
  close(motion.get('car', 1500).speed, 5);
  close(motion.get('car', 2500).speed, 0);
});

test('seeking, teleports, departed cars, and stale reconnections clear inappropriate motion', () => {
  const motion = new VehicleMotion();
  motion.update([row(0)], 0, 0);
  motion.update([row(1000)], 1, 1000);
  close(motion.get('car', 1000).x, 1000);
  motion.update([row(4)], 0, 1100);
  close(motion.get('car', 1100).x, 4);
  motion.update([row(8)], 1, 9000);
  close(motion.get('car', 9000).x, 8);
  motion.update([], 2, 10000);
  assert.equal(motion.get('car', 10000), null);
});

test('headings take the short turn across the angle boundary and stay put when stopped', () => {
  const motion = new VehicleMotion();
  const direction = -Math.PI + .1;
  motion.update([row(0, {heading: Math.PI - .1})], 0, 0);
  const target = row(10 * Math.sin(direction), {y: 10 * Math.cos(direction)});
  motion.update([target], 1, 1000);
  close(motion.get('car', 1500).heading, Math.PI);
  const end = motion.get('car', 2000).heading;
  motion.update([target], 2, 2000);
  close(motion.get('car', 2500).heading, end);
});

test('road heading initializes the marker before its first moving observation', () => {
  const motion = new VehicleMotion();
  motion.update([row(0)], 0, 0, () => Math.PI / 2);
  assert.equal(motion.get('car', 0).headingKnown, true);
  close(motion.get('car', 0).heading, Math.PI / 2);
  motion.update([row(10)], 1, 1000);
  close(motion.get('car', 1000).heading, Math.PI / 2);
});

test('camera easing follows elapsed time rather than monitor refresh rate', () => {
  function run(step) {
    const camera = new Camera();
    camera.update({x: 0, y: 0, scale: 1}, 0);
    for (let now = step; now <= 1000; now += step) camera.update({x: 100, y: 50, scale: 2}, now);
    return camera.current;
  }
  const fast = run(10), slow = run(20);
  close(fast.x, slow.x); close(fast.y, slow.y); close(fast.scale, slow.scale);
  assert.ok(fast.x < 100 && fast.scale < 2);
});

test('direct camera movement remains immediate for dragging', () => {
  const camera = new Camera();
  camera.update({x: 0, y: 0, scale: 1}, 0);
  assert.deepEqual(camera.update({x: 20, y: 10, scale: 2}, 16, true), {x: 20, y: 10, scale: 2});
});

test('replay ghost carries movement across short vertices and changes speed at road boundaries', () => {
  const route = [{shape: [[0, 0], [1, 0], [2, 0]]}, {shape: [[2, 0], [10, 0]]}];
  const car = {active: true, currentSeg: 0, progress: 0, x: 0, y: 0,
    edgeDetails: [{speed_kmh: 36}, {speed_kmh: 18}]};
  advanceGhost(car, route, .5);
  close(car.x, 3.5); // .2 s at 10 m/s, followed by .3 s at 5 m/s.
  advanceGhost(car, route, 10);
  close(car.x, 10);
  assert.equal(car.active, false);
  assert.equal(car.speed, 0);
});

test('replay ghost terminates on zero-length shapes and respects stopped traffic', () => {
  const car = {active: true, currentSeg: 0, progress: 0, edgeDetails: [{speed_kmh: 0}]};
  advanceGhost(car, [{shape: [[0, 0], [10, 0]]}], 1);
  assert.equal(car.progress, 0);
  assert.equal(car.speed, 0);
  advanceGhost(car, [{shape: [[0, 0], [0, 0]]}], 1);
  // A stopped car stays put, even if its geometry happens to be degenerate.
  assert.equal(car.progress, 0);
  const moving = {active: true, currentSeg: 0, progress: 0};
  advanceGhost(moving, Array.from({length: 1100}, () => ({shape: []})), 1);
  assert.equal(moving.currentSeg, 1000); // Per-frame traversal is bounded.
});

test('reduced-motion preference shows observed endpoints and direct camera changes', () => {
  const fs = require('node:fs'), vm = require('node:vm');
  const context = {module: {exports: {}}, matchMedia: () => ({matches: true})};
  vm.runInNewContext(fs.readFileSync(require.resolve('../src/frontend/assets/js/motion.js'), 'utf8'), context);
  const motion = new context.module.exports.VehicleMotion();
  motion.update([row(0)], 0, 0);
  motion.update([row(10)], 1, 1000);
  close(motion.get('car', 1000).x, 10);
  const camera = new context.module.exports.Camera();
  camera.update({x: 0, y: 0, scale: 1}, 0);
  close(camera.update({x: 100, y: 0, scale: 2}, 16).x, 100);
});
