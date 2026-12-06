from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from src.backend.api.main import create_app
from config.settings import V2XConfig
from tests import test_controller


class APITests(unittest.TestCase):
    def completed(self, client, request_id):
        for _ in range(200):
            record = client.get('/api/requests/' + request_id).json()
            if record['status'] != 'pending':
                return record
            time.sleep(0.02)
        self.fail('Controller request did not complete')

    def test_live_pause_preview_route_and_single_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            app = create_app(config, speed=100)
            with TestClient(app) as client:
                self.assertEqual(client.get('/api/meta').json()['status'], 'paused')
                preview = client.get('/api/route-plan', params={'origin': 'A', 'destination': 'E'}).json()
                self.assertEqual(preview['path'], ['A', 'D', 'E'])
                self.assertTrue(preview['preview'])
                self.assertEqual(client.get('/api/metrics').json()['counters']['reroutes'], 0)
                control = client.post('/api/simulation/control', json={'action': 'resume'}).json()
                self.completed(client, control['request_id'])
                for _ in range(100):
                    data = client.get('/api/vehicles').json()
                    if data['vehicles']:
                        break
                    time.sleep(0.01)
                self.assertTrue(data['vehicles'])
                request = client.post('/api/simulation/control', json={'action': 'pause'}).json()
                self.completed(client, request['request_id'])
                vehicle_id = client.get('/api/vehicles').json()['vehicles'][0]['id']
                advice = client.get('/api/driver-advice/' + vehicle_id).json()
                self.assertTrue(advice['path'])
                self.assertTrue(advice['instructions'])
                compact = client.get('/api/vehicles?compact=true').json()
                self.assertEqual(compact['vehicles'][0]['id'], vehicle_id)
                self.assertNotIn('route', compact['vehicles'][0])
                self.assertTrue(client.get('/api/vehicles').json()['vehicles'][0]['route'])
                reroute = client.post('/api/vehicles/' + vehicle_id + '/reroute').json()
                self.assertIn(self.completed(client, reroute['request_id'])['result']['status'], ('applied', 'unchanged'))
                with self.assertRaises(RuntimeError):
                    app.state.service.controller.apply_route(vehicle_id, ['A', 'D', 'E'])
                state = app.state.service.snapshot()
                state['vehicles'].clear()
                self.assertTrue(app.state.service.snapshot()['vehicles'])
                self.assertEqual(client.post('/api/simulation/control', json={'action': 'speed', 'speed': -1}).status_code, 422)
                self.assertEqual(client.get('/api/requests/missing').status_code, 404)
                self.assertEqual(client.get('/').status_code, 200)
            self.assertFalse(app.state.service.thread.is_alive())

    def test_replay_remains_available(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            path = Path(config.sumocfg).parent / 'trajectories_full.csv'
            path.write_text('timestep_time;vehicle_id;vehicle_x;vehicle_y;vehicle_lane;vehicle_speed\n'
                            '1;v0;5;0;A_0;10\n2;v0;15;0;A_0;10\n', encoding='utf-8')
            with TestClient(create_app(config, replay=True)) as client:
                self.assertEqual(client.get('/api/meta').json()['mode'], 'replay')
                self.assertEqual(client.get('/api/vehicles?timestep=1').json()['vehicles'][0]['id'], 'v0')
                self.assertEqual(client.get('/api/driver-advice/v0?timestep=1').status_code, 200)
                self.assertEqual(client.post('/api/simulation/control', json={'action': 'resume'}).status_code, 409)
                self.assertEqual(client.get('/api/optimize?timestep=1').status_code, 200)
                self.assertEqual(client.get('/api/convergence').status_code, 200)
                from src.backend.core.traffic_engine import TrafficEngine
                engine = TrafficEngine()
                engine.load_network(str(Path(config.sumocfg).parent / 'network.net.xml'))
                engine.load_routes(str(Path(config.sumocfg).parent / 'routes.rou.xml'))
                from src.backend.optimization.aco_engine import RouteSearchResult
                with patch.object(engine.aco, 'search', return_value=RouteSearchResult(failure_reason='time_budget')):
                    fallback = engine.get_route_for_driver('A', 'E')
                    self.assertEqual(fallback['source'], 'historical_fallback')
                    self.assertIsNone(engine.network.validate_route(fallback['path'], 'A', 'E'))

    def test_delayed_v2x_requests_are_correlated(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            config.v2x = V2XConfig(enabled=True, delay=2)
            with TestClient(create_app(config, speed=1)) as client:
                first = client.post('/api/simulation/control', json={'action': 'resume'}).json()
                self.completed(client, first['request_id'])
                for _ in range(100):
                    if client.get('/api/vehicles').json()['vehicles']:
                        break
                    time.sleep(0.01)
                pause = client.post('/api/simulation/control', json={'action': 'pause'}).json()
                self.completed(client, pause['request_id'])
                ids = [client.post('/api/vehicles/v0/reroute').json()['request_id'] for _ in range(2)]
                time.sleep(0.1)
                self.assertTrue(all(client.get('/api/requests/' + key).json()['status'] == 'pending' for key in ids))
                speed = client.post('/api/simulation/control', json={'action': 'speed', 'speed': 100}).json()
                self.completed(client, speed['request_id'])
                client.post('/api/simulation/control', json={'action': 'resume'})
                for key in ids:
                    self.assertIn(self.completed(client, key)['result']['status'], ('applied', 'unchanged'))
