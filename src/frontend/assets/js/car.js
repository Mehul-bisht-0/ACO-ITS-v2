/* Car cockpit. Reads the existing snapshot APIs; route checks use the owner's command queue. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const {VehicleMotion, Camera, RoadLayer, FrameStats, FrameGate, reducedMotion, syncOptions} = window.ACODashboard;
  const motion = new VehicleMotion(), camera = new Camera(), frames = new FrameStats();
  const frameGate = new FrameGate();
  let roadLayer = null;
  const state = {
    meta: null, roads: [], roadById: new Map(), vehicles: [], selected: null,
    initialized: false, vehicle: null, advice: null, connected: false,
    view: 'follow', scale: .8, center: {x: 0, y: 0}, offset: {x: 0, y: 0},
    routeRoads: [], lastTime: 0, lastEvents: 0, messageAt: null,
    v2x: {enabled: false}, request: null, busy: false, feedbackTimer: null,
  };
  const distance = metres => metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`;
  const duration = seconds => seconds < 60 ? `${Math.max(1, Math.ceil(seconds))} sec` : `${Math.ceil(seconds / 60)} min`;
  const clock = seconds => `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
  const icon = action => /left/i.test(action) ? 'i-left' : /right/i.test(action) ? 'i-right' : 'i-arrow';
  const svgIcon = name => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS(svg.namespaceURI, 'use');
    use.setAttribute('href', `#${name}`);
    svg.append(use);
    return svg;
  };
  const text = (id, value) => { const element = $(id); if (element.textContent !== String(value)) element.textContent = value; };
  async function api(path, body) {
    const response = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
    });
    if (!response.ok) {
      const error = new Error(`Request failed (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return response.json();
  }
  function feedback(message) {
    clearTimeout(state.feedbackTimer);
    text('feedback', message);
    $('feedback').hidden = false;
    state.feedbackTimer = setTimeout(() => { $('feedback').hidden = true; }, 6000);
  }
  function clearMessage() {
    state.messageAt = null;
    text('road-message', state.v2x.enabled ? 'Listening for route-relevant messages' : 'V2X is disabled for this run');
    text('message-detail', state.v2x.enabled ? 'Only delivered messages for your vehicle or remaining route appear here.' : 'Navigation continues using live traffic. Enable V2X when starting the server.');
  }
  function selectVehicle(id) {
    state.selected = id || null;
    state.initialized = true;
    state.advice = null;
    state.routeRoads = [];
    state.view = 'follow';
    state.offset = {x: 0, y: 0};
    // Avoid replaying stale messages belonging to the previously selected car.
    state.lastEvents = Math.max(0, ...(state.v2x.events || []).map(event => event.id));
    clearMessage();
  }
  function updateVehicles(data) {
    state.vehicles = data.vehicles.filter(vehicle => vehicle.class === 'passenger');
    motion.update(state.vehicles, data.timestep, performance.now(), vehicle => {
      const road = state.roadById.get(vehicle.edge) || state.roadById.get(vehicle.route?.[Math.max(0, vehicle.route_index)]);
      return road?.shape.length > 1 ? Math.atan2(road.shape[1][0] - road.shape[0][0], road.shape[1][1] - road.shape[0][1]) : undefined;
    });
    if (!state.initialized && state.vehicles.length) selectVehicle(String(state.vehicles[0].id));
    state.vehicle = state.vehicles.find(vehicle => String(vehicle.id) === state.selected) || null;
    const ids = state.vehicles.map(vehicle => String(vehicle.id));
    const optionKey = ids.join('|') + ':' + state.selected;
    if ($('car-select').dataset.key !== optionKey) {
      const select = $('car-select');
      select.dataset.key = optionKey;
      const options = [{value: '', label: 'Choose a vehicle'}];
      if (state.selected && !ids.includes(state.selected)) options.push({value: state.selected, label: `Vehicle ${state.selected} · trip ended`});
      ids.forEach(id => options.push({value: id, label: `Vehicle ${id}`}));
      syncOptions(select, options, state.selected || '');
    }
    if (!state.vehicle) { state.advice = null; state.routeRoads = []; }
  }
  // Project the car onto the current edge to estimate its remaining fraction.
  function remainingFraction(vehicle, road) {
    if (!road || road.shape.length < 2) return 1;
    let travelled = 0, bestDistance = Infinity, bestAlong = 0, total = 0;
    for (let i = 1; i < road.shape.length; i++) {
      const [ax, ay] = road.shape[i - 1], [bx, by] = road.shape[i];
      const dx = bx - ax, dy = by - ay, length = Math.hypot(dx, dy);
      const ratio = length ? Math.max(0, Math.min(1, ((vehicle.x - ax) * dx + (vehicle.y - ay) * dy) / (length * length))) : 0;
      const separation = Math.hypot(vehicle.x - ax - ratio * dx, vehicle.y - ay - ratio * dy);
      if (separation < bestDistance) { bestDistance = separation; bestAlong = travelled + ratio * length; }
      travelled += length;
      total += length;
    }
    return total ? Math.max(0, 1 - bestAlong / total) : 1;
  }
  function currentSteps() {
    if (!state.vehicle || !state.advice) return [];
    const steps = state.advice.instructions.map(step => ({...step}));
    if (state.vehicle.edge.startsWith(':')) return steps.slice(1);
    if (steps.length) {
      const ratio = remainingFraction(state.vehicle, state.roadById.get(state.vehicle.edge));
      steps[0].distance_m *= ratio;
      steps[0].eta_seconds *= ratio;
    }
    return steps;
  }
  function render() {
    const vehicle = state.vehicle, steps = currentSteps();
    const status = state.meta?.status || 'connecting';
    text('connection-label', !state.connected ? 'Reconnecting' : state.meta.mode === 'replay' ? 'Historical replay' : `Live simulation · ${status}`);
    $('connection-dot').classList.toggle('offline', !state.connected || status !== 'running');
    text('sim-clock', clock(state.lastTime));
    text('destination-label', vehicle ? `Road ${vehicle.destination}` : state.selected ? 'Trip ended or vehicle no longer active' : 'Choose a vehicle to navigate');
    text('trip-state', state.meta?.mode === 'replay' ? 'Use original dashboard for replay' : vehicle ? `Vehicle ${vehicle.id} · ${status === 'running' ? 'Live guidance' : status}` : 'Choose another vehicle to continue');
    if (!vehicle || !state.connected) {
      text('car-speed', '—');
      $('dial-fill').style.strokeDasharray = '0 100';
    }
    const congestion = vehicle?.congestion;
    text('traffic-label', !state.connected ? 'Live traffic unavailable' : congestion === 'High' ? 'Heavy traffic on current road' : congestion === 'Medium' ? 'Moderate traffic on current road' : vehicle ? 'Light traffic on current road' : 'No active vehicle selected');
    $('traffic-dot').style.background = congestion === 'High' ? 'var(--red)' : congestion === 'Medium' ? 'var(--amber)' : 'var(--mint)';
    const next = steps[1] || steps[0];
    text('turn-kicker', vehicle?.edge.startsWith(':') ? 'AT THE JUNCTION' : steps.length > 1 ? 'NEXT MANEUVER' : 'YOUR ROUTE');
    text('turn-action', !state.connected ? 'Connection interrupted' : !vehicle ? state.selected ? 'Trip ended' : 'Ready when you are' : vehicle.edge.startsWith(':') ? 'Continue through junction' : steps.length === 1 ? 'Approaching destination' : next?.action || 'Loading your route…');
    text('turn-road', !vehicle ? 'Choose a live vehicle above' : next?.road || `Road ${vehicle.edge}`);
    const turnKey = $('turn-action').textContent + ':' + $('turn-road').textContent;
    if ($('next-turn').dataset.turn !== turnKey) {
      if ($('next-turn').dataset.turn && !reducedMotion()) $('next-turn').animate(
        [{opacity: .65, transform: 'translateY(3px)'}, {opacity: 1, transform: 'translateY(0)'}], {duration: 240});
      $('next-turn').dataset.turn = turnKey;
    }
    $('turn-icon').firstElementChild.setAttribute('href', `#${icon(next?.action || '')}`);
    text('turn-distance', steps.length && !vehicle.edge.startsWith(':') ? distance(steps[0].distance_m) : '—');
    text('eta-value', steps.length ? duration(steps.reduce((sum, step) => sum + step.eta_seconds, 0)) : '—');
    text('distance-value', steps.length ? distance(steps.reduce((sum, step) => sum + step.distance_m, 0)) : '—');
    text('route-state', state.connected ? 'Actual vehicle route' : 'Last observed route');
    $('map-empty').hidden = Boolean(state.roads.length && vehicle);
    text('map-empty', !state.roads.length ? 'Loading road network…' : state.selected ? 'This vehicle is no longer active. Select another car above.' : status === 'paused' ? 'Simulation is paused. Start it in the original dashboard.' : 'Waiting for a live passenger vehicle…');
    const list = $('upcoming-turns');
    const upcoming = steps.slice(2, 5);
    const stepKey = upcoming.map(step => `${step.action}|${step.road}|${Math.round(step.distance_m)}`).join(';') + ':' + Boolean(vehicle && steps.length);
    if (list.dataset.steps !== stepKey) {
      list.dataset.steps = stepKey;
      list.replaceChildren();
      for (const step of upcoming) {
        const row = document.createElement('li'), detail = document.createElement('div');
        detail.className = 'step-description';
        const action = document.createElement('strong'), road = document.createElement('small'), length = document.createElement('span');
        action.textContent = step.action;
        road.textContent = step.road;
        length.className = 'step-distance';
        length.textContent = distance(step.distance_m);
        detail.append(action, road);
        row.append(svgIcon(icon(step.action)), detail, length);
        list.append(row);
      }
    }
    if (!list.children.length) {
      const row = document.createElement('li');
      row.className = 'empty-step';
      row.textContent = vehicle && steps.length ? 'Continue on the remaining route.' : 'Your next turns will appear here.';
      list.append(row);
    }
    $('check-route').disabled = !vehicle || !state.connected || Boolean(state.request) || state.meta?.mode !== 'live' || vehicle.constrained || vehicle.edge.startsWith(':') || !['paused', 'running'].includes(status);
    if (!state.request) text('assist-detail', vehicle?.constrained ? 'This trip has stops or routing constraints' : vehicle?.edge.startsWith(':') ? 'Route checks resume after the junction' : 'Check alternatives using current traffic');
    $('follow-car').classList.toggle('active', state.view === 'follow');
    const enabled = state.v2x.enabled && state.connected;
    text('v2x-title', !state.connected ? 'Connection lost' : enabled ? 'Connected' : 'Not enabled');
    text('v2x-description', enabled ? 'Live broker · Network message totals' : 'Current route stays available');
    $('v2x-dot').classList.toggle('offline', !enabled);
    text('delivered-count', enabled ? (state.v2x.counters?.delivered || 0).toLocaleString() : '—');
    text('lost-count', enabled ? ((state.v2x.counters?.dropped || 0) + (state.v2x.counters?.expired || 0)).toLocaleString() : '—');
  }
  function processMessages() {
    const route = new Set(state.advice?.path || []);
    for (const event of state.v2x.events || []) {
      if (event.id <= state.lastEvents) continue;
      state.lastEvents = event.id;
      const message = event.message;
      if (!message || !state.vehicle) continue;
      if (event.type === 'TrafficEventMessage' && event.outcome === 'delivered' && route.has(message.edge_id)) {
        text('road-message', 'Congestion reported on your route');
        text('message-detail', `Road ${message.edge_id} · Delivered at simulation ${clock(state.lastTime)}`);
        state.messageAt = state.lastTime;
      } else if (event.type === 'RouteRecommendationMessage' && String(message.vehicle_id) === state.selected) {
        if (event.outcome === 'delivered') {
          text('road-message', 'Route recommendation received');
          text('message-detail', 'The controller validates it before application. The map shows the actual vehicle route.');
          state.messageAt = state.lastTime;
        } else if (['rejected', 'expired', 'dropped'].includes(event.outcome)) {
          text('road-message', 'Route message could not be used');
          text('message-detail', `Existing route retained · ${event.reason || event.outcome}`);
          state.messageAt = state.lastTime;
        }
      }
    }
    if (!state.v2x.enabled || (state.messageAt !== null && state.lastTime - state.messageAt > 10)) clearMessage();
  }
  async function requestResult() {
    if (!state.request?.id) return;
    let record;
    try { record = await api(`/api/requests/${state.request.id}`); }
    catch (error) {
      if (error.status !== 404) throw error;
      feedback('Route request is no longer available. Check the vehicle route or try again.');
      state.request = null;
      $('check-route').querySelector('span').textContent = 'Check route';
      return;
    }
    if (record.status === 'pending') return;
    const result = record.result || {};
    const description = result.status === 'applied' ? 'A better route was applied' : result.status === 'unchanged' ? 'Current route retained' : result.reason || result.error || result.status || 'Route check finished';
    feedback(`Vehicle ${state.request.vehicle}: ${description.replaceAll('_', ' ')}`);
    state.request = null;
    $('check-route').querySelector('span').textContent = 'Check route';
  }
  async function poll() {
    if (state.busy || document.hidden) return;
    state.busy = true;
    try {
      if (!state.meta || !state.connected) {
        state.meta = await api('/api/meta');
        if (!state.roads.length) {
          const network = await api('/api/network-geometry');
          state.roads = network.edges.map(road => {
            const xs = road.shape.map(point => point[0]), ys = road.shape.map(point => point[1]);
            return {...road, bounds: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]};
          });
          state.roadById = new Map(state.roads.map(road => [road.id, road]));
          roadLayer = new RoadLayer(state.roads);
        }
      }
      const [vehicles, v2x] = await Promise.all([api(`/api/vehicles?compact=true&timestep=${state.meta.time || 0}`), api('/api/v2x')]);
      if (vehicles.timestep !== state.lastTime) frameGate.invalidate();
      if (vehicles.timestep < state.lastTime) { state.initialized = false; state.selected = null; state.lastEvents = 0; clearMessage(); }
      state.lastTime = vehicles.timestep;
      state.meta.status = vehicles.status || 'replay';
      state.v2x = v2x;
      updateVehicles(vehicles);
      if (state.vehicle) {
        const id = state.selected;
        try {
          const advice = await api(`/api/driver-advice/${encodeURIComponent(id)}?timestep=${vehicles.timestep}`);
          if (state.selected === id) {
            state.advice = advice;
            state.routeRoads = advice.path.map(edge => state.roadById.get(edge)).filter(Boolean);
          }
        } catch (error) { state.advice = null; state.routeRoads = []; }
      }
      await requestResult();
      state.connected = true;
      processMessages();
      if (vehicles.error) feedback(vehicles.error);
    } catch (error) {
      state.connected = false;
    } finally {
      render();
      state.busy = false;
    }
  }
  const canvas = $('car-map'), context = canvas.getContext('2d');
  let dragging = null;
  function draw(now) {
    requestAnimationFrame(draw);
    if (!frameGate.shouldRender(now, motion.isAnimating(now) || !camera.settled || Boolean(dragging), document.hidden)) return;
    const started = performance.now();
    const width = canvas.clientWidth, height = canvas.clientHeight, dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
    }
    context.setTransform(dpr, 0, 0, dpr, 0, 0);
    context.fillStyle = '#202c2b'; context.fillRect(0, 0, width, height);
    const vehicle = state.vehicle;
    const car = vehicle ? motion.get(vehicle.id, now) : null;
    if (car && state.connected) {
      text('car-speed', Math.round(car.speed * 3.6));
      const fill = `${Math.min(100, car.speed * 3.6 / 130 * 100).toFixed(2)} 100`;
      if ($('dial-fill').style.strokeDasharray !== fill) $('dial-fill').style.strokeDasharray = fill;
    }
    let center = state.center, scale = state.scale;
    const route = state.routeRoads;
    if (state.view === 'follow' && car) center = car;
    else if (state.view === 'route' && route.length) {
      const bounds = route.reduce((b, road) => [Math.min(b[0], road.bounds[0]), Math.min(b[1], road.bounds[1]), Math.max(b[2], road.bounds[2]), Math.max(b[3], road.bounds[3])], [Infinity, Infinity, -Infinity, -Infinity]);
      center = {x: (bounds[0] + bounds[2]) / 2, y: (bounds[1] + bounds[3]) / 2};
      scale = Math.min((width - 150) / Math.max(100, bounds[2] - bounds[0]), (height - 280) / Math.max(100, bounds[3] - bounds[1]));
    } else if (state.view === 'follow' && state.meta) {
      const m = state.meta;
      center = {x: (m.x_min + m.x_max) / 2, y: (m.y_min + m.y_max) / 2};
      scale = Math.min(width / Math.max(1, m.x_max - m.x_min), height / Math.max(1, m.y_max - m.y_min));
    }
    const view = camera.update({x: center.x - state.offset.x / scale,
      y: center.y + state.offset.y / scale, scale}, now, Boolean(dragging));
    scale = view.scale;
    state.drawScale = scale;
    state.drawCenter = view;
    const sx = x => width / 2 + (x - view.x) * scale;
    const sy = y => height / 2 + 40 - (y - view.y) * scale;
    context.strokeStyle = '#2a3835'; context.lineWidth = 1;
    const grid = Math.max(40, 100 * scale);
    context.beginPath();
    for (let x = sx(0) % grid; x < width; x += grid) { context.moveTo(x, 0); context.lineTo(x, height); }
    for (let y = sy(0) % grid; y < height; y += grid) { context.moveTo(0, y); context.lineTo(width, y); }
    context.stroke();
    const strokeRoad = road => {
      const b = road.bounds;
      if (sx(b[2]) < -20 || sx(b[0]) > width + 20 || sy(b[1]) < -20 || sy(b[3]) > height + 20 || road.shape.length < 2) return;
      context.beginPath();
      road.shape.forEach(([x,y], index) => index ? context.lineTo(sx(x),sy(y)) : context.moveTo(sx(x),sy(y)));
      context.stroke();
    };
    context.lineCap = 'round'; context.lineJoin = 'round';
    roadLayer?.draw(context, {...view, y: view.y + 40 / scale, w: width, h: height, dpr},
      '#465751', Math.max(1.5, Math.min(6, 4 * scale)));
    context.strokeStyle = '#101b17'; context.lineWidth = 10; route.forEach(strokeRoad);
    context.strokeStyle = '#b8f4cb'; context.lineWidth = 5; route.forEach(strokeRoad);
    const traffic = [new Path2D(), new Path2D(), new Path2D()];
    motion.forEachVisible(now, {...view, y: view.y + 40 / scale, w: width, h: height}, other => {
      if (String(other.id) === state.selected) return;
      const x = sx(other.x), y = sy(other.y);
      if (x < 0 || y < 0 || x > width || y > height) return;
      const path = traffic[other.congestion === 'High' ? 2 : other.congestion === 'Medium' ? 1 : 0];
      path.moveTo(x + 2.5, y); path.arc(x, y, 2.5, 0, Math.PI * 2);
    });
    ['#80948b', '#80948b', '#d39a78'].forEach((color, index) => {
      context.fillStyle = color; context.fill(traffic[index]);
    });
    if (route.length) {
      const destination = route[route.length - 1].shape.at(-1);
      if (destination) {
        const x = sx(destination[0]), y = sy(destination[1]);
        context.fillStyle = '#b8f4cb'; context.beginPath(); context.arc(x, y, 8, 0, Math.PI * 2); context.fill();
        context.fillStyle = '#21362a'; context.beginPath(); context.arc(x, y, 3, 0, Math.PI * 2); context.fill();
      }
    }
    if (car) {
      const road = state.roadById.get(vehicle.edge) || route[0];
      let heading = car.heading;
      if (!car.headingKnown && road?.shape.length > 1) {
        heading = Math.atan2(road.shape[1][0] - road.shape[0][0], road.shape[1][1] - road.shape[0][1]);
      }
      context.save(); context.translate(sx(car.x),sy(car.y)); context.rotate(heading);
      context.fillStyle = '#b8f4cb19'; context.beginPath(); context.arc(0,0,25,0,Math.PI*2); context.fill();
      context.beginPath(); context.moveTo(0,-14); context.lineTo(10,10); context.lineTo(0,6); context.lineTo(-10,10); context.closePath();
      context.fillStyle = '#e6fff0'; context.strokeStyle = '#335544'; context.lineWidth = 2; context.fill(); context.stroke(); context.restore();
    }
    frames.record(canvas, now, performance.now() - started);
  }
  function manualView() {
    if (state.view !== 'manual') {
      state.center = state.drawCenter ? {...state.drawCenter} : state.center;
      state.scale = state.drawScale || state.scale;
      state.offset = {x: 0, y: 0};
    }
    state.view = 'manual'; $('follow-car').classList.remove('active');
  }
  $('car-select').addEventListener('change', event => {
    selectVehicle(event.target.value);
    state.vehicle = state.vehicles.find(vehicle => String(vehicle.id) === state.selected) || null;
    render();
    poll();
  });
  $('zoom-in').addEventListener('click', () => { manualView(); state.scale = Math.min(4, state.scale * 1.3); });
  $('zoom-out').addEventListener('click', () => { manualView(); state.scale = Math.max(.05, state.scale / 1.3); });
  $('follow-car').addEventListener('click', () => { state.view = 'follow'; state.scale = .8; state.offset = {x: 0, y: 0}; render(); });
  $('fit-route').addEventListener('click', () => { state.view = 'route'; state.offset = {x: 0, y: 0}; render(); });
  canvas.addEventListener('pointerdown', event => { manualView(); dragging = {x: event.clientX, y: event.clientY, offset: {...state.offset}}; canvas.setPointerCapture(event.pointerId); });
  canvas.addEventListener('pointermove', event => { if (dragging) state.offset = {x: dragging.offset.x + event.clientX - dragging.x, y: dragging.offset.y + event.clientY - dragging.y}; });
  canvas.addEventListener('pointerup', () => { dragging = null; });
  canvas.addEventListener('pointercancel', () => { dragging = null; });
  canvas.addEventListener('wheel', event => { event.preventDefault(); manualView(); state.scale = Math.max(.05, Math.min(4, state.scale * (event.deltaY < 0 ? 1.15 : .85))); }, {passive: false});
  $('check-route').addEventListener('click', async () => {
    const vehicle = state.selected;
    if (!vehicle || state.request) return;
    state.request = {vehicle};
    $('check-route').disabled = true;
    $('check-route').querySelector('span').textContent = 'Checking…';
    text('assist-detail', 'Waiting for the controller and V2X delivery');
    try {
      const record = await api(`/api/vehicles/${encodeURIComponent(vehicle)}/reroute`, {});
      state.request = {id: record.request_id, vehicle};
    } catch (error) { state.request = null; feedback(error.message); $('check-route').querySelector('span').textContent = 'Check route'; }
  });
  requestAnimationFrame(draw);
  for (const event of ['pointerdown', 'pointermove', 'wheel', 'click', 'change', 'resize']) {
    window.addEventListener(event, input => { if (event !== 'pointermove' || input.buttons) frameGate.invalidate(); }, {passive: true});
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { frameGate.invalidate(); poll(); } });
  poll();
  setInterval(poll, 1000);
})();
