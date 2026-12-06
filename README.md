# ACO-ITS v2 — Live SUMO + TraCI + ACO

This upgrade extends the existing ACO-ITS project. SUMO runs step by step while Python reads live traffic, searches legal routes with ACO, validates recommendations, and applies qualifying changes through TraCI. The existing dashboard, historical replay, navigation instructions, advisory PSO, and offline benchmarks remain available.

```
SUMO .net.xml → legal road graph → ACO
SUMO ↔ TraCI ↔ Python controller ↔ ACO
                         ↕
             optional simulated V2X broker
```

Live routing does **not** read recorded trajectory CSVs. The V2X broker models application messages, simulation-time delay, loss, and expiry; it does not implement ITS-G5 radio or claim ETSI compliance.

See [the implementation guide](docs/v2_implementation.md) for architecture, algorithms, file inventory, verification results, and limitations.

### Planned changes (two pheromones, ACO–PSO coupling)

Optional, flag-controlled upgrades from the planned-changes one-pager: a repulsive crowding pheromone next to the attractive one, live PSO signal timing with a minimum green, ACO–PSO coupling (PSO greens the roads cars are about to use; ACO counts the expected red-light wait), traffic-adaptive evaporation, a forward-looking forecast pheromone, pheromone per destination or zone, and straight-line ant guidance instead of exact Dijkstra distances. All flags default to off, which reproduces the original behaviour.

```powershell
# Everything on
python main.py --config config/aco_pso.example.json --max-time 900

# Baselines and the one-pager's ablations, with CO2, into one summary.csv
python run_experiments.py --max-time 900
```

See [docs/planned_changes.md](docs/planned_changes.md) for each flag, the formulas, and results on synthetic test networks.

## Setup

1. Install **Python 3.10 or newer** (tested with 3.12), and enable its executable on PATH. On Windows, enable the Python installer's PATH option. Confirm `python --version` and `python -m pip --version`.
2. Install **Eclipse SUMO 1.26.x**, including `sumo`, `sumo-gui`, and `netconvert`. The requirements pin the TraCI/sumolib minor release to match this binary. If using another SUMO version, use its matching Python tools/packages and revalidate.
3. Add SUMO's `bin` directory to PATH. Set `SUMO_HOME` to the installation directory when using its bundled Python tools. Pip-installed `traci`/`sumolib` also work without `SUMO_HOME`.
4. Create a virtual environment and install the requirements:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
sumo --version
python -c "import traci, sumolib; print(traci.__file__); print(sumolib.__file__)"
```

Example SUMO setup for the installation present in this workspace:

```powershell
$env:SUMO_HOME = 'C:\Program Files (x86)\Eclipse\Sumo'
$env:PATH = "$env:SUMO_HOME\bin;$env:PATH"
```

The default scenario uses `data/simulation/simulation.sumocfg`, `network.net.xml`, and `routes.rou.xml`. The network and demand files exist in this working copy but are ignored by Git due to size. On another checkout, supply them or download the original dataset:

```powershell
python -m pip install gdown
python data/simulation/download_data.py
```

Historical replay additionally requires `trajectories_full.csv`. Live mode does not need it, FCD recordings, or previous trip results.

## Run

From the repository root:

```powershell
# Live routing, as fast as the simulator/controller can run
python main.py

# Short smoke check; reports unfinished trips explicitly
python main.py --max-time 120

# Show SUMO's native GUI
python main.py --gui

# Original input routes, with no Python rerouting
python main.py --mode baseline

# Other baselines: exact shortest-time rerouting, SUMO's built-in rerouting
python main.py --mode dijkstra
python main.py --mode sumo

# Sequential original-route baseline and ACO runs
python main.py --mode compare --max-time 120

# Enable simulated message delivery before route application
python main.py --v2x

# Car dashboard and original dashboard preview, live and initially paused
python run_server.py

# Existing dashboard in historical playback mode
python run_server.py --replay
```

Open [the car dashboard](http://127.0.0.1:8000) for a driver-focused cockpit with live speed, the selected passenger vehicle's applied route, upcoming turns, estimated remaining distance/time, and route-relevant delivered V2X messages. **Check route** queues a routing request through the existing controller; the map continues to show the actual vehicle route. The displayed navigation distances are estimates based on road geometry, and message counters cover the whole simulated network. A selected car stays selected when its trip ends; choose another car to continue. This is a simulated cockpit, not an interface to a physical car.

The [original dashboard preview](http://127.0.0.1:8000/preview.html) is preserved separately, including its planner, map, replay, and simulation controls. Both views connect to the same server and simulation. Use its Play/Pause and speed controls to start/manage the run. **Preview Route** draws a proposed path without moving a vehicle; **Request ACO reroute** queues a live routing decision. Historical seeking, ghost animation, and random proximity-demo alerts are restricted to replay. When running with `--replay`, use this original preview for playback.

The server uses one worker and no auto-reload to preserve sole ownership of TraCI. Restart it to begin another simulation after completion or Stop. CLI runs are unpaced; dashboard runs default to 1×. Requested dashboard speed is an upper target, limited by controller computation.

The original demand inserts 24,000 vehicles until 7,200 seconds. Default runs drain until SUMO has no expected traffic or the 10,800-second safety cap is reached. `--max-time` is an absolute simulation-time cap and overrides draining.

## Configuration

Defaults are centralized in `config/settings.py`. The old replay/PSO constants remain. JSON configuration merges with defaults; relative paths in JSON are relative to the JSON file. Relative scenario/output paths supplied by CLI are relative to the repository root.

```powershell
python main.py --config config/live.example.json --max-time 120
python main.py --sumocfg path/to/scenario.sumocfg --seed 42 --output-dir data/output
python main.py --set aco.ants=40 --set routing.vehicle_interval=60
python main.py --v2x --set v2x.delay=1.0 --set v2x.loss=0.1
python run_server.py --v2x --speed 2 --max-time 120
```

Use `python main.py --help` or `python run_server.py --help` for all flags. `--binary` selects an executable explicitly; `--fcd` enables otherwise suppressed FCD output. Never confuse weighted routing cost/predicted ETA with measured trip duration.

## Results

Each run creates a unique directory under `data/output/`:

| Artifact | Content |
|---|---|
| `config.json`, `run_metadata.json` | Resolved parameters, SUMO version, topology size, horizon |
| `tripinfo.xml`, `summary.xml` | Actual SUMO trip and simulation output |
| `traffic_steps.csv` | Live counts, speed, congestion, halting counts, reroute totals |
| `routing_decisions.jsonl` | Searches, timing, predicted costs, raw origin observation, applied/rejected routes |
| `events.jsonl` | Startup, errors, and V2X message outcomes |
| `metrics.json` | Measured aggregates, counters, completion/truncation/failure status |
| `comparison.json` | Baseline/ACO summaries and measured differences, in the ACO run directory |
| `experiments-*/summary.csv` | One row per `run_experiments.py` variant: travel/waiting time, CO2, arrivals |
| `sumo*.log` | Simulator diagnostics |

Completed-trip travel time, waiting time, distance, and trip speed come from SUMO trip output. Unfinished, removed, and teleported vehicles are reported separately. A capped comparison may have different completed populations; inspect completion counts before interpreting averages. No performance gain is assumed.

All simulator output files receive the run-directory prefix, including outputs requested by the scenario. Existing recorded trajectory, summary, and trip files are preserved.

## API

| Endpoint | Behavior |
|---|---|
| `GET /api/meta` | Mode, lifecycle, simulator time, horizon, network bounds |
| `GET /api/vehicles?timestep=T` | Live snapshot; historical time selection only in replay |
| `GET /api/driver-advice/{id}` | Actual remaining route and turn instructions |
| `GET /api/route-plan?origin=A&destination=B` | Read-only route preview |
| `GET /api/network-geometry`, `/api/edges`, `/api/random-trip` | Map and legal OD selection |
| `GET /api/optimize` | Latest live summary; original advisory optimization in replay |
| `GET /api/pheromones`, `/api/convergence` | ACO pheromone and crowding display; PSO convergence (live when `pso.enabled`, otherwise replay) |
| `POST /api/simulation/control` | JSON action: `resume`, `pause`, `stop`, or `speed` with numeric `speed` |
| `POST /api/vehicles/{id}/reroute` | Queued routing request |
| `GET /api/requests/{id}` | Bounded request history; pending/completed/failed and result |
| `GET /api/metrics`, `/api/v2x` | Measured metrics and simulated communication outcomes |

Queued requests return HTTP 202 and a request ID. Delayed V2X reroute requests remain pending until application, rejection, or expiry. Communication progresses with simulation time, so a delayed recommendation cannot be delivered while the simulation is paused. Live-only mutations return HTTP 409 in replay mode.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The integration suite runs the installed SUMO and generates a small deterministic network with `netconvert` in temporary directories. It tests legal connectivity, manual and ACO route changes, dynamic costs, backtracking, deadlines, eligibility/cooldowns, failure cleanup, actual metrics, dashboard APIs, replay, and V2X delivery/loss/expiry. No recorded dataset is needed for these tests.

The existing [historical benchmark](docs/algorithm_comparison.md) and `python docs/benchmark.py` remain available. Their costs are modeled from recorded data, and their preserved figures are not v2 simulation results. The benchmark now builds legal topology from the SUMO network.

## This workspace's interpreter

During implementation, `python` was absent from PATH and the `py` launcher pointed at an inaccessible Windows Store installation. Tests used Codex's bundled Python and web dependencies installed only into ignored `.test-deps/`, without changing the system Python.

Until normal Python setup is repaired, this PowerShell command runs the implementation in this workspace:

```powershell
$pythonExe = "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
$env:PYTHONPATH = "$PWD\.test-deps"
& $pythonExe main.py --max-time 120
& $pythonExe run_server.py
```

The portable setup above remains the recommended installation for another machine.

## License

This project was developed as an academic minor project on bio-inspired computing for Intelligent Transportation Systems.
