"""Run one SUMO scenario under each method and tabulate the measured results.

Variants follow the planned-changes one-pager: three baselines (no rerouting,
Dijkstra, SUMO's built-in rerouting), the original ACO, live PSO alone, the new
ACO + PSO setup, and that setup with change 1 (crowding pheromone) or change 3
(ACO-PSO coupling) turned off. Every run records CO2 through SUMO's emissions device.

    python run_experiments.py --max-time 900
    python run_experiments.py --variants no_rerouting aco_pso --jobs 2 --max-time 900
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import copy
import csv
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

from config.settings import LiveConfig
from main import add_config_arguments, config_from_args

NEW_SETUP = {'aco': {'guidance': 'heuristic', 'pheromone_scope': 'zone', 'crowding': True,
                     'adaptive_evaporation': True, 'forecast': True, 'signal_wait': True},
             'pso': {'enabled': True, 'aco_forecast': True}}


def merged(base, override):
    result = copy.deepcopy(base)
    for key, value in override.items():
        result[key] = merged(result.get(key, {}), value) if isinstance(value, dict) else value
    return result


VARIANTS = {
    'no_rerouting': ('baseline', {}),
    'dijkstra': ('dijkstra', {}),
    'sumo_rerouting': ('sumo', {}),
    'aco_original': ('aco', {}),
    'pso_only': ('baseline', {'pso': {'enabled': True}}),
    'aco_pso': ('aco', NEW_SETUP),
    'aco_pso_no_crowding': ('aco', merged(NEW_SETUP, {'aco': {'crowding': False}})),
    'aco_pso_no_coupling': ('aco', merged(NEW_SETUP, {'aco': {'signal_wait': False}, 'pso': {'aco_forecast': False}})),
}
COLUMNS = ('variant', 'mode', 'status', 'simulation_time', 'departed', 'arrived', 'unfinished', 'teleported',
           'average_travel_time_s', 'average_waiting_time_s', 'average_route_length_m', 'average_co2_g',
           'total_co2_kg', 'reroutes', 'pso_runs', 'output_directory')


def run_variant(name, mode, values):
    # Imported here so worker processes start cleanly on Windows.
    from src.backend.controller.traci_controller import TraCIController
    result = TraCIController(LiveConfig.from_dict(values), mode).run()
    trips = result.get('completed_trip_metrics') or {}
    row = {'variant': name, 'mode': mode, **{key: result.get(key) for key in COLUMNS if key in result}}
    row.update({key: trips.get(key) for key in COLUMNS if key in trips})
    row['reroutes'] = result['counters'].get('reroutes', 0)
    row['pso_runs'] = result['counters'].get('pso_runs', 0)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--variants', nargs='+', choices=list(VARIANTS), default=list(VARIANTS))
    parser.add_argument('--jobs', type=int, default=1, help='Simulations to run in parallel')
    add_config_arguments(parser)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(message)s')
    try:
        base = config_from_args(args).to_dict()
    except (OSError, ValueError) as exc:
        print(f'ACO-ITS: {exc}', file=sys.stderr)
        return 1
    base['emissions'] = True
    base['v2x']['enabled'] = False
    jobs = [(name, VARIANTS[name][0], merged(base, VARIANTS[name][1])) for name in args.variants]
    with ProcessPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        rows = list(pool.map(run_variant, *zip(*jobs)))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output = Path(base['output_dir']) / f'experiments-{stamp}'
    output.mkdir(parents=True, exist_ok=True)
    with (output / 'summary.csv').open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    (output / 'summary.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    for row in rows:
        values = {key: (f'{value:.1f}' if isinstance(value, float) else value) for key, value in row.items()}
        print('{variant:22} {status:9} arrived={arrived} unfinished={unfinished} travel={average_travel_time_s}s '
              'wait={average_waiting_time_s}s co2={average_co2_g}g'.format(**{key: values.get(key) for key in COLUMNS}))
    print(f'Summary: {output / "summary.csv"}')
    return 1 if any(row['status'] == 'failed' for row in rows) else 0


if __name__ == '__main__':
    raise SystemExit(main())
