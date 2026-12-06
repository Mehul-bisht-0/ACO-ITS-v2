/* ================================================================
   Driver HUD — Vanilla JavaScript
   Self-contained dashboard with map logic & API polling.
================================================================ */

(function () {
  'use strict';

  // ── Config ──
  const API_BASE = window.location.origin;
  const POLL_INTERVAL_MS = 1000;   // match the default SUMO tick
  const COMM_RADIUS_M = 150;
  const MAX_STEPS_SHOWN = 6;
  const {VehicleMotion, Camera, RoadLayer, FrameStats, FrameGate, reducedMotion, syncOptions, advanceGhost} = window.ACODashboard;
  const motion = new VehicleMotion(), mapCamera = new Camera(), frames = new FrameStats();
  const frameGate = new FrameGate();
  let roadLayer = null;

  // ── State ──
  const state = {
    connected: false,
    mode: 'replay', simulationStatus: 'starting', v2xEnabled: false, lastV2XEvent: 0,
    retryCount: 0,
    metaLoaded: false,
    minTime: 0, maxTime: 1000, currentTime: 0,
    isPlaying: false, speedMult: 1,
    lastFrameMs: 0,   // rAF delta-time for smooth playback clock

    driverId: null, driverVehicle: null,
    vehicles: [], instructions: [],

    xMin: 0, xMax: 100, yMin: 0, yMax: 100,
    networkEdges: [], networkLoaded: false, roadById: new Map(),
    edgesList: [], plannedRoute: null, plannedRouteShapes: [], driverRouteShapes: [],

    mapZoom: 1.0, mapOffsetX: 0, mapOffsetY: 0,
    mapDragging: false, mapDragStartX: 0, mapDragStartY: 0,
    mapDragOffsetStartX: 0, mapDragOffsetStartY: 0,
    autoCenter: true,
    manualCenter: null,

    // canvas resize cache
    _canvasW: 0, _canvasH: 0,
    // nav panel diff-cache
    _lastInstructionKey: '',
    _lastPrimary: null,
    
    // Ghost car for ACO visualization
    acoCar: { active: false, currentSeg: 0, progress: 0, x: 0, y: 0 },
  };

  let pollTimer = null;
  const dom = {};

  const $ = (sel) => document.querySelector(sel);

  function cacheDom() {
    dom.statusDot = $('#status-dot');
    dom.vehicleIdBadge = $('#vehicle-id');
    dom.v2vStatusBadge = $('#v2v-status');
    dom.timeBadge = $('#time-badge');

    dom.navIcon = $('#nav-icon');
    dom.navAction = $('#nav-action');
    dom.navRoad = $('#nav-road');
    dom.metricDist = $('#metric-dist');
    dom.metricEta = $('#metric-eta');

    dom.speedValue = $('#speed-value');
    dom.congestionFill = $('#congestion-fill');
    dom.congestionLevel = $('#congestion-level');
    dom.laneInfo = $('#lane-info');

    dom.stepsList = $('#steps-list');
    dom.navMapCanvas = $('#nav-map');
    dom.mapInfoOverlay = $('#map-info-overlay');
    
    dom.mapZoomIn = $('#map-zoom-in');
    dom.mapZoomOut = $('#map-zoom-out');
    dom.mapCenter = $('#map-center');

    dom.originSelect = $('#origin-select');
    dom.destSelect = $('#dest-select');
    dom.planRouteBtn = $('#plan-route-btn');
    dom.randomTripBtn = $('#random-trip-btn');
    dom.routeResult = $('#route-result');

    dom.playBtn = $('#play-btn');
    dom.timeSlider = $('#time-slider');
    dom.timeDisplay = $('#time-display');
    dom.speedSelect = $('#speed-select');

    dom.reconnectOverlay = $('#reconnect-overlay');
    dom.reconnectMsg = $('#reconnect-msg');
    
    dom.toastContainer = $('#v2v-toast-container');
    dom.modeStatus = $('#mode-status');
    dom.liveControls = $('#live-vehicle-controls');
    dom.vehicleSelect = $('#vehicle-select');
    dom.rerouteVehicleBtn = $('#reroute-vehicle-btn');
    dom.liveMetrics = $('#live-metrics');
  }

  // ── Utils ──
  function getIconForAction(action) {
    if (!action) return '📍';
    const a = action.toLowerCase();
    if (a.includes('left')) return '↰';
    if (a.includes('right')) return '↱';
    if (a.includes('u-turn')) return '↩';
    if (a.includes('head') || a.includes('straight')) return '⇧';
    return '📍';
  }

  function dist(v1, v2) {
    const dx = v1.x - v2.x, dy = v1.y - v2.y;
    return Math.sqrt(dx * dx + dy * dy);
  }

  function truncate(str, len) {
    if (!str) return '';
    return str.length > len ? str.slice(0, len) + '…' : str;
  }

  // ── API ──
  async function apiGet(path) {
    const res = await fetch(API_BASE + path);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  function setConnected(yes) {
    state.connected = yes;
    if (yes) {
      state.retryCount = 0;
      dom.reconnectOverlay.classList.remove('visible');
      dom.statusDot.classList.remove('offline');
      dom.v2vStatusBadge.textContent = state.mode === 'live' ? (state.v2xEnabled ? 'Simulated' : 'Off') : 'Replay demo';
      dom.v2vStatusBadge.className = 'status-online';
    } else {
      state.retryCount++;
      dom.reconnectOverlay.classList.add('visible');
      dom.reconnectMsg.textContent = `Attempt ${state.retryCount}… Looking for server on port 8000`;
      dom.statusDot.classList.add('offline');
      dom.v2vStatusBadge.textContent = 'Offline';
      dom.v2vStatusBadge.className = 'status-offline';
    }
  }

  async function fetchMeta() {
    try {
      const data = await apiGet('/api/meta');
      state.mode = data.mode;
      state.simulationStatus = data.status;
      dom.liveControls.hidden = state.mode !== 'live';
      dom.timeSlider.disabled = state.mode === 'live';
      dom.modeStatus.textContent = state.mode === 'live' ? 'Live SUMO' : 'Historical replay';
      state.minTime = data.time_min; state.maxTime = data.time_max;
      state.xMin = data.x_min; state.xMax = data.x_max;
      state.yMin = data.y_min; state.yMax = data.y_max;
      state.currentTime = data.time ?? data.time_min;
      state.metaLoaded = true;

      dom.timeSlider.min = data.time_min;
      dom.timeSlider.max = data.time_max;
      dom.timeSlider.value = data.time_min;

      setConnected(true);
      return true;
    } catch (e) {
      setConnected(false);
      return false;
    }
  }

  async function fetchNetworkGeometry() {
    if (state.networkLoaded) return;
    try {
      const data = await apiGet('/api/network-geometry');
      state.networkEdges = data.edges || [];
      state.roadById = new Map(state.networkEdges.map(edge => [edge.id, edge.shape]));
      roadLayer = new RoadLayer(state.networkEdges);
      state.networkLoaded = true;
    } catch (e) { console.warn(e.message); }
  }

  async function fetchEdgesList() {
    if (state.edgesList.length > 0) return;
    try {
      const data = await apiGet('/api/edges');
      state.edgesList = data.edges || [];
      const makeOptions = (select, placeholder) => {
        select.innerHTML = `<option value="">${placeholder}</option>`;
        for (const edge of state.edgesList) {
          const opt = document.createElement('option');
          opt.value = edge; opt.textContent = edge;
          select.appendChild(opt);
        }
      };
      makeOptions(dom.originSelect, '— Select Origin —');
      makeOptions(dom.destSelect, '— Select Destination —');
      
    } catch (e) { console.warn(e.message); }
  }

  async function fetchVehicles() {
    try {
      const data = await apiGet('/api/vehicles?compact=true&timestep=' + Math.floor(state.currentTime));
      if (data.timestep !== motion.version) frameGate.invalidate();
      const incoming = data.vehicles || [];
      if (state.mode === 'live') {
        state.currentTime = data.timestep;
        state.simulationStatus = data.status;
        state.isPlaying = data.status === 'running';
        dom.playBtn.textContent = state.isPlaying ? '⏸ Pause' : '▶ Play';
        dom.playBtn.disabled = ['completed', 'truncated', 'stopped', 'failed'].includes(data.status);
        dom.modeStatus.textContent = `Live SUMO · ${data.status}`;
        dom.timeDisplay.textContent = `T = ${state.currentTime.toFixed(1)}`;
        dom.timeSlider.value = state.currentTime;
        const ids = incoming.map(v => String(v.id)).sort();
        const key = ids.join('|');
        if (key !== state._vehicleOptions) {
          state._vehicleOptions = key;
          if (!ids.includes(state.driverId)) state.driverId = ids[0] || null;
          syncOptions(dom.vehicleSelect, ids.length ? ids.map(id => ({value: id, label: id})) :
            [{value: '', label: 'No active vehicles'}], state.driverId || '');
        }
        state.driverVehicle = incoming.find(v => String(v.id) === state.driverId) || null;
        dom.rerouteVehicleBtn.disabled = !state.driverVehicle;
        if (!state.driverVehicle) { state.instructions = []; state.driverRouteShapes = []; }
        const metrics = data.metrics || {};
        dom.liveMetrics.textContent = `Arrived: ${metrics.arrived ?? 0} · Reroutes: ${metrics.counters?.reroutes ?? 0} · Unfinished: ${metrics.unfinished ?? 0}`;
        if (data.error) showToast(data.error, 'danger');
      }
      setConnected(true);

      motion.update(incoming, data.timestep, performance.now());
      state.vehicles = incoming;
    } catch (e) { setConnected(false); }
  }

  async function fetchDriverAdvice() {
    if (!state.driverId || state.driverId === "ACO Agent") return;
    try {
      const data = await apiGet(`/api/driver-advice/${state.driverId}?timestep=${Math.floor(state.currentTime)}`);
      if (data.instructions) state.instructions = data.instructions;
      else state.instructions = [];
      
      state.driverRouteShapes = [];
      if (data.path && data.path.length > 0) {
        for (const edgeId of data.path) {
          if (state.roadById.has(edgeId)) state.driverRouteShapes.push({ id: edgeId, shape: state.roadById.get(edgeId) });
        }
      }
    } catch (e) { console.warn('Fetch advice failed'); }
  }

  async function planRoute() {
    const origin = dom.originSelect.value, dest = dom.destSelect.value;
    if (!origin || !dest) return;
    
    dom.planRouteBtn.disabled = true;
    dom.planRouteBtn.textContent = '⏳ Planning...';
    try {
      const data = await apiGet(`/api/route-plan?origin=${encodeURIComponent(origin)}&destination=${encodeURIComponent(dest)}&timestep=${Math.floor(state.currentTime)}`);
      if (!data.error) {
        state.plannedRoute = data;
        state.plannedRouteShapes = [];
        for (const edgeId of data.path) {
          if (state.roadById.has(edgeId)) state.plannedRouteShapes.push({ id: edgeId, shape: state.roadById.get(edgeId) });
        }
        dom.routeResult.innerHTML = `<div style="color:var(--success); font-size: 0.8rem; text-align:center; padding: 5px;">Route Acquired: ${data.total_distance_m}m ETA: ${data.total_eta_seconds}s</div>`;
        
        // Update the driver HUD with the ACO instructions
        if (state.mode === 'replay') {
          state.instructions = data.instructions || [];
          state.driverId = "ACO Agent";
          state.driverVehicle = { speed: 18, congestion: "Low", lane: "ACO Preview" };
        }

        // Spawn the ACO Ghost Car at the start of the route
        if (state.mode === 'replay' && state.plannedRouteShapes.length > 0 && state.plannedRouteShapes[0].shape.length > 0) {
            state.acoCar.active = true;
            state.acoCar.currentSeg = 0;
            state.acoCar.progress = 0;
            state.acoCar.edgeDetails = data.edge_details || [];
            state.acoCar.x = state.plannedRouteShapes[0].shape[0][0];
            state.acoCar.y = state.plannedRouteShapes[0].shape[0][1];
        }
      } else {
        // Clear previous route
        state.plannedRoute = null;
        state.plannedRouteShapes = [];
        dom.routeResult.innerHTML = `<div style="color:var(--danger); font-size: 0.8rem; text-align:center; padding: 5px;">Error: ${data.error}</div>`;
      }
    } catch (e) {
      state.plannedRoute = null;
      state.plannedRouteShapes = [];
      dom.routeResult.innerHTML = `<div style="color:var(--danger); font-size: 0.8rem; text-align:center; padding: 5px;">Failed to plan route</div>`;
    } finally {
      dom.planRouteBtn.disabled = false;
      dom.planRouteBtn.textContent = 'Preview Route';
    }
  }
  async function randomTrip() {
    if (state.edgesList.length < 10 || state.networkEdges.length === 0) {
      showToast('Network not loaded yet', 'warn'); return;
    }

    try {
      dom.randomTripBtn.disabled = true;
      const data = await apiGet('/api/random-trip');
      dom.originSelect.value = data.origin;
      dom.destSelect.value = data.destination;
      showToast(`🎲 Random trip selected`, 'info');
      planRoute();
    } catch (e) {
      // Fallback if endpoint fails
      let origIdx = Math.floor(Math.random() * state.edgesList.length);
      let destIdx = Math.floor(Math.random() * state.edgesList.length);
      while (origIdx === destIdx) {
        destIdx = Math.floor(Math.random() * state.edgesList.length);
      }
      dom.originSelect.value = state.edgesList[origIdx];
      dom.destSelect.value = state.edgesList[destIdx];
      showToast(`🎲 Random trip selected (fallback)`, 'info');
      planRoute();
    } finally {
      dom.randomTripBtn.disabled = false;
    }
  }

  function showToast(msg, severity) {
    const el = document.createElement('div');
    el.className = `toast ${severity}`;
    el.textContent = `T=${state.currentTime.toFixed(1)}: ${msg}`;
    dom.toastContainer.appendChild(el);
    // Traffic bursts should not create dozens of simultaneous animated DOM nodes.
    while (dom.toastContainer.children.length > 3) dom.toastContainer.firstElementChild.remove();
    setTimeout(() => {
      el.style.animation = 'toastFade 0.3s ease-in forwards';
      setTimeout(() => el.remove(), 300);
    }, 4000);
  }

  function generateV2VAlerts() {
    if (!state.driverVehicle || state.vehicles.length < 2) return;
    const me = state.driverVehicle;
    const nearby = state.vehicles.filter(v => String(v.id) !== String(me.id) && dist(me, v) < COMM_RADIUS_M);
    
    let added = 0;
    for (const neighbor of nearby) {
      if (added >= 1) break;
      if (neighbor.congestion === 'High' && Math.random() < 0.2) {
        showToast(`⚠ Heavy traffic on ${truncate(neighbor.lane, 12)}`, 'danger');
        added++;
      } else if (neighbor.congestion === 'Medium' && Math.random() < 0.1) {
        showToast(`Moderate traffic on ${truncate(neighbor.lane, 12)}`, 'warn');
        added++;
      }
    }
  }

  // ── Renders ──
  // Helper: only set textContent if the value changed (avoids layout thrash)
  function setText(el, val) {
    if (el && el.textContent !== String(val)) el.textContent = val;
  }

  function renderUI() {
    setText(dom.vehicleIdBadge, state.driverId || '\u2014');

    // ── Primary nav instruction ──
    if (state.instructions.length > 0) {
      const p = state.instructions[0];
      const key = p.action + p.road + p.distance_m;
      if (key !== (state._lastPrimary || '')) {
        state._lastPrimary = key;
        setText(dom.navIcon,   getIconForAction(p.action));
        setText(dom.navAction, p.action);
        setText(dom.navRoad,   p.road);
        setText(dom.metricDist, p.distance_m + ' m');
        setText(dom.metricEta,  p.eta_seconds + ' s');
        // Briefly highlight primary card so user notices the change
        if (!reducedMotion()) dom.navAction.animate([{opacity: .55}, {opacity: 1}], {duration: 250});
      }
    } else {
      if (state._lastPrimary !== '') {
        state._lastPrimary = '';
        setText(dom.navAction, 'Waiting for Path');
        setText(dom.navRoad,   '...');
      }
    }

    // ── Speed / congestion gauge ──
    if (state.driverVehicle) {
      const cong = state.driverVehicle.congestion || 'Low';
      if (dom.congestionLevel.textContent !== cong) {
        dom.congestionLevel.textContent = cong;
        dom.congestionLevel.className = 'fw-bold ' +
          (cong === 'High' ? 'text-danger' : cong === 'Medium' ? 'text-warning' : 'text-success');
        dom.congestionFill.style.width = (cong === 'High' ? 90 : cong === 'Medium' ? 55 : 25) + '%';
        dom.congestionFill.className   = 'congestion-fill ' + cong.toLowerCase();
      }
      setText(dom.laneInfo, 'Lane: ' + truncate(state.driverVehicle.lane, 20));
    }

    // ── Steps list ──
    // Build a cheap string key to detect if instructions changed
    const upcoming = state.instructions.slice(1, MAX_STEPS_SHOWN + 1);
    const instrKey = upcoming.map(i => i.action + i.road + i.distance_m).join('|');
    if (instrKey !== state._lastInstructionKey) {
      state._lastInstructionKey = instrKey;
      dom.stepsList.innerHTML = '';
      upcoming.forEach((inst, idx) => {
        const card = document.createElement('div');
        card.className = 'step-card';
        card.style.animationDelay = (idx * 40) + 'ms';
        card.innerHTML =
          `<span>${getIconForAction(inst.action)} ${inst.action} onto ${inst.road}</span>` +
          `<span style="color:var(--success)">${inst.distance_m}m</span>`;
        dom.stepsList.appendChild(card);
      });
    }
  }

  function renderMap(now = performance.now()) {
    const started = performance.now();
    const canvas = dom.navMapCanvas;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');

    // ── Resize only when needed (avoid thrash every rAF frame) ──
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr  = Math.min(window.devicePixelRatio || 1, 1.5);
    const cw   = Math.round(rect.width  * dpr);
    const ch   = Math.round(rect.height * dpr);
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width  = cw;
      canvas.height = ch;
      canvas.style.width  = rect.width  + 'px';
      canvas.style.height = rect.height + 'px';
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = rect.width, h = rect.height;

    ctx.clearRect(0, 0, w, h);
    if (!state.metaLoaded || !state.networkLoaded) return;

    const driverId = state.driverId ? String(state.driverId) : null;
    const driverSmooth = driverId ? motion.get(driverId, now) : null;
    const netW = Math.max(1, state.xMax - state.xMin), netH = Math.max(1, state.yMax - state.yMin);
    const baseScale = Math.min(w / netW, h / netH);
    const manual = state.manualCenter || {x: (state.xMin + state.xMax) / 2, y: (state.yMin + state.yMax) / 2};
    const target = state.autoCenter && driverSmooth ? driverSmooth : {
      x: manual.x - state.mapOffsetX / (baseScale * state.mapZoom),
      y: manual.y + state.mapOffsetY / (baseScale * state.mapZoom),
    };
    const view = mapCamera.update({x: target.x, y: target.y, scale: baseScale * state.mapZoom}, now, state.mapDragging);
    const scale = view.scale, zoom = scale / baseScale;
    state.baseScale = baseScale;
    const sx = x => w / 2 + (x - view.x) * scale;
    const sy = y => h / 2 - (y - view.y) * scale;
    const speed = state.driverId === 'ACO Agent' ? state.driverVehicle?.speed : driverSmooth?.speed;
    setText(dom.speedValue, speed === undefined ? '—' : Math.round(speed * 3.6));

    // ── Grid ──
    ctx.strokeStyle = 'rgba(56,189,248,0.05)';
    ctx.lineWidth = 1;
    const gridSize = 100 * scale;
    const offX = sx(0) % gridSize;
    const offY = sy(0) % gridSize;
    ctx.beginPath();
    for (let x = offX; x < w; x += gridSize) { ctx.moveTo(x, 0); ctx.lineTo(x, h); }
    for (let y = offY; y < h; y += gridSize) { ctx.moveTo(0, y); ctx.lineTo(w, y); }
    ctx.stroke();

    // Reuse the rasterized network while the camera moves within its overscan margin.
    roadLayer?.draw(ctx, {...view, w, h, dpr}, 'rgba(71, 85, 105, 0.55)', Math.max(2, Math.min(6, 2 * zoom)));
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    // ── ACO Planned route ──
    if (state.plannedRouteShapes.length > 0) {
      ctx.lineWidth = Math.max(4, 5 * zoom);
      ctx.strokeStyle = 'rgba(52, 211, 153, 0.9)';
      for (const seg of state.plannedRouteShapes) {
        if (seg.shape.length < 2) continue;
        ctx.beginPath();
        ctx.moveTo(sx(seg.shape[0][0]), sy(seg.shape[0][1]));
        for (let i = 1; i < seg.shape.length; i++) ctx.lineTo(sx(seg.shape[i][0]), sy(seg.shape[i][1]));
        ctx.stroke();
      }
    }

    // ── Driver true route ──
    if (state.driverRouteShapes && state.driverRouteShapes.length > 0) {
      ctx.lineWidth = Math.max(3, 4 * zoom);
      ctx.strokeStyle = 'rgba(56, 189, 248, 0.6)';
      for (const seg of state.driverRouteShapes) {
        if (seg.shape.length < 2) continue;
        ctx.beginPath();
        ctx.moveTo(sx(seg.shape[0][0]), sy(seg.shape[0][1]));
        for (let i = 1; i < seg.shape.length; i++) ctx.lineTo(sx(seg.shape[i][0]), sy(seg.shape[i][1]));
        ctx.stroke();
      }
    }

    // ── Vehicles (interpolated positions) ──
    const dotR = Math.max(2, 2.5 * zoom);
    const traffic = [new Path2D(), new Path2D(), new Path2D()];
    motion.forEachVisible(now, {...view, w, h}, (v, id) => {
      if (id === driverId) return;
      const vx = sx(v.x), vy = sy(v.y);
      if (vx < -10 || vx > w + 10 || vy < -10 || vy > h + 10) return;
      const path = traffic[v.congestion === 'High' ? 2 : v.congestion === 'Medium' ? 1 : 0];
      path.moveTo(vx + dotR, vy); path.arc(vx, vy, dotR, 0, Math.PI * 2);
    });
    ['#64748b', '#fbbf24', '#f87171'].forEach((color, index) => {
      ctx.fillStyle = color; ctx.fill(traffic[index]);
    });

    // ── Driver vehicle (interpolated + pulsing ring) ──
    if (driverSmooth) {
      const dx = sx(driverSmooth.x), dy = sy(driverSmooth.y);
      const pulse = reducedMotion() ? 12 : 12 + 2 * Math.sin(now / 600);

      ctx.beginPath();
      ctx.arc(dx, dy, pulse, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(56, 189, 248, 0.15)';
      ctx.fill();

      ctx.beginPath();
      ctx.arc(dx, dy, 7, 0, Math.PI * 2);
      ctx.fillStyle = '#38bdf8';
      ctx.fill();
    }

    // ── ACO Ghost Car (Smart Vehicle) ──
    if (state.acoCar.active) {
      const ax = sx(state.acoCar.x), ay = sy(state.acoCar.y);
      const pulse = reducedMotion() ? 14 : 14 + 2 * Math.sin(now / 600);

      ctx.beginPath();
      ctx.arc(ax, ay, pulse, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(16, 185, 129, 0.4)'; // glowing emerald
      ctx.fill();

      ctx.beginPath();
      ctx.arc(ax, ay, 6, 0, Math.PI * 2);
      ctx.fillStyle = '#10b981';
      ctx.fill();
      
      ctx.fillStyle = '#ffffff';
      ctx.font = 'bold 11px sans-serif';
      ctx.fillText('ACO', ax + 12, ay + 4);
    }

    setText(dom.mapInfoOverlay, `${state.vehicles.length} vehicles | Zoom: ${zoom.toFixed(1)}x`);
    frames.record(canvas, now, performance.now() - started);
  }

  // ── Start/Events ──
  let polling = false;
  async function postCommand(path, body) {
    const response = await fetch(API_BASE + path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const { request_id } = await response.json();
    for (let attempt = 0; attempt < 50; attempt++) {
      const record = await apiGet('/api/requests/' + request_id);
      if (record.status !== 'pending') {
        if (record.status === 'failed') throw new Error(record.result?.error || 'Command failed');
        return record.result;
      }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    return { status: 'pending', request_id };
  }

  async function fetchV2X() {
    const data = await apiGet('/api/v2x');
    state.v2xEnabled = data.enabled;
    dom.v2vStatusBadge.textContent = data.enabled ? 'Simulated' : 'Off';
    let trafficCount = 0, lastTraffic = null, lastRejected = null;
    for (const event of data.events || []) {
      if (event.id <= state.lastV2XEvent) continue;
      state.lastV2XEvent = event.id;
      if (event.outcome === 'delivered' && event.type === 'TrafficEventMessage') {
        trafficCount++;
        lastTraffic = event.message.edge_id;
      } else if (event.outcome === 'rejected' && event.type === 'RouteRecommendationMessage') {
        lastRejected = event.reason;
      }
    }
    if (trafficCount) showToast(`${trafficCount} congestion message${trafficCount === 1 ? '' : 's'} received · Road ${lastTraffic}`, 'warn');
    if (lastRejected) showToast(`Route message rejected: ${lastRejected}`, 'warn');
  }

  async function poll() {
    if (polling || document.hidden) return;
    polling = true;
    try {
      if (!state.metaLoaded) { const ok = await fetchMeta(); if (!ok) return; }
      if (!state.networkLoaded) await fetchNetworkGeometry();
      if (state.edgesList.length === 0) await fetchEdgesList();
      await fetchVehicles();
      await fetchDriverAdvice();
      if (state.mode === 'live') await fetchV2X();
      else generateV2VAlerts();
      renderUI();
    } catch (error) { console.warn(error.message); }
    finally { polling = false; }
  }

  // Playback clock runs inside rAF so time advances at true 60fps
  function mapAnimLoop(nowMs) {
    if (state.isPlaying && state.metaLoaded && state.mode === 'replay' && !document.hidden) {
      const dt = state.lastFrameMs > 0 ? Math.min(.1, (nowMs - state.lastFrameMs) / 1000) : 0;
      state.currentTime += dt * state.speedMult;
      
      // Keep replay movement continuous across vertices and road boundaries.
      if (state.acoCar.active && state.plannedRouteShapes.length > 0) {
        advanceGhost(state.acoCar, state.plannedRouteShapes, dt * state.speedMult);
        if (state.driverId === 'ACO Agent') state.driverVehicle = {
          speed: state.acoCar.speed, congestion: state.acoCar.congestion, lane: state.acoCar.lane,
        };
      }

      if (state.currentTime > state.maxTime) {
        state.currentTime = state.minTime;
        state.isPlaying = false;
        dom.playBtn.textContent = '▶ Play';
      }
      dom.timeDisplay.textContent = `T = ${state.currentTime.toFixed(1)}`;
      dom.timeSlider.value = state.currentTime;
    }
    state.lastFrameMs = state.isPlaying ? nowMs : 0;
    if (frameGate.shouldRender(nowMs, motion.isAnimating(nowMs) || !mapCamera.settled || state.mapDragging ||
        (state.isPlaying && state.mode === 'replay'), document.hidden)) renderMap(nowMs);
    requestAnimationFrame(mapAnimLoop);
  }

  function init() {
    cacheDom();
    for (const event of ['pointerdown', 'pointermove', 'wheel', 'click', 'change', 'resize']) {
      window.addEventListener(event, input => { if (event !== 'pointermove' || input.buttons) frameGate.invalidate(); }, {passive: true});
    }
    document.addEventListener('visibilitychange', () => {
      state.lastFrameMs = 0;
      if (!document.hidden) { frameGate.invalidate(); poll(); }
    });

    if (dom.playBtn) dom.playBtn.addEventListener('click', async () => {
      if (state.mode === 'live') {
        try {
          await postCommand('/api/simulation/control', { action: state.isPlaying ? 'pause' : 'resume' });
          await poll();
        } catch (error) { showToast(error.message, 'danger'); }
      } else {
        state.isPlaying = !state.isPlaying;
        state.lastFrameMs = 0;
        dom.playBtn.textContent = state.isPlaying ? '⏸ Pause' : '▶ Play';
      }
    });

    if (dom.timeSlider) dom.timeSlider.addEventListener('input', e => {
      state.currentTime = parseFloat(e.target.value);
      motion.clear();
    });
    if (dom.speedSelect) dom.speedSelect.addEventListener('change', async e => {
      state.speedMult = parseFloat(e.target.value);
      if (state.mode === 'live') {
        try { await postCommand('/api/simulation/control', { action: 'speed', speed: state.speedMult }); }
        catch (error) { showToast(error.message, 'danger'); }
      }
    });

    dom.vehicleSelect.addEventListener('change', async e => {
      state.driverId = e.target.value || null;
      state.driverVehicle = state.vehicles.find(v => String(v.id) === state.driverId) || null;
      await fetchDriverAdvice();
      renderUI();
    });
    dom.rerouteVehicleBtn.addEventListener('click', async () => {
      if (!state.driverId) return;
      dom.rerouteVehicleBtn.disabled = true;
      try {
        const result = await postCommand(`/api/vehicles/${encodeURIComponent(state.driverId)}/reroute`);
        showToast(`Reroute ${result.status}${result.reason ? ': ' + result.reason : ''}`, 'info');
        await fetchDriverAdvice();
      } catch (error) { showToast(error.message, 'danger'); }
      finally { dom.rerouteVehicleBtn.disabled = !state.driverVehicle; }
    });

    if (dom.planRouteBtn) dom.planRouteBtn.addEventListener('click', planRoute);
    if (dom.randomTripBtn) dom.randomTripBtn.addEventListener('click', randomTrip);
    function manualMap() {
      if (state.autoCenter && mapCamera.current) {
        state.manualCenter = {x: mapCamera.current.x, y: mapCamera.current.y};
        state.mapOffsetX = 0; state.mapOffsetY = 0;
      }
      state.autoCenter = false;
    }
    function zoomMap(factor) {
      manualMap();
      if (mapCamera.current && state.baseScale) {
        // Keep the same world position under the viewport center when zooming.
        state.manualCenter = {x: mapCamera.current.x, y: mapCamera.current.y};
        state.mapOffsetX = 0; state.mapOffsetY = 0;
      }
      state.mapZoom = Math.max(.3, Math.min(30, state.mapZoom * factor));
    }
    if (dom.mapZoomIn) dom.mapZoomIn.addEventListener('click', () => zoomMap(1.3));
    if (dom.mapZoomOut) dom.mapZoomOut.addEventListener('click', () => zoomMap(.75));
    if (dom.mapCenter) dom.mapCenter.addEventListener('click', () => { state.autoCenter=true; state.mapZoom=3.0; state.mapOffsetX=0; state.mapOffsetY=0; });

    const cvs = dom.navMapCanvas;
    if (cvs) {
      cvs.addEventListener('wheel', e => { e.preventDefault(); zoomMap(e.deltaY > 0 ? .85 : 1.18); }, {passive:false});
      cvs.addEventListener('pointerdown', e => {
        manualMap();
        state.mapDragging=true; state.mapDragStartX=e.clientX; state.mapDragStartY=e.clientY;
        state.mapDragOffsetStartX=state.mapOffsetX; state.mapDragOffsetStartY=state.mapOffsetY;
        cvs.setPointerCapture(e.pointerId);
      });
      cvs.addEventListener('pointermove', e => {
        if (!state.mapDragging) return;
        state.mapOffsetX=state.mapDragOffsetStartX+(e.clientX-state.mapDragStartX);
        state.mapOffsetY=state.mapDragOffsetStartY+(e.clientY-state.mapDragStartY);
      });
      cvs.addEventListener('pointerup', () => { state.mapDragging=false; });
      cvs.addEventListener('pointercancel', () => { state.mapDragging=false; });
    }

    // Canvas sizing is checked once per animation frame; no extra resize draw is needed.
    
    requestAnimationFrame(mapAnimLoop);
    poll();
    setInterval(poll, POLL_INTERVAL_MS);
  }

  document.addEventListener('DOMContentLoaded', init);
})();
