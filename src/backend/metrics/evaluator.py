from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid
import xml.etree.ElementTree as ET


def mean(values):
    return sum(values) / len(values) if values else None


class RunMetrics:
    def __init__(self, config, mode):
        name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + mode + '-' + uuid.uuid4().hex[:8]
        self.directory = Path(config.output_dir).resolve() / name
        self.directory.mkdir(parents=True, exist_ok=False)
        self.mode = mode
        self.counters = Counter()
        self.departed, self.arrived, self.removed, self.teleported = set(), set(), set(), set()
        self.search_times = []
        self.speed_sum = self.vehicle_samples = self.congestion_sum = self.steps = 0
        self.time = 0.0
        self.status = 'ready'
        self.error = None
        self.completed = None
        self.pending = None
        (self.directory / 'config.json').write_text(json.dumps(config.to_dict(), indent=2), encoding='utf-8')
        self._step_file = (self.directory / 'traffic_steps.csv').open('w', newline='', encoding='utf-8')
        self._steps = csv.DictWriter(self._step_file, fieldnames=[
            'time', 'active_vehicles', 'departed', 'arrived', 'mean_speed_m_s',
            'mean_active_edge_congestion', 'halting_vehicles', 'reroutes'])
        self._steps.writeheader()
        self._decisions = (self.directory / 'routing_decisions.jsonl').open('w', encoding='utf-8')
        self._events = (self.directory / 'events.jsonl').open('w', encoding='utf-8', buffering=65536)
        self._closed = False

    def event(self, kind, **values):
        if not self._closed:
            self._events.write(json.dumps({'time': self.time, 'kind': kind, **values}, allow_nan=False) + '\n')

    def decision(self, **values):
        self._decisions.write(json.dumps({'time': self.time, **values}, allow_nan=False) + '\n')

    def flush(self):
        """Persist a simulation tick in batches, including all V2X events."""
        if not self._closed:
            for output in (self._step_file, self._decisions, self._events):
                output.flush()

    def search(self, result):
        self.counters['successful_aco_routes' if result.path else 'failed_aco_searches'] += 1
        self.search_times.append(result.computation_time)

    def observe(self, now, vehicles, states, departed, arrived, removed, teleported):
        self.time = now
        self.departed.update(departed)
        self.arrived.update(arrived)
        self.removed.update(removed)
        self.teleported.update(teleported)
        speeds = [vehicle['speed'] for vehicle in vehicles]
        active_congestion = [state.congestion for state in states.values() if state.count]
        congestion = mean(active_congestion)
        self.speed_sum += sum(speeds)
        self.vehicle_samples += len(speeds)
        self.congestion_sum += congestion or 0
        self.steps += 1
        self._steps.writerow({'time': now, 'active_vehicles': len(vehicles),
                              'departed': len(departed), 'arrived': len(arrived),
                              'mean_speed_m_s': mean(speeds), 'mean_active_edge_congestion': congestion,
                              'halting_vehicles': sum(state.halting for state in states.values()),
                              'reroutes': self.counters['reroutes']})

    def snapshot(self):
        counters = dict(self.counters)
        for name in ('successful_aco_routes', 'failed_aco_searches', 'reroutes', 'rejected_routes'):
            counters.setdefault(name, 0)
        return {'mode': self.mode, 'status': self.status, 'simulation_time': self.time,
                'pending_expected_vehicles': self.pending,
                'truncated': self.status in ('truncated', 'stopped', 'failed'),
                'output_directory': str(self.directory), 'error': self.error,
                'departed': len(self.departed), 'arrived': len(self.arrived),
                'throughput_vehicles': len(self.arrived), 'removed': len(self.removed),
                'teleported': len(self.teleported),
                'unfinished': len(self.departed - self.arrived - self.removed),
                'mean_observed_speed_m_s': self.speed_sum / self.vehicle_samples if self.vehicle_samples else None,
                'mean_active_edge_congestion': self.congestion_sum / self.steps if self.steps else None,
                'mean_route_computation_seconds': mean(self.search_times),
                'counters': counters, 'completed_trip_metrics': self.completed}

    def finalize(self, status, error=None, pending=None):
        if self._closed:
            return self.snapshot()
        self.status, self.error = status, error
        self.pending = pending
        durations, waiting, lengths, speeds, co2 = [], [], [], [], []
        path = self.directory / 'tripinfo.xml'
        if path.exists():
            try:
                for _, element in ET.iterparse(path, events=('end',)):
                    if element.tag == 'tripinfo':
                        if float(element.get('arrival', '-1')) >= 0:
                            duration = float(element.get('duration', '0'))
                            length = float(element.get('routeLength', '0'))
                            durations.append(duration)
                            waiting.append(float(element.get('waitingTime', '0')))
                            lengths.append(length)
                            if duration > 0:
                                speeds.append(length / duration)
                            emissions = element.find('emissions')
                            if emissions is not None:
                                co2.append(float(emissions.get('CO2_abs', '0')))
                        element.clear()
                self.completed = {'count': len(durations), 'average_travel_time_s': mean(durations),
                                  'average_waiting_time_s': mean(waiting), 'average_route_length_m': mean(lengths),
                                  'average_trip_speed_m_s': mean(speeds)}
                if co2:
                    # SUMO reports CO2_abs in milligrams per trip.
                    self.completed.update(average_co2_g=mean(co2) / 1e3, total_co2_kg=sum(co2) / 1e6)
            except (ET.ParseError, ValueError) as exc:
                self.event('tripinfo_parse_error', message=str(exc))
        result = self.snapshot()
        result['pending_expected_vehicles'] = pending
        result['truncated'] = status in ('truncated', 'stopped', 'failed')
        (self.directory / 'metrics.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
        self._step_file.close()
        self._decisions.close()
        self._events.close()
        self._closed = True
        return result


def compare_runs(baseline, aco, path):
    names = ('average_travel_time_s', 'average_waiting_time_s', 'average_route_length_m', 'average_trip_speed_m_s',
             'average_co2_g')
    differences = {}
    for name in names:
        before = (baseline.get('completed_trip_metrics') or {}).get(name)
        after = (aco.get('completed_trip_metrics') or {}).get(name)
        differences[name] = {'baseline': before, 'aco': after,
                             'aco_minus_baseline': after - before if before is not None and after is not None else None}
    result = {'baseline': baseline, 'aco': aco, 'differences': differences,
              'interpretation': 'Completed-trip averages may describe different populations. '
                                'Inspect completion, unfinished and teleport counts before interpreting differences.'}
    Path(path).write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
    return result
