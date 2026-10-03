"""
ACO-ITS Configuration Settings
"""

# ACO Hyperparameters
ACO_ALPHA = 1.0        # pheromone importance
ACO_BETA = 2.0         # heuristic (1/travel_time) importance
ACO_EVAPORATION = 0.1  # pheromone evaporation rate per timestep
ACO_Q = 100.0          # pheromone deposit constant
ACO_N_ANTS = 20        # ants per optimization cycle
ACO_INIT_PHEROMONE = 1.0

# PSO Hyperparameters
PSO_SWARM_SIZE = 30
PSO_MAX_ITERATIONS = 100
PSO_W = 0.7            # inertia weight
PSO_C1 = 1.5           # cognitive coefficient
PSO_C2 = 1.5           # social coefficient

# Simulation Settings
SIM_BEGIN_TIME = 0
SIM_END_TIME = 3600
SIM_TIME_STEP = 1

# Server Settings
HOST = "0.0.0.0"
PORT = 8000
DEBUG = True

# Data Paths
DATA_DIR = "data/simulation"
OUTPUT_DIR = "data/output"

# Congestion Thresholds
CONGESTION_HIGH = 5
CONGESTION_MEDIUM = 2

# Speed calculations (m/s)
BASE_SPEED = 13.89  # ~50 km/h
CONGESTION_SPEED_PENALTY = 1.5

# Live settings. Legacy constants above remain for replay/PSO.
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
import math

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class ACOConfig:
    alpha: float = ACO_ALPHA
    beta: float = ACO_BETA
    evaporation: float = ACO_EVAPORATION
    q: float = ACO_Q
    ants: int = ACO_N_ANTS
    iterations: int = 5
    initial_pheromone: float = ACO_INIT_PHEROMONE
    max_expansions: int = 2000
    search_seconds: float = 0.25


@dataclass
class RoutingConfig:
    evaluation_interval: float = 5.0
    vehicle_interval: float = 30.0
    max_searches: int = 10
    evaluation_budget: float = 1.0
    min_improvement: float = 0.05
    congestion_trigger: float = 0.7
    cost_increase_trigger: float = 0.2
    congestion_weight: float = 1.0
    distance_weight: float = 0.0
    smoothing: float = 0.3
    max_time_ratio: float = 20.0
    speed_weight: float = 0.5
    occupancy_weight: float = 0.3
    queue_weight: float = 0.2


@dataclass
class V2XConfig:
    enabled: bool = False
    delay: float = 0.0
    loss: float = 0.0
    lifetime: float = 5.0
    queue_limit: int = 10000


@dataclass
class LiveConfig:
    sumocfg: str = str(PROJECT_ROOT / DATA_DIR / 'simulation.sumocfg')
    output_dir: str = str(PROJECT_ROOT / OUTPUT_DIR)
    binary: str = ''
    gui: bool = False
    step_length: float = 1.0
    seed: int = 42
    max_time: float | None = None
    drain_seconds: float = 3600.0
    connection_retries: int = 10
    fcd: bool = False
    aco: ACOConfig = field(default_factory=ACOConfig)
    routing: RoutingConfig = field(default_factory=RoutingConfig)
    v2x: V2XConfig = field(default_factory=V2XConfig)

    def validate(self):
        for group in (self, self.aco, self.routing, self.v2x):
            for f in fields(group):
                value = getattr(group, f.name)
                if f.type in (int, float) and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    raise ValueError(f'{f.name} must be numeric')
                if f.type is bool and not isinstance(value, bool):
                    raise ValueError(f'{f.name} must be a boolean')
                if f.type is str and not isinstance(value, str):
                    raise ValueError(f'{f.name} must be a string')
                if isinstance(value, (int, float)) and not math.isfinite(value):
                    raise ValueError(f'{f.name} must be finite')
        if self.max_time is not None and (isinstance(self.max_time, bool) or not isinstance(self.max_time, (int, float))):
            raise ValueError('max_time must be numeric or null')
        positive = (self.step_length, self.connection_retries, self.aco.ants,
                    self.aco.iterations, self.aco.max_expansions, self.aco.search_seconds,
                    self.aco.q, self.aco.initial_pheromone, self.routing.evaluation_interval,
                    self.routing.vehicle_interval, self.routing.max_searches,
                    self.routing.evaluation_budget, self.v2x.lifetime, self.v2x.queue_limit)
        if any(v <= 0 for v in positive):
            raise ValueError('Intervals, budgets, counts and pheromone parameters must be positive')
        for value in (self.aco.ants, self.aco.iterations, self.aco.max_expansions,
                      self.routing.max_searches, self.connection_retries, self.v2x.queue_limit, self.seed):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError('Counts and seed must be integers')
        if self.seed < 0:
            raise ValueError('seed must be nonnegative')
        if not 0 <= self.aco.evaporation < 1 or not 0 < self.routing.smoothing <= 1:
            raise ValueError('Invalid evaporation or smoothing')
        for value in (self.routing.min_improvement, self.routing.congestion_trigger, self.v2x.loss):
            if not 0 <= value <= 1:
                raise ValueError('Improvement, congestion threshold and loss must be in [0, 1]')
        nonnegative = (self.aco.alpha, self.aco.beta, self.drain_seconds, self.v2x.delay,
                       self.routing.cost_increase_trigger, self.routing.congestion_weight,
                       self.routing.distance_weight, self.routing.speed_weight,
                       self.routing.occupancy_weight, self.routing.queue_weight)
        if any(v < 0 for v in nonnegative) or self.routing.max_time_ratio < 1:
            raise ValueError('Weights/delay must be nonnegative and max_time_ratio >= 1')
        if not math.isclose(self.routing.speed_weight + self.routing.occupancy_weight
                            + self.routing.queue_weight, 1.0):
            raise ValueError('Congestion component weights must sum to 1')
        if self.max_time is not None and self.max_time <= 0:
            raise ValueError('max_time must be positive')
        return self

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, values):
        values = dict(values)
        try:
            for key, kind in (('aco', ACOConfig), ('routing', RoutingConfig), ('v2x', V2XConfig)):
                if key in values:
                    values[key] = kind(**values[key])
            return cls(**values).validate()
        except TypeError as exc:
            raise ValueError(f'Invalid configuration: {exc}') from exc
