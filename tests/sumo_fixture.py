from pathlib import Path
import shutil
import subprocess
from src.backend.sumo.runtime import sumo_binary

FIXTURES = Path(__file__).parent / 'fixtures'


def make_scenario(directory, traffic_lights=()):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    netconvert = shutil.which('netconvert')
    if not netconvert:
        executable = Path(sumo_binary())
        netconvert = str(executable.with_name('netconvert' + executable.suffix))
    subprocess.run([netconvert, '--node-files', str(FIXTURES / 'nodes.nod.xml'),
                    '--edge-files', str(FIXTURES / 'edges.edg.xml'),
                    '--connection-files', str(FIXTURES / 'connections.con.xml'),
                    '--no-turnarounds', 'true', '--output-file', str(directory / 'network.net.xml')]
                   + (['--tls.set', ','.join(traffic_lights)] if traffic_lights else []),
                   check=True, capture_output=True, text=True)
    shutil.copyfile(FIXTURES / 'routes.rou.xml', directory / 'routes.rou.xml')
    path = directory / 'simulation.sumocfg'
    path.write_text('<configuration><input><net-file value="network.net.xml"/>'
                    '<route-files value="routes.rou.xml"/></input>'
                    '<time><begin value="0"/><end value="120"/></time></configuration>', encoding='utf-8')
    return path
