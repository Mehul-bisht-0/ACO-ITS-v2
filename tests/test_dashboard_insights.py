"""Cockpit extras: insights frame, incident injection and in-place restart."""
import tempfile
import time
import unittest

from fastapi.testclient import TestClient
from src.backend.api.main import create_app
from tests import test_controller


class DashboardInsightTests(unittest.TestCase):
    def completed(self, client, request_id):
        for _ in range(300):
            record = client.get('/api/requests/' + request_id).json()
            if record['status'] != 'pending':
                return record
            time.sleep(0.02)
        self.fail('Controller request did not complete')

    def control(self, client, action):
        return self.completed(client, client.post('/api/simulation/control', json={'action': action}).json()['request_id'])

    def test_insights_incident_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            app = create_app(config, speed=100)
            with TestClient(app) as client:
                insights = client.get('/api/insights').json()
                self.assertEqual(insights['status'], 'paused')
                self.assertEqual(insights['summary']['active'], 0)
                self.assertIn('signals', client.get('/api/signals').json())
                self.control(client, 'resume')
                for _ in range(200):
                    if client.get('/api/vehicles?compact=true').json()['vehicles']:
                        break
                    time.sleep(0.01)
                self.control(client, 'pause')
                incident = client.post('/api/incidents', json={'edge': 'D', 'duration': 60}).json()
                self.assertEqual(incident['status'], 'applied')
                self.assertEqual(incident['edge'], 'D')
                controller = app.state.service.controller
                self.assertEqual(controller.states['D'].congestion, 1.0)
                insights = client.get('/api/insights').json()
                self.assertEqual([item['edge'] for item in insights['incidents']], ['D'])
                self.assertEqual(client.post('/api/incidents', json={'edge': 'nope'}).json()['status'], 'rejected')
                self.assertEqual(client.request('DELETE', '/api/incidents').json()['edges'], ['D'])
                self.assertFalse(client.get('/api/insights').json()['incidents'])
                old = app.state.service.controller
                self.assertEqual(self.control(client, 'restart')['status'], 'completed')
                for _ in range(200):
                    if app.state.service.controller is not old and client.get('/api/meta').json()['time'] == 0:
                        break
                    time.sleep(0.02)
                self.assertIsNot(app.state.service.controller, old)
                self.assertEqual(client.get('/api/meta').json()['status'], 'paused')
                self.assertTrue(old.metrics._closed)

    def test_batch_controller_skips_display_work(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            from src.backend.controller.traci_controller import TraCIController
            controller = TraCIController(config)
            self.assertFalse(controller.display)
            controller.run()
            self.assertEqual(len(controller.history), 0)
            self.assertFalse(controller.recent_reroutes)


if __name__ == '__main__':
    unittest.main()
