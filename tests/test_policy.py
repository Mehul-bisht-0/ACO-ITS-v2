import unittest
from unittest.mock import patch
from config.settings import RoutingConfig
from src.backend.controller.routing_controller import RoutingPolicy
from src.backend.network.traffic_state import estimate_state
from src.backend.optimization.aco_engine import ACOEngine
from tests.test_aco import network


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = RoutingConfig()
        self.network = network({'A': {'B'}, 'B': {'E'}, 'E': set()})
        self.aco = ACOEngine()
        self.aco.set_network(self.network)
        self.states = {edge: estimate_state(road, {'count': 0, 'travel_time': 10}, None, self.config)
                       for edge, road in self.network.roads.items()}
        self.policy = RoutingPolicy(self.config)

    def vehicle(self, vehicle_id, **values):
        return {'id': vehicle_id, 'class': 'passenger', 'constrained': False,
                'edge': 'A', 'route': ['A', 'B', 'E'], 'route_index': 0, **values}

    def test_cooldown_and_eligibility(self):
        vehicles = [self.vehicle('normal'), self.vehicle('bus', **{'class': 'bus'}),
                    self.vehicle('stops', constrained=True), self.vehicle('internal', edge=':junction')]
        result = self.policy.candidates(vehicles, 1, self.network, self.states, self.aco)
        self.assertEqual([item[1]['id'] for item in result], ['normal'])
        self.policy.evaluated('normal', 1, 1)
        self.assertFalse(self.policy.candidates(vehicles, 20, self.network, self.states, self.aco))
        self.assertTrue(self.policy.candidates(vehicles, 31, self.network, self.states, self.aco))

    def test_cost_trigger_prioritization_and_oldest_fairness(self):
        vehicles = [self.vehicle('old'), self.vehicle('urgent', edge='B', route_index=1)]
        self.policy.evaluated('old', 1, 1)
        self.policy.evaluated('urgent', 20, 0.5)
        result = self.policy.candidates(vehicles, 70, self.network, self.states, self.aco)
        self.assertEqual(result[0][1]['id'], 'old')
        self.assertEqual(result[1][2], ['B', 'E'])

    def test_repeated_current_edge_uses_route_index(self):
        vehicle = self.vehicle('loop', route=['A', 'B', 'A', 'B', 'E'], route_index=2)
        result = self.policy.candidates([vehicle], 1, self.network, self.states, self.aco)
        self.assertEqual(result[0][2], ['A', 'B', 'E'])
