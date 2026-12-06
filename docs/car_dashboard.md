# Car dashboard and original preview

The main page (`/`) is now a driver-focused car cockpit. The original dashboard is preserved at `/preview.html`, with its original JavaScript and stylesheet. These are separate views of one server and one TraCI controller, not separate simulation runs.

## Run and use

```powershell
python run_server.py --v2x
```

Open `http://127.0.0.1:8000/preview.html` and press Play to start the initially paused simulation. Open `http://127.0.0.1:8000/` for the car cockpit. The **Original dashboard** link opens the preview in another tab; simulation controls remain there. Existing historical replay also uses the original preview, with `python run_server.py --replay`.

Select an active passenger vehicle. The cockpit shows:

- Its live speed and current road's measured congestion category.
- Its actual remaining route, next maneuver, and upcoming turns, using existing navigation advice.
- Estimated remaining distance and travel time. The first edge is adjusted by projecting the observed position onto its geometry. This is an approximation, not lane-position navigation or a measured completed-trip time.
- V2X network message totals and recent delivered congestion messages on the selected route. Vehicle recommendations and communication failures are filtered to the selected vehicle. Route messages are reported as received; the map changes only when the vehicle's actual route changes.
- **Check route**, which queues an ACO routing request. Normal validation and improvement thresholds still apply. With V2X enabled, delivery and fresh validation precede application. Failed searches or unusable recommendations leave the existing route in place.

Map controls support follow, full remaining-route overview, zoom, and pointer pan. A selected vehicle remains selected when it leaves the simulation; the UI clears its guidance and asks the user to choose another car. It does not silently switch to another vehicle. No active traffic, paused simulation, disabled V2X, and connection loss have explicit states. On connection loss, speed is cleared and the route is labeled as last observed.

## Presentation features

The cockpit can now run a whole demo on its own, without switching to the original dashboard.

- **Header controls.** Start / Pause, a speed picker (1× to Max) and **Restart**. A thin bar under the header shows progress toward the run's time cap, and the clock reads `mm:ss of mm:ss`.
- **End-of-run screen.** When the run completes, hits its time cap (`--max-time`) or stops, an overlay says why and shows trips completed, average travel and waiting time of finished trips, ACO reroutes, PSO optimisations and V2X deliveries. **Restart simulation** finalises the old run's outputs and starts a fresh, paused run on the same network in the same server process.
- **Map layers** (toggles at the top right): *Congestion* paints roads by measured congestion (yellow, orange, red); *Pheromone* animates the ACO pheromone deposited this epoch as violet trails; *Signals* shows each signalised approach's live light (green, amber, red) from SUMO, with a ring around junctions whose green splits PSO controls.
- **Reroute visualisation.** When ACO changes the followed car's route, the replaced route stays on the map as a dashed line for about 12 seconds and a card shows the estimated cost before and after.
- **Block road ahead.** Closes a road a few edges ahead of the followed car (or the busiest road ahead if none is followed) for 5 minutes. Its lanes are slowed to 1 m/s in SUMO, routing sees it as fully congested at the travel-time cap, a V2X incident message is sent when V2X is on, and the cars heading into it are re-planned at once. **Clear incidents** reopens the roads.
- **Live system metrics.** A strip under the map shows vehicles on the road, average speed, average waiting time, ACO reroutes and searches, PSO activity, each with a sparkline sampled every 5 simulated seconds, plus the latest ACO decisions with their estimated cost reduction.
- **V2X off.** Without `--v2x` the V2X card says so and shows routes applied and route searches instead of dashes.
- **Auto-follow.** When the followed car finishes its trip, the cockpit picks another recently departed car and says so in a toast. Untick *Auto-follow next car* to keep the previous behaviour.

New endpoints: `GET /api/insights` (summary, history, congestion, pheromone, signal states, incidents and recent reroutes, encoded once per published step), `GET /api/signals` (static approach positions), `POST /api/incidents` (`{"edge": optional, "duration": seconds}`), `DELETE /api/incidents`, and the `restart` action on `/api/simulation/control`.

These extras run only in the dashboard: `TraCIController.display` is off by default, so `main.py` batch runs and `run_experiments.py` do not subscribe to signal states or keep history, and incidents never occur there.

## Reused components

The cockpit uses `/api/meta`, `/api/network-geometry`, `/api/vehicles`, `/api/driver-advice/{id}`, `/api/v2x`, `POST /api/vehicles/{id}/reroute`, and `/api/requests/{id}`. DriverModel still generates instructions; the existing controller still owns all TraCI calls. No additional SUMO connection or CSV source was introduced. The original planner, ghost replay, navigation rendering, and simulation controls retain their original scripts.

New frontend files are `assets/css/car.css`, `assets/js/car.js`, and `preview.html`; `index.html` is the new cockpit. Assets use local system fonts and inline SVG icons, without new packages or external requests.

Both views use `assets/js/motion.js` for display smoothing. Vehicle positions, headings, and speed readings interpolate between observed snapshots, rebasing from the displayed state on each new simulator tick. Duplicate ticks do not restart movement; missing vehicles, teleports, seeks, and stale reconnections are handled separately. There is no extrapolation beyond the last observation. Rendering may lag the simulator by approximately one observation interval; controller state, routing decisions, and recorded metrics are unchanged.

The map uses the browser's animation frame cadence, elapsed-time camera easing, and a cached road layer with overscan. Nearby traffic is drawn in batches. Vehicle menus and upcoming-turn lists reuse existing nodes; preview V2X bursts are summarized with at most three simultaneous toasts. Large preview panels retain their styling without repeatedly blurring the moving map. Reduced-motion preferences disable interpolation and decorative transitions. Replay ghost movement carries elapsed time through road vertices instead of dropping it at each boundary.

Run the display-motion regression tests with `node --test tests/frontend_motion.test.cjs` (Node.js 18+; no additional packages). Canvas `data-fps` and `data-render-ms` attributes expose rolling browser diagnostics for development, not traffic evaluation metrics or a guaranteed frame rate.

## Dashboard workload

Both views request `/api/vehicles?compact=true`. This feed includes all active vehicle markers and the fields needed for display, while full routes are fetched only for the selected vehicle through driver advice. The original `/api/vehicles` response still includes complete routes for existing consumers. The compact JSON is encoded once per published simulation state and reused across dashboard requests. Small endpoints copy only their requested fields; driver advice copies only the selected vehicle and reuses static road geometry. Published state remains detached from the TraCI controller.

Dashboard polling runs once per second and stops while its document is hidden. Moving vehicles and camera transitions retain animation-frame smoothing; settled maps repaint at most twice per second, with immediate invalidation for user interaction and new observations. Canvas resolution is capped at 1.5 device pixels per CSS pixel to reduce rendering and cache memory on high-DPI screens. Hidden views skip map drawing. Idle controller wakeups do not rebuild snapshots.

Simulation traffic, ACO parameters, and V2X remain unchanged. Every V2X event is still recorded; log buffers are flushed together at the end of each simulation step and on finalization instead of flushing individually for each message. Commands issued while paused are flushed when their worker batch completes.

A comparison using the same actual live snapshot (4,648 vehicles at simulation time 2,035 seconds) measured 4,800,514 bytes for the complete vehicle feed and 1,107,300 bytes for the compact feed: a 76.9% reduction. In-process API checks averaged 484 ms for the complete feed and 2.58 ms for the cached compact feed over ten requests. These are payload/request measurements on this machine, not a claim about traffic performance or guaranteed browser frame rate. Regression coverage includes 27 Python tests and 14 frontend motion tests.

## Verification

- Root page, original preview, CSS, JS, and live API endpoints return HTTP 200.
- JavaScript syntax check and Git whitespace check pass.
- Existing API tests pass for live controls, replay, and delayed/correlated V2X requests (3 tests).
- Browser checks verified selected vehicle guidance, map controls, V2X counters, and a cockpit route request that applied a better route to vehicle 2830 in the running scenario.
- Desktop and narrow-screen layouts were inspected. The 390-pixel breakpoint uses one column and has no horizontal overflow. No browser errors were reported during the checks.

The cockpit remains a simulation interface. Road IDs are shown because this network interface exposes IDs rather than human-readable street names. Its V2X totals cover the entire network; recent events come from the broker's bounded history and may omit older messages. It does not connect to a physical car, implement radio hardware, or steer a vehicle.
