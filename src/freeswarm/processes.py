"""Import the same FreeSwarm sources in the separate evaluator interpreter."""

import os
from pathlib import Path

import bench


def child_env():
    roots = (Path(__file__).resolve().parents[1], Path(bench.__file__).resolve().parents[1])
    paths = list(dict.fromkeys(map(str, roots)))
    if os.environ.get('PYTHONPATH'):
        paths.append(os.environ['PYTHONPATH'])
    return {**os.environ, 'PYTHONPATH': os.pathsep.join(paths)}
