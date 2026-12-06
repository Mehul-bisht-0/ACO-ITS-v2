"""Import installed SUMO tools, with SUMO_HOME fallback; never install implicitly."""
import importlib
import os
from pathlib import Path
import shutil
import sys


def sumo_modules():
    try:
        return importlib.import_module('traci'), importlib.import_module('sumolib')
    except ImportError as original:
        home = os.environ.get('SUMO_HOME')
        executable = shutil.which('sumo')
        candidates = [Path(home) / 'tools'] if home else []
        if executable:
            candidates.append(Path(executable).resolve().parents[1] / 'tools')
        for directory in candidates:
            if directory.is_dir():
                sys.path.insert(0, str(directory))
                try:
                    return importlib.import_module('traci'), importlib.import_module('sumolib')
                except ImportError:
                    continue
        raise RuntimeError('TraCI/sumolib unavailable. Install compatible traci and sumolib '
                           'packages or set SUMO_HOME to your SUMO installation.') from original


def sumo_binary(gui=False, explicit=''):
    name = 'sumo-gui' if gui else 'sumo'
    if explicit:
        found = shutil.which(explicit)
        if found:
            return found
        raise RuntimeError(f'SUMO executable not found: {explicit}')
    found = shutil.which(name)
    if found:
        return found
    home = os.environ.get('SUMO_HOME')
    if home:
        candidate = Path(home) / 'bin' / (name + ('.exe' if os.name == 'nt' else ''))
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError('SUMO not installed or not discoverable. Add its bin directory to PATH '
                       'or set SUMO_HOME (or supply --binary).')
