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
    insights: null, signals: [], layers: {heat: true, pheromone: false, signals: true},
    ghostRoads: [], ghostUntil: 0, eventTimer: null, overlayDismissed: false, incidentBusy: false,
    controlBusy: false, autoFollow: true,
  };
  const ENDED = {completed: 'All trips finished', truncated: 'Time cap reached', stopped: 'Simulation stopped', failed: 'Simulation failed'};
  const STATUS_LABEL = {running: 'Running', paused: 'Paused', starting: 'Starting', ready: 'Ready',
    completed: 'Ended · all trips done', truncated: 'Ended · time cap', stopped: 'Stopped', failed: 'Failed'};
  const isEnded = status => Boolean(ENDED[status]);
  const number = value => value === null || value === undefined ? '—' : Math.round(value).toLocaleString();
  const percent = (before, after) => before > 0 ? Math.round((1 - after / before) * 100) : 0;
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
  async function api(path, body, method) {
    const response = await fetch(path, method ? {method} : body === undefined ? {} : {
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
  // Prefer a car that just started its trip, so the demo follows a long journey.
  function pickVehicle(exclude) {
    const usable = state.vehicles.filter(v => String(v.id) !== exclude && !v.constrained && !v.edge.startsWith(':'));
    const fresh = usable.filter(v => v.route_index === 0 && v.speed > 1);
    const pool = fresh.length ? fresh : usable;
    return pool.length ? String(pool[Math.floor(Math.random() * pool.length)].id) : null;
  }
  function updateVehicles(data) {
    state.vehicles = data.vehicles.filter(vehicle => vehicle.class === 'passenger');
    motion.update(state.vehicles, data.timestep, performance.now(), vehicle => {
      const road = state.roadById.get(vehicle.edge) || state.roadById.get(vehicle.route?.[Math.max(0, vehicle.route_index)]);
      return road?.shape.length > 1 ? Math.atan2(road.shape[1][0] - road.shape[0][0], road.shape[1][1] - road.shape[0][1]) : undefined;
    });
    if (!state.initialized && state.vehicles.length) selectVehicle(pickVehicle() || String(state.vehicles[0].id));
    state.vehicle = state.vehicles.find(vehicle => String(vehicle.id) === state.selected) || null;
    if (!state.vehicle && state.selected && state.autoFollow && !isEnded(data.status)) {
      const next = pickVehicle(state.selected);
      if (next) {
        feedback(`Vehicle ${state.selected} finished its trip. Now following vehicle ${next}.`);
        selectVehicle(next);
        state.vehicle = state.vehicles.find(vehicle => String(vehicle.id) === next) || null;
      }
    }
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
    text('connection-label', !state.connected ? 'Reconnecting' : state.meta.mode === 'replay' ? 'Historical replay' : `Live simulation · ${STATUS_LABEL[status] || status}`);
    $('connection-dot').classList.toggle('offline', !state.connected || status !== 'running');
    $('connection-dot').classList.toggle('ended', state.connected && isEnded(status));
    text('sim-clock', clock(state.lastTime));
    const horizon = state.insights?.horizon ?? state.meta?.time_max, begin = state.insights?.begin ?? state.meta?.time_min ?? 0;
    text('sim-limit', horizon ? `of ${clock(horizon)}` : '');
    $('run-progress-fill').style.width = horizon > begin ? `${Math.min(100, (state.lastTime - begin) / (horizon - begin) * 100).toFixed(2)}%` : '0%';
    renderControls(status);
    text('destination-label', vehicle ? `Road ${vehicle.destination}` : state.selected ? 'Trip ended or vehicle no longer active' : 'Choose a vehicle to navigate');
    text('trip-state', state.meta?.mode === 'replay' ? 'Use original dashboard for replay' : isEnded(status) ? `Run ended · ${ENDED[status]}` : vehicle ? `Vehicle ${vehicle.id} · ${status === 'running' ? 'Live guidance' : STATUS_LABEL[status] || status}` : state.vehicles.length ? 'Choose another vehicle to continue' : 'Waiting for traffic');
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
    text('map-empty-text', !state.roads.length ? 'Loading road network…' : isEnded(status) ? 'The simulation has ended. Restart it from the header to run again.' : state.selected ? `Vehicle ${state.selected} finished its trip.` : status === 'paused' ? 'Simulation is paused. Press Start above to begin.' : 'Waiting for a live passenger vehicle…');
    $('pick-car').hidden = !(state.selected && !vehicle && state.vehicles.length && !isEnded(status));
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
    $('block-road').disabled = !state.connected || state.incidentBusy || state.meta?.mode !== 'live' || status !== 'running' && status !== 'paused' || !state.insights || !state.vehicles.length;
    $('clear-incidents').hidden = !state.insights?.incidents?.length || isEnded(status);
    if (!state.request) text('assist-detail', vehicle?.constrained ? 'This trip has stops or routing constraints' : vehicle?.edge.startsWith(':') ? 'Route checks resume after the junction' : 'Check alternatives using current traffic');
    $('follow-car').classList.toggle('active', state.view === 'follow');
    const enabled = state.v2x.enabled && state.connected;
    const summary = state.insights?.summary;
    text('v2x-title', !state.connected ? 'Connection lost' : enabled ? (isEnded(status) ? 'Run finished' : 'Connected') : 'Off for this run');
    text('v2x-description', enabled ? 'Live broker · Network message totals' : 'ACO routes are applied to cars directly. Start the server with --v2x to simulate vehicle messaging.');
    $('v2x-dot').classList.toggle('offline', !enabled);
    $('communication-card').classList.toggle('disabled', !enabled);
    text('delivered-count', enabled ? (state.v2x.counters?.delivered || 0).toLocaleString() : number(summary?.reroutes));
    text('lost-count', enabled ? ((state.v2x.counters?.dropped || 0) + (state.v2x.counters?.expired || 0)).toLocaleString() : number(summary?.searches));
    text('delivered-label', enabled ? 'delivered' : 'routes applied');
    text('lost-label', enabled ? 'dropped / expired' : 'route searches');
    text('v2x-foot', enabled ? 'Software-simulated V2X' : 'Direct ACO control · no messaging');
    renderInsights(status);
    renderOverlay(status);
  }
  function renderControls(status) {
    const live = state.connected && state.meta?.mode === 'live', ended = isEnded(status);
    const play = $('play-toggle');
    const label = status === 'running' ? 'Pause' : state.lastTime > (state.meta?.time_min || 0) ? 'Resume' : 'Start';
    play.disabled = !live || ended || state.controlBusy || !['running', 'paused'].includes(status);
    play.classList.toggle('pulse', live && status === 'paused' && !ended);
    play.querySelector('use').setAttribute('href', status === 'running' ? '#i-pause' : '#i-play');
    if (play.querySelector('span').textContent !== label) play.querySelector('span').textContent = label;
    $('restart-run').disabled = !live || state.controlBusy;
    $('restart-run').classList.toggle('attention', ended);
    $('sim-speed').disabled = !live || ended;
    const speed = state.insights?.speed ?? state.meta?.speed;
    if (speed && document.activeElement !== $('sim-speed')) {
      const option = [...$('sim-speed').options].reduce((best, o) => Math.abs(o.value - speed) < Math.abs(best.value - speed) ? o : best);
      $('sim-speed').value = option.value;
    }
  }
  function spark(id, values, max) {
    const svg = $(id), data = values.filter(value => value !== null && value !== undefined);
    const key = data.length + ':' + data.at(-1) + ':' + data[0];
    if (svg.dataset.key === key) return;
    svg.dataset.key = key;
    if (data.length < 2) { svg.replaceChildren(); return; }
    const top = Math.max(max ?? 0, ...data) || 1, bottom = Math.min(0, ...data);
    const points = data.map((value, i) => `${(i / (data.length - 1) * 120).toFixed(1)},${(28 - (value - bottom) / (top - bottom || 1) * 26).toFixed(1)}`);
    const ns = svg.namespaceURI, area = document.createElementNS(ns, 'path'), line = document.createElementNS(ns, 'path');
    area.setAttribute('d', `M0,30L${points.join('L')}L120,30Z`); area.setAttribute('class', 'spark-area');
    line.setAttribute('d', `M${points.join('L')}`); line.setAttribute('class', 'spark-line');
    svg.replaceChildren(area, line);
  }
  function renderInsights(status) {
    const data = state.insights;
    if (!data) return;
    const s = data.summary, history = data.history || [];
    const series = key => history.map(sample => sample[key]).concat(s[key]);
    text('m-active', number(s.active));
    text('m-active-detail', `${number(s.arrived)} arrived · ${number(s.departed)} departed${s.teleported ? ` · ${number(s.teleported)} teleported` : ''}`);
    spark('s-active', series('active'));
    text('m-speed', s.active ? `${s.speed_kmh.toFixed(1)}` : '—');
    text('m-speed-detail', `km/h across ${number(s.active)} active cars`);
    spark('s-speed', series('speed_kmh'));
    text('m-wait', s.active ? `${Math.round(s.wait_s)} s` : '—');
    text('m-wait-detail', `${number(s.halting)} cars halted right now`);
    spark('s-wait', series('wait_s'));
    text('m-reroutes', number(s.reroutes));
    text('m-reroutes-detail', `${number(s.searches)} searches${s.mean_search_ms !== null ? ` · ${s.mean_search_ms} ms avg` : ''}${s.incident_reroutes ? ` · ${number(s.incident_reroutes)} around incidents` : ''}`);
    spark('s-reroutes', history.map((sample, i) => i ? sample.reroutes - history[i - 1].reroutes : 0).slice(1));
    const pso = data.pso;
    $('m-pso').closest('.insight').classList.toggle('off', !pso.enabled);
    text('m-pso', pso.enabled ? `${pso.junctions} junctions` : 'Off');
    text('m-pso-detail', pso.enabled ? `${number(s.pso_runs)} optimisations · ${number(s.signal_adjustments)} green-time changes${pso.coupled ? ' · ACO-coupled' : ''}` : 'Fixed-time signals. Enable with --set pso.enabled=true');
    spark('s-pso', pso.history || []);
    const feed = $('decision-feed'), recent = (data.reroutes || []).slice(-4).reverse();
    const feedKey = recent.map(item => `${item.vehicle}@${item.time}`).join('|');
    if (feed.dataset.key !== feedKey) {
      feed.dataset.key = feedKey;
      feed.replaceChildren(...(recent.length ? recent.map(item => {
        const row = document.createElement('li'), who = document.createElement('span'), gain = document.createElement('strong');
        who.textContent = `${clock(item.time)} · Vehicle ${item.vehicle}`;
        gain.textContent = `−${percent(item.previous_cost, item.routing_cost)}% cost`;
        row.classList.toggle('mine', String(item.vehicle) === state.selected);
        row.append(who, gain);
        return row;
      }) : [Object.assign(document.createElement('li'), {className: 'empty-step', textContent: isEnded(status) ? 'No route changes in this run.' : 'Route changes will appear here.'})]));
    }
  }
  function renderOverlay(status) {
    const show = state.connected && isEnded(status) && !state.overlayDismissed && state.meta?.mode === 'live';
    $('run-overlay').hidden = !show;
    if (!show) return;
    const data = state.insights || {}, s = data.summary || {}, trips = data.completed_trips;
    text('run-kicker', status === 'failed' ? 'SIMULATION FAILED' : 'SIMULATION ENDED');
    text('run-title', status === 'truncated' ? `Time cap reached at ${clock(state.lastTime)}` : status === 'completed' ? `Every trip finished by ${clock(state.lastTime)}` : ENDED[status]);
    text('run-detail', status === 'truncated' ? `This run was limited to ${clock(data.horizon || state.lastTime)} of simulated time (--max-time). Cars still on the road were recorded as unfinished.` : status === 'completed' ? 'No vehicles remain in the scenario.' : state.meta?.error || 'The controller stopped this run.');
    const stats = [
      ['Trips completed', number(trips?.count ?? s.arrived)],
      ['Avg travel time', trips?.average_travel_time_s ? `${(trips.average_travel_time_s / 60).toFixed(1)} min` : '—'],
      ['Avg waiting per trip', trips?.average_waiting_time_s !== undefined && trips?.average_waiting_time_s !== null ? `${Math.round(trips.average_waiting_time_s)} s` : '—'],
      ['ACO reroutes', number(s.reroutes)],
      ['PSO optimisations', data.pso?.enabled ? number(s.pso_runs) : 'Off'],
      ['V2X delivered', state.v2x.enabled ? number(state.v2x.counters?.delivered) : 'Off'],
    ];
    const key = JSON.stringify(stats);
    if ($('run-stats').dataset.key !== key) {
      $('run-stats').dataset.key = key;
      $('run-stats').replaceChildren(...stats.map(([label, value]) => {
        const cell = document.createElement('div'), dt = document.createElement('dt'), dd = document.createElement('dd');
        dt.textContent = label; dd.textContent = value; cell.append(dt, dd); return cell;
      }));
    }
    text('run-note', 'Results for this run are saved in the output folder. Restart begins a fresh run, paused, on the same network.');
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
  function showMapEvent(title, detail) {
    text('map-event-title', title);
    text('map-event-detail', detail);
    $('map-event').hidden = false;
    clearTimeout(state.eventTimer);
    state.eventTimer = setTimeout(() => { $('map-event').hidden = true; }, 9000);
  }
  // A route that is not just the old one minus the roads already driven means the car was re-planned.
  function detectReroute(previous, next) {
    if (!previous?.path?.length || !next?.path?.length || previous.vehicle_id !== next.vehicle_id) return;
    const start = previous.path.indexOf(next.path[0]);
    const old = start >= 0 ? previous.path.slice(start) : previous.path;
    if (old.length === next.path.length && old.every((edge, i) => edge === next.path[i])) return;
    state.ghostRoads = old.map(edge => state.roadById.get(edge)).filter(Boolean);
    state.ghostUntil = performance.now() + 12000;
    const decision = (state.insights?.reroutes || []).filter(item => String(item.vehicle) === String(next.vehicle_id)).at(-1);
    showMapEvent('ACO found a faster route for your car',
      decision ? `Estimated route cost ${Math.round(decision.previous_cost)} → ${Math.round(decision.routing_cost)} (−${percent(decision.previous_cost, decision.routing_cost)}%). Dashed line shows the old route.` : 'The dashed line shows the route it replaced.');
    frameGate.invalidate();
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
    const description = result.status === 'applied' ? `A better route was applied${result.previous_cost ? ` · estimated cost −${percent(result.previous_cost, result.routing_cost)}%` : ''}` : result.status === 'unchanged' ? 'Current route retained' : result.reason || result.error || result.status || 'Route check finished';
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
        if (!state.signals.length && state.meta.mode === 'live') {
          state.signals = (await api('/api/signals').catch(() => ({signals: []}))).signals.map(signal => ({
            ...signal,
            x: signal.approaches.reduce((sum, a) => sum + a.x, 0) / signal.approaches.length,
            y: signal.approaches.reduce((sum, a) => sum + a.y, 0) / signal.approaches.length,
          }));
        }
      }
      const [vehicles, v2x, insights] = await Promise.all([api(`/api/vehicles?compact=true&timestep=${state.meta.time || 0}`), api('/api/v2x'),
        state.meta.mode === 'live' ? api('/api/insights').catch(() => null) : null]);
      if (vehicles.timestep !== state.lastTime) frameGate.invalidate();
      if (vehicles.timestep < state.lastTime) {
        // A restart: forget the previous run's selection, messages and overlay.
        state.initialized = false; state.selected = null; state.lastEvents = 0; state.overlayDismissed = false;
        state.ghostRoads = []; clearMessage();
      }
      state.insights = insights;
      state.heat = (insights?.congestion || []).map(([edge, level]) => [state.roadById.get(edge), level]).filter(([road]) => road);
      state.pheromone = (insights?.pheromone || []).map(([edge, level]) => [state.roadById.get(edge), level]).filter(([road]) => road);
      state.lastTime = vehicles.timestep;
      state.meta.status = vehicles.status || 'replay';
      state.v2x = v2x;
      updateVehicles(vehicles);
      if (state.vehicle) {
        const id = state.selected;
        try {
          const advice = await api(`/api/driver-advice/${encodeURIComponent(id)}?timestep=${vehicles.timestep}`);
          if (state.selected === id) {
            detectReroute(state.advice, advice);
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
    const animated = (state.layers.pheromone && state.pheromone?.length) || state.insights?.incidents?.length || (state.ghostRoads.length && now < state.ghostUntil + 50);
    if (!frameGate.shouldRender(now, motion.isAnimating(now) || !camera.settled || Boolean(dragging) || Boolean(animated) && !reducedMotion(), document.hidden)) return;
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
    const roadWidth = Math.max(2.5, Math.min(9, 6 * scale));
    if (state.layers.heat && state.heat?.length) {
      // Congestion heat: a soft glow plus a solid core, bucketed so each colour is one stroke.
      const buckets = [[], [], []];
      for (const [road, level] of state.heat) buckets[level >= 0.7 ? 2 : level >= 0.45 ? 1 : 0].push(road);
      ['#e9d27a', '#f0a35b', '#f4665a'].forEach((color, index) => {
        if (!buckets[index].length) return;
        context.globalAlpha = .22; context.strokeStyle = color; context.lineWidth = roadWidth * 3.2; buckets[index].forEach(strokeRoad);
        context.globalAlpha = .85; context.lineWidth = roadWidth; buckets[index].forEach(strokeRoad);
      });
      context.globalAlpha = 1;
    }
    if (state.layers.pheromone && state.pheromone?.length) {
      context.setLineDash([10, 8]); context.lineDashOffset = -now / 45;
      context.strokeStyle = '#b99cff';
      for (const [road, level] of state.pheromone) {
        context.globalAlpha = .12 + .18 * level; context.lineWidth = roadWidth * (2 + 2 * level); strokeRoad(road);
        context.globalAlpha = .55 + .45 * level; context.lineWidth = 2.5 + 3.5 * level; strokeRoad(road);
      }
      context.setLineDash([]); context.globalAlpha = 1;
    }
    for (const incident of state.insights?.incidents || []) {
      const road = state.roadById.get(incident.edge);
      if (!road) continue;
      context.strokeStyle = '#ff5d52'; context.lineWidth = roadWidth * 1.6; context.setLineDash([6, 5]); strokeRoad(road); context.setLineDash([]);
    }
    if (state.ghostRoads.length && now < state.ghostUntil) {
      context.globalAlpha = Math.min(1, (state.ghostUntil - now) / 3000) * .9;
      context.setLineDash([7, 7]); context.strokeStyle = '#dfe9e4'; context.lineWidth = 3; state.ghostRoads.forEach(strokeRoad);
      context.setLineDash([]); context.globalAlpha = 1;
    } else if (state.ghostRoads.length) state.ghostRoads = [];
    context.strokeStyle = '#101b17'; context.lineWidth = 10; route.forEach(strokeRoad);
    context.strokeStyle = '#b8f4cb'; context.lineWidth = 5; route.forEach(strokeRoad);
    if (state.layers.signals && state.signals.length && state.insights?.signals) {
      const lights = state.insights.signals, radius = Math.max(2, Math.min(5.5, 5 * scale));
      const groups = {G: new Path2D(), y: new Path2D(), r: new Path2D()}, rings = new Path2D();
      for (const signal of state.signals) {
        const x = sx(signal.x), y = sy(signal.y);
        if (x < -30 || y < -30 || x > width + 30 || y > height + 30) continue;
        const lamp = lights[signal.id];
        if (!lamp) continue;
        if (signal.pso && scale > .25) { rings.moveTo(x + radius * 4, y); rings.arc(x, y, radius * 4, 0, Math.PI * 2); }
        for (const approach of signal.approaches) {
          const chars = approach.links.map(index => lamp[index] || 'r');
          const kind = chars.some(c => c === 'G' || c === 'g') ? 'G' : chars.some(c => c === 'y' || c === 'Y') ? 'y' : 'r';
          const ax = sx(approach.x), ay = sy(approach.y);
          groups[kind].moveTo(ax + radius, ay); groups[kind].arc(ax, ay, radius, 0, Math.PI * 2);
        }
      }
      context.strokeStyle = '#7fd8ff55'; context.lineWidth = 1.5; context.stroke(rings);
      [['r', '#ff6b5e'], ['y', '#ffc65c'], ['G', '#5dff9d']].forEach(([kind, color]) => {
        context.fillStyle = color; context.fill(groups[kind]);
      });
    }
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
    for (const incident of state.insights?.incidents || []) {
      const x = sx(incident.x), y = sy(incident.y), pulse = reducedMotion() ? 0 : (now % 1600) / 1600;
      context.fillStyle = `rgba(255,93,82,${.35 * (1 - pulse)})`; context.beginPath(); context.arc(x, y, 12 + 18 * pulse, 0, Math.PI * 2); context.fill();
      context.fillStyle = '#ff5d52'; context.beginPath(); context.arc(x, y, 11, 0, Math.PI * 2); context.fill();
      context.fillStyle = '#fff'; context.font = '700 14px Inter, "Segoe UI", sans-serif'; context.textAlign = 'center'; context.textBaseline = 'middle';
      context.fillText('!', x, y + 1);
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
  async function control(action, body = {}) {
    state.controlBusy = true; render();
    try {
      const {request_id: id} = await api('/api/simulation/control', {action, ...body});
      for (let i = 0; i < 40; i++) {
        const record = await api(`/api/requests/${id}`);
        if (record.status !== 'pending') {
          if (record.status === 'failed') feedback(record.result?.error || 'Control request failed');
          break;
        }
        await new Promise(resolve => setTimeout(resolve, 150));
      }
    } catch (error) { feedback(error.message); }
    finally { state.controlBusy = false; await poll(); }
  }
  $('play-toggle').addEventListener('click', () => control(state.meta?.status === 'running' ? 'pause' : 'resume'));
  $('sim-speed').addEventListener('change', event => control('speed', {speed: Number(event.target.value)}));
  const restart = async () => {
    state.overlayDismissed = true;
    feedback('Restarting the simulation…');
    await control('restart');
    state.meta = await api('/api/meta').catch(() => state.meta);
    feedback('Fresh run ready. Press Start to begin.');
  };
  $('restart-run').addEventListener('click', restart);
  $('run-restart').addEventListener('click', restart);
  $('run-dismiss').addEventListener('click', () => { state.overlayDismissed = true; render(); });
  $('pick-car').addEventListener('click', () => { const next = pickVehicle(state.selected); if (next) { selectVehicle(next); poll(); } });
  $('auto-follow').addEventListener('change', event => { state.autoFollow = event.target.checked; });
  document.querySelectorAll('.layer-toggles button').forEach(button => button.addEventListener('click', () => {
    const layer = button.dataset.layer;
    state.layers[layer] = !state.layers[layer];
    button.classList.toggle('active', state.layers[layer]);
    button.setAttribute('aria-pressed', String(state.layers[layer]));
    document.querySelector(`.legend-${layer}`)?.classList.toggle('hidden', !state.layers[layer]);
    frameGate.invalidate();
  }));
  $('block-road').addEventListener('click', async () => {
    // Close a road a little ahead on the followed car's route (never the one it is on), else the busiest road ahead.
    const path = state.advice?.path || [];
    const usable = id => !id.startsWith(':') && state.roadById.has(id) && id !== state.vehicle?.edge;
    const edge = state.vehicle ? path.slice(2, 5).find(usable) || path.slice(1, 2).find(usable) || null : null;
    state.incidentBusy = true; render();
    try {
      const result = await api('/api/incidents', {edge, duration: 300});
      if (result.status === 'applied') {
        const outcomes = result.outcomes || {}, applied = outcomes.applied || 0, queued = outcomes.queued || 0;
        feedback(`Road ${result.edge} blocked for 5 min · ${result.affected} cars were heading into it · ${applied} rerouted by ACO${queued ? ` · ${queued} recommendations sent over V2X` : ''}`);
        showMapEvent(`Incident on road ${result.edge}`, `${result.affected} cars had it on their route. ACO re-planned them using the blocked road's cost.`);
      } else feedback(result.status === 'extended' ? `Incident on road ${result.edge} extended` : `Could not block a road: ${(result.reason || result.status || '').replaceAll('_', ' ')}`);
    } catch (error) { feedback(error.message); }
    finally { state.incidentBusy = false; poll(); }
  });
  $('clear-incidents').addEventListener('click', async () => {
    try { const result = await api('/api/incidents', undefined, 'DELETE'); feedback(`Cleared ${result.edges?.length || 0} incident(s); roads reopened`); }
    catch (error) { feedback(error.message); }
    poll();
  });
  requestAnimationFrame(draw);
  for (const event of ['pointerdown', 'pointermove', 'wheel', 'click', 'change', 'resize']) {
    window.addEventListener(event, input => { if (event !== 'pointermove' || input.buttons) frameGate.invalidate(); }, {passive: true});
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { frameGate.invalidate(); poll(); } });
  poll();
  setInterval(poll, 1000);
})();
