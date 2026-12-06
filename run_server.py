"""Serve the existing dashboard with one live TraCI owner, or historical replay."""
import argparse
import sys

from main import add_config_arguments, config_from_args


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', action='store_true')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--speed', type=float, default=1.0)
    add_config_arguments(parser)
    args = parser.parse_args(argv)
    try:
        from src.backend.api.main import create_app
        import uvicorn
        app = create_app(config_from_args(args), replay=args.replay, speed=args.speed)
        uvicorn.run(app, host=args.host, port=args.port, reload=False, workers=1)
        return 0
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        print(f'ACO-ITS server: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
