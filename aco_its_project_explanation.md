> Historical document: this describes the original CSV replay implementation. See [the v2 implementation guide](docs/v2_implementation.md) and [README](README.md) for live SUMO/TraCI architecture, setup, and measured validation. Results below are historical, not v2 performance claims.

# ACO-ITS: Complete Project Explanation

## Table of Contents
1. [What Is ACO-ITS?](#what-is-aco-its)
2. [Production Pipeline & Data Loading](#production-pipeline--data-loading)
3. [How Files Are Connected](#how-files-are-connected)
4. [API Endpoints & Why They Are Necessary](#api-endpoints--why-they-are-necessary)
5. [ACO Engine — Step-by-Step](#aco-engine--step-by-step)
6. [PSO Engine — Where & How It Is Used](#pso-engine--where--how-it-is-used)
7. [Why Use ACO When Dijkstra / A* Exist?](#why-use-aco-when-dijkstra--a-exist)
8. [Novelty of This Project](#novelty-of-this-project)
9. [How to Use It](#how-to-use-it)

---

## What Is ACO-ITS?

ACO-ITS is a **real-time traffic optimization and navigation system** that uses two bio-inspired algorithms:

| Algorithm | Purpose |
|-----------|---------|
| **ACO** (Ant Colony Optimization) | Finds low-congestion vehicle routes through the road network |
| **PSO** (Particle Swarm Optimization) | Tunes traffic-signal green-phase durations at junctions |

It runs on top of a real **SUMO** (Simulation of Urban Mobility) traffic simulation with ~8,600 road edges, ~24,000 vehicle routes, and ~10–18 million trajectory records.

---

## Production Pipeline & Data Loading

### Step 1: Server Startup — `run_server.py`

```
run_server.py
  ├── Adds src/backend/core, src/backend/optimization, config/ to sys.path
  └── Launches uvicorn → loads src/backend/api/main.py
```

### Step 2: FastAPI App Initialization — `main.py`

On import, `main.py` creates two global objects:
- `traffic_engine = TrafficEngine()` — the orchestrator
- `driver_model = DriverModel(traffic_engine)` — turn-by-turn instruction generator

### Step 3: Data Loading — `@app.on_event("startup")`

The `load_data()` startup hook loads **three data files** in sequence:

#### File 1: `trajectories_full.csv` (~880 MB) — **CSV**
```python
traffic_engine.load_trajectories(traj_path)
```
- **What it contains**: Every vehicle's position at every simulation timestep
- **Columns**: `timestep_time`, `vehicle_id`, `vehicle_x`, `vehicle_y`, `vehicle_lane`, `vehicle_speed`
- **Separator**: semicolon (`;`)
- **How it's loaded**: `pandas.read_csv()` → stored as a DataFrame indexed by `timestep_time`
- **Purpose**: This is the **live feed** — when the frontend asks "show me vehicles at T=500", this CSV is queried
- **Origin**: Converted from SUMO's XML output using `convert_trajectories.py`

#### File 2: `network.net.xml` — **XML**
```python
traffic_engine.load_network(base_net)
```
- **What it contains**: The road network topology from SUMO
- **Parsed using**: `xml.etree.ElementTree`
- **Extracts**:
  - `edge_lengths` — length in meters for each road edge
  - `edge_geoms` — start/end coordinates for each edge (used for heuristic distance calculations)
  - `edge_shapes` — full polyline shapes (used to draw roads on the canvas)
  - `lane_to_junction` — maps each lane to its parent junction (used by PSO)

#### File 3: `routes.rou.xml` — **XML**
```python
traffic_engine.load_routes(base_routes)
```
- **What it contains**: Pre-defined vehicle routes (sequences of edges each vehicle follows)
- **Parsed using**: `xml.etree.ElementTree`
- **Extracts**:
  - `true_routes` — `vehicle_id → [edge1, edge2, ...]` (used as fallback routes)
  - Feeds all routes into `ACOEngine.build_graph_from_routes()` to build the adjacency graph

### Summary: Which Format Is Used For What

| File | Format | Used For |
|------|--------|----------|
| `trajectories_full.csv` | CSV | Real-time vehicle positions (the "live" simulation data) |
| `network.net.xml` | XML | Road topology: edge lengths, geometries, lane-junction mappings |
| `routes.rou.xml` | XML | Building the ACO graph adjacency + fallback historical routes |

> [!IMPORTANT]
> The CSV is the **runtime data source** (queried every timestep). The two XML files are loaded **once at startup** to build the graph and network metadata.

---

## How Files Are Connected

```mermaid
graph TD
    A[run_server.py] -->|"uvicorn.run()"| B[main.py - FastAPI App]
    B -->|"creates"| C[TrafficEngine]
    B -->|"creates"| D[DriverModel]
    
    C -->|"owns"| E[ACOEngine]
    C -->|"owns"| F[PSOEngine]
    
    G[trajectories_full.csv] -->|"load_trajectories()"| C
    H[network.net.xml] -->|"load_network()"| C
    I[routes.rou.xml] -->|"load_routes() → build_graph_from_routes()"| E
    
    C -->|"edge_lengths, edge_geoms"| E
    C -->|"lane_to_junction"| F
    
    D -->|"uses edge_geoms for turn detection"| C
    D -->|"uses _travel_time() for ETAs"| E
    
    B -->|"serves static files"| J[Frontend: index.html + app.js + style.css]
    J -->|"HTTP API calls"| B
```

### File Dependency Chain

| File | Depends On | Provides To |
|------|-----------|-------------|
| `config/settings.py` | Nothing | Hyperparameters to `main.py` |
| `aco_engine.py` | Nothing (standalone) | ACO optimization to `TrafficEngine` |
| `pso_engine.py` | Nothing (standalone) | PSO optimization to `TrafficEngine` |
| `traffic_engine.py` | `aco_engine.py`, `pso_engine.py` | Data + orchestration to `main.py` |
| `driver_model.py` | `traffic_engine` (passed in constructor) | Turn-by-turn instructions to `main.py` |
| `main.py` | All of the above | REST API to the frontend |
| `index.html` / `app.js` | `main.py` API endpoints | User interface |

---

## API Endpoints & Why They Are Necessary

### Are the APIs necessary?

**Yes.** The architecture is a **client-server split**: the heavy Python computation (loading 880 MB of data, running ACO/PSO) happens on the backend, while the lightweight JavaScript frontend renders the UI. The APIs bridge them.

### Endpoint Reference

| Endpoint | What It Returns | Who Calls It | Why It's Needed |
|----------|----------------|--------------|-----------------|
| `GET /api/meta` | Network bounds (x/y min/max), time range | Frontend on load | Canvas needs to know coordinate space to draw the map |
| `GET /api/vehicles?timestep=T` | All vehicle positions at time T | Frontend on every tick | Powers the vehicle dots on the map + speed/congestion HUD |
| `GET /api/network-geometry` | Full road polyline shapes | Frontend on load | Draws the road network on the canvas |
| `GET /api/edges` | List of all valid edge IDs | Frontend route planner | Populates the origin/destination dropdown selects |
| `GET /api/random-trip` | A random connected origin→destination pair | "Random Trip" button | Lets users quickly test routing without knowing edge IDs |
| `GET /api/route-plan?origin=X&destination=Y&timestep=T` | ACO-optimized route + turn-by-turn instructions | "Start Navigation" button | The core feature — runs 40 ants to find the best route |
| `GET /api/optimize?timestep=T` | Combined ACO + PSO results | Frontend optimization panel | Shows how many routes were optimized, top pheromone edges, PSO signal timings |
| `GET /api/pheromones` | Top edges by pheromone level | Frontend pheromone overlay | Visualizes which roads the ACO is currently favoring |
| `GET /api/convergence` | PSO fitness score history | Frontend convergence chart | Shows the PSO learning curve over time |
| `GET /api/driver-advice/{vehicle_id}?timestep=T` | Turn-by-turn navigation for a specific vehicle | Vehicle click/selection | Personalized navigation for any vehicle in the simulation |

---

## ACO Engine — Step-by-Step

### Location: [aco_engine.py](file:///c:/Users/Mehul%20Bisht/Desktop/ACO-ITS/ACO-for-ITS/src/backend/optimization/aco_engine.py)

### Hyperparameters

| Parameter | Value | Meaning |
|-----------|-------|---------|
| `ALPHA` | 1.0 | Weight of pheromone in path selection |
| `BETA` | 2.0 | Weight of heuristic (1/travel_time) — heuristic matters more |
| `EVAPORATION` | 0.1 | 10% pheromone decay per cycle |
| `Q` | 100.0 | Pheromone deposit constant |
| `N_ANTS` | 20 | Ants per OD pair per cycle |
| `INIT_PHEROMONE` | 1.0 | Starting pheromone on all edges |

### Step-by-Step Execution

**Phase 1 — Graph Construction** (once, at startup)

```
routes.rou.xml → 24,000 routes
For each route: [edge_A, edge_B, edge_C, ...]
  → graph[edge_A].add(edge_B)
  → graph[edge_B].add(edge_C)
Result: Directed adjacency graph of all legal edge transitions
```

**Phase 2 — Per-Timestep Optimization** (`optimize()` method)

```
Step 1: EVAPORATE
  For every edge: pheromone[edge] *= 0.9
  Floor at 0.01 to prevent dead paths

Step 2: For each OD pair (up to 10 pairs):
  Run 20 ants, each doing:
  
  Step 2a: ANT WALK (_ant_walk)
    current = origin_edge
    path = [origin]
    visited = {origin}
    
    Repeat up to 200 steps:
      neighbors = graph[current] minus visited
      if no neighbors → stop (dead end)
      
      For each neighbor n, compute:
        tau = pheromone[n] ^ ALPHA        (pheromone attractiveness)
        eta = (1 / (travel_time(n) + euclidean_heuristic(n, dest))) ^ BETA
        score = tau × eta
      
      Normalize scores → probability distribution
      Pick next edge via weighted random choice
      
      if next == destination → success, stop
    
    Return path
  
  Step 2b: EVALUATE
    cost = sum of travel_time(edge) for each edge in path
    Keep the ant with the lowest cost
  
  Step 2c: DEPOSIT PHEROMONE
    deposit_amount = Q / best_cost = 100 / cost
    For each edge in best_path:
      pheromone[edge] += deposit_amount
```

### How `_travel_time` Works

```python
length = edge_length[edge]                    # meters (from network XML)
congestion = edge_congestion[edge]            # vehicles currently on this edge
speed = max(1.0, 13.89 - congestion * 1.5)    # base 50 km/h, penalized
travel_time = length / speed                  # seconds
```

### How `_heuristic` Works

```python
# Euclidean distance from current edge to goal edge, divided by base speed
# Acts like A*'s admissible heuristic — guides ants toward the destination
distance = sqrt((ux - gx)² + (uy - gy)²)
heuristic = distance / 13.89
```

---

## PSO Engine — Where & How It Is Used

### Location: [pso_engine.py](file:///c:/Users/Mehul%20Bisht/Desktop/ACO-ITS/ACO-for-ITS/src/backend/optimization/pso_engine.py)

### Where PSO Is Called

PSO is called inside `TrafficEngine.run_optimization()` — the **same function** that runs ACO. They run **sequentially** at every optimization tick:

```python
# Inside run_optimization(timestep):
# 1. ACO runs first (route optimization)
aco_result = self.aco.optimize(od_pairs)

# 2. PSO runs second (signal timing optimization)
active_junctions = [junctions with vehicles on them]  # max 20
self.pso.set_junctions(active_junctions)
pso_result = self.pso.optimize(vehicles, self.lane_to_junction)
```

### What PSO Optimizes

ACO optimizes **routes** (which roads to take). PSO optimizes **traffic signals** (how long each junction's green light lasts).

### Hyperparameters

| Parameter | Value | Meaning |
|-----------|-------|---------|
| `N_PARTICLES` | 15 | Number of candidate solutions in the swarm |
| `MAX_ITER` | 10 | Iterations per timestep (kept low for real-time) |
| `W` | 0.5 | Inertia — how much the particle keeps its current direction |
| `C1` | 1.5 | Cognitive pull — attraction toward particle's own best |
| `C2` | 1.5 | Social pull — attraction toward swarm's global best |
| `PHASE_MIN` | 10s | Minimum green phase duration |
| `PHASE_MAX` | 60s | Maximum green phase duration |

### Step-by-Step Execution

```
Step 1: SELECT ACTIVE JUNCTIONS
  From lane_to_junction map, find junctions with vehicles → cap at 20

Step 2: INITIALIZE SWARM (if junction set changed)
  15 particles, each = vector of green-phase durations (one per junction)
  Random values between 10s and 60s

Step 3: UPDATE CONGESTION
  Count vehicles per junction from current vehicle positions

Step 4: ITERATE (10 times)
  For each particle:
    fitness = Σ (congestion[j] × (1 - green_time[j] / 60))
    
    If fitness < particle's personal best → update personal best
    If fitness < swarm's global best → update global best
  
  Update velocities:
    v = 0.5×v + 1.5×r1×(personal_best - position) + 1.5×r2×(global_best - position)
  
  Update positions:
    position = clamp(position + velocity, 10, 60)

Step 5: RETURN RESULT
  For each junction: { green_phase_duration, congestion }
```

### PSO Output Example

```json
{
  "junction_A": { "green_phase_duration": 45.2, "congestion": 8 },
  "junction_B": { "green_phase_duration": 22.7, "congestion": 2 }
}
```

High-congestion junctions get longer green phases; low-congestion ones get shorter ones.

---

## Why Use ACO When Dijkstra / A* Exist?

### The Core Problem with Dijkstra / A*

Dijkstra and A* find the **shortest path for a single vehicle in isolation**. But in a real city with thousands of vehicles:

> If every GPS tells every driver to take the same "optimal" route, that route becomes congested, and nobody benefits. This is called the **Tragedy of the Commons**.

### ACO's Advantage: Multi-Agent Awareness

| Feature | Dijkstra / A* | ACO |
|---------|---------------|-----|
| Considers other vehicles? | ❌ No | ✅ Yes (congestion-weighted) |
| Adapts to changing traffic? | ❌ Static | ✅ Dynamic (pheromone decay + update) |
| Route diversity? | ❌ Everyone gets same path | ✅ Probabilistic → diverse routes |
| Learns over time? | ❌ No memory | ✅ Pheromone memory improves with each cycle |
| Can optimize signals too? | ❌ No | ✅ Combined with PSO |

### Benchmark Results (from this project)

| Metric | ACO | Dijkstra | A* |
|--------|-----|----------|-----|
| Execution time | 313 ms | 17 ms | 12 ms |
| Path cost (single vehicle) | 207.9 s | 105.7 s | 106.4 s |
| Path length (edges) | **47.4** | 53.9 | 52.3 |
| Success rate | 100% | 100% | 100% |

**Key insight**: ACO's individual path cost appears higher (207.9 vs 105.7), but it uses **fewer edges** (47.4 vs 53.9) and distributes traffic across the network. When thousands of vehicles use ACO simultaneously, overall system congestion drops because vehicles aren't all funneled onto the same roads.

### When to Use What

| Scenario | Best Algorithm |
|----------|---------------|
| Single GPS navigation, no traffic data | A* |
| Offline route pre-computation | Dijkstra |
| Networks with negative weights | Bellman-Ford |
| **Real-time multi-vehicle traffic optimization** | **ACO** |

---

## Novelty of This Project

### 1. Dual Bio-Inspired Optimization
Most ITS projects use either ACO *or* PSO. This project uses **both simultaneously**:
- ACO handles the **routing** layer (which roads)
- PSO handles the **signaling** layer (how long green lights last)
- They share the same traffic state, creating a **cooperative optimization loop**

### 2. Real SUMO Simulation Data
Not a toy graph — the system operates on a real urban network with 8,607 edges, 24,000 routes, and millions of trajectory records.

### 3. Real-Time Closed-Loop System
Unlike offline benchmarks, this runs as a **live server** with a dashboard. The optimization adapts at every timestep as traffic conditions change.

### 4. Congestion-Aware Heuristic
The ACO uses a combined heuristic: `travel_time(edge) + euclidean_distance_to_goal`. The travel time itself is dynamically penalized by current congestion, making it an **informed, adaptive A*-like heuristic** embedded inside the ant walk.

### 5. V2V Communication Simulation
The frontend simulates Vehicle-to-Vehicle alerts — vehicles within communication radius share congestion warnings via toast notifications.

### 6. Historical Fallback Routing
If ACO fails to find a path (ant doesn't reach destination), the system falls back to a proven historical route from the SUMO dataset, ensuring 100% reliability.

---

## How to Use It

### Setup
```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Download simulation data (~880 MB)
pip install gdown
python data/simulation/download_data.py

# 3. Start the server
python run_server.py
```

### Using the Dashboard (http://localhost:8000)

1. **Map Canvas** — Shows the full road network + vehicle positions as colored dots
2. **Time Slider** — Scrub through simulation timesteps (playback controls at bottom)
3. **Route Planner** (left panel) — Select origin/destination edges or click "Random Trip", then "Start Navigation"
4. **Speed/Congestion Gauge** (bottom-right) — Shows current vehicle speed and lane congestion
5. **Map Controls** (right) — Zoom in/out, center on vehicle

### Running the Benchmark
```bash
python docs/benchmark.py
# Generates comparison charts in docs/figures/
```
