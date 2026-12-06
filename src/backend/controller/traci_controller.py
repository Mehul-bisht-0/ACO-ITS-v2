"""All SUMO interaction is owned by the thread that calls open/step/close."""
from collections import deque
from dataclasses import asdict, replace
import logging
import os
from pathlib import Path
import threading
import time
import uuid
import socket
import subprocess
import json
import math

import numpy as np

from config.settings import BASE_SPEED
from src.backend.core.driver_model import DriverModel
from src.backend.metrics.evaluator import RunMetrics
from src.backend.network.graph_builder import Signal, build_network, scenario_paths
from src.backend.network.traffic_state import estimate_state
from src.backend.optimization.aco_engine import ACOEngine
from src.backend.optimization.signal_pso import SignalPSO, plan_waits
from src.backend.controller.routing_controller import RoutingPolicy
from src.backend.sumo.runtime import sumo_binary, sumo_modules
from src.backend.v2x.communication import CommunicationLayer
from src.backend.v2x.messages import VehicleStatusMessage, TrafficEventMessage, RouteRecommendationMessage

LOG = logging.getLogger(__name__)
MODES = ('aco', 'baseline', 'dijkstra', 'sumo')
ROUTING_MODES = ('aco', 'dijkstra')


class TraCIController:
    def __init__(self, config, mode='aco'):
        self.config = config.validate()
        if mode not in MODES:
            raise ValueError('Controller mode must be one of ' + ', '.join(MODES))
        self.mode = mode
        self.metrics = RunMetrics(config, mode)
        self.connection = None
        self.owner = None
        self._stdout = None
        self._process = None
        self.now = 0.0
        self.status = 'ready'
        self.error = None
        self._closed = False
        self.pending = None
        # Dashboard-only extras (signal states, history samples). Batch runs leave this off.
        self.display = False
        self.incidents = {}
        self.history = deque(maxlen=720)
        self.recent_reroutes = deque(maxlen=40)
        self._signal_view, self._signal_states = {}, {}
        try:
            self.scenario, net_path, self.begin, scenario_end = scenario_paths(config.sumocfg)
            self.horizon = config.max_time if config.max_time is not None else (
                scenario_end + config.drain_seconds if scenario_end is not None and scenario_end >= 0 else None)
            if self.horizon is None:
                raise ValueError('Scenario has no finite end; supply --max-time')
            if self.horizon <= self.begin:
                raise ValueError('Run horizon must be later than the scenario begin time')
            self.network = build_network(net_path)
            self.aco = ACOEngine(config.aco, config.seed)
            self.aco.set_network(self.network)
            # Forecast is also kept when only PSO needs it (coupling without forecast routing cost).
            self.aco.track_forecast = config.aco.forecast or (config.pso.enabled and config.pso.aco_forecast)
            self.signals, self.pso, self.signal_plans = {}, None, {}
            self._signal_phase, self._lane_times = {}, None
            self._next_signal = self.begin
            self.edge_lengths = self.aco.edge_length
            self.edge_geoms = self.aco.edge_geoms
            self.driver = DriverModel(self)
            self.states = {edge: estimate_state(road, {'count': 0, 'travel_time': road.free_flow_time},
                                               None, config.routing) for edge, road in self.network.roads.items()}
            self.policy = RoutingPolicy(config.routing)
            self.vehicles = {}
            self._vehicle_info = {}
            self._active = set()
            self._teleporting = set()
            self._next_evaluation = self.begin
            self._next_communication = self.begin
            self.now = self.begin
            self.broker = CommunicationLayer(config.v2x, config.seed, self.metrics.event) if config.v2x.enabled else None
            self.received_status = {}
            self.received_events = {}
            self._v2x_results = {}
            self._recommendation_count = 0
            if self.broker:
                self.broker.subscribe(VehicleStatusMessage, self._receive_status)
                self.broker.subscribe(TrafficEventMessage, self._receive_event)
                self.broker.subscribe(RouteRecommendationMessage, self._receive_route)
        except Exception as exc:
            self.metrics.finalize('failed', str(exc))
            raise

    def _assert_owner(self):
        if self.owner != threading.get_ident():
            raise RuntimeError('TraCI may only be accessed by its owning controller thread')

    def open(self):
        if self.connection is not None:
            raise RuntimeError('Controller already connected')
        self.owner = threading.get_ident()
        try:
            self.traci, _ = sumo_modules()
            self.constants = self.traci.constants
            self.label = uuid.uuid4().hex
            directory = self.metrics.directory
            command = [sumo_binary(self.config.gui, self.config.binary), '-c', str(self.scenario),
                       '--seed', str(self.config.seed), '--step-length', str(self.config.step_length),
                       '--end', str(self.horizon), '--output-prefix', str(directory) + os.sep,
                       '--tripinfo-output', 'tripinfo.xml', '--tripinfo-output.write-unfinished', 'true',
                       '--summary-output', 'summary.xml', '--fcd-output', 'fcd.xml' if self.config.fcd else os.devnull,
                       '--log', 'sumo.log', '--error-log', 'sumo-errors.log', '--no-step-log', 'true']
            if self.config.emissions:
                command += ['--device.emissions.probability', '1']
            if self.mode == 'sumo':
                # SUMO's built-in rerouting baseline, at the same per-vehicle interval as ACO.
                command += ['--device.rerouting.probability', '1',
                            '--device.rerouting.period', str(self.config.routing.vehicle_interval)]
            self.metrics.event('start', command=command)
            self._stdout = (directory / 'sumo.stdout.log').open('w', encoding='utf-8')
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            self._process = subprocess.Popen(command + ['--remote-port', str(port)],
                                             stdout=self._stdout, stderr=subprocess.STDOUT)
            self.connection = self.traci.connect(port, numRetries=self.config.connection_retries,
                                                 proc=self._process)
            (directory / 'run_metadata.json').write_text(json.dumps({
                'sumo_version': self.connection.getVersion(), 'scenario': str(self.scenario),
                'legal_road_edges': len(self.network.roads),
                'legal_connections': sum(map(len, self.network.adjacency.values())),
                'horizon': self.horizon, 'vehicle_class': self.network.vehicle_class}, indent=2), encoding='utf-8')
            self._edge_vars = {self.constants.LAST_STEP_VEHICLE_NUMBER: 'count',
                               self.constants.LAST_STEP_MEAN_SPEED: 'mean_speed',
                               self.constants.LAST_STEP_OCCUPANCY: 'occupancy',
                               self.constants.LAST_STEP_VEHICLE_HALTING_NUMBER: 'halting',
                               self.constants.VAR_CURRENT_TRAVELTIME: 'travel_time'}
            for edge in self.network.roads:
                self.connection.edge.subscribe(edge, tuple(self._edge_vars))
            self._vehicle_vars = (self.constants.VAR_POSITION, self.constants.VAR_SPEED,
                                  self.constants.VAR_ROAD_ID, self.constants.VAR_LANE_ID,
                                  self.constants.VAR_ROUTE_INDEX, self.constants.VAR_EDGES,
                                  self.constants.VAR_DISTANCE, self.constants.VAR_ACCUMULATED_WAITING_TIME)
            if self.config.pso.enabled or self.config.aco.signal_wait:
                self._load_signals()
            if self.display:
                self._load_signal_view()
            self._next_sample = self.begin
            self.pending = self.connection.simulation.getMinExpectedNumber()
            self.metrics.pending = self.pending
            self.status = 'running'
            self.metrics.status = 'running'
        except Exception as exc:
            self.status, self.error = 'failed', str(exc)
            self.close()
            raise RuntimeError(f'SUMO startup/connection failed: {exc}') from exc

    def _load_signals(self):
        """Read the programs SUMO actually runs (additional files may replace the net's)."""
        domain, roads = self.connection.trafficlight, self.network.roads
        for tls in domain.getIDList():
            program = domain.getProgram(tls)
            logic = next((item for item in domain.getAllProgramLogics(tls) if item.programID == program), None)
            if logic is None:
                continue
            links = tuple(sorted((index, incoming.rsplit('_', 1)[0], outgoing.rsplit('_', 1)[0], incoming)
                                 for index, group in enumerate(domain.getControlledLinks(tls))
                                 for incoming, outgoing, _ in group
                                 if incoming.rsplit('_', 1)[0] in roads and outgoing.rsplit('_', 1)[0] in roads))
            if logic.phases and links:
                self.signals[tls] = Signal(tuple((float(p.duration), p.state) for p in logic.phases), links)
        self.aco.signal_wait = plan_waits(self.signals)
        if not self.config.pso.enabled:
            return
        self.pso = SignalPSO(self.signals, self.config.pso, self.config.seed)
        c, lanes = self.constants, self.connection.lane
        for lane in self.pso.lanes:
            lanes.subscribe(lane, (c.LAST_STEP_VEHICLE_NUMBER, c.LAST_STEP_VEHICLE_HALTING_NUMBER))
        for tls in self.pso.ids:
            domain.subscribe(tls, (c.TL_CURRENT_PHASE,))
        self._lane_times = np.array([lanes.getLength(lane) / max(1.0, lanes.getMaxSpeed(lane))
                                     for lane in self.pso.lanes])
        self.metrics.event('signals_loaded', traffic_lights=len(self.signals), optimized=len(self.pso.ids),
                           green_phases=len(self.pso.dims), lanes=len(self.pso.lanes))

    def _load_signal_view(self):
        """Stop-line positions of every signalised approach, for the dashboard map."""
        domain, c, roads = self.connection.trafficlight, self.constants, self.network.roads
        pso_ids = set(self.pso.ids) if self.pso else set()
        for tls in domain.getIDList():
            approaches = {}
            for index, group in enumerate(domain.getControlledLinks(tls)):
                for incoming, _, _ in group:
                    edge = incoming.rsplit('_', 1)[0]
                    if edge in roads and roads[edge].shape:
                        approaches.setdefault(edge, set()).add(index)
            if not approaches:
                continue
            items = []
            for edge, indices in sorted(approaches.items()):
                shape = roads[edge].shape
                (x1, y1), (x0, y0) = shape[-1], shape[-2] if len(shape) > 1 else shape[-1]
                length = math.hypot(x1 - x0, y1 - y0) or 1.0
                back = min(8.0, length / 3)
                items.append({'edge': edge, 'x': round(x1 - (x1 - x0) / length * back, 1),
                              'y': round(y1 - (y1 - y0) / length * back, 1), 'links': sorted(indices)})
            self._signal_view[tls] = {'id': tls, 'pso': tls in pso_ids, 'approaches': items}
            # Same variable set PSO uses plus the light state (a subscription replaces earlier ones).
            domain.subscribe(tls, (c.TL_CURRENT_PHASE, c.TL_RED_YELLOW_GREEN_STATE))

    def signal_view(self):
        return list(self._signal_view.values())

    def _optimize_signals(self):
        """PSO over green splits from live lane queues (plus ACO's routed arrivals when coupled)."""
        c, pso = self.constants, self.pso
        observed = self.connection.lane.getAllSubscriptionResults()
        count = np.array([observed.get(lane, {}).get(c.LAST_STEP_VEHICLE_NUMBER, 0) for lane in pso.lanes], float)
        queue = np.array([observed.get(lane, {}).get(c.LAST_STEP_VEHICLE_HALTING_NUMBER, 0)
                          for lane in pso.lanes], float)
        arrival = np.maximum(0.0, count - queue) / np.maximum(self._lane_times, 1.0)
        if self.config.pso.aco_forecast:
            if self.mode not in ROUTING_MODES:
                self.aco.refresh_forecast(self.vehicles.values(), self.now)
            window = max(2 * self.config.pso.interval, self.config.aco.forecast_slot)
            for edge, indices in pso.edge_lanes.items():
                expected = self.aco.expected_arrivals(edge, self.now, self.now + window)
                if expected:
                    arrival[indices] += expected / window / len(indices)
        self.signal_plans = pso.optimize(queue, arrival)
        self.aco.signal_wait = plan_waits(self.signals, self.signal_plans)
        self.metrics.counters['pso_runs'] += 1

    def _actuate_signals(self):
        """Apply planned green times when a green phase starts; yellow/red phases are untouched."""
        phases = self.connection.trafficlight.getAllSubscriptionResults()
        key = self.constants.TL_CURRENT_PHASE
        for tls, plan in self.signal_plans.items():
            phase = (phases.get(tls) or {}).get(key)
            if phase is None or phase == self._signal_phase.get(tls):
                continue
            self._signal_phase[tls] = phase
            if phase in self.pso.green_set[tls] and phase < len(plan):
                try:
                    self.connection.trafficlight.setPhaseDuration(tls, plan[phase])
                    self.metrics.counters['signal_phase_adjustments'] += 1
                except self.traci.TraCIException as exc:
                    self.metrics.event('signal_error', tls=tls, message=str(exc))

    def _subscribe_vehicle(self, vehicle_id):
        domain = self.connection.vehicle
        try:
            vehicle_class = domain.getVehicleClass(vehicle_id)
            constrained = bool(domain.getStops(vehicle_id) or domain.getVia(vehicle_id))
            self._vehicle_info[vehicle_id] = {'class': vehicle_class, 'constrained': constrained}
            domain.subscribe(vehicle_id, self._vehicle_vars)
            if vehicle_class != self.network.vehicle_class:
                self.metrics.counters['skipped_unsupported_class'] += 1
            elif constrained:
                self.metrics.counters['skipped_constrained_trip'] += 1
        except self.traci.TraCIException as exc:
            self.metrics.event('vehicle_read_error', vehicle_id=vehicle_id, message=str(exc))

    def _read_state(self):
        domain, c = self.connection, self.constants
        departed = domain.simulation.getDepartedIDList()
        arrived = domain.simulation.getArrivedIDList()
        teleporting = domain.simulation.getStartingTeleportIDList()
        self._teleporting.update(teleporting)
        self._teleporting.difference_update(domain.simulation.getEndingTeleportIDList())
        active = set(domain.vehicle.getIDList())
        removed = self._active - active - set(arrived) - self._teleporting
        for vehicle_id in sorted(active - set(self._vehicle_info)):
            self._subscribe_vehicle(vehicle_id)
        edge_results = domain.edge.getAllSubscriptionResults()
        for edge, road in self.network.roads.items():
            observations = edge_results.get(edge)
            raw = {name: observations.get(variable) for variable, name in self._edge_vars.items()} if observations else {}
            self.states[edge] = estimate_state(road, raw, self.states.get(edge), self.config.routing)
            if observations is None:
                self.metrics.counters['missing_edge_observations'] += 1
        if self.incidents:
            self._mark_incidents()
        self.aco.update_costs(self.states)
        vehicles = {}
        for vehicle_id, values in domain.vehicle.getAllSubscriptionResults().items():
            if vehicle_id not in active or vehicle_id not in self._vehicle_info:
                continue
            if (any(variable not in values for variable in self._vehicle_vars)
                    or values[c.VAR_SPEED] < 0 or not values[c.VAR_ROAD_ID]
                    or not all(math.isfinite(value) for value in values[c.VAR_POSITION])):
                self.metrics.counters['invalid_vehicle_observations'] += 1
                continue
            edge = values[c.VAR_ROAD_ID]
            state = self.states.get(edge)
            x, y = values[c.VAR_POSITION]
            route = list(values[c.VAR_EDGES])
            index = values[c.VAR_ROUTE_INDEX]
            vehicles[vehicle_id] = {'id': vehicle_id, 'x': x, 'y': y, 'speed': values[c.VAR_SPEED],
                                    'edge': edge, 'lane': values[c.VAR_LANE_ID], 'route': route,
                                    'route_index': index, 'destination': route[-1] if route else None,
                                    'distance': values[c.VAR_DISTANCE],
                                    'waiting': values[c.VAR_ACCUMULATED_WAITING_TIME],
                                    'lane_density': state.count if state else 0,
                                    'congestion': 'High' if state and state.congestion >= 0.7 else
                                                  'Medium' if state and state.congestion >= 0.3 else 'Low',
                                    **self._vehicle_info[vehicle_id]}
        self.vehicles = vehicles
        for vehicle_id in set(self._vehicle_info) - active - self._teleporting:
            self._vehicle_info.pop(vehicle_id, None)
            self.aco.release(vehicle_id)
        self._active = active
        self.metrics.observe(self.now, list(vehicles.values()), self.states, departed, arrived, removed, teleporting)

    def _reject(self, vehicle_id, route, reason):
        self.metrics.counters['rejected_routes'] += 1
        self.metrics.decision(vehicle_id=vehicle_id, path=list(route), outcome='rejected', reason=reason)
        LOG.warning('Route rejected at %.1f for %s: %s', self.now, vehicle_id, reason)
        return {'status': 'rejected', 'reason': reason}

    def apply_route(self, vehicle_id, route):
        self._assert_owner()
        domain = self.connection.vehicle
        remaining = None
        # A car must not be repelled by its own crowding/forecast deposit.
        self.aco.release(vehicle_id)
        try:
            if vehicle_id not in domain.getIDList():
                return self._reject(vehicle_id, route, 'vehicle_left_simulation')
            origin = domain.getRoadID(vehicle_id)
            current = domain.getRoute(vehicle_id)
            if domain.getVehicleClass(vehicle_id) != self.network.vehicle_class:
                return self._reject(vehicle_id, route, 'unsupported_class')
            if domain.getStops(vehicle_id) or domain.getVia(vehicle_id):
                return self._reject(vehicle_id, route, 'constrained_trip')
            reason = self.network.validate_route(route, origin, current[-1] if current else None)
            if reason:
                return self._reject(vehicle_id, route, reason)
            index = domain.getRouteIndex(vehicle_id)
            remaining = list(current[index:])
            old_cost, new_cost = self.aco.path_cost(remaining), self.aco.path_cost(route)
            if list(route) == remaining or new_cost >= old_cost * (1 - self.config.routing.min_improvement):
                self.metrics.counters['unchanged_routes'] += 1
                self.aco.commit(vehicle_id, remaining, self.now)
                return {'status': 'unchanged', 'reason': 'insufficient_improvement'}
            domain.setRoute(vehicle_id, list(route))
            applied = list(domain.getRoute(vehicle_id))
            self.aco.commit(vehicle_id, applied[domain.getRouteIndex(vehicle_id):], self.now)
            self.metrics.counters['reroutes'] += 1
            self.metrics.decision(vehicle_id=vehicle_id, path=applied, outcome='applied',
                                  previous_cost=old_cost, routing_cost=new_cost)
            if self.display:
                self.recent_reroutes.append({'vehicle': vehicle_id, 'time': self.now, 'edges': len(applied),
                                             'previous_cost': round(old_cost, 1), 'routing_cost': round(new_cost, 1)})
            if vehicle_id in self.vehicles:
                self.vehicles[vehicle_id]['route'] = applied
                self.vehicles[vehicle_id]['route_index'] = domain.getRouteIndex(vehicle_id)
            return {'status': 'applied', 'path': applied, 'previous_cost': old_cost, 'routing_cost': new_cost}
        except self.traci.TraCIException as exc:
            if remaining:
                self.aco.commit(vehicle_id, remaining, self.now)
            return self._reject(vehicle_id, route, 'sumo_rejection:' + str(exc))

    def search_vehicle(self, vehicle_id, budget=None):
        vehicle = self.vehicles.get(vehicle_id)
        if vehicle is None:
            return {'status': 'rejected', 'reason': 'vehicle_not_active'}
        if vehicle['class'] != self.network.vehicle_class or vehicle['constrained']:
            return {'status': 'rejected', 'reason': 'unsupported_or_constrained_trip'}
        if vehicle['edge'] not in self.network.roads:
            return {'status': 'rejected', 'reason': 'vehicle_in_intersection_or_off_network'}
        remaining = vehicle['route'][vehicle['route_index']:]
        self.aco.release(vehicle_id)
        if self.mode == 'dijkstra':
            result = self.aco.shortest_path(vehicle['edge'], vehicle['destination'], budget)
        else:
            result = self.aco.search(vehicle['edge'], vehicle['destination'], budget)
        self.metrics.search(result)
        self.metrics.decision(vehicle_id=vehicle_id, outcome='search', **asdict(result),
                              origin_observation=asdict(self.states[vehicle['edge']])
                              if vehicle['edge'] in self.states else None)
        if not result.path:
            self.aco.commit(vehicle_id, remaining, self.now)
            return {'status': 'failed', 'reason': result.failure_reason}
        return self._recommend(vehicle_id, result, remaining)

    def _recommend(self, vehicle_id, result, remaining=()):
        if self.broker:
            # Until a recommendation is delivered the car keeps (and is counted on) its current route.
            self.aco.commit(vehicle_id, remaining, self.now)
            self._recommendation_count += 1
            recommendation_id = str(self._recommendation_count)
            message = RouteRecommendationMessage(vehicle_id, self.now, result.path, result.estimated_time, recommendation_id)
            sent = self.broker.send(message, self.now)
            self.broker.advance(self.now)
            outcome = self._v2x_results.pop(recommendation_id, None)
            return outcome[1] if outcome else {'status': 'queued' if sent else 'dropped',
                                               'recommendation_id': recommendation_id,
                                               'recommendation_time': self.now}
        return self.apply_route(vehicle_id, result.path)

    def _receive_status(self, message):
        self.received_status[message.vehicle_id] = message

    def _receive_event(self, message):
        self.received_events[message.edge_id] = message

    def _receive_route(self, message):
        outcome = self.apply_route(message.vehicle_id, message.recommended_route)
        self._v2x_results[message.recommendation_id] = (message.timestamp, outcome)
        return outcome

    def _communicate(self):
        if not self.broker:
            return
        # Publish at routing epochs to keep communication proportional to policy work.
        if self.now >= self._next_communication:
            for vehicle in self.vehicles.values():
                self.broker.send(VehicleStatusMessage(vehicle['id'], self.now,
                                 (vehicle['x'], vehicle['y']), vehicle['speed'], vehicle['edge'],
                                 vehicle['destination']), self.now)
            for edge, state in self.states.items():
                if state.congestion >= self.config.routing.congestion_trigger:
                    self.broker.send(TrafficEventMessage(edge, state.congestion, 'congestion', self.now), self.now)
            self._next_communication = self.now + self.config.routing.evaluation_interval
        self.broker.advance(self.now)
        self.received_status = {key: value for key, value in self.received_status.items()
                                if key in self.vehicles and self.now - value.timestamp <= self.config.v2x.lifetime}
        self.received_events = {key: value for key, value in self.received_events.items()
                               if self.now - value.timestamp <= self.config.v2x.lifetime}
        self._v2x_results = {key: value for key, value in self._v2x_results.items()
                            if self.now - value[0] <= 2 * self.config.v2x.lifetime}

    def _evaluate(self):
        self.aco.begin_epoch(self.now)
        self.aco.refresh_forecast(self.vehicles.values(), self.now)
        started = time.perf_counter()
        candidates = self.policy.candidates(list(self.vehicles.values()), self.now, self.network, self.states, self.aco)
        for _, vehicle, _, ratio in candidates[:self.config.routing.max_searches]:
            budget = self.config.routing.evaluation_budget - (time.perf_counter() - started)
            if budget <= 0:
                break
            self.policy.evaluated(vehicle['id'], self.now, ratio)
            self.search_vehicle(vehicle['id'], budget)

    def step(self):
        self._assert_owner()
        if self.status != 'running':
            return False
        try:
            if self.pending == 0:
                self.status = 'completed'
                return False
            if self.now >= self.horizon:
                self.status = 'truncated'
                return False
            self.connection.simulationStep()
            self.now = self.connection.simulation.getTime()
            self._read_state()
            self._communicate()
            if self.mode in ROUTING_MODES and self.now >= self._next_evaluation:
                self._evaluate()
                self._next_evaluation = self.now + self.config.routing.evaluation_interval
            if self.pso is not None:
                if self.now >= self._next_signal:
                    self._optimize_signals()
                    self._next_signal = self.now + self.config.pso.interval
                self._actuate_signals()
            if self.display:
                self._display_step()
            self.pending = self.connection.simulation.getMinExpectedNumber()
            self.metrics.pending = self.pending
            if self.pending == 0:
                self.status = 'completed'
            elif self.now >= self.horizon:
                self.status = 'truncated'
            self.metrics.status = self.status
            return self.status == 'running'
        except Exception as exc:
            self.status, self.error = 'failed', str(exc)
            self.metrics.event('controller_error', message=str(exc))
            raise
        finally:
            self.metrics.flush()

    # ----- Dashboard extras: incidents, signal states and a sampled history -----
    def _mark_incidents(self):
        """A blocked road is reported to routing as fully congested at the travel-time cap."""
        routing = self.config.routing
        for edge in self.incidents:
            road, state = self.network.roads[edge], self.states[edge]
            travel = max(state.travel_time, road.free_flow_time * routing.max_time_ratio)
            self.states[edge] = replace(state, travel_time=travel, congestion=1.0,
                                        cost=travel * (1 + routing.congestion_weight)
                                        + routing.distance_weight * road.length / BASE_SPEED)

    def _busiest_edge_ahead(self):
        counts = {}
        for vehicle in self.vehicles.values():
            index = max(0, vehicle['route_index'])
            for edge in vehicle['route'][index + 1:index + 4]:
                if edge in self.network.roads and edge not in self.incidents:
                    counts[edge] = counts.get(edge, 0) + 1
        return max(sorted(counts), key=counts.get) if counts else None

    def add_incident(self, edge=None, duration=300.0, speed=1.0, budget=2.0, max_reroutes=25):
        """Block a road (lanes slowed to a crawl) and immediately re-plan the cars heading into it."""
        self._assert_owner()
        if self.status != 'running' or self.connection is None:
            return {'status': 'rejected', 'reason': 'simulation_not_running'}
        edge = edge or self._busiest_edge_ahead()
        if edge not in self.network.roads:
            return {'status': 'rejected', 'reason': 'unknown_or_internal_road'}
        if edge in self.incidents:
            self.incidents[edge]['until'] = self.now + duration
            return {'status': 'extended', 'edge': edge, 'until': self.now + duration}
        lanes = {}
        try:
            for number in range(self.connection.edge.getLaneNumber(edge)):
                lane = f'{edge}_{number}'
                lanes[lane] = self.connection.lane.getMaxSpeed(lane)
                self.connection.lane.setMaxSpeed(lane, speed)
        except self.traci.TraCIException as exc:
            for lane, original in lanes.items():
                self.connection.lane.setMaxSpeed(lane, original)
            return {'status': 'rejected', 'reason': 'sumo_rejection:' + str(exc)}
        shape = self.network.roads[edge].shape
        x, y = shape[len(shape) // 2] if len(shape) > 2 else (
            (shape[0][0] + shape[-1][0]) / 2, (shape[0][1] + shape[-1][1]) / 2)
        self.incidents[edge] = {'edge': edge, 'x': x, 'y': y, 'started': self.now,
                                'until': self.now + duration, 'lanes': lanes}
        self._mark_incidents()
        self.aco.update_costs(self.states)
        self.metrics.counters['incidents'] += 1
        self.metrics.event('incident', edge=edge, duration=duration)
        if self.broker:
            self.broker.send(TrafficEventMessage(edge, 1.0, 'incident', self.now), self.now)
        affected = []
        for vehicle_id, vehicle in self.vehicles.items():
            remaining = vehicle['route'][max(0, vehicle['route_index']):]
            if edge in remaining[1:] and vehicle['edge'] != edge:
                affected.append((remaining.index(edge), vehicle_id))
        outcomes, started = {}, time.perf_counter()
        for _, vehicle_id in sorted(affected)[:max_reroutes]:
            left = budget - (time.perf_counter() - started)
            if left <= 0:
                break
            status = self.search_vehicle(vehicle_id, left).get('status', 'failed')
            outcomes[status] = outcomes.get(status, 0) + 1
        self.metrics.counters['incident_reroutes'] += outcomes.get('applied', 0)
        return {'status': 'applied', 'edge': edge, 'until': self.now + duration,
                'affected': len(affected), 'outcomes': outcomes}

    def clear_incident(self, edge):
        incident = self.incidents.pop(edge, None)
        if incident is None:
            return False
        if self.connection is not None:
            for lane, original in incident['lanes'].items():
                try:
                    self.connection.lane.setMaxSpeed(lane, original)
                except self.traci.TraCIException as exc:
                    self.metrics.event('incident_clear_error', lane=lane, message=str(exc))
        self.metrics.event('incident_cleared', edge=edge)
        return True

    def clear_incidents(self):
        cleared = [edge for edge in list(self.incidents) if self.clear_incident(edge)]
        return {'status': 'cleared', 'edges': cleared}

    def _display_step(self):
        if self._signal_view:
            key = self.constants.TL_RED_YELLOW_GREEN_STATE
            results = self.connection.trafficlight.getAllSubscriptionResults()
            self._signal_states = {tls: values[key] for tls, values in results.items()
                                   if tls in self._signal_view and values.get(key)}
        for edge, incident in list(self.incidents.items()):
            if self.now >= incident['until']:
                self.clear_incident(edge)
        if self.now >= self._next_sample:
            self._next_sample = self.now + 5
            self.history.append(self._summary(compact=True))

    def _summary(self, compact=False):
        vehicles = list(self.vehicles.values())
        count = len(vehicles)
        counters, metrics = self.metrics.counters, self.metrics
        summary = {'t': self.now, 'active': count, 'arrived': len(metrics.arrived),
                   'speed_kmh': round(sum(v['speed'] for v in vehicles) / count * 3.6, 2) if count else 0,
                   'wait_s': round(sum(v['waiting'] for v in vehicles) / count, 2) if count else 0,
                   'halting': sum(state.halting for state in self.states.values()),
                   'reroutes': counters['reroutes'], 'pso_runs': counters['pso_runs'],
                   'signal_adjustments': counters['signal_phase_adjustments']}
        if compact:
            return summary
        searches = counters['successful_aco_routes'] + counters['failed_aco_searches']
        return {**summary, 'departed': len(metrics.departed), 'teleported': len(metrics.teleported),
                'searches': searches, 'rejected': counters['rejected_routes'],
                'unchanged': counters['unchanged_routes'], 'incidents': counters['incidents'],
                'incident_reroutes': counters['incident_reroutes'],
                'mean_search_ms': round(1000 * sum(metrics.search_times) / len(metrics.search_times), 1)
                if metrics.search_times else None}

    def display_snapshot(self):
        """Presentation layers for the cockpit; copies only plain values, never touches TraCI."""
        try:
            pheromone = self.aco.get_pheromone_snapshot(top_n=80)
        except (ValueError, ZeroDivisionError):
            pheromone = []
        return {'time': self.now, 'begin': self.begin, 'horizon': self.horizon, 'status': self.status,
                'mode': self.mode, 'summary': self._summary(), 'history': list(self.history),
                'completed_trips': self.metrics.completed,
                'congestion': [[edge, round(state.congestion, 2)] for edge, state in self.states.items()
                               if state.count and state.congestion >= 0.25],
                'pheromone': [[item['edge'], item['intensity']] for item in pheromone if item['intensity'] > 0],
                'signals': dict(self._signal_states),
                'reroutes': list(self.recent_reroutes)[-12:],
                'incidents': [{key: value for key, value in incident.items() if key != 'lanes'}
                              for incident in self.incidents.values()],
                'pso': {'enabled': self.pso is not None, 'coupled': bool(self.pso) and self.config.pso.aco_forecast,
                        'junctions': len(self.pso.ids) if self.pso else 0,
                        'history': list(self.pso.history[-60:]) if self.pso else [],
                        'score': self.pso.last_score if self.pso else None},
                'aco': {'crowding': self.config.aco.crowding, 'forecast': self.config.aco.forecast,
                        'signal_wait': self.config.aco.signal_wait},
                'v2x': bool(self.broker)}

    def preview(self, origin, destination):
        # A separate optimizer prevents previews changing controller pheromones/RNG.
        preview = ACOEngine(self.config.aco, self.config.seed)
        preview.set_network(self.network)
        preview.update_costs(self.states)
        preview.copy_memory(self.aco)
        result = preview.search(origin, destination)
        if not result.path:
            return {'error': result.failure_reason}
        path = list(result.path)
        details = [{'edge': edge, 'length_m': self.edge_lengths[edge],
                    'speed_kmh': self.states[edge].mean_speed * 3.6,
                    'congestion': 'High' if self.states[edge].congestion >= 0.7 else
                                  'Medium' if self.states[edge].congestion >= 0.3 else 'Low',
                    'vehicles_on_edge': self.states[edge].count} for edge in path]
        return {'origin': origin, 'destination': destination, 'path': path,
                'total_distance_m': sum(self.edge_lengths[edge] for edge in path),
                'total_eta_seconds': result.estimated_time, 'routing_cost': result.routing_cost,
                'edges_count': len(path), 'instructions': self.driver.generate_instructions(path),
                'edge_details': details, 'preview': True}

    def snapshot(self):
        return {'mode': 'live', 'status': self.status, 'error': self.error, 'time': self.now,
                'time_min': self.begin, 'time_max': self.horizon, 'bounds': self.network.bounds,
                'vehicles': list(self.vehicles.values()), 'metrics': self.metrics.snapshot(),
                'edge_times': dict(self.aco.edge_times),
                'pheromones': self.aco.get_pheromone_snapshot(),
                'crowding': self.aco.get_crowding_snapshot() if self.config.aco.crowding else [],
                'pso': {'enabled': self.pso is not None, 'coupled': self.config.pso.aco_forecast,
                        'junctions': len(self.pso.ids) if self.pso else 0,
                        'history': list(self.pso.history[-50:]) if self.pso else [],
                        'current_score': self.pso.last_score if self.pso else None},
                'v2x': self.broker.snapshot() if self.broker else {'enabled': False, 'events': []}}

    def close(self):
        if self._closed:
            return self.metrics.snapshot()
        if self.connection is not None:
            self._assert_owner()
            try:
                # Bound process waiting ourselves, including failed connections.
                self.connection.close(wait=False)
            except Exception as exc:
                self.status, self.error = 'failed', str(exc)
            self.connection = None
        if self._stdout is not None:
            if self._process is not None and self._process.poll() is None:
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
                        self._process.wait(timeout=5)
            self._stdout.close()
        if self.status in ('running', 'ready'):
            self.status = 'stopped'
        self.metrics.time = self.now
        if self.broker:
            self.broker.finish()
            for name, count in self.broker.counters.items():
                self.metrics.counters['v2x_' + name] = count
        self._closed = True
        return self.metrics.finalize(self.status, self.error, self.pending)

    def run(self):
        try:
            self.open()
            while self.step():
                pass
        except KeyboardInterrupt:
            self.status = 'stopped'
        except Exception as exc:
            self.status, self.error = 'failed', str(exc)
            self.metrics.event('run_failed', message=str(exc))
        finally:
            result = self.close()
        return result
