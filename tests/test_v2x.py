from dataclasses import replace
import tempfile
import unittest
from config.settings import V2XConfig
from src.backend.v2x.communication import CommunicationLayer
from src.backend.v2x.messages import RouteRecommendationMessage, VehicleStatusMessage
from src.backend.controller.traci_controller import TraCIController
from tests import test_controller


class V2XTests(unittest.TestCase):
    def message(self):
        return RouteRecommendationMessage('v0', 0, ('A', 'D', 'E'), 60)

    def test_delay_loss_expiry_and_queue(self):
        delivered = []
        broker = CommunicationLayer(V2XConfig(delay=2), seed=42)
        broker.subscribe(RouteRecommendationMessage, delivered.append)
        broker.send(self.message(), 0)
        broker.advance(1)
        self.assertFalse(delivered)
        broker.advance(2)
        self.assertEqual(len(delivered), 1)
        expired = CommunicationLayer(V2XConfig(delay=6, lifetime=5))
        expired.send(self.message(), 0)
        expired.advance(6)
        self.assertEqual(expired.counters['expired'], 1)
        full = CommunicationLayer(V2XConfig(queue_limit=1))
        full.send(self.message(), 0)
        self.assertFalse(full.send(self.message(), 0))
        a, b = CommunicationLayer(V2XConfig(loss=0.5)), CommunicationLayer(V2XConfig(loss=0.5))
        for _ in range(20):
            a.send(self.message(), 0)
            b.send(self.message(), 0)
        self.assertEqual(a.counters, b.counters)

    def test_broker_routes_reach_real_sumo_and_loss_preserves_routes(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            result = TraCIController(replace(config, v2x=V2XConfig(enabled=True))).run()
            self.assertGreaterEqual(result['counters']['reroutes'], 4)
            self.assertGreater(result['counters']['v2x_delivered'], 0)
            lost = TraCIController(replace(config, v2x=V2XConfig(enabled=True, loss=1))).run()
            self.assertEqual(lost['counters']['reroutes'], 0)
            self.assertGreater(lost['counters']['v2x_dropped'], 0)

    def test_delayed_recommendation_revalidates_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            config = test_controller.ControllerTests().config(directory)
            controller = TraCIController(replace(config, v2x=V2XConfig(enabled=True, delay=1)))
            try:
                controller.open()
                controller.step()
                while controller.now < 35 and controller.step():
                    pass
                outcome = controller._receive_route(RouteRecommendationMessage('v0', controller.now,
                                                                              ('A', 'D', 'E'), 60))
                self.assertEqual(outcome['status'], 'rejected')
                self.assertEqual(outcome['reason'], 'incorrect_origin')
            finally:
                controller.close()


if __name__ == '__main__':
    unittest.main()
