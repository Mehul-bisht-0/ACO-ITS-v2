"""Dashboard worker: only this thread touches its controller/TraCI connection."""
from collections import OrderedDict
import copy
import queue
import threading
import time
import uuid

from src.backend.controller.traci_controller import TraCIController


class LiveService:
    def __init__(self, config, speed=1.0):
        if not 0 < speed <= 100:
            raise ValueError('Dashboard speed must be in (0, 100]')
        self.config, self.speed = config, speed
        self.lock = threading.RLock()
        self.commands = queue.Queue(maxsize=100)
        self.requests = OrderedDict()
        self.changed = threading.Event()
        self.ready = threading.Event()
        self.shutdown = threading.Event()
        self.thread = None
        self.controller = None
        self.paused = True
        self.finished = False
        self.geometry = None
        self._snapshot = {'mode': 'live', 'status': 'starting', 'error': None, 'vehicles': [],
                          'time': 0, 'metrics': {}, 'v2x': {'enabled': False, 'events': []}}
        self.pending_recommendations = {}

    def start(self):
        self.thread = threading.Thread(target=self._run, name='aco-its-traci-owner', daemon=True)
        self.thread.start()
        if not self.ready.wait(timeout=30):
            self.stop()
            raise RuntimeError('Live controller startup timed out')
        if self.snapshot()['status'] == 'failed':
            raise RuntimeError(self.snapshot()['error'])

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self._snapshot)

    def _publish(self):
        snapshot = self.controller.snapshot()
        snapshot['status'] = 'paused' if self.paused and self.controller.status == 'running' else self.controller.status
        snapshot['speed'] = self.speed
        snapshot['metrics']['status'] = snapshot['status']
        with self.lock:
            self._snapshot = copy.deepcopy(snapshot)

    def submit(self, kind, **values):
        if self.thread is None or not self.thread.is_alive() or self.shutdown.is_set():
            raise RuntimeError('Live controller worker unavailable')
        request_id = uuid.uuid4().hex
        with self.lock:
            while len(self.requests) >= 256:
                terminal = next((key for key, value in self.requests.items() if value['status'] != 'pending'), None)
                if terminal is None:
                    raise RuntimeError('Too many pending controller requests')
                self.requests.pop(terminal)
            self.requests[request_id] = {'request_id': request_id, 'status': 'pending', 'result': None}
            try:
                self.commands.put_nowait((request_id, kind, values))
            except queue.Full:
                self.requests.pop(request_id)
                raise RuntimeError('Controller command queue full') from None
        self.changed.set()
        return request_id

    def request(self, request_id):
        with self.lock:
            return copy.deepcopy(self.requests.get(request_id))

    def wait(self, request_id, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            record = self.request(request_id)
            if not record or record['status'] != 'pending':
                return record
            self.shutdown.wait(0.05)
        return self.request(request_id)

    def _complete(self, request_id, result, failed=False):
        with self.lock:
            if request_id in self.requests:
                self.requests[request_id].update(status='failed' if failed else 'completed', result=result)

    def _process_commands(self):
        for _ in range(5):
            try:
                request_id, kind, values = self.commands.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == 'preview':
                    result = self.controller.preview(values['origin'], values['destination'])
                elif kind == 'reroute':
                    if self.finished:
                        result = {'status': 'rejected', 'reason': 'simulation_ended'}
                    else:
                        result = self.controller.search_vehicle(values['vehicle_id'])
                        if result.get('status') == 'queued':
                            self.pending_recommendations[request_id] = (result['recommendation_id'], result['recommendation_time'])
                            continue
                elif kind == 'control':
                    action = values['action']
                    if action in ('resume', 'start'):
                        if self.finished:
                            raise ValueError('Simulation ended; restart the server for a new run')
                        self.paused = False
                    elif action == 'pause':
                        self.paused = True
                    elif action == 'stop':
                        self.shutdown.set()
                    elif action == 'speed':
                        speed = float(values['speed'])
                        if not 0 < speed <= 100:
                            raise ValueError('Speed must be in (0, 100]')
                        self.speed = speed
                    else:
                        raise ValueError('Unknown controller action')
                    result = {'status': 'accepted', 'action': action, 'speed': self.speed}
                else:
                    raise ValueError('Unknown controller command')
                self._complete(request_id, result)
            except Exception as exc:
                self._complete(request_id, {'error': str(exc)}, failed=True)
        for request_id, key in list(self.pending_recommendations.items()):
            delivered = self.controller._v2x_results.pop(key[0], None)
            outcome = delivered[1] if delivered else None
            if outcome is None and (self.finished or self.controller.now - key[1] > self.config.v2x.lifetime):
                outcome = {'status': 'expired', 'reason': 'recommendation_not_delivered_before_expiry'}
            if outcome is not None:
                self._complete(request_id, outcome)
                self.pending_recommendations.pop(request_id)

    def _run(self):
        try:
            self.controller = TraCIController(self.config)
            self.controller.open()
            self.geometry = {'edges': [{'id': edge, 'shape': road.shape, 'length': road.length}
                                       for edge, road in self.controller.network.roads.items()]}
            self._publish()
            self.ready.set()
            next_step = time.monotonic()
            while not self.shutdown.is_set():
                self.changed.clear()
                self._process_commands()
                if not self.paused and not self.finished and not self.shutdown.is_set():
                    if time.monotonic() >= next_step:
                        if not self.controller.step():
                            self.finished = True
                            self.controller.close()
                        next_step = time.monotonic() + self.config.step_length / self.speed
                else:
                    next_step = time.monotonic()
                self._publish()
                if not self.commands.empty():
                    continue
                wait = max(0, next_step - time.monotonic()) if not self.paused and not self.finished else 2
                self.changed.wait(timeout=min(wait, 2))
        except Exception as exc:
            with self.lock:
                self._snapshot['status'] = 'failed'
                self._snapshot['error'] = str(exc)
        finally:
            if self.controller is not None:
                self.controller.close()
                self.finished = True
                self._process_commands()
                self._publish()
            with self.lock:
                for record in self.requests.values():
                    if record['status'] == 'pending':
                        record.update(status='failed', result={'error': 'Controller stopped'})
            self.ready.set()

    def stop(self):
        self.shutdown.set()
        self.changed.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=15)
