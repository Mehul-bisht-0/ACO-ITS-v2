from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

from src.backend.sumo.runtime import sumo_modules


@dataclass(frozen=True)
class Road:
    length: float
    speed: float
    shape: tuple

    @property
    def free_flow_time(self):
        return max(0.01, self.length / max(0.1, self.speed))


@dataclass
class RoadNetwork:
    roads: dict
    adjacency: dict
    bounds: tuple
    lane_to_junction: dict
    vehicle_class: str = 'passenger'

    def validate_route(self, route, origin, destination):
        if not route:
            return 'empty_route'
        if route[0] != origin:
            return 'incorrect_origin'
        if route[-1] != destination:
            return 'incorrect_destination'
        if len(route) != len(set(route)):
            return 'repeated_edge'
        if any(edge not in self.roads for edge in route):
            return 'unknown_or_forbidden_edge'
        for source, target in zip(route, route[1:]):
            if target not in self.adjacency.get(source, ()):
                return f'illegal_connection:{source}->{target}'
        return None


def scenario_paths(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'SUMO scenario not found: {path}')
    root = ET.parse(path).getroot()
    net = root.find('./input/net-file')
    if net is None or not net.get('value'):
        raise ValueError('Scenario must specify an input/net-file')
    network = (path.parent / net.get('value')).resolve()
    if not network.is_file():
        raise FileNotFoundError(f'SUMO network not found: {network}')
    for tag in ('route-files', 'additional-files'):
        element = root.find(f'./input/{tag}')
        if element is not None:
            for filename in element.get('value', '').split(','):
                if filename.strip() and not (path.parent / filename.strip()).is_file():
                    raise FileNotFoundError(f'Scenario input not found: {filename}')
    begin = root.find('./time/begin')
    end = root.find('./time/end')
    begin = float(begin.get('value')) if begin is not None else 0.0
    end = float(end.get('value')) if end is not None else None
    return path, network, begin, end


def _internal_path_allowed(net, connection, vehicle_class):
    """Follow all via lanes, including split internal junction connections."""
    via = connection.getViaLaneID()
    if not via:
        return True
    goal = connection.getToLane().getID()
    pending, visited = [net.getLane(via)], set()
    while pending:
        lane = pending.pop()
        if lane.getID() in visited or not lane.allows(vehicle_class):
            continue
        visited.add(lane.getID())
        if lane.getID() == goal:
            return True
        if not lane.getEdge().getID().startswith(':'):
            continue
        for movement in lane.getOutgoing():
            if (movement.allows(vehicle_class) and movement.getFromLane().allows(vehicle_class)
                    and movement.getToLane().allows(vehicle_class)):
                pending.append(net.getLane(movement.getViaLaneID()) if movement.getViaLaneID()
                               else movement.getToLane())
    return False


def build_network(path, vehicle_class='passenger'):
    _, sumolib = sumo_modules()
    net = sumolib.net.readNet(str(path), withInternal=True)
    edges = {e.getID(): e for e in net.getEdges()
             if not e.getID().startswith(':') and e.getFunction() == ''
             and e.allows(vehicle_class)}
    roads, adjacency, mappings = {}, {}, {}
    for edge_id, edge in edges.items():
        lanes = [lane for lane in edge.getLanes() if lane.allows(vehicle_class)]
        lane = max(lanes, key=lambda value: value.getSpeed())
        roads[edge_id] = Road(lane.getLength(), lane.getSpeed(), tuple(lane.getShape()))
        neighbors = set()
        for outgoing, connections in edge.getAllowedOutgoing(vehicle_class).items():
            if outgoing.getID() not in edges:
                continue
            for connection in connections:
                if not _internal_path_allowed(net, connection, vehicle_class):
                    continue
                neighbors.add(outgoing.getID())
                mappings[connection.getFromLane().getID()] = edge.getToNode().getID()
        adjacency[edge_id] = frozenset(neighbors)
    if not roads:
        raise ValueError(f'Network contains no roads for {vehicle_class}')
    return RoadNetwork(roads, adjacency, tuple(net.getBoundary()), mappings, vehicle_class)
