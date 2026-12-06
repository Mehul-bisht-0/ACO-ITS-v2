"""Planned changes: two pheromones, ACO-PSO coupling and the supporting fixes, each behind a flag."""
from pathlib import Path
import tempfile
import unittest

import numpy as np

from config.settings import ACOConfig, LiveConfig, PSOConfig, RoutingConfig
from src.backend.network.graph_builder import Road, RoadNetwork, Signal
from src.backend.optimization.aco_engine import ACOEngine
from src.backend.optimization.signal_pso import SignalPSO, plan_waits


def diamond():
    """A splits into equal branches B-C and D-F that meet at E; U is unreachable."""
    shape = {'A': ((0, 0), (100, 0)), 'B': ((100, 0), (200, 50)), 'C': ((200, 50), (300, 0)),
             'D': ((100, 0), (200, -50)), 'F': ((200, -50), (300, 0)), 'E': ((300, 0), (400, 0)),
             'U': ((900, 900), (1000, 900))}
    adjacency = {'A': {'B', 'D'}, 'B': {'C'}, 'C': {'E'}, 'D': {'F'}, 'F': {'E'}, 'E': set(), 'U': set()}
    roads = {edge: Road(100, 10, points) for edge, points in shape.items()}
    return RoadNetwork(roads, adjacency, (0, -50, 1000, 900), {})


def engine(**values):
    aco = ACOEngine(ACOConfig(**values), seed=3)
    aco.set_network(diamond())
    return aco


class ConfigTests(unittest.TestCase):
    def test_defaults_keep_original_behaviour_and_new_values_are_checked(self):
        config = LiveConfig().validate()
        self.assertEqual((config.aco.guidance, config.aco.pheromone_scope), ('dijkstra', 'global'))
        self.assertFalse(any((config.aco.crowding, config.aco.adaptive_evaporation, config.aco.forecast,
                              config.aco.signal_wait, config.pso.enabled, config.pso.aco_forecast)))
        for values in ({'aco': {'guidance': 'astar'}}, {'aco': {'pheromone_scope': 'city'}},
                       {'aco': {'zone_grid': 0}}, {'aco': {'crowding_evaporation': 1.0}},
                       {'aco': {'evaporation_min': 0.5, 'evaporation_max': 0.1}},
                       {'pso': {'min_green': 70.0}}, {'pso': {'particles': 0}}, {'pso': {'enabled': 1}}):
            with self.assertRaises(ValueError):
                LiveConfig.from_dict(values)
        self.assertTrue(LiveConfig.from_dict({'pso': {'enabled': True}}).pso.enabled)


class TwoPheromoneTests(unittest.TestCase):
    def test_crowding_builds_with_routed_cars_and_spreads_the_next_car(self):
        aco = engine(crowding=True)
        self.assertIn(aco.search('A', 'E').path, (('A', 'B', 'C', 'E'), ('A', 'D', 'F', 'E')))
        for index in range(15):
            aco.commit(f'car{index}', ['A', 'B', 'C', 'E'])
        self.assertGreater(aco.crowding['B'], 0)
        self.assertNotIn('A', aco.crowding, 'the edge a car is already on is observed, not forecast')
        self.assertGreater(aco.cost('B'), aco.cost('D'))
        self.assertEqual(aco.search('A', 'E').path, ('A', 'D', 'F', 'E'))
        for index in range(15):
            aco.release(f'car{index}')
        self.assertFalse(aco.crowding)

    def test_crowding_evaporates_and_release_removes_only_what_is_left(self):
        aco = engine(crowding=True, crowding_evaporation=0.5)
        aco.commit('car', ['A', 'B', 'C', 'E'])
        aco.commit('other', ['A', 'B', 'C', 'E'])
        before = aco.crowding['B']
        aco.begin_epoch(5.0)
        self.assertAlmostEqual(aco.crowding['B'], before * 0.5)
        aco.release('car')
        self.assertAlmostEqual(aco.crowding['B'], before * 0.25)

    def test_crowding_off_changes_nothing(self):
        aco = engine()
        aco.commit('car', ['A', 'B', 'C', 'E'])
        self.assertFalse(aco.crowding)
        self.assertEqual(aco.cost('B'), aco.cost('D'))


class GuidanceAndMemoryTests(unittest.TestCase):
    def test_heuristic_guidance_paths_and_failures(self):
        aco = engine(guidance='heuristic')
        self.assertIsNone(diamond().validate_route(aco.search('A', 'E').path, 'A', 'E'))
        self.assertEqual(aco.search('A', 'U').failure_reason, 'unreachable_destination')
        self.assertEqual(aco.search('A', 'E', budget=0).failure_reason, 'time_budget')
        aco.edge_costs['B'] = 10000
        self.assertEqual(aco.search('A', 'E').path, ('A', 'D', 'F', 'E'))

    def test_pheromone_per_destination_and_zone(self):
        aco = engine(pheromone_scope='destination', max_pheromone_maps=2)
        aco.search('A', 'E')
        aco.search('A', 'C')
        self.assertEqual(set(aco.maps), {'E', 'C'})
        self.assertEqual(aco.pheromone['B'], 1.0, 'the shared map is not written')
        self.assertTrue(aco.maps['E']['values'])
        aco.search('A', 'F')
        self.assertEqual(set(aco.maps), {'C', 'F'}, 'least recently used map is dropped')
        zones = engine(pheromone_scope='zone', zone_grid=2)
        self.assertEqual(zones.colony('E'), zones.colony('C'))
        self.assertNotEqual(zones.colony('E'), zones.colony('U'))

    def test_scoped_pheromone_evaporates_lazily(self):
        aco = engine(pheromone_scope='destination', evaporation=0.5)
        aco.deposit(['B'], 100.0, key='E')
        self.assertAlmostEqual(aco.tau('B', 'E'), 2.0)
        aco.begin_epoch(1)
        self.assertAlmostEqual(aco.tau('B', 'E'), 1.0)
        self.assertAlmostEqual(aco.tau('D', 'E'), 0.5)

    def test_adaptive_evaporation_is_faster_on_volatile_roads(self):
        aco = engine(adaptive_evaporation=True)
        aco.begin_epoch(0)
        aco.edge_costs['B'] = aco.base_cost('B') * 4
        aco.begin_epoch(5)
        self.assertGreater(aco.evaporation_rate('B'), aco.evaporation_rate('D'))
        self.assertAlmostEqual(aco.evaporation_rate('D'), aco.config.evaporation_min)
        self.assertLess(aco.pheromone['B'], aco.pheromone['D'])

    def test_forecast_marks_future_slots_and_raises_cost_then(self):
        aco = engine(forecast=True, forecast_slot=10.0, forecast_cost=10.0)
        aco.now = 0.0
        for index in range(10):
            aco.commit(f'car{index}', ['A', 'B', 'C', 'E'], now=0.0)
        # A takes 10 s; half of it remains, so B is entered at 5 s, C at 15 s.
        self.assertEqual(aco.forecast[('B', 0)], 10)
        self.assertEqual(aco.forecast[('C', 1)], 10)
        self.assertGreater(aco.cost('C', at=15.0), aco.cost('C', at=100.0))
        self.assertEqual(aco.expected_arrivals('C', 0.0, 20.0), 10)
        self.assertEqual(aco.expected_arrivals('B', 0.0, 20.0), 0, 'only slots after now count')
        self.assertEqual(aco.search('A', 'E').path, ('A', 'D', 'F', 'E'))
        aco.refresh_forecast([{'id': 'v', 'route': ['A', 'D', 'F', 'E'], 'route_index': 0}], 0.0)
        self.assertEqual(set(aco.forecast), {('D', 0), ('F', 1), ('E', 2)})

    def test_dijkstra_baseline_is_exact(self):
        aco = engine(crowding=True)
        aco.edge_costs.update(B=1, C=1, D=50)
        result = aco.shortest_path('A', 'E')
        self.assertEqual(result.path, ('A', 'B', 'C', 'E'))
        self.assertAlmostEqual(result.routing_cost, aco.edge_costs['A'] + 2 + aco.edge_costs['E'])
        self.assertEqual(aco.shortest_path('A', 'U').failure_reason, 'unreachable_destination')


def two_phase_signal():
    """Approach N (lane N_0) and approach W (lane W_0) alternate; 3 s yellow after each."""
    return Signal(((30.0, 'Gr'), (3.0, 'yr'), (30.0, 'rG'), (3.0, 'ry')),
                  ((0, 'N', 'S', 'N_0'), (1, 'W', 'E', 'W_0')))


class SignalTests(unittest.TestCase):
    def test_expected_red_wait(self):
        waits = plan_waits({'j': two_phase_signal()})
        # N is green 30 s of a 66 s cycle: red 36 s, mean wait 36^2 / (2 * 66).
        self.assertAlmostEqual(waits[('N', 'S')], 36 ** 2 / 132)
        longer = plan_waits({'j': two_phase_signal()}, {'j': (50.0, 3.0, 10.0, 3.0)})
        self.assertLess(longer[('N', 'S')], waits[('N', 'S')])
        self.assertGreater(longer[('W', 'E')], waits[('W', 'E')])

    def test_signal_wait_is_part_of_route_cost_only_when_enabled(self):
        for enabled in (False, True):
            aco = engine(signal_wait=enabled)
            aco.signal_wait = {('A', 'B'): 40.0}
            self.assertEqual(aco.path_cost(['A', 'B']) - aco.path_cost(['A', 'D']), 40.0 if enabled else 0.0)
            if enabled:
                self.assertEqual(aco.search('A', 'E').path, ('A', 'D', 'F', 'E'))

    def test_pso_gives_green_to_demand_and_does_not_max_out(self):
        pso = SignalPSO({'j': two_phase_signal(), 'single': Signal(((90.0, 'G'),), ((0, 'X', 'Y', 'X_0'),))},
                        PSOConfig(), seed=1)
        self.assertEqual(pso.ids, ['j'], 'a one-phase light has nothing to optimise')
        light = pso.optimize(queue=[1.0, 1.0], arrival=[0.05, 0.05])['j']
        self.assertLess(max(light[0], light[2]), PSOConfig().max_green, 'light traffic must not max out green')
        self.assertEqual((light[1], light[3]), (3.0, 3.0), 'yellow is never changed')
        busy = pso.optimize(queue=[20.0, 1.0], arrival=[0.3, 0.05])['j']
        self.assertGreater(busy[0], busy[2])
        self.assertTrue(all(PSOConfig().min_green <= busy[i] <= PSOConfig().max_green for i in (0, 2)))
        default = pso.fitness(pso.default[None, :], np.array([20.0, 1.0]), np.array([0.3, 0.05]))
        chosen = pso.fitness(pso.best[None, :], np.array([20.0, 1.0]), np.array([0.3, 0.05]))
        self.assertLessEqual(chosen.sum(), default.sum())
        self.assertEqual(len(pso.history), 2)


class LiveIntegrationTests(unittest.TestCase):
    def config(self, directory, **values):
        from tests.sumo_fixture import make_scenario
        scenario = make_scenario(Path(directory) / 'scenario', traffic_lights=('a', 'c'))
        return LiveConfig.from_dict({'sumocfg': str(scenario), 'output_dir': str(Path(directory) / 'runs'),
                                     'max_time': 300, 'routing': RoutingConfig(evaluation_interval=1,
                                                                               vehicle_interval=5).__dict__,
                                     **values})

    def test_all_changes_live_with_signals(self):
        from src.backend.controller.traci_controller import TraCIController
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory, emissions=True,
                                 aco={'guidance': 'heuristic', 'pheromone_scope': 'zone', 'crowding': True,
                                      'adaptive_evaporation': True, 'forecast': True, 'signal_wait': True},
                                 pso={'enabled': True, 'interval': 10.0, 'aco_forecast': True})
            controller = TraCIController(config)
            result = controller.run()
            self.assertEqual(result['status'], 'completed', result['error'])
            self.assertEqual(result['arrived'], 6)
            self.assertGreater(result['counters']['pso_runs'], 0)
            self.assertGreater(result['counters']['signal_phase_adjustments'], 0)
            self.assertGreater(result['counters']['reroutes'], 0)
            self.assertGreater(result['completed_trip_metrics']['average_co2_g'], 0)
            self.assertTrue(controller.aco.signal_wait)
            self.assertFalse(controller.aco._vehicle_crowding, 'arrived cars release their deposits')

    def test_baseline_modes(self):
        from src.backend.controller.traci_controller import TraCIController
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            dijkstra = TraCIController(config, 'dijkstra').run()
            self.assertEqual(dijkstra['status'], 'completed')
            self.assertGreater(dijkstra['counters']['reroutes'], 0)
            sumo = TraCIController(config, 'sumo').run()
            self.assertEqual(sumo['status'], 'completed')
            self.assertEqual(sumo['counters']['reroutes'], 0)
            with self.assertRaises(ValueError):
                TraCIController(config, 'astar')


if __name__ == '__main__':
    unittest.main()
