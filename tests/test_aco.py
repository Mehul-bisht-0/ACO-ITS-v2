import unittest
from config.settings import ACOConfig, LiveConfig, RoutingConfig
from src.backend.network.graph_builder import Road, RoadNetwork
from src.backend.network.traffic_state import estimate_state
from src.backend.optimization.aco_engine import ACOEngine


def network(adjacency):
    return RoadNetwork({edge: Road(100, 10, ((0, 0), (100, 0))) for edge in adjacency},
                       adjacency, (0, 0, 100, 100), {})


class ACOTests(unittest.TestCase):
    def setUp(self):
        self.net = network({'A': {'B', 'D'}, 'B': {'C'}, 'C': {'B'}, 'D': {'E'}, 'E': set()})
        self.aco = ACOEngine(ACOConfig(ants=3, iterations=2))
        self.aco.set_network(self.net)

    def test_forced_dead_end_backtracks(self):
        class ChooseFirst:
            def choices(self, candidates, **kwargs):
                return [candidates[0]]
        self.aco.rng = ChooseFirst()
        self.assertEqual(self.aco._ant_walk('A', 'E'), ['A', 'D', 'E'])

    def test_only_complete_paths_and_failures(self):
        result = self.aco.search('A', 'E')
        self.assertEqual(result.path, ('A', 'D', 'E'))
        self.assertIsNone(self.net.validate_route(result.path, 'A', 'E'))
        self.assertEqual(self.aco.search('B', 'E').failure_reason, 'unreachable_destination')
        self.assertEqual(self.aco.search('missing', 'E').failure_reason, 'unknown_edge')
        self.assertEqual(self.aco.search('E', 'E').path, ('E',))
        self.assertFalse(self.aco._ant_walk('A', 'E', max_steps=1))
        self.assertEqual(self.aco.search('A', 'E', budget=0).failure_reason, 'time_budget')

    def test_no_deposit_on_failure_and_epoch_once(self):
        before = dict(self.aco.pheromone)
        self.assertEqual(self.aco.optimize([('B', 'E')]), {})
        self.assertFalse(self.aco.pheromone_delta)
        self.aco.begin_epoch(10)
        value = self.aco.pheromone['A']
        self.aco.begin_epoch(10)
        self.assertEqual(value, self.aco.pheromone['A'])
        self.assertLess(value, before['A'])

    def test_route_validation(self):
        self.assertEqual(self.net.validate_route([], 'A', 'E'), 'empty_route')
        self.assertEqual(self.net.validate_route(['D', 'E'], 'A', 'E'), 'incorrect_origin')
        self.assertEqual(self.net.validate_route(['A', 'D'], 'A', 'E'), 'incorrect_destination')
        self.assertEqual(self.net.validate_route(['A', 'B', 'A', 'E'], 'A', 'E'), 'repeated_edge')
        self.assertTrue(self.net.validate_route(['A', 'X', 'E'], 'A', 'E'))
        self.assertTrue(self.net.validate_route(['A', 'E'], 'A', 'E'))

    def test_dynamic_cost_changes_choice(self):
        self.aco.set_network(network({'A': {'B', 'D'}, 'B': {'E'}, 'D': {'E'}, 'E': set()}))
        self.aco.edge_costs['B'] = 10000
        self.assertEqual(self.aco.search('A', 'E').path, ('A', 'D', 'E'))


class StateTests(unittest.TestCase):
    def test_empty_invalid_bound_and_smoothing(self):
        road, config = Road(100, 10, ()), RoutingConfig()
        empty = estimate_state(road, {'count': 0, 'travel_time': 999999}, None, config)
        self.assertEqual(empty.travel_time, 10)
        stopped = estimate_state(road, {'count': 2, 'mean_speed': 0, 'halting': 2,
                                      'travel_time': 999999, 'occupancy': 50}, None, config)
        self.assertEqual(stopped.travel_time, 200)
        self.assertGreater(stopped.cost, stopped.travel_time)
        invalid = estimate_state(road, {'count': 2, 'travel_time': float('nan')}, empty, config)
        self.assertIsNone(invalid.raw_travel_time)
        self.assertFalse(invalid.valid)
        smoothed = estimate_state(road, {'count': 2, 'travel_time': 100}, empty, config)
        self.assertAlmostEqual(smoothed.travel_time, 37)

    def test_config_validation(self):
        LiveConfig().validate()
        for values in ({'step_length': 0}, {'routing': {'smoothing': 2}},
                       {'aco': {'ants': 1.5}}, {'v2x': {'loss': 1.1}},
                       {'routing': {'speed_weight': 0.1}}):
            with self.assertRaises(ValueError):
                LiveConfig.from_dict(values)


if __name__ == '__main__':
    unittest.main()
