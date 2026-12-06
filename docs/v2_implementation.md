# ACO-ITS v2 implementation and verification

## Repository inspection and reuse

The original application started through `run_server.py`. FastAPI loaded the large `trajectories_full.csv` using `TrafficEngine`, read lane geometry from `network.net.xml`, and inferred ACO links from inline vehicle routes in `routes.rou.xml`. Recorded vehicle counts supplied synthetic congestion costs. Route-planning endpoints returned instructions and the frontend moved a separate ACO ghost along those shapes. There was no TraCI connection or route actuation. PSO returned advisory timing suggestions using its existing approximate fitness function.

The original `simulation.sumocfg` selected the existing network and demand, a 7,200-second end, and recorded FCD, summary, and trip outputs. The data folder also contains route/trip definitions, CSVs, and previous XML outputs. The converter and benchmark scripts are retained. Existing untracked `.ua/`, `output/`, and `tmp/` material was not changed.

The network has 8,607 ordinary edges and 6,128 passenger-permitted edges. Demand contains 24,000 vehicles departing through 7,199.7 seconds. Live mode reuses these files, the ACO engine, DriverModel turn logic, FastAPI, and the canvas dashboard. Replay and advisory PSO remain supported.

## Closed-loop architecture

`TraCIController` launches a SUMO subprocess, connects through its local TraCI TCP port, subscribes to traffic values, and owns stepping, optimization, and route application. A standalone run calls it directly. `LiveService` owns it on one background thread for the dashboard. HTTP handlers read copies of published snapshots or submit commands; they never touch TraCI.

Each step reads departed/arrived/teleport IDs, vehicle subscription results, and road subscription results. Routes, positions, speed, distance, waiting information, occupancy, counts, halted vehicles, and travel times come from the running simulator. Startup has bounded retries; close sends TraCI's close command and waits a bounded time for the owned process. Failure or interruption finalizes run artifacts.

The SUMO output prefix redirects simulator outputs to a unique run directory. Null-device FCD output prevents another multi-gigabyte recording by default. Baseline uses the same demand, seed, horizon, lane behavior, and signal settings without Python route changes. Compare runs create independent controllers/pheromone state and disable V2X.

## Legal graph and route validation

`sumolib.net.readNet(..., withInternal=True)` supplies road topology. Ordinary permitted roads become vertices, legal outgoing SUMO connections become arcs. Source/target lanes, movement permissions, and the full internal via-lane path must permit passenger vehicles. Internal edges are not submitted as route elements. Geometry and static distance/free-flow values come from permitted lanes. Historical routes no longer determine adjacency in the live controller, replay engine, or benchmark loader.

The initial controller actuates passenger vehicles only. It skips vehicles with mandatory stops or via constraints. Before every application it verifies active membership, class/constraints, fresh current edge and destination, edge existence, legal consecutive movements, and absence of repeated edges. SUMO rejections are also caught and logged; topology validation cannot guarantee strategic lane availability at a vehicle's exact position. Costs include a whole-edge estimate for the current road rather than its exact remaining lane distance.

The current route index, rather than the first occurrence of an edge ID, identifies remaining travel. Intersection positions defer automated rerouting. Vehicles keep their current route on failure, stale delivery, or insufficient predicted improvement.

## ACO search and live costs

The existing road-based pheromone convention is preserved: desirability uses the next road's pheromone raised to alpha and inverse estimated cost-to-go raised to beta. Reverse Dijkstra distances prune unreachable branches and guide stochastic traversal. They do not supply a route labeled as ACO; only complete ant walks do. Guidance computation is included in timing/deadline accounting.

Each ant has a path stack, path-local visited/tabu set, and attempted alternatives for every stack frame. At a dead end it removes the failed frame and tabu entry, then tries a different remaining alternative. It cannot choose the same failed alternative again from that frame. Expansion and wall-clock budgets bound the search. No recursion is used, partial paths return failure, and failed walks deposit no pheromone. A completed iteration's best ant deposits `Q / cost`. Evaporation happens once per controller evaluation epoch, not once per vehicle query.

Raw live edge observations are separate from routing estimates. Empty roads use free-flow time; invalid travel-time readings use free-flow fallback; occupied-road estimates are clamped to free flow through 20 times free flow and smoothed with alpha 0.3. The first planning smoke test observed an instantaneous estimate above 12,000 seconds for a just-departed stopped vehicle, which motivated this bound.

Normalized congestion is `0.5 × speed loss + 0.3 × occupancy fraction + 0.2 × halted fraction`. Default routing cost is `smoothed travel time × (1 + congestion)`. A configurable distance term is available. Occupancy from TraCI is converted from percent to a fraction. Predicted travel time and weighted optimization cost are reported separately; neither is a measured trip result.

Evaluation runs every 5 simulation seconds. Eligible vehicles have a 30-second reconsideration cooldown. Congestion at or above 0.7 and normalized remaining-cost increases of 20% receive priority; sufficiently overdue vehicles outrank newly urgent ones. Each evaluation permits at most 10 searches and one wall-clock second of search work, with each search capped at 250 ms. Searches may complete fewer than all configured ants/iterations. Route changes require a different path and at least 5% lower current predicted cost. Preview searches use a separate optimizer so they cannot alter controller pheromones or random state.

## Simulated V2X

Immutable status, traffic-event, and route-recommendation dataclasses travel through a bounded, seeded broker. Status and congestion events publish at routing epochs. Controller subscribers retain delivered information; authoritative edge costs still come directly from TraCI. Route recommendations must pass through delivery before the vehicle application handler can actuate them.

Delay, loss, lifetime, and queue capacity are configurable. Simulation time schedules delivery, so coarse steps quantize latency. Every recommendation has a correlation ID; multiple requests for one vehicle in one tick remain distinguishable. Requests wait for actual application/rejection or expiry. Recommendations are revalidated against the current vehicle position and destination. Disabled V2X uses direct validation/application, and dropped messages leave routes unchanged.

Sent, delivered, dropped, expired, and rejected events are logged. The dashboard displays delivered traffic alerts and rejected route messages instead of generating random live alerts. This is an application-level simulation inspired by ITS-G5 terminology, without radio range, propagation, channel contention, CAM/DENM encoding, security, or standards compliance.

## Metrics and interpretation

Per-step CSV observations, JSONL routing/error/message events, resolved configuration, topology/SUMO metadata, SUMO trip information, and a final JSON summary are written for each run. Raw origin-edge data is attached to search diagnostics; subscription state keeps raw travel time separate from bounded estimates.

Completed-trip duration, waiting time, route length, and distance/duration speed come from actual SUMO `tripinfo.xml`. Mean observed speed is averaged over vehicle-step samples; mean congestion averages active road congestion by step, counting empty steps as zero. Throughput is the arrived-vehicle count. Departed, arrived, removed, teleported, unfinished, and pending expected vehicles are distinct. Undefined averages are null. Teleported trips are counted and may appear in completed averages; inspect this count before interpretation.

Pending expected traffic is SUMO's current reported count, which may not include all not-yet-loaded future demand. Unfinished counts refer to departed vehicles that neither arrived nor were removed. Truncated, stopped, and failed runs are labeled. Comparative completed-trip populations may differ, so the JSON comparison explicitly cautions against interpreting a short cutoff as a performance result.

The preserved historical charts use modeled costs and hypothetical added traffic; they were not regenerated or presented as live results. Their source report carries a historical-results notice.

## Verification

Tests use a generated fixture with a slower original branch, faster alternate, cyclic branch, prohibited turn, bus-only road, isolated component, bus vehicle, and mandatory-stop vehicle. Integration tests run the real installed SUMO 1.26.0. See `tests/` and the commands in README.

Final validation: **23 tests passed** using Python 3.12.14 and SUMO 1.26.0. Python compilation, `node --check` on the dashboard script, and `git diff --check` also passed. API tests used FastAPI 0.142.2 with HTTPX 0.28.1. Starlette emitted a TestClient HTTPX deprecation notice; it did not affect results.

Validated behaviors:

| Gate | Evidence |
|---|---|
| Start/connect/step/read | Existing-network planning smoke and fixture TraCI tests |
| Manual and ACO application | Legal fixture alternate accepted and read back from SUMO |
| Topology | Prohibited turn, one-way direction, passenger restrictions, internal links, isolated road |
| Ant safety | Forced dead-end backtracking, cycles, unreachable/unknown OD, deadline and expansion exhaustion |
| Live costs | Empty/invalid/large readings, smoothing, alternative selection after cost change |
| Policy | Eligibility, cooldowns, oldest fairness, repeated-road route index, multi-vehicle actuation |
| Validation/errors | Stale origin, missing vehicle, illegal link, simulated SUMO rejection and connection failure |
| Metrics | All six fixture vehicles complete; aggregates reconciled with trip XML; baseline has zero reroutes |
| CSV isolation | Live run succeeds with `pandas.read_csv` patched to raise |
| API/replay | Paused startup, resume/pause, previews, advice, reroute queue, snapshot isolation, owner enforcement, replay/PSO endpoints |
| V2X | Delivery into real SUMO, delay, deterministic loss, queue bounds, expiry, stale-route rejection, request correlation |
| Browser | Real vehicles, speed, turn advice, applied-reroute counts, simulated V2X badge, disabled live seeking |

A 60-second existing-network comparison produced:

| Measurement | Original routes | ACO |
|---|---:|---:|
| Run status | Truncated | Truncated |
| Departed / arrived | 197 / 1 | 196 / 1 |
| Unfinished | 196 | 195 |
| Successful searches / failed searches | 0 / 0 | 41 / 7 |
| Applied reroutes | 0 | 1 |
| SUMO-rejected routes | 0 | 0 |
| Completed-trip average duration | 48 seconds | 48 seconds |

This bounded run verifies integration. One completed trip cannot establish a system-wide improvement. The full 24,000-vehicle/drain experiment has not been run. Recorded `summary.xml`, `tripinfo.xml`, and `trajectories.xml` retained their original sizes and modification timestamps.

## File inventory

Modified existing files:

- `.gitignore`, `README.md`, `requirements.txt`, `run_server.py`.
- `config/settings.py`.
- `src/backend/optimization/aco_engine.py`, `src/backend/core/traffic_engine.py`, `src/backend/api/main.py`.
- `src/frontend/index.html`, `src/frontend/assets/js/app.js`.
- `docs/benchmark.py`, `docs/algorithm_comparison.md`, `aco_its_project_explanation.md`.

New files:

- `main.py`, `requirements-dev.txt`, `config/live.example.json`, this guide.
- `src/backend/sumo/__init__.py`, `runtime.py`.
- `src/backend/network/__init__.py`, `graph_builder.py`, `traffic_state.py`.
- `src/backend/controller/__init__.py`, `traci_controller.py`, `routing_controller.py`, `live_service.py`.
- `src/backend/metrics/__init__.py`, `evaluator.py`.
- `src/backend/v2x/__init__.py`, `messages.py`, `communication.py`.
- `tests/__init__.py`, `sumo_fixture.py`, `test_aco.py`, `test_policy.py`, `test_sumo.py`, `test_controller.py`, `test_api.py`, `test_v2x.py`.
- `tests/fixtures/nodes.nod.xml`, `edges.edg.xml`, `connections.con.xml`, `routes.rou.xml`.

Generated runtime output lives in ignored `data/output/`. Temporary fixture networks and outputs are created outside tracked source. Local web-test dependencies are in ignored `.test-deps/` only.

## Limitations and future work

- Passenger-class actuation only; mandatory-stop/via trips retain their routes. Extend class-specific graphs and constrained routing next.
- Aggregate road travel estimates omit lane-specific queues and turn/signal forecasts. Bounds/smoothing trade responsiveness for stability.
- The large graph can exhaust search budgets. A fixed seed controls random choices, but wall-clock cutoffs can change results across hardware/load. Benchmark throughput before increasing vehicle coverage.
- Signal actuation remains unchanged; PSO is advisory in replay. Future live PSO requires separate signal safety validation and experiments.
- Replay still loads recorded CSVs into memory, and destination reconstruction supports inline/named vehicle routes rather than every SUMO demand format.
- The simulated communication model omits physical ITS-G5 behavior. Add range, RSUs, contention, and standards-specific messages as separate modules if required.
- Run multi-seed, full-duration experiments with matched completion populations before drawing performance conclusions. Consider a native SUMO dynamic-routing baseline in a later experiment.

Exact setup, CLI flags, dashboard commands, and API endpoints are documented in the repository README.

TraCI route application follows [SUMO's vehicle-state API](https://sumo.dlr.de/docs/TraCI/Change_Vehicle_State.html); live road measurements follow [the edge-value API](https://sumo.dlr.de/docs/TraCI/Edge_Value_Retrieval.html). Output prefixes and platform-independent null devices follow [SUMO's command-line documentation](https://eclipse.dev/sumo/docs/Basics/Using_the_Command_Line_Applications.html).
