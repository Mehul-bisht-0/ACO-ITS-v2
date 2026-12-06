"""Existing dashboard APIs with explicit live and historical replay modes."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import random
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from config.settings import LiveConfig, PROJECT_ROOT, DATA_DIR
from src.backend.controller.live_service import LiveService
from src.backend.core.driver_model import DriverModel


class IncidentRequest(BaseModel):
    edge: str | None = None
    duration: float = Field(default=300.0, gt=0, le=7200)


class ControlRequest(BaseModel):
    action: str
    speed: float | None = Field(default=None, gt=0, le=100)


def create_app(config=None, replay=False, speed=1.0):
    config = config or LiveConfig()
    service = None if replay else LiveService(config, speed)
    replay_engine = None
    rng = random.Random(config.seed)

    @asynccontextmanager
    async def lifespan(app):
        nonlocal replay_engine
        try:
            if replay:
                from src.backend.core.traffic_engine import TrafficEngine
                replay_engine = TrafficEngine()
                def load():
                    from src.backend.network.graph_builder import scenario_paths
                    scenario, net, _, _ = scenario_paths(config.sumocfg)
                    replay_engine.load_trajectories(str(scenario.parent / 'trajectories_full.csv'))
                    replay_engine.load_network(str(net))
                    # Original inline routes are used only for replay destinations/advice.
                    import xml.etree.ElementTree as ET
                    routes = ET.parse(scenario).getroot().find('./input/route-files')
                    if routes is not None:
                        for filename in routes.get('value', '').split(','):
                            replay_engine.load_routes(str(scenario.parent / filename.strip()))
                    if not hasattr(replay_engine, 'trajectories'):
                        raise RuntimeError('Replay requires trajectories_full.csv alongside the scenario')
                await asyncio.to_thread(load)
            else:
                await asyncio.to_thread(service.start)
            yield
        finally:
            if service:
                await asyncio.to_thread(service.stop)

    app = FastAPI(title='ACO-ITS v2', lifespan=lifespan)
    app.state.service = service

    def snapshot(*fields, vehicle_id=None):
        state = service.snapshot(*fields, 'bounds', 'error', vehicle_id=vehicle_id)
        if 'bounds' not in state:
            raise HTTPException(503, state.get('error') or 'Controller starting')
        return state

    def replay_vehicles(timestep):
        return replay_engine.get_vehicles_at(timestep)

    def submit(kind, **values):
        if replay:
            raise HTTPException(409, 'Live control is unavailable in historical replay mode')
        try:
            return service.submit(kind, **values)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.get('/api/meta')
    async def meta():
        if replay:
            bounds = (replay_engine.x_min, replay_engine.y_min, replay_engine.x_max, replay_engine.y_max)
            values = {'mode': 'replay', 'status': 'ready', 'time': replay_engine.min_time,
                      'time_min': replay_engine.min_time, 'time_max': replay_engine.max_time}
        else:
            state = snapshot('mode', 'status', 'time', 'time_min', 'time_max', 'speed')
            bounds = state['bounds']
            values = {key: state[key] for key in ('mode', 'status', 'time', 'time_min', 'time_max', 'error', 'speed')}
        return {**values, 'x_min': bounds[0], 'y_min': bounds[1], 'x_max': bounds[2], 'y_max': bounds[3]}

    @app.get('/api/vehicles')
    async def vehicles(timestep: float = 0, compact: bool = False):
        if replay:
            values, closest = replay_vehicles(timestep)
            return {'mode': 'replay', 'timestep': closest, 'vehicles': values}
        if compact:
            frame = service.dashboard_frame()
            if frame is None:
                raise HTTPException(503, 'Controller starting')
            return Response(content=frame, media_type='application/json')
        state = snapshot('time', 'status', 'vehicles', 'metrics')
        return {'mode': 'live', 'timestep': state['time'], 'status': state['status'],
                'error': state['error'], 'vehicles': state['vehicles'], 'metrics': state['metrics']}

    @app.get('/api/network-geometry')
    async def geometry():
        if replay:
            return {'edges': [{'id': edge, 'shape': shape, 'length': replay_engine.edge_lengths[edge]}
                              for edge, shape in replay_engine.edge_shapes.items()]}
        snapshot('bounds')
        return service.geometry

    @app.get('/api/edges')
    async def edges():
        values = sorted(replay_engine.edge_lengths) if replay else sorted(edge['id'] for edge in service.geometry['edges'])
        return {'edges': values, 'count': len(values)}

    @app.get('/api/random-trip')
    async def random_trip():
        if replay:
            routes = [route for route in replay_engine.true_routes.values() if len(route) >= 2]
            if not routes:
                raise HTTPException(503, 'No original routes loaded')
            route = rng.choice(routes)
        else:
            state = snapshot('vehicles')
            routes = [vehicle['route'][vehicle['route_index']:] for vehicle in state['vehicles']
                      if vehicle['class'] == 'passenger' and vehicle['route_index'] >= 0
                      and len(vehicle['route']) - vehicle['route_index'] >= 2 and not vehicle['edge'].startswith(':')]
            if routes:
                route = rng.choice(routes)
            else:
                # Worker-owned topology is immutable; reading legal adjacency is safe.
                adjacency = service.controller.network.adjacency
                sources = [edge for edge, neighbors in adjacency.items() if neighbors]
                if not sources:
                    raise HTTPException(503, 'Network has no connected roads')
                source = rng.choice(sorted(sources))
                route = [source, rng.choice(sorted(adjacency[source]))]
        return {'origin': route[0], 'destination': route[-1]}

    @app.get('/api/route-plan')
    async def route_plan(origin: str, destination: str, timestep: float = 0):
        if not replay:
            request_id = submit('preview', origin=origin, destination=destination)
            record = await asyncio.to_thread(service.wait, request_id)
            if record is None:
                raise HTTPException(503, 'Preview request expired from request history')
            if record['status'] == 'pending':
                return JSONResponse(status_code=202, content={'error': 'Preview pending', 'request_id': request_id})
            return record['result']
        current, _ = replay_vehicles(timestep)
        replay_engine.aco.update_congestion(current)
        result = replay_engine.get_route_for_driver(origin, destination)
        if not result:
            return {'error': 'No complete ACO route found'}
        path = result['path']
        return {'origin': origin, 'destination': destination, 'path': path,
                'total_distance_m': sum(replay_engine.edge_lengths[e] for e in path),
                'total_eta_seconds': result['estimated_time'], 'edges_count': len(path),
                'instructions': DriverModel(replay_engine).generate_instructions(path),
                'edge_details': [{'edge': e, 'length_m': replay_engine.edge_lengths[e],
                                  'speed_kmh': replay_engine.edge_lengths[e] / replay_engine.aco._travel_time(e) * 3.6,
                                  'vehicles_on_edge': replay_engine.aco.edge_congestion.get(e, 0),
                                  'congestion': 'High' if replay_engine.aco.edge_congestion.get(e, 0) > 5 else
                                                'Medium' if replay_engine.aco.edge_congestion.get(e, 0) > 2 else 'Low'} for e in path],
                'preview': True, 'source': result.get('source', 'aco')}

    @app.get('/api/driver-advice/{vehicle_id}')
    async def driver_advice(vehicle_id: str, timestep: float = 0):
        if replay:
            current, _ = replay_vehicles(timestep)
            vehicle = next((v for v in current if str(v['id']) == vehicle_id), None)
            if vehicle is None:
                raise HTTPException(404, 'Vehicle not present at requested replay time')
            origin = vehicle['lane'].rsplit('_', 1)[0]
            route = replay_engine.true_routes.get(vehicle_id, [])
            path = route[route.index(origin):] if origin in route else []
            return {'vehicle_id': vehicle_id, 'origin': origin, 'destination': route[-1] if route else None,
                    'path': path, 'instructions': DriverModel(replay_engine).generate_instructions(path)}
        state = snapshot('vehicles', 'edge_times', vehicle_id=vehicle_id)
        vehicle = next((v for v in state['vehicles'] if v['id'] == vehicle_id), None)
        if vehicle is None:
            raise HTTPException(404, 'Vehicle no longer active')
        path = vehicle['route'][max(0, vehicle['route_index']):]
        # Reuse the existing turn generator with immutable snapshot costs/geometry.
        view = SimpleNamespace(**service.driver_geometry,
                               aco=SimpleNamespace(_travel_time=lambda edge: state['edge_times'].get(edge, 0)))
        instructions = DriverModel(view).generate_instructions(path)
        return {'vehicle_id': vehicle_id, 'origin': vehicle['edge'], 'destination': vehicle['destination'],
                'path': path, 'instructions': instructions}

    @app.get('/api/optimize')
    async def optimize(timestep: float = 0):
        if replay:
            return replay_engine.run_optimization(timestep)
        state = snapshot('time', 'vehicle_count', 'metrics', 'pso')
        live_pso = (state.get('pso') or {}).get('enabled', False)
        return {'timestep': state['time'], 'vehicle_count': state['vehicle_count'],
                'aco': state['metrics']['counters'],
                'pso': {'advisory': not live_pso, 'automatic_live_actuation': live_pso,
                        'coupled_with_aco': bool((state.get('pso') or {}).get('coupled')) and live_pso}}

    @app.get('/api/pheromones')
    async def pheromones():
        if replay:
            return {'pheromones': replay_engine.aco.get_pheromone_snapshot()}
        state = snapshot('pheromones', 'crowding')
        return {'pheromones': state['pheromones'], 'crowding': state.get('crowding', [])}

    @app.get('/api/convergence')
    async def convergence():
        if replay:
            pso = replay_engine.pso
            score = pso.global_best_score
            return {'history': pso.get_convergence(), 'current_score': score if score != float('inf') else 0}
        pso = snapshot('pso').get('pso') or {}
        if pso.get('enabled'):
            return {'history': pso['history'], 'current_score': pso['current_score'], 'advisory': False}
        return {'history': [], 'current_score': None, 'advisory': True}

    @app.post('/api/simulation/control', status_code=202)
    async def control(request: ControlRequest):
        if request.action not in ('resume', 'start', 'pause', 'stop', 'speed', 'restart'):
            raise HTTPException(400, 'Unknown control action')
        if request.action == 'speed' and request.speed is None:
            raise HTTPException(400, 'Speed action requires speed')
        return {'request_id': submit('control', action=request.action, speed=request.speed)}

    @app.post('/api/vehicles/{vehicle_id}/reroute', status_code=202)
    async def reroute(vehicle_id: str):
        return {'request_id': submit('reroute', vehicle_id=vehicle_id)}

    @app.get('/api/requests/{request_id}')
    async def request_status(request_id: str):
        if replay:
            raise HTTPException(409, 'No live request queue in replay mode')
        record = service.request(request_id)
        if record is None:
            raise HTTPException(404, 'Request unknown or evicted from bounded history')
        return record

    @app.get('/api/insights')
    async def insights():
        if replay:
            raise HTTPException(409, 'Live insights are unavailable in historical replay mode')
        frame = service.insights_frame()
        if frame is None:
            raise HTTPException(503, 'Controller starting')
        return Response(content=frame, media_type='application/json')

    @app.get('/api/signals')
    async def signals():
        return {'signals': [] if replay else service.signals}

    async def wait_for(request_id):
        record = await asyncio.to_thread(service.wait, request_id, 15)
        if record is None:
            raise HTTPException(503, 'Request expired from request history')
        if record['status'] == 'pending':
            return JSONResponse(status_code=202, content={'status': 'pending', 'request_id': request_id})
        return record['result']

    @app.post('/api/incidents')
    async def add_incident(request: IncidentRequest):
        return await wait_for(submit('incident', edge=request.edge, duration=request.duration))

    @app.delete('/api/incidents')
    async def clear_incidents():
        return await wait_for(submit('clear_incidents'))

    @app.get('/api/metrics')
    async def metrics():
        return {'mode': 'replay', 'measured_live_metrics': None} if replay else snapshot('metrics')['metrics']

    @app.get('/api/v2x')
    async def v2x():
        return {'enabled': False, 'mode': 'replay', 'events': []} if replay else snapshot('v2x')['v2x']

    frontend = PROJECT_ROOT / 'src' / 'frontend'
    app.mount('/', StaticFiles(directory=str(frontend), html=True), name='frontend')
    return app


app = create_app()
