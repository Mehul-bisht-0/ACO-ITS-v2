"""Shared ACO for legal SUMO routes and replay; failed walks never become routes.

Every planned change is behind an ACOConfig flag; with all flags off the engine
behaves as the original (one global attractive pheromone, exact Dijkstra guidance).
"""
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass
import heapq
import math
import random
import time

from config.settings import ACOConfig, BASE_SPEED, CONGESTION_SPEED_PENALTY

PHEROMONE_FLOOR = 0.01
FLOW_PER_LANE = 0.5  # vehicles per second a lane discharges (1800 veh/h), for forecast load


@dataclass(frozen=True)
class RouteSearchResult:
    path: tuple = ()
    estimated_time: float | None = None
    routing_cost: float | None = None
    computation_time: float = 0.0
    failure_reason: str | None = None

    def as_legacy(self):
        return {'path': list(self.path), 'estimated_time': self.estimated_time,
                'routing_cost': self.routing_cost, 'edges_count': len(self.path),
                'computation_time': self.computation_time}


class ACOEngine:
    def __init__(self, config=None, seed=42):
        self.config = config or ACOConfig()
        self.rng = random.Random(seed)
        self.pheromone = defaultdict(lambda: self.config.initial_pheromone)
        self.pheromone_delta = defaultdict(float)
        self.graph = defaultdict(set)
        self.reverse_graph = defaultdict(set)
        self.edge_length = {}
        self.edge_geoms = {}
        self.edge_congestion = defaultdict(int)
        self.edge_times = {}
        self.edge_costs = {}
        self.best_routes = {}
        self._epoch = None
        self.now = 0.0
        # Planned-change state. Empty unless the matching flag is on.
        self.edge_capacity = {}            # jammed storage, vehicles
        self.edge_lanes = {}
        self.bounds = None
        self.maps = OrderedDict()          # destination or zone -> {'created': n, 'values': {edge: (tau, log_ret)}}
        self._epochs = 0
        self._log_retention = defaultdict(float)
        self._rates = {}                   # adaptive per-edge evaporation
        self._volatility = defaultdict(float)
        self._epoch_costs = {}
        self.crowding = defaultdict(float)
        self._vehicle_crowding = {}
        self.forecast = defaultdict(float)  # (edge, slot) -> vehicles expected to enter
        self._vehicle_forecast = {}
        self.track_forecast = self.config.forecast
        self.signal_wait = {}              # (from_edge, to_edge) -> expected red wait, seconds
        self._reachable_cache = OrderedDict()
        self._last_delta = {}

    def set_network(self, network):
        self.graph = {edge: set(neighbors) for edge, neighbors in network.adjacency.items()}
        self.edge_length = {edge: road.length for edge, road in network.roads.items()}
        self.edge_geoms = {edge: (road.shape[0], road.shape[-1])
                           for edge, road in network.roads.items() if road.shape}
        self.edge_times = {edge: road.free_flow_time for edge, road in network.roads.items()}
        self.edge_costs = dict(self.edge_times)
        self.edge_capacity = {edge: road.capacity for edge, road in network.roads.items()}
        self.edge_lanes = {edge: road.lanes for edge, road in network.roads.items()}
        self.bounds = network.bounds
        self.pheromone.clear()
        self.pheromone.update({edge: self.config.initial_pheromone for edge in self.graph})
        self.maps.clear()
        self._reachable_cache.clear()
        self._index_reverse()

    def _index_reverse(self):
        self.reverse_graph = defaultdict(set)
        for source, neighbors in self.graph.items():
            for target in neighbors:
                self.reverse_graph[target].add(source)

    def build_graph_from_routes(self, routes, edge_lengths, edge_geoms):
        """Compatibility for external offline callers; live/replay use set_network."""
        self.edge_length.update(edge_lengths)
        self.edge_geoms.update(edge_geoms)
        for edge in edge_lengths:
            self.graph.setdefault(edge, set())
        for route in routes:
            for source, target in zip(route, route[1:]):
                self.graph[source].add(target)
        self._reachable_cache.clear()
        self._index_reverse()

    def update_congestion(self, vehicles):
        """Historical replay only. Live mode supplies TraCI costs to update_costs."""
        self.edge_times.clear()
        self.edge_costs.clear()
        self.edge_congestion.clear()
        for vehicle in vehicles:
            lane = str(vehicle.get('lane', ''))
            edge = vehicle.get('edge') or lane.rsplit('_', 1)[0]
            self.edge_congestion[edge] += 1

    def update_costs(self, states):
        self.edge_times = {edge: state.travel_time for edge, state in states.items()}
        self.edge_costs = {edge: state.cost for edge, state in states.items()}
        self.edge_congestion = defaultdict(int, {edge: state.count for edge, state in states.items()})

    # ------------------------------------------------------------------ costs
    def _travel_time(self, edge):
        if edge in self.edge_times:
            return self.edge_times[edge]
        speed = max(1.0, BASE_SPEED - self.edge_congestion.get(edge, 0) * CONGESTION_SPEED_PENALTY)
        return self.edge_length.get(edge, 100.0) / speed

    def base_cost(self, edge):
        """Observed traffic cost only (what the Dijkstra baseline minimises)."""
        return self.edge_costs.get(edge, self._travel_time(edge))

    def forecast_load(self, edge, at=None):
        """Routed inflow expected while entering at `at`, as a share of the road's discharge flow."""
        slot = self.config.forecast_slot
        expected = self.forecast.get((edge, int((self.now if at is None else at) // slot)), 0.0)
        return expected / (max(1, self.edge_lanes.get(edge, 1)) * FLOW_PER_LANE * slot)

    def cost(self, edge, at=None):
        value = self.base_cost(edge)
        if self.config.crowding:
            value *= 1 + self.config.crowding_cost * self.crowding.get(edge, 0.0)
        if self.config.forecast:
            value *= 1 + self.config.forecast_cost * self.forecast_load(edge, at)
        return value

    def turn_wait(self, source, target):
        return self.signal_wait.get((source, target), 0.0) if self.config.signal_wait else 0.0

    def path_cost(self, path, start=None):
        """Routing cost of a path; time-aware when forecast pheromone is on.

        The first edge is where the car is now; on average half of it remains.
        """
        clock = self.now if start is None else start
        total, previous = 0.0, None
        for edge in path:
            if previous is not None:
                wait = self.turn_wait(previous, edge)
                total += wait
                clock += wait
            total += self.cost(edge, clock)
            clock += self._travel_time(edge) * (0.5 if previous is None else 1.0)
            previous = edge
        return total

    def path_time(self, path):
        return sum(self._travel_time(edge) for edge in path) + sum(
            self.turn_wait(a, b) for a, b in zip(path, path[1:]))

    def _heuristic(self, edge, goal):
        """Straight-line time from the end of `edge` to the start of `goal`."""
        if edge not in self.edge_geoms or goal not in self.edge_geoms:
            return 0.0
        return math.dist(self.edge_geoms[edge][1], self.edge_geoms[goal][0]) / BASE_SPEED

    # --------------------------------------------------------------- guidance
    def _guidance(self, goal, deadline, cost=None, waits=True):
        cost = cost or self.cost
        turn_wait = self.turn_wait if waits else (lambda source, target: 0.0)
        distances = {goal: 0.0}
        queue = [(0.0, goal)]
        while queue:
            if time.perf_counter() >= deadline:
                return None
            distance, target = heapq.heappop(queue)
            if distance != distances[target]:
                continue
            for source in self.reverse_graph.get(target, ()):
                candidate = distance + cost(target) + turn_wait(source, target)
                if candidate < distances.get(source, math.inf):
                    distances[source] = candidate
                    heapq.heappush(queue, (candidate, source))
        return distances

    def _reachable(self, goal):
        """Edges with any legal path to `goal` (topology only, so cached)."""
        if goal in self._reachable_cache:
            self._reachable_cache.move_to_end(goal)
            return self._reachable_cache[goal]
        seen, pending = {goal}, deque([goal])
        while pending:
            for source in self.reverse_graph.get(pending.popleft(), ()):
                if source not in seen:
                    seen.add(source)
                    pending.append(source)
        seen = frozenset(seen)
        self._reachable_cache[goal] = seen
        while len(self._reachable_cache) > 128:
            self._reachable_cache.popitem(last=False)
        return seen

    # -------------------------------------------------------------- pheromone
    def _zone(self, edge):
        if self.bounds is None:
            points = [point for geom in self.edge_geoms.values() for point in geom]
            self.bounds = (min(p[0] for p in points), min(p[1] for p in points),
                           max(p[0] for p in points), max(p[1] for p in points)) if points else (0, 0, 1, 1)
        x0, y0, x1, y1 = self.bounds
        x, y = self.edge_geoms.get(edge, ((x0, y0), (x0, y0)))[1]
        grid = self.config.zone_grid
        column = min(grid - 1, max(0, int((x - x0) / max(x1 - x0, 1e-9) * grid)))
        row = min(grid - 1, max(0, int((y - y0) / max(y1 - y0, 1e-9) * grid)))
        return row * grid + column

    def colony(self, destination):
        """Key of the pheromone map ants heading to `destination` read and write."""
        scope = self.config.pheromone_scope
        return None if scope == 'global' else destination if scope == 'destination' else self._zone(destination)

    def _map(self, key):
        memory = self.maps.get(key)
        if memory is None:
            memory = self.maps[key] = {'created': self._epochs, 'values': {}}
            while len(self.maps) > self.config.max_pheromone_maps:
                self.maps.popitem(last=False)
        else:
            self.maps.move_to_end(key)
        return memory

    def tau(self, edge, key=None):
        if key is None:
            return self.pheromone[edge]
        memory = self._map(key)
        stored = memory['values'].get(edge)
        if stored is None:
            # Untouched edges evaporate at the base rate since the map was created.
            age = self._epochs - memory['created']
            return max(PHEROMONE_FLOOR, self.config.initial_pheromone * (1 - self.config.evaporation) ** age)
        value, retention = stored
        return max(PHEROMONE_FLOOR, value * math.exp(self._log_retention[edge] - retention))

    def begin_epoch(self, epoch):
        if epoch != self._epoch:
            self.now = float(epoch) if isinstance(epoch, (int, float)) else self.now
            if self.config.adaptive_evaporation:
                self._update_volatility()
            self.evaporate()
            self._last_delta = dict(self.pheromone_delta)
            self.pheromone_delta.clear()
            self._epoch = epoch

    def _update_volatility(self):
        """Smoothed relative cost change per edge since the previous epoch."""
        low, high, scale = self.config.evaporation_min, self.config.evaporation_max, self.config.volatility_scale
        for edge in self.graph:
            current, previous = self.base_cost(edge), self._epoch_costs.get(edge)
            if previous is not None:
                change = abs(current - previous) / max(previous, 0.01)
                self._volatility[edge] = 0.5 * self._volatility[edge] + 0.5 * change
            volatility = self._volatility[edge]
            self._rates[edge] = low + (high - low) * volatility / (volatility + scale) if scale else high
            self._epoch_costs[edge] = current

    def evaporation_rate(self, edge):
        return self._rates.get(edge, self.config.evaporation_min) if self.config.adaptive_evaporation \
            else self.config.evaporation

    def evaporate(self):
        adaptive = self.config.adaptive_evaporation
        for edge in list(self.pheromone):
            rate = self.evaporation_rate(edge) if adaptive else self.config.evaporation
            self.pheromone[edge] = max(PHEROMONE_FLOOR, self.pheromone[edge] * (1 - rate))
        if self.config.pheromone_scope != 'global':
            for edge in self.graph:
                self._log_retention[edge] += math.log(max(1e-12, 1 - self.evaporation_rate(edge)))
        self._epochs += 1
        if self.config.crowding:
            keep = 1 - self.config.crowding_evaporation
            for edge in list(self.crowding):
                self.crowding[edge] *= keep
                if self.crowding[edge] < 1e-4:
                    del self.crowding[edge]

    def deposit(self, path, cost, key=None):
        if cost <= 0 or not math.isfinite(cost):
            return
        amount = self.config.q / cost
        values = None if key is None else self._map(key)['values']
        for edge in path:
            if values is None:
                self.pheromone[edge] += amount
            else:
                values[edge] = (self.tau(edge, key) + amount, self._log_retention[edge])
            self.pheromone_delta[edge] += amount

    # ------------------------------------------- crowding and forecast memory
    def commit(self, vehicle_id, route, now=None):
        """Record that `vehicle_id` will drive `route` (its remaining edges, current edge first)."""
        self.release(vehicle_id)
        ahead = list(route[1:])
        if not ahead:
            return
        if self.config.crowding:
            deposits = tuple((edge, 1.0 / self.edge_capacity.get(edge, 13.3)) for edge in ahead)
            for edge, amount in deposits:
                self.crowding[edge] += amount
            self._vehicle_crowding[vehicle_id] = (self._epochs, deposits)
        if self.track_forecast:
            self._vehicle_forecast[vehicle_id] = self._forecast_route(route, self.now if now is None else now)

    def _forecast_route(self, route, now):
        horizon, slot = now + self.config.forecast_horizon, self.config.forecast_slot
        clock, keys = now + 0.5 * self._travel_time(route[0]), []
        for previous, edge in zip(route, route[1:]):
            clock += self.signal_wait.get((previous, edge), 0.0)
            if clock > horizon:
                break
            key = (edge, int(clock // slot))
            self.forecast[key] += 1.0
            keys.append(key)
            clock += self._travel_time(edge)
        return tuple(keys)

    def release(self, vehicle_id):
        crowd = self._vehicle_crowding.pop(vehicle_id, None)
        if crowd:
            remaining = (1 - self.config.crowding_evaporation) ** (self._epochs - crowd[0])
            for edge, amount in crowd[1]:
                value = self.crowding.get(edge, 0.0) - amount * remaining
                if value > 1e-4:
                    self.crowding[edge] = value
                else:
                    self.crowding.pop(edge, None)
        for key in self._vehicle_forecast.pop(vehicle_id, ()):
            value = self.forecast.get(key, 0.0) - 1.0
            if value > 1e-9:
                self.forecast[key] = value
            else:
                self.forecast.pop(key, None)

    def refresh_forecast(self, vehicles, now):
        """Rebuild the forecast from every known remaining route (cheap: horizon-bounded)."""
        if not self.track_forecast:
            return
        self.forecast.clear()
        self._vehicle_forecast.clear()
        for vehicle in vehicles:
            route, index = vehicle.get('route') or (), vehicle.get('route_index', -1)
            if 0 <= index < len(route) - 1:
                self._vehicle_forecast[vehicle['id']] = self._forecast_route(route[index:], now)

    def expected_arrivals(self, edge, start, end):
        """Vehicles expected to enter `edge` in slots overlapping (start, end]."""
        slot = self.config.forecast_slot
        return sum(self.forecast.get((edge, s), 0.0) for s in range(int(start // slot) + 1, int(end // slot) + 1))

    # ------------------------------------------------------------------ search
    def _ant_walk(self, start_edge, end_edge, max_steps=None, *, guidance=None, deadline=math.inf, key=None):
        if start_edge not in self.graph or end_edge not in self.graph:
            return []
        config = self.config
        exact = isinstance(guidance, dict)
        timed = config.forecast
        here = {}  # straight-line estimate from the end of each expanded edge
        path, visited, attempted = [start_edge], {start_edge}, [set()]
        clocks = [self.now + 0.5 * self._travel_time(start_edge)] if timed else None
        limit = config.max_expansions if max_steps is None else max_steps
        for _ in range(limit):
            if time.perf_counter() >= deadline:
                return []
            current = path[-1]
            if current == end_edge:
                return path
            candidates = sorted(edge for edge in self.graph.get(current, ())
                                if edge not in visited and edge not in attempted[-1]
                                and (guidance is None or edge in guidance))
            if not candidates:
                removed = path.pop()
                visited.remove(removed)
                attempted.pop()
                if timed:
                    clocks.pop()
                if not path:
                    return []
                continue
            # Log scores avoid overflow for large pheromone levels or exponents.
            scores = []
            if not exact and current not in here:
                here[current] = self._heuristic(current, end_edge)
            for edge in candidates:
                wait = self.turn_wait(current, edge)
                step = wait + self.cost(edge, clocks[-1] + wait if timed else None)
                if exact:
                    desirability = -math.log(max(0.01, step + guidance[edge]))
                else:
                    # Detour versus the straight-line estimate: scale-free on large networks.
                    detour = max(0.0, step + self._heuristic(edge, end_edge) - here[current])
                    desirability = -math.log1p(detour / config.detour_scale)
                score = (config.alpha * math.log(max(1e-12, self.tau(edge, key)))
                         + config.beta * desirability)
                if config.crowding:
                    score -= config.crowding_weight * math.log1p(self.crowding.get(edge, 0.0))
                scores.append(score)
            largest = max(scores)
            weights = [math.exp(score - largest) for score in scores]
            selected = self.rng.choices(candidates, weights=weights, k=1)[0]
            attempted[-1].add(selected)
            path.append(selected)
            visited.add(selected)
            attempted.append(set())
            if timed:
                clocks.append(clocks[-1] + self.turn_wait(current, selected) + self._travel_time(selected))
        return []

    def search(self, origin, destination, budget=None):
        started = time.perf_counter()
        deadline = started + (self.config.search_seconds if budget is None
                              else min(budget, self.config.search_seconds))
        def failed(reason):
            return RouteSearchResult(computation_time=time.perf_counter() - started, failure_reason=reason)
        if origin not in self.graph or destination not in self.graph:
            return failed('unknown_edge')
        if origin == destination:
            return RouteSearchResult((origin,), self._travel_time(origin), self.cost(origin),
                                     time.perf_counter() - started)
        if self.config.guidance == 'heuristic':
            guidance = self._reachable(destination)
        else:
            guidance = self._guidance(destination, deadline)
            if guidance is None:
                return failed('time_budget')
        if origin not in guidance:
            return failed('unreachable_destination')
        key = self.colony(destination)
        best, best_cost = (), math.inf
        for _ in range(self.config.iterations):
            iteration_best, iteration_cost = (), math.inf
            for _ in range(self.config.ants):
                if time.perf_counter() >= deadline:
                    break
                path = self._ant_walk(origin, destination, guidance=guidance, deadline=deadline, key=key)
                if path:
                    cost = self.path_cost(path)
                    if cost < iteration_cost:
                        iteration_best, iteration_cost = tuple(path), cost
                    if cost < best_cost:
                        best, best_cost = tuple(path), cost
            if iteration_best:
                self.deposit(iteration_best, iteration_cost, key)
            if time.perf_counter() >= deadline:
                break
        if not best:
            return failed('time_budget' if time.perf_counter() >= deadline else 'ant_budget')
        self.best_routes[(origin, destination)] = list(best)
        return RouteSearchResult(best, self.path_time(best), best_cost, time.perf_counter() - started)

    def shortest_path(self, origin, destination, budget=None):
        """Dijkstra baseline: exact minimum observed-cost path, no ants or pheromone."""
        started = time.perf_counter()
        deadline = started + (self.config.search_seconds if budget is None else budget)
        def failed(reason):
            return RouteSearchResult(computation_time=time.perf_counter() - started, failure_reason=reason)
        if origin not in self.graph or destination not in self.graph:
            return failed('unknown_edge')
        distances = self._guidance(destination, deadline, self.base_cost, waits=False)
        if distances is None:
            return failed('time_budget')
        if origin not in distances:
            return failed('unreachable_destination')
        path = [origin]
        while path[-1] != destination:
            path.append(min((edge for edge in self.graph[path[-1]] if edge in distances),
                            key=lambda edge: (self.base_cost(edge) + distances[edge], edge)))
        cost = sum(self.base_cost(edge) for edge in path)
        return RouteSearchResult(tuple(path), sum(self._travel_time(edge) for edge in path), cost,
                                 time.perf_counter() - started)

    def optimize(self, od_pairs):
        self.begin_epoch(0 if self._epoch is None else self._epoch + 1)
        results = {}
        for origin, destination in od_pairs[:10]:
            result = self.search(origin, destination)
            if result.path:
                results[(origin, destination)] = result.as_legacy()
        return results

    def get_pheromone_snapshot(self, top_n=20):
        scoped = self.config.pheromone_scope != 'global'
        source = self.pheromone_delta if any(self.pheromone_delta.values()) else (
            self._last_delta if scoped else self.pheromone)
        ordered = heapq.nlargest(top_n, source.items(), key=lambda item: item[1])
        maximum = ordered[0][1] if ordered else 1.0
        return [{'edge': edge, 'pheromone': round(value if scoped else self.pheromone[edge], 3),
                 'intensity': round(value / max(maximum, 1e-12), 3)} for edge, value in ordered]

    def copy_memory(self, other):
        """Load another engine's learned state (used by side-effect-free previews)."""
        self.pheromone.update(other.pheromone)
        self.maps = OrderedDict((key, {'created': memory['created'], 'values': dict(memory['values'])})
                                for key, memory in other.maps.items())
        self._epochs, self.now = other._epochs, other.now
        self._log_retention = defaultdict(float, other._log_retention)
        self._rates = dict(other._rates)
        self.crowding = defaultdict(float, other.crowding)
        self.forecast = defaultdict(float, other.forecast)
        self.signal_wait = dict(other.signal_wait)

    def get_crowding_snapshot(self, top_n=20):
        ordered = heapq.nlargest(top_n, self.crowding.items(), key=lambda item: item[1])
        return [{'edge': edge, 'crowding': round(value, 3)} for edge, value in ordered]
