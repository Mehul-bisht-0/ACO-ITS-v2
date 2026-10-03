from dataclasses import dataclass


@dataclass(frozen=True)
class VehicleStatusMessage:
    vehicle_id: str
    timestamp: float
    position: tuple
    speed: float
    current_edge: str
    destination: str


@dataclass(frozen=True)
class TrafficEventMessage:
    edge_id: str
    congestion: float
    event_type: str
    timestamp: float


@dataclass(frozen=True)
class RouteRecommendationMessage:
    vehicle_id: str
    timestamp: float
    recommended_route: tuple
    expected_travel_time: float
    recommendation_id: str = ''
