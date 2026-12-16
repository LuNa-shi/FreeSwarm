"""Run fresh one-hour G3 cohorts after the initial G3 cohort seals."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import subprocess
import sys
import time

from freeswarm.artifacts import status
from freeswarm.finish import finish
from freeswarm.processes import child_env
from freeswarm.provider import load_route
from freeswarm.runner import DEFAULT_FREEHAND

from . import VARIANT_MODELS
from .score import EVALUATOR


PROFILE = Path.home() / '.pi/agent/models.json'


def check_models(profile, provider):
    url, headers = load_route(profile, provider)
    kind = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
    connection = kind(url.hostname, url.port, timeout=15)
    try:
        connection.request('GET', url.path.rstrip('/') + '/models', headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f'Provider inventory responded HTTP {response.status}')
        offered = {model['id'] for model in json.loads(response.read())['data']}
    finally:
        connection.close()
    status('model_inventory', models={model: model in offered for model in VARIANT_MODELS})
    return set(VARIANT_MODELS) <= offered


def successful_requests(run_dir):
    successful = 0
    for wire in (run_dir / 'wire').glob('*/wire.jsonl'):
        with wire.open() as file:
            for line in file:
                event = json.loads(line)
                successful += event.get('kind') == 'response' and event.get('http') == 200
    return successful


def add_arguments(parser):
    parser.add_argument('initial_run', type=Path)
    parser.add_argument('--freehand', type=Path, default=DEFAULT_FREEHAND)
    parser.add_argument('--evaluator', type=Path, default=EVALUATOR)
    parser.add_argument('--profile', type=Path, default=PROFILE)
    parser.add_argument('--provider', default='gpt_proxy')
    parser.add_argument('--check-models', action='store_true')


def execute(args):
    if not check_models(args.profile, args.provider):
        return 2
    if args.check_models:
        return 0
    initial = args.initial_run.resolve()
    initial_manifest = json.loads((initial / 'manifest.json').read_text())
    if initial_manifest.get('preflight_only') or not any(arm['name'] == 'G3' for arm in initial_manifest['arms']):
        args.command_parser.error('the initial run must include a real G3 group')
    write_mode = initial_manifest.get('session_write_mode', 'replace')
    status('waiting_for_initial_g3', directory=str(initial / 'G3'))
    while not (initial / 'G3/candidate.json').is_file():
        time.sleep(10)
    pending_grades = []
    completed = True
    with ThreadPoolExecutor(max_workers=2) as pool:
        for model in VARIANT_MODELS:
            target = initial.with_name(initial.name + '-' + model)
            status('starting_variant', model=model, directory=str(target))
            with target.with_name(target.name + '.launch.jsonl').open('xb') as log:
                process = subprocess.run([sys.executable, '-m', 'freeswarm', 'run', str(target), '--g3-only',
                                          '--session-write-mode', write_mode, '--freehand', str(args.freehand),
                                          '--model', model, '--profile', str(args.profile), '--provider', args.provider],
                                         env=child_env(), stdout=log, stderr=subprocess.STDOUT)
            successful = successful_requests(target)
            status('sealed_variant', model=model, process_exit=process.returncode, successful_requests=successful)
            if process.returncode == 0 and successful and (target / 'G3/candidate.json').is_file():
                pending_grades.append(pool.submit(finish, target / 'G3', args.evaluator))
            else:
                completed = False
    return 0 if completed and all(job.result() for job in pending_grades) else 1
