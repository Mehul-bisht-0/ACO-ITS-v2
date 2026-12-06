"""Run the existing SUMO scenario with live ACO, original routes, or both."""
import argparse
import json
import logging
from pathlib import Path
import sys

from config.settings import LiveConfig, PROJECT_ROOT
from src.backend.controller.traci_controller import TraCIController
from src.backend.metrics.evaluator import compare_runs


def add_config_arguments(parser):
    parser.add_argument('--config', help='JSON configuration; keys match config/settings.py dataclasses')
    parser.add_argument('--sumocfg', help='Scenario .sumocfg path')
    parser.add_argument('--output-dir')
    parser.add_argument('--binary', help='SUMO executable path')
    parser.add_argument('--gui', action='store_true', default=None)
    parser.add_argument('--seed', type=int)
    parser.add_argument('--max-time', type=float, help='Absolute simulation horizon in seconds')
    parser.add_argument('--step-length', type=float)
    parser.add_argument('--fcd', action='store_true', default=None)
    parser.add_argument('--v2x', action='store_true', default=None)
    parser.add_argument('--emissions', action='store_true', default=None, help='Record CO2 per trip (SUMO emissions device)')
    parser.add_argument('--set', action='append', default=[], metavar='GROUP.PARAM=JSON',
                        help='Override any setting, e.g. --set aco.ants=40 --set v2x.delay=1.0')


def config_from_args(args):
    values = LiveConfig().to_dict()
    if args.config:
        path = Path(args.config).resolve()
        supplied = json.loads(path.read_text(encoding='utf-8'))
        for key, value in supplied.items():
            if key in ('aco', 'routing', 'v2x', 'pso'):
                values[key].update(value)
            else:
                values[key] = value
        for key in ('sumocfg', 'output_dir'):
            if key in supplied:
                if not isinstance(supplied[key], str):
                    raise ValueError(f'{key} must be a path string')
                values[key] = str((path.parent / supplied[key]).resolve())
    for key in ('sumocfg', 'output_dir', 'binary', 'gui', 'seed', 'max_time', 'step_length', 'fcd', 'emissions'):
        value = getattr(args, key, None)
        if value is not None:
            values[key] = value
    if args.v2x is not None:
        values['v2x']['enabled'] = args.v2x
    for assignment in args.set:
        name, separator, raw = assignment.partition('=')
        if not separator:
            raise ValueError('--set requires NAME=JSON')
        parts = name.split('.')
        target = values
        for part in parts[:-1]:
            if part not in target or not isinstance(target[part], dict):
                raise ValueError(f'Unknown setting: {name}')
            target = target[part]
        if parts[-1] not in target:
            raise ValueError(f'Unknown setting: {name}')
        target[parts[-1]] = json.loads(raw)
    config = LiveConfig.from_dict(values)
    for key in ('sumocfg', 'output_dir'):
        path = Path(getattr(config, key))
        setattr(config, key, str((PROJECT_ROOT / path).resolve() if not path.is_absolute() else path.resolve()))
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['aco', 'baseline', 'dijkstra', 'sumo', 'compare'], default='aco',
                        help='aco: live ACO routing; baseline: original routes; dijkstra: exact shortest-time '
                             'rerouting; sumo: SUMO built-in rerouting; compare: baseline then aco')
    add_config_arguments(parser)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    try:
        config = config_from_args(args)
        if args.mode == 'compare':
            config.v2x.enabled = False
            baseline = TraCIController(config, 'baseline').run()
            aco = TraCIController(config, 'aco').run()
            path = Path(aco['output_directory']) / 'comparison.json'
            result = compare_runs(baseline, aco, path)
            print(json.dumps({'comparison_file': str(path), 'differences': result['differences'],
                              'baseline_status': baseline['status'], 'aco_status': aco['status']}, indent=2))
            return 1 if 'failed' in (baseline['status'], aco['status']) else 0
        result = TraCIController(config, args.mode).run()
        print(json.dumps(result, indent=2))
        return 1 if result['status'] == 'failed' else 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'ACO-ITS: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
