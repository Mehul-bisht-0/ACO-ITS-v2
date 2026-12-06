# Planned changes: two pheromones and ACO–PSO coupling

This implements the one-pager *ACO-ITS-v2: Planned Changes*. The goal is that congestion never forms: ACO spreads cars over good roads before they fill, and PSO times the lights for the traffic that is about to arrive. Every change sits behind its own flag in `config/settings.py`. With all flags off (the default) the controller behaves as before, so old and new runs can be compared on the same scenario.

`config/aco_pso.example.json` turns everything on. `run_experiments.py` runs the comparison from the one-pager.

## Flags

| Change | Flag(s) | What happens |
|---|---|---|
| 1 Two pheromones | `aco.crowding` | A repulsive *crowding* pheromone is deposited on every road a car is routed onto (`1 / road capacity` per car) and evaporates at `aco.crowding_evaporation` per epoch. Ants are pushed away from it (`aco.crowding_weight`) and route cost is multiplied by `1 + aco.crowding_cost × crowding`. A car's own deposit is removed before it is re-evaluated, so it is never repelled by itself, and it is removed when the car arrives. |
| 3 ACO and PSO work together | `aco.signal_wait`, `pso.aco_forecast` | ACO adds the expected red-light wait of every turn (`red² / (2 × cycle)` from the current signal plan) to route cost. PSO adds the cars that routes are about to bring to each approach (from the forecast below) to its arrival rates, so those roads get more green. |
| 2 Traffic-adaptive evaporation | `aco.adaptive_evaporation` | Each road evaporates between `aco.evaporation_min` (steady) and `aco.evaporation_max` (volatile), by the smoothed relative change of its cost between epochs. |
| 4 Forward-looking pheromone | `aco.forecast` | Every car's remaining route is projected `aco.forecast_horizon` seconds ahead in `aco.forecast_slot`-second slots. Ants price a road by the inflow expected *when they would arrive there*, as a share of the road's discharge capacity. |
| 5 Zone colonies | `aco.pheromone_scope = "zone"` | One attractive pheromone map (one colony) per destination zone on a `zone_grid × zone_grid` grid. PSO runs one small swarm per junction. Border sharing between zones is not implemented. |
| Fix: ant guidance | `aco.guidance = "heuristic"` | Ants use pheromone plus a straight-line hint instead of exact reverse-Dijkstra distances. A turn's desirability is `1 / (1 + detour / aco.detour_scale)`, where detour is how much the turn costs beyond the straight-line progress it makes. Reachability is still pruned (topology only). |
| Fix: pheromone per destination | `aco.pheromone_scope = "destination"` | One map per destination edge, least recently used maps beyond `aco.max_pheromone_maps` are dropped. Maps evaporate lazily, so many maps cost nothing per step. |
| Fix: PSO goal | (live PSO) | A plan is scored by a one-cycle queue model per lane: mean number of waiting cars plus `pso.residual_weight` × cars still queued when green ends. More green for one approach means more red for the others, so the best plan is a split, not 60 s everywhere. |
| Fix: PSO runs live | `pso.enabled` | Every `pso.interval` seconds PSO re-plans the green time of each green phase from live lane queues. When a green phase starts, its duration is set through TraCI. Greens stay within `pso.min_green`–`pso.max_green`; yellow and all-red phases are never changed. SUMO's original plan and the current plan stay in the swarm, so a new plan never scores worse than either. |

Replay mode and the dashboard keep working. The replay PSO is unchanged (it is advisory and has no per-direction data). `GET /api/convergence` now returns the live PSO history when live PSO is on, and `GET /api/pheromones` also returns the most crowded roads.

## Baselines

`python main.py --mode MODE` with:

| Mode | Routing |
|---|---|
| `baseline` | Original routes, no rerouting |
| `dijkstra` | Exact shortest observed-cost path, same policy, cooldowns and 5% improvement rule as ACO |
| `sumo` | SUMO's built-in rerouting device, every `routing.vehicle_interval` seconds |
| `aco` | Live ACO (old or new, depending on flags) |

`--emissions` (or `"emissions": true`) records CO2 per trip; `metrics.json` then reports `average_co2_g` and `total_co2_kg` for completed trips.

## Running the comparison

```powershell
# All eight variants, one after another, 15 simulated minutes each
python run_experiments.py --max-time 900

# Two at a time, on a chosen subset
python run_experiments.py --jobs 2 --max-time 900 --variants no_rerouting pso_only aco_pso
```

Variants: `no_rerouting`, `dijkstra`, `sumo_rerouting`, `aco_original`, `pso_only`, `aco_pso` (all changes), `aco_pso_no_crowding` (change 1 off), `aco_pso_no_coupling` (change 3 off). Each run keeps its usual directory; `experiments-<time>/summary.csv` collects travel time, waiting time, CO2, arrivals, unfinished and teleported trips. `--set` overrides apply to every variant, for example `--set routing.max_searches=40`.

Compare averages only together with arrived and unfinished counts: a capped run can finish different sets of cars.

## Results on synthetic test cities

These come from generated networks in a cloud container, not from the project's scenario. They show the code works and how the pieces behave; the real numbers need runs on the project network.

**10 × 10 signalised grid** (288 roads, 64 traffic lights, 5,000 random trips over 15 minutes, 20-minute cap, seed 42, `run_experiments.py --max-time 1200`):

| Variant | Arrived | Unfinished | Travel time (s) | Waiting time (s) | CO2 (g/trip) |
|---|---|---|---|---|---|
| no_rerouting | 4,813 | 187 | 294.8 | 107.9 | 637.0 |
| dijkstra | 4,757 | 243 | 305.8 | 113.7 | 660.5 |
| sumo_rerouting | 4,360 | 640 | 346.8 | 136.8 | 741.5 |
| aco_original | 4,763 | 237 | 305.2 | 113.7 | 659.2 |
| pso_only | 4,891 | 109 | 265.5 | 65.2 | 621.9 |
| **aco_pso** (all changes) | 4,928 | 72 | 249.3 | 49.2 | 600.8 |
| aco_pso_no_crowding | 4,929 | 71 | 247.9 | 48.4 | 597.8 |
| aco_pso_no_coupling | 4,879 | 121 | 265.8 | 64.2 | 626.0 |

What this shows:

- The full setup cuts waiting time by 54% and travel time by 15% against no rerouting, and finishes more trips.
- Change 3 (coupling) is where most of the gain comes from: turning it off loses about 15 s of waiting per trip. Most of that is the PSO side. PSO with route forecasts but no rerouting at all reached 245.5 s travel and 48.1 s waiting in a separate run, about the same as the full setup.
- Change 1 (crowding) made no measurable difference here. Random trips on a uniform grid rarely share one best road, which is the case crowding is for. In a separate commuter-wave test (3,200 cars from three western entries to three eastern exits) the new ACO with crowding had 356 s travel against 364 s without it and 367 s for the original ACO, but the network was gridlocked and fewer trips finished, so that comparison is weak.
- On this grid every rerouting method, Dijkstra included, is slightly worse than keeping the original routes: transient red-light queues make roads look congested for a few seconds at a time.

**Ant guidance on an irregular 4,370-road network** (175 random origin–destination pairs, fresh pheromone, 0.25 s per search): route cost relative to the true optimum had a median of 1.60 (90th percentile 2.66) with the original exact-Dijkstra guidance and 1.13 (1.34) with the new straight-line guidance at `detour_scale = 10`. The original desirability `1 / (cost + distance-to-go)` barely separates turns when the destination is far away, so ants wander; the detour form does not depend on distance.

## Limitations

- Crowding and forecast only see cars the controller knows the routes of (all cars in SUMO; in reality, cars using the system).
- The queue model in PSO is deterministic and has no random-arrival term, so it prefers shorter cycles than Webster's formula at high load. `pso.residual_weight` and `pso.min_green` control this.
- Expected red wait uses the plan, not the current phase; observed edge travel time already contains some of the same queueing.
- Zone colonies do not exchange pheromone at their borders.
