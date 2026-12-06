"""Guard against copying/encoding every route for every dashboard request."""
import json
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from config.settings import LiveConfig
from src.backend.api.main import create_app
from src.backend.controller.live_service import LiveService
from src.backend.metrics.evaluator import RunMetrics


def vehicle():
    return {'id': 'car', 'x': 10, 'y': 20, 'speed': 5, 'edge': 'A', 'lane': 'A_0',
            'route_index': 0, 'destination': 'B', 'class': 'passenger', 'constrained': False,
            'congestion': 'Low', 'lane_density': 1, 'route': ['A', 'B']}


class HeavyField:
    def __deepcopy__(self, memo):
        raise AssertionError('Unrelated heavy field was copied')


class DashboardPerformanceTests(unittest.TestCase):
    def service(self):
        service = LiveService(LiveConfig())
        state = {'mode': 'live', 'status': 'running', 'time': 1, 'time_min': 0, 'time_max': 10,
                 'error': None, 'bounds': (0, 0, 100, 100), 'vehicles': [vehicle()],
                 'metrics': {'counters': {}}, 'edge_times': {'A': 1, 'B': 2},
                 'pheromones': {}, 'v2x': {'enabled': True, 'events': []}}
        service.controller = SimpleNamespace(status='running', snapshot=lambda: state)
        service._publish()
        return service

    def test_compact_frame_is_cached_and_does_not_expose_or_mutate_routes(self):
        service = self.service()
        encoded = service.dashboard_frame()
        self.assertIs(encoded, service.dashboard_frame())
        compact = json.loads(encoded)
        self.assertNotIn('route', compact['vehicles'][0])
        full = service.snapshot('vehicles')
        for key, value in compact['vehicles'][0].items():
            self.assertEqual(full['vehicles'][0][key], value)
        full['vehicles'][0]['route'].clear()
        self.assertEqual(service.snapshot('vehicles')['vehicles'][0]['route'], ['A', 'B'])
        service.controller.snapshot()['vehicles'][0]['x'] = 50
        self.assertEqual(json.loads(encoded)['vehicles'][0]['x'], 10)
        service._publish()
        self.assertEqual(json.loads(service.dashboard_frame())['vehicles'][0]['x'], 50)
        self.assertIsNot(encoded, service.dashboard_frame())

    def test_small_endpoints_do_not_copy_vehicle_or_pheromone_fields(self):
        app = create_app()
        service = app.state.service
        prepared = self.service()
        service._snapshot = {**prepared._snapshot, 'vehicles': HeavyField(), 'pheromones': HeavyField()}
        service._dashboard_frame = prepared.dashboard_frame()
        with patch.object(service, 'start'), patch.object(service, 'stop'):
            with TestClient(app) as client:
                for path in ('/api/meta', '/api/metrics', '/api/v2x', '/api/optimize', '/api/vehicles?compact=true'):
                    self.assertEqual(client.get(path).status_code, 200, path)

    def test_selected_vehicle_advice_does_not_copy_other_routes(self):
        service = self.service()
        service._snapshot['vehicles'].append(HeavyField())
        selected = service.snapshot('vehicles', 'edge_times', vehicle_id='car')
        self.assertEqual(selected['vehicles'][0]['route'], ['A', 'B'])
        self.assertEqual(service.snapshot('vehicles', vehicle_id='absent')['vehicles'], [])

    def test_events_are_batched_and_flushed_without_losing_records(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics = RunMetrics(LiveConfig(output_dir=directory), 'aco')
            path = metrics.directory / 'events.jsonl'
            with patch.object(metrics, '_events', wraps=metrics._events) as output:
                for index in range(100):
                    metrics.event('v2x', index=index)
                output.flush.assert_not_called()
                metrics.flush()
                output.flush.assert_called_once()
                records = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                self.assertEqual([row['index'] for row in records], list(range(100)))
            metrics.finalize('completed')
