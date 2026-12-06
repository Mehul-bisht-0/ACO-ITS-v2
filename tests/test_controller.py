from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from config.settings import LiveConfig, RoutingConfig
from src.backend.controller.traci_controller import TraCIController
from src.backend.metrics.evaluator import compare_runs
from tests.sumo_fixture import make_scenario
from src.backend.optimization.aco_engine import RouteSearchResult


class ControllerTests(unittest.TestCase):
    def config(self, directory):
        scenario = make_scenario(Path(directory) / 'scenario')
        return LiveConfig(sumocfg=str(scenario), output_dir=str(Path(directory) / 'runs'), max_time=300,
                          routing=RoutingConfig(evaluation_interval=1, vehicle_interval=5))

    def test_multi_vehicle_reroutes_and_measured_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            controller = TraCIController(config)
            with patch('pandas.read_csv', side_effect=AssertionError('Live routing read a CSV')):
                result = controller.run()
            self.assertEqual(result['status'], 'completed')
            self.assertGreaterEqual(result['counters']['reroutes'], 4)
            self.assertEqual(result['counters']['skipped_unsupported_class'], 1)
            self.assertEqual(result['counters']['skipped_constrained_trip'], 1)
            self.assertEqual(result['arrived'], 6)
            self.assertEqual(result['unfinished'], 0)
            completed = result['completed_trip_metrics']
            self.assertEqual(completed['count'], 6)
            trips = ET.parse(Path(result['output_directory']) / 'tripinfo.xml').getroot().findall('tripinfo')
            self.assertAlmostEqual(completed['average_travel_time_s'], sum(float(t.get('duration')) for t in trips) / 6)
            self.assertFalse((Path(result['output_directory']) / 'fcd.xml').exists())
            baseline = TraCIController(config, 'baseline').run()
            self.assertEqual(baseline['counters']['reroutes'], 0)
            comparison = compare_runs(baseline, result, Path(directory) / 'comparison.json')
            self.assertIsNotNone(comparison['differences']['average_travel_time_s']['aco_minus_baseline'])

    def test_rejections_and_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = TraCIController(self.config(directory))
            try:
                controller.open()
                controller.step()
                self.assertEqual(controller.apply_route('missing', ['A', 'D', 'E'])['reason'], 'vehicle_left_simulation')
                self.assertEqual(controller.apply_route('v0', ['B', 'C', 'E'])['reason'], 'incorrect_origin')
                self.assertEqual(controller.apply_route('v0', ['A', 'F', 'E'])['status'], 'rejected')
                with patch.object(controller.connection.vehicle, 'setRoute', side_effect=controller.traci.TraCIException('denied')):
                    # Return to original route so the legal alternate offers improvement.
                    # The current route already uses D, so use a cheaper original branch.
                    controller.aco.edge_costs['B'] = 0.01
                    controller.aco.edge_costs['C'] = 0.01
                    response = controller.apply_route('v0', ['A', 'B', 'C', 'E'])
                    self.assertEqual(response['status'], 'rejected')
                    self.assertIn('sumo_rejection', response['reason'])
            finally:
                controller.close()
            self.assertIsNone(controller.connection)

    def test_truncation_and_failed_start(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            truncated = TraCIController(replace(config, max_time=2), 'baseline').run()
            self.assertEqual(truncated['status'], 'truncated')
            self.assertGreater(truncated['unfinished'], 0)
            self.assertTrue(truncated['truncated'])
            controller = TraCIController(replace(config, binary='nonexistent-sumo-executable'))
            self.assertEqual(controller.run()['status'], 'failed')
            self.assertEqual(controller.metrics.status, 'failed')
            self.assertTrue((controller.metrics.directory / 'metrics.json').exists())

    def test_connection_loss_is_failed_and_cleaned(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = TraCIController(self.config(directory))
            try:
                controller.open()
                with patch.object(controller.connection, 'simulationStep',
                                  side_effect=controller.traci.FatalTraCIError('lost connection')):
                    with self.assertRaises(controller.traci.FatalTraCIError):
                        controller.step()
            finally:
                result = controller.close()
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['error'], 'lost connection')
            self.assertIsNone(controller.connection)

    def test_evaluation_enforces_search_count_and_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            config.routing.max_searches = 2
            config.routing.evaluation_interval = 100
            controller = TraCIController(config)
            try:
                controller.open()
                for _ in range(7):
                    controller.step()
                before = sum(controller.metrics.counters[name] for name in ('successful_aco_routes', 'failed_aco_searches'))
                controller._evaluate()
                after = sum(controller.metrics.counters[name] for name in ('successful_aco_routes', 'failed_aco_searches'))
                self.assertEqual(after - before, 2)
                controller.policy.history.clear()
                controller.config.routing.evaluation_budget = 0.02
                with patch.object(controller.aco, 'search', return_value=RouteSearchResult(failure_reason='time_budget')) as search:
                    with patch('src.backend.controller.traci_controller.time.perf_counter', side_effect=[0, 0.01, 0.05]):
                        controller._evaluate()
                    self.assertEqual(search.call_count, 1)
                    self.assertAlmostEqual(search.call_args.args[2], 0.01)
            finally:
                controller.close()


if __name__ == '__main__':
    unittest.main()
