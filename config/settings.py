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
    # Each flag below enables one planned change; all off reproduces the original ACO.
    # Ant guidance: 'dijkstra' (exact reverse-Dijkstra distances) or 'heuristic'
    # (pheromone plus straight-line distance; reachability is still pruned).
    guidance: str = 'dijkstra'
    detour_scale: float = 10.0   # heuristic guidance: seconds of detour that halve a turn's desirability
    # Attractive pheromone memory: one 'global' map, one per 'destination', or per destination 'zone'.
    pheromone_scope: str = 'global'
    zone_grid: int = 4
    max_pheromone_maps: int = 256
    # Change 1: repulsive crowding pheromone deposited on the roads each routed car will use.
    crowding: bool = False
    crowding_weight: float = 1.0
    crowding_cost: float = 1.0
    crowding_evaporation: float = 0.05
    # Change 2: evaporation between evaporation_min (steady roads) and evaporation_max (volatile roads).
    adaptive_evaporation: bool = False
    evaporation_min: float = 0.02
    evaporation_max: float = 0.3
    volatility_scale: float = 0.1
    # Change 4: time-slotted forecast of where routed cars will be within forecast_horizon seconds.
    forecast: bool = False
    forecast_horizon: float = 300.0
    forecast_slot: float = 30.0
    forecast_cost: float = 1.0
    # Change 3 (ACO side): add the expected red-light wait of each turn to route cost.
    signal_wait: bool = False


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
class PSOConfig:
    """Live signal timing. Disabled keeps SUMO's own fixed programs."""
    enabled: bool = False
    interval: float = 30.0
    particles: int = 20
    iterations: int = 30
    inertia: float = 0.6
    cognitive: float = 1.5
    social: float = 1.5
    min_green: float = 10.0
    max_green: float = 60.0
    lost_time: float = 2.0
    saturation_flow: float = 0.5
    residual_weight: float = 1.0
    # Change 3 (PSO side): add arrivals ACO has already routed toward each junction.
    aco_forecast: bool = False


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
    emissions: bool = False
    aco: ACOConfig = field(default_factory=ACOConfig)
    routing: RoutingConfig = field(default_factory=RoutingConfig)
    v2x: V2XConfig = field(default_factory=V2XConfig)
    pso: PSOConfig = field(default_factory=PSOConfig)

    def validate(self):
        for group in (self, self.aco, self.routing, self.v2x, self.pso):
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
        aco, pso = self.aco, self.pso
        if aco.guidance not in ('dijkstra', 'heuristic'):
            raise ValueError('aco.guidance must be dijkstra or heuristic')
        if aco.pheromone_scope not in ('global', 'destination', 'zone'):
            raise ValueError('aco.pheromone_scope must be global, destination or zone')
        if isinstance(aco.zone_grid, bool) or not isinstance(aco.zone_grid, int) or aco.zone_grid < 1 \
                or isinstance(aco.max_pheromone_maps, bool) or not isinstance(aco.max_pheromone_maps, int) \
                or aco.max_pheromone_maps < 1:
            raise ValueError('aco.zone_grid and aco.max_pheromone_maps must be positive integers')
        if any(v < 0 for v in (aco.crowding_weight, aco.crowding_cost, aco.forecast_cost, aco.volatility_scale)):
            raise ValueError('ACO crowding/forecast weights must be nonnegative')
        if not (0 <= aco.crowding_evaporation < 1 and 0 <= aco.evaporation_min <= aco.evaporation_max < 1):
            raise ValueError('Invalid crowding or adaptive evaporation rates')
        if aco.forecast_horizon <= 0 or aco.forecast_slot <= 0 or aco.detour_scale <= 0:
            raise ValueError('Forecast horizon, forecast slot and detour scale must be positive')
        for value in (pso.particles, pso.iterations):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError('PSO particles and iterations must be positive integers')
        if pso.interval <= 0 or pso.saturation_flow <= 0 or not 0 < pso.min_green <= pso.max_green:
            raise ValueError('PSO interval, saturation flow and green bounds must be positive')
        if any(v < 0 for v in (pso.inertia, pso.cognitive, pso.social, pso.lost_time, pso.residual_weight)):
            raise ValueError('PSO coefficients must be nonnegative')
        return self

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, values):
        values = dict(values)
        try:
            for key, kind in (('aco', ACOConfig), ('routing', RoutingConfig), ('v2x', V2XConfig),
                              ('pso', PSOConfig)):
                if key in values:
                    values[key] = kind(**values[key])
            return cls(**values).validate()
        except TypeError as exc:
            raise ValueError(f'Invalid configuration: {exc}') from exc
