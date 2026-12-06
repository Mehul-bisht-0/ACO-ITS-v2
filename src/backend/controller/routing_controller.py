from dataclasses import dataclass
import math


@dataclass
class VehicleRoutingState:
    last_evaluated: float = -math.inf
    cost_ratio: float = 1.0


class RoutingPolicy:
    def __init__(self, config):
        self.config = config
        self.history = {}

    def candidates(self, vehicles, now, network, states, aco):
        live = {vehicle['id'] for vehicle in vehicles}
        self.history = {key: value for key, value in self.history.items() if key in live}
        candidates = []
        for vehicle in vehicles:
            if vehicle['class'] != network.vehicle_class or vehicle['constrained']:
                continue
            origin, route = vehicle['edge'], vehicle['route']
            index = vehicle['route_index']
            if origin not in network.roads or not route or origin == route[-1] or index < 0:
                continue
            remaining = route[index:]
            if not remaining or remaining[0] != origin or any(edge not in network.roads for edge in remaining):
                continue
            history = self.history.setdefault(vehicle['id'], VehicleRoutingState())
            age = now - history.last_evaluated
            if age < self.config.vehicle_interval:
                continue
            cost = aco.path_cost(remaining)
            free = sum(network.roads[edge].free_flow_time for edge in remaining)
            ratio = cost / max(free, 0.01)
            urgent = (any(states[edge].congestion >= self.config.congestion_trigger for edge in remaining)
                      or ratio >= history.cost_ratio * (1 + self.config.cost_increase_trigger))
            # Long-overdue vehicles outrank newly urgent ones, preventing starvation.
            priority = (0 if math.isfinite(age) and age >= 2 * self.config.vehicle_interval else 1,
                        0 if urgent else 1, history.last_evaluated, vehicle['id'])
            candidates.append((priority, vehicle, remaining, ratio))
        return sorted(candidates, key=lambda item: item[0])

    def evaluated(self, vehicle_id, now, ratio):
        self.history[vehicle_id] = VehicleRoutingState(now, ratio)
