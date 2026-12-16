"""Wait for each submission, then audit and grade it."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time

from bench.pandoc.score import EVALUATOR

from .artifacts import status
from .processes import child_env


def finish(arm, evaluator):
    while not (arm / 'candidate.json').is_file():
        time.sleep(10)
    commands = {
        'audit': [sys.executable, '-m', 'freeswarm', 'audit', str(arm)],
        'score': [sys.executable, '-m', 'freeswarm', 'score', str(arm),
                  '--evaluator', str(evaluator)],
    }
    processes = {}
    for name, command in commands.items():
        with (arm / (name + '.log')).open('wb') as log:
            processes[name] = subprocess.Popen(command, env=child_env(), stdout=log, stderr=subprocess.STDOUT)
    results = {job: process.wait() for job, process in processes.items()}
    status('finished_analysis', arm=arm.name, exits=results)
    return all(code == 0 for code in results.values())


def add_arguments(parser):
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--evaluator', type=Path, default=EVALUATOR)


def execute(args):
    manifest = json.loads((args.run_dir / 'manifest.json').read_text())
    if manifest.get('preflight_only'):
        args.command_parser.error('a preflight does not produce submissions')
    arms = manifest['arms']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda arm: finish(args.run_dir.resolve() / arm['name'], args.evaluator), arms))
    return 0 if all(results) else 1
