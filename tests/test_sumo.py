import os
import subprocess
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from tests.sumo_fixture import make_scenario
from src.backend.network.graph_builder import build_network, scenario_paths
from src.backend.optimization.aco_engine import ACOEngine
from src.backend.sumo.runtime import sumo_modules, sumo_binary


class SUMOGates(unittest.TestCase):
    def test_internal_lane_permission_is_respected(self):
        with tempfile.TemporaryDirectory() as directory:
            scenario = make_scenario(directory)
            _, net_path, _, _ = scenario_paths(scenario)
            tree = ET.parse(net_path)
            root = tree.getroot()
            connection = next(c for c in root.findall('connection') if c.get('from') == 'A' and c.get('to') == 'B')
            via = connection.get('via')
            lane = next(lane for lane in root.iter('lane') if lane.get('id') == via)
            lane.set('allow', 'bus')
            lane.attrib.pop('disallow', None)
            tree.write(net_path)
            network = build_network(net_path)
            self.assertNotIn('B', network.adjacency['A'])
            self.assertIn('D', network.adjacency['A'])

    def test_topology_manual_and_aco_application(self):
        traci, _ = sumo_modules()
        with tempfile.TemporaryDirectory() as directory:
            scenario = make_scenario(directory)
            _, net_path, _, _ = scenario_paths(scenario)
            network = build_network(net_path)
            self.assertNotIn('R', network.roads)
            self.assertNotIn('F', network.adjacency['A'])
            self.assertEqual(network.adjacency['A'], {'B', 'D'})
            self.assertNotIn('A', network.adjacency['B'])
            self.assertFalse(network.adjacency['U'])
            self.assertTrue(all(not edge.startswith(':') for edge in network.roads))
            label = uuid.uuid4().hex
            connection = None
            try:
                traci.start([sumo_binary(), '-c', str(scenario), '--no-step-log', 'true',
                             '--tripinfo-output', os.devnull], label=label, stdout=subprocess.DEVNULL)
                connection = traci.getConnection(label)
                connection.simulationStep()
                self.assertIn('v0', connection.vehicle.getIDList())
                self.assertEqual(connection.vehicle.getRoadID('v0'), 'A')
                self.assertGreaterEqual(connection.edge.getLastStepVehicleNumber('A'), 1)
                self.assertGreater(connection.edge.getTraveltime('A'), 0)
                connection.vehicle.setRoute('v0', ['A', 'D', 'E'])
                self.assertEqual(connection.vehicle.getRoute('v0'), ('A', 'D', 'E'))
                # Congestion event on the original branch; ACO must use legal alternate.
                connection.lane.setMaxSpeed('B_0', 1.0)
                aco = ACOEngine()
                aco.set_network(network)
                aco.edge_costs['B'] = 10000
                result = aco.search('A', 'E')
                self.assertIsNone(network.validate_route(result.path, 'A', 'E'))
                connection.vehicle.setRoute('v0', result.path)
                self.assertEqual(connection.vehicle.getRoute('v0'), result.path)
                self.assertFalse(aco.search('A', 'U').path)
            finally:
                if connection is not None:
                    connection.close()


if __name__ == '__main__':
    unittest.main()
