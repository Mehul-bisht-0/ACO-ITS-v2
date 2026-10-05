/* Shared display-only motion. Interpolates observed samples; never predicts simulator state. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.ACODashboard = factory();
})(typeof globalThis === 'object' ? globalThis : this, function () {
  'use strict';
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  const mix = (from, to, alpha) => from + (to - from) * alpha;
  const angleDelta = (from, to) => Math.atan2(Math.sin(to - from), Math.cos(to - from));
  const motionPreference = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : null;
  const reducedMotion = () => Boolean(motionPreference?.matches);

  class VehicleMotion {
    constructor() { this.tracks = new Map(); this.version = null; this.arrival = null; this.activeUntil = 0; }
    clear() { this.tracks.clear(); this.version = null; this.arrival = null; this.activeUntil = 0; }
    update(vehicles, version, now, initialHeading) {
      if (version === this.version) return;
      if (this.version !== null && version < this.version) this.clear();
      const duration = this.arrival === null ? 0 : clamp(now - this.arrival, 120, 3000);
      const elapsed = this.version === null ? 0 : Math.max(0, version - this.version);
      this.activeUntil = now;
      const ids = new Set();
      for (const row of vehicles) {
        if (!Number.isFinite(row.x) || !Number.isFinite(row.y)) continue;
        const id = String(row.id);
        ids.add(id);
        let track = this.tracks.get(id);
        const previousTarget = track?.to;
        const displayed = track ? this.get(id, now) : row;
        const from = {x: displayed.x, y: displayed.y, speed: displayed.speed || 0,
          heading: displayed.heading || 0};
        const seedHeading = !track ? initialHeading?.(row) : undefined;
        if (Number.isFinite(seedHeading)) from.heading = seedHeading;
        let heading = from.heading;
        let headingKnown = track?.display.headingKnown || Number.isFinite(row.heading) || Number.isFinite(seedHeading);
        if (previousTarget) {
          const dx = row.x - previousTarget.x, dy = row.y - previousTarget.y;
          if (Math.hypot(dx, dy) > .1) {
            heading += angleDelta(heading, Math.atan2(dx, dy));
            headingKnown = true;
          }
        }
        const jumpLimit = Math.max(120, Math.max(from.speed, row.speed || 0) * elapsed * 3 + 20);
        const snap = !track || now - this.arrival > 6000 || Math.hypot(row.x - from.x, row.y - from.y) > jumpLimit;
        const to = {x: row.x, y: row.y, speed: row.speed || 0, heading};
        if (!track) { track = {display: {}}; this.tracks.set(id, track); }
        Object.assign(track.display, row);
        track.display.headingKnown = headingKnown;
        track.from = snap ? to : from;
        track.to = to;
        track.start = now;
        track.duration = snap ? 0 : duration;
        if (Math.abs(track.from.x - to.x) + Math.abs(track.from.y - to.y) +
            Math.abs(track.from.speed - to.speed) + Math.abs(track.from.heading - to.heading) > .001) {
          this.activeUntil = Math.max(this.activeUntil, now + track.duration);
        }
      }
      for (const id of this.tracks.keys()) if (!ids.has(id)) this.tracks.delete(id);
      this.version = version;
      this.arrival = now;
    }
    get(id, now) {
      const track = this.tracks.get(String(id));
      if (!track) return null;
      return this.sample(track, now);
    }
    isAnimating(now) { return !reducedMotion() && now < this.activeUntil; }
    sample(track, now) {
      const alpha = reducedMotion() || !track.duration ? 1 : clamp((now - track.start) / track.duration, 0, 1);
      track.display.x = mix(track.from.x, track.to.x, alpha);
      track.display.y = mix(track.from.y, track.to.y, alpha);
      track.display.speed = mix(track.from.speed, track.to.speed, alpha);
      track.display.heading = mix(track.from.heading, track.to.heading, alpha);
      return track.display;
    }
    forEachVisible(now, view, callback) {
      const halfW = (view.w / 2 + 10) / view.scale, halfH = (view.h / 2 + 10) / view.scale;
      const left = view.x - halfW, right = view.x + halfW, bottom = view.y - halfH, top = view.y + halfH;
      for (const track of this.tracks.values()) {
        if (Math.max(track.from.x, track.to.x) < left || Math.min(track.from.x, track.to.x) > right ||
            Math.max(track.from.y, track.to.y) < bottom || Math.min(track.from.y, track.to.y) > top) continue;
        callback(this.sample(track, now), String(track.display.id));
      }
    }
  }

  class Camera {
    constructor() { this.current = null; this.time = null; this.settled = true; }
    update(target, now, direct = false) {
      if (!this.current) this.current = {...target};
      const dt = this.time === null ? 0 : clamp(now - this.time, 0, 100);
      this.time = now;
      const alpha = direct || reducedMotion() ? 1 : 1 - Math.exp(-dt / 110);
      for (const key of ['x', 'y', 'scale']) this.current[key] = mix(this.current[key], target[key], alpha);
      this.settled = Math.hypot(this.current.x - target.x, this.current.y - target.y) * target.scale < .2 &&
        Math.abs(this.current.scale / target.scale - 1) < .0005;
      return this.current;
    }
  }

  // Keep moving views smooth, but avoid repainting an idle or hidden map at 60 Hz.
  class FrameGate {
    constructor() { this.last = -Infinity; this.dirty = true; }
    invalidate() { this.dirty = true; }
    shouldRender(now, active, hidden = false) {
      if (hidden) return false;
      if (!this.dirty && now - this.last < (active ? 1000 / 60 - .5 : 500)) return false;
      this.dirty = false;
      this.last = now;
      return true;
    }
  }

  class RoadLayer {
    constructor(roads) {
      this.path = new Path2D();
      for (const road of roads) road.shape.forEach(([x, y], index) => index ? this.path.lineTo(x, y) : this.path.moveTo(x, y));
      this.surface = document.createElement('canvas');
      this.context = this.surface.getContext('2d');
      this.cache = null;
    }
    draw(context, view, color, width) {
      const {x, y, scale, w, h, dpr} = view;
      const padding = 160;
      let cache = this.cache;
      let ratio = cache ? scale / cache.scale : 1;
      let left = cache ? w / 2 + (cache.x - x) * scale - (cache.w / 2 + padding) * ratio : 0;
      let top = cache ? h / 2 - (cache.y - y) * scale - (cache.h / 2 + padding) * ratio : 0;
      if (!cache || cache.w !== w || cache.h !== h || cache.dpr !== dpr || cache.color !== color ||
          ratio < .8 || ratio > 1.25 || left > 0 || top > 0 || left + (w + padding * 2) * ratio < w || top + (h + padding * 2) * ratio < h) {
        this.surface.width = Math.ceil((w + padding * 2) * dpr);
        this.surface.height = Math.ceil((h + padding * 2) * dpr);
        const ctx = this.context;
        ctx.setTransform(dpr * scale, 0, 0, -dpr * scale,
          dpr * (w / 2 + padding - x * scale), dpr * (h / 2 + padding + y * scale));
        ctx.strokeStyle = color;
        ctx.lineWidth = width / scale;
        ctx.lineCap = 'round'; ctx.lineJoin = 'round';
        ctx.stroke(this.path);
        cache = this.cache = {x, y, scale, w, h, dpr, color};
        ratio = 1; left = -padding; top = -padding;
      }
      context.drawImage(this.surface, left, top, (w + padding * 2) * ratio, (h + padding * 2) * ratio);
    }
  }

  // DOM diagnostics update once per second, without visible counters or per-frame layout work.
  class FrameStats {
    constructor() { this.start = null; this.frames = 0; this.cost = 0; }
    record(canvas, now, cost) {
      if (this.start === null) this.start = now;
      this.frames++; this.cost += cost;
      if (now - this.start >= 1000) {
        canvas.dataset.fps = (this.frames * 1000 / (now - this.start)).toFixed(1);
        canvas.dataset.renderMs = (this.cost / this.frames).toFixed(2);
        this.start = now; this.frames = 0; this.cost = 0;
      }
    }
  }
  const optionCache = new WeakMap();
  function advanceGhost(car, route, elapsed) {
    let remaining = elapsed;
    for (let attempt = 0; remaining > 0 && attempt < 1000; attempt++) {
      const segment = route[car.currentSeg];
      if (!segment) { car.active = false; car.speed = 0; break; }
      const shape = segment.shape, index = Math.floor(car.progress);
      if (index >= shape.length - 1) { car.currentSeg++; car.progress = 0; continue; }
      const details = car.edgeDetails?.[car.currentSeg];
      const speed = (details?.speed_kmh ?? 65) / 3.6;
      car.speed = speed; car.congestion = details?.congestion || 'Low'; car.lane = details?.edge || 'ACO Preview';
      if (speed <= 0) break;
      const p1 = shape[index], p2 = shape[index + 1];
      const length = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]);
      if (length < .001) { car.progress = index + 1; continue; }
      const fraction = car.progress - index;
      const seconds = length * (1 - fraction) / speed;
      const consumed = Math.min(seconds, remaining);
      car.progress += consumed * speed / length;
      const ratio = Math.min(1, fraction + consumed * speed / length);
      car.x = mix(p1[0], p2[0], ratio); car.y = mix(p1[1], p2[1], ratio);
      remaining -= consumed;
      if (consumed >= seconds) car.progress = index + 1;
    }
    if (car.currentSeg === route.length - 1 && car.progress >= route.at(-1).shape.length - 1) {
      car.active = false; car.speed = 0;
    }
  }
  function syncOptions(select, options, selected) {
    let cached = optionCache.get(select);
    if (!cached) {
      cached = new Map();
      select.replaceChildren();
      optionCache.set(select, cached);
    }
    const ids = new Set(options.map(option => option.value));
    for (const [id, node] of cached) if (!ids.has(id)) { node.remove(); cached.delete(id); }
    let next = select.firstElementChild;
    for (const option of options) {
      let node = cached.get(option.value);
      if (!node) { node = new Option(option.label, option.value); cached.set(option.value, node); }
      if (node.textContent !== option.label) node.textContent = option.label;
      if (node === next) next = next.nextElementSibling;
      else select.insertBefore(node, next);
    }
    if (select.value !== selected) select.value = selected;
  }
  return {VehicleMotion, Camera, RoadLayer, FrameStats, FrameGate, reducedMotion, syncOptions, advanceGhost};
});
