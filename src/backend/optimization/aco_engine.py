"""Shared ACO for legal SUMO routes and replay; failed walks never become routes."""
from collections import defaultdict
from dataclasses import dataclass
import heapq
import math
import random
import time

from config.settings import ACOConfig, BASE_SPEED, CONGESTION_SPEED_PENALTY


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

    def set_network(self, network):
        self.graph = {edge: set(neighbors) for edge, neighbors in network.adjacency.items()}
        self.edge_length = {edge: road.length for edge, road in network.roads.items()}
        self.edge_geoms = {edge: (road.shape[0], road.shape[-1])
                           for edge, road in network.roads.items() if road.shape}
        self.edge_times = {edge: road.free_flow_time for edge, road in network.roads.items()}
        self.edge_costs = dict(self.edge_times)
        self.pheromone.clear()
        self.pheromone.update({edge: self.config.initial_pheromone for edge in self.graph})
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

    def _travel_time(self, edge):
        if edge in self.edge_times:
            return self.edge_times[edge]
        speed = max(1.0, BASE_SPEED - self.edge_congestion.get(edge, 0) * CONGESTION_SPEED_PENALTY)
        return self.edge_length.get(edge, 100.0) / speed

    def cost(self, edge):
        return self.edge_costs.get(edge, self._travel_time(edge))

    def path_cost(self, path):
        return sum(self.cost(edge) for edge in path)

    def _heuristic(self, edge, goal):
        if edge not in self.edge_geoms or goal not in self.edge_geoms:
            return 0.0
        return math.dist(self.edge_geoms[edge][0], self.edge_geoms[goal][0]) / BASE_SPEED

    def _guidance(self, goal, deadline):
        distances = {goal: 0.0}
        queue = [(0.0, goal)]
        while queue:
            if time.perf_counter() >= deadline:
                return None
            distance, target = heapq.heappop(queue)
            if distance != distances[target]:
                continue
            for source in self.reverse_graph.get(target, ()):
                candidate = distance + self.cost(target)
                if candidate < distances.get(source, math.inf):
                    distances[source] = candidate
                    heapq.heappush(queue, (candidate, source))
        return distances

    def _ant_walk(self, start_edge, end_edge, max_steps=None, *, guidance=None, deadline=math.inf):
        if start_edge not in self.graph or end_edge not in self.graph:
            return []
        path, visited, attempted = [start_edge], {start_edge}, [set()]
        limit = self.config.max_expansions if max_steps is None else max_steps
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
                if not path:
                    return []
                continue
            # Log scores avoid overflow for large pheromone levels or exponents.
            scores = [self.config.alpha * math.log(max(1e-12, self.pheromone[edge]))
                      - self.config.beta * math.log(max(0.01, self.cost(edge)
                        + (guidance[edge] if guidance is not None else self._heuristic(edge, end_edge))))
                      for edge in candidates]
            largest = max(scores)
            weights = [math.exp(score - largest) for score in scores]
            selected = self.rng.choices(candidates, weights=weights, k=1)[0]
            attempted[-1].add(selected)
            path.append(selected)
            visited.add(selected)
            attempted.append(set())
        return []

    def begin_epoch(self, epoch):
        if epoch != self._epoch:
            self.evaporate()
            self.pheromone_delta.clear()
            self._epoch = epoch

    def evaporate(self):
        for edge in list(self.pheromone):
            self.pheromone[edge] = max(0.01, self.pheromone[edge] * (1 - self.config.evaporation))

    def deposit(self, path, cost):
        if cost <= 0 or not math.isfinite(cost):
            return
        for edge in path:
            amount = self.config.q / cost
            self.pheromone[edge] += amount
            self.pheromone_delta[edge] += amount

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
        guidance = self._guidance(destination, deadline)
        if guidance is None:
            return failed('time_budget')
        if origin not in guidance:
            return failed('unreachable_destination')
        best, best_cost = (), math.inf
        for _ in range(self.config.iterations):
            iteration_best, iteration_cost = (), math.inf
            for _ in range(self.config.ants):
                if time.perf_counter() >= deadline:
                    break
                path = self._ant_walk(origin, destination, guidance=guidance, deadline=deadline)
                if path:
                    cost = self.path_cost(path)
                    if cost < iteration_cost:
                        iteration_best, iteration_cost = tuple(path), cost
                    if cost < best_cost:
                        best, best_cost = tuple(path), cost
            if iteration_best:
                self.deposit(iteration_best, iteration_cost)
            if time.perf_counter() >= deadline:
                break
        if not best:
            return failed('time_budget' if time.perf_counter() >= deadline else 'ant_budget')
        self.best_routes[(origin, destination)] = list(best)
        return RouteSearchResult(best, sum(self._travel_time(edge) for edge in best), best_cost,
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
        source = self.pheromone_delta if any(self.pheromone_delta.values()) else self.pheromone
        ordered = sorted(source.items(), key=lambda item: item[1], reverse=True)[:top_n]
        maximum = ordered[0][1] if ordered else 1.0
        return [{'edge': edge, 'pheromone': round(self.pheromone[edge], 3),
                 'intensity': round(value / max(maximum, 1e-12), 3)} for edge, value in ordered]
