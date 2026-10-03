"""Raw TraCI observations are preserved separately from bounded routing estimates."""
from dataclasses import dataclass
import math

from config.settings import BASE_SPEED


@dataclass(frozen=True)
class EdgeState:
    count: int
    mean_speed: float
    occupancy: float
    halting: int
    raw_travel_time: float | None
    travel_time: float
    congestion: float
    cost: float
    valid: bool = True


def estimate_state(road, raw, previous, config):
    def finite(value, default=0.0):
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else default
    count = max(0, int(finite(raw.get('count'))))
    speed = max(0.0, finite(raw.get('mean_speed'), road.speed))
    occupancy = max(0.0, min(100.0, finite(raw.get('occupancy'))))
    halting = max(0, min(count, int(finite(raw.get('halting')))))
    travel = raw.get('travel_time')
    valid = isinstance(travel, (int, float)) and math.isfinite(travel) and travel > 0
    raw_time = float(travel) if valid else None
    free = road.free_flow_time
    bounded = max(free, min(free * config.max_time_ratio, raw_time)) if count and valid else free
    estimate = (config.smoothing * bounded + (1 - config.smoothing) * previous.travel_time
                if previous is not None and count else bounded)
    congestion = (config.speed_weight * max(0, 1 - speed / max(road.speed, 0.1))
                  + config.occupancy_weight * occupancy / 100
                  + config.queue_weight * halting / count) if count else 0.0
    cost = estimate * (1 + config.congestion_weight * congestion)
    cost += config.distance_weight * road.length / BASE_SPEED
    return EdgeState(count, speed, occupancy, halting, raw_time, estimate,
                     min(1.0, congestion), cost, bool(valid))
