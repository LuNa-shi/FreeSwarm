"""Run the local pinned ProgramBench evaluator against a sealed source archive."""

from collections import Counter
from functools import wraps
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys

from bench import circles
from freeswarm.artifacts import digest, write
from freeswarm.processes import child_env

from . import IMAGE, IMAGE_ID, TASK


EVALUATOR = Path.cwd() / '.deps' / 'ProgramBench'
EVALUATOR_REV = '895f65916bc5ba34a915d36da321fde0301125ad'
TEST_REV = '5954a1957b5e0d770ec2c5523506abd212806315'
BLOBS = Path.home() / ('.cache/huggingface/hub/datasets--programbench--ProgramBench-Tests/snapshots/' + TEST_REV)
DEPS = Path.cwd() / 'runs/scorer-deps'


def prepare_dependencies(destination):
    destination = destination.resolve()
    destination.mkdir(parents=True)
    for name in ('debs', 'wheels', 'empty'):
        (destination / name).mkdir()
    common = ['docker', 'run', '--rm', '--network', 'bridge', '--pull', 'never']
    subprocess.run([*common, '-v', f'{destination / "debs"}:/deps', '--entrypoint', '/bin/bash', IMAGE_ID, '-ec',
                    'apt-get update -qq\n'
                    'apt-get -y --download-only -o Dir::Cache::archives=/deps -o APT::Keep-Downloaded-Packages=true '
                    'install libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf2.0-0 unzip\n'
                    'rmdir /deps/partial\n'], check=True)
    index = subprocess.check_output(['dpkg-scanpackages', '--multiversion', '.', '/dev/null'], cwd=destination / 'debs')
    (destination / 'debs/Packages.gz').write_bytes(gzip.compress(index, mtime=0))
    (destination / 'offline.list').write_text('deb [trusted=yes] file:/judge-debs ./\n')
    subprocess.run([*common, '-v', f'{destination / "wheels"}:/deps', '--entrypoint', '/usr/bin/python3', IMAGE_ID,
                    '-m', 'pip', 'download', '--only-binary=:all:', '--dest', '/deps', 'pytest-rerunfailures==16.4',
                    'pytest', 'pytest-timeout', 'pytest-xdist', 'beautifulsoup4', 'lxml', 'pypdf', 'weasyprint', 'Pillow'],
                   check=True)


def only_official(raw, manifest):
    expected = {}
    for branch, info in manifest['branches'].items():
        if not info.get('ignored'):
            ignored_names = {row['name'] for row in info.get('ignored_tests') or []}
            expected[branch] = set(info['tests']) - ignored_names
    counts = Counter()
    branch_counts = {branch: Counter() for branch in expected}
    seen = set()
    duplicates = []
    for row in raw['test_results']:
        branch, name = row['branch'], row['name']
        if name not in expected.get(branch, set()):
            continue
        if (branch, name) in seen:
            duplicates.append([branch, name])
            continue
        seen.add((branch, name))
        counts[row['status']] += 1
        branch_counts[branch][row['status']] += 1
    total = sum(map(len, expected.values()))
    complete = (len(seen) == total and not duplicates and not counts['system_error']
                and not raw.get('error_code') and not raw.get('test_branch_errors'))
    return dict(passed=counts['passed'], eligible=total, missing=total-len(seen), duplicates=duplicates,
                score=counts['passed']/total if complete else None, all_passed=complete and counts['passed'] == total,
                statuses=dict(counts), branches={key: dict(value) for key, value in branch_counts.items()},
                warnings=raw.get('warnings'), error=raw.get('error_code'), branch_errors=raw.get('test_branch_errors'),
                executable_sha256=raw.get('executable_hash'))


def grade(args):
    arm = args.arm.resolve()
    if not (arm / 'sealed.json').is_file():
        raise RuntimeError('The solve window has not been sealed')
    archive = arm / 'submission' / TASK / 'submission.tar.gz'
    expected = json.loads((arm / 'candidate.json').read_text())['sha256']
    if digest(archive) != expected:
        raise RuntimeError('Sealed archive digest mismatch')
    checkout = args.evaluator.resolve()
    revision = subprocess.check_output(['git', '-C', str(checkout), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != EVALUATOR_REV:
        raise RuntimeError('ProgramBench evaluator revision does not match')
    image = subprocess.check_output(['docker', 'image', 'inspect', IMAGE, '--format', '{{.Id}}'], text=True).strip()
    if image != IMAGE_ID:
        raise RuntimeError('ProgramBench cleanroom image does not match')
    os.environ['PROGRAMBENCH_BLOB_DIR'] = str(args.blobs.resolve())
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['PROGRAMBENCH_HF_REVISION'] = TEST_REV
    sys.path.insert(0, str(checkout / 'src'))
    manifest_path = checkout / 'src/programbench/data/tasks' / TASK / 'tests.json'
    manifest = json.loads(manifest_path.read_text())
    blobs = args.blobs / TASK / 'tests'
    checksums = {branch: digest(blobs / (branch + '.tar.gz')) for branch in manifest['branches']}
    deps = args.deps.resolve()
    if not (deps / 'debs/Packages.gz').is_file() or not list((deps / 'wheels').glob('*.whl')):
        raise RuntimeError('Prepare the offline ProgramBench dependency repository first')
    packages = {path.relative_to(deps).as_posix(): digest(path)
                for path in sorted(deps.rglob('*')) if path.is_file() and path.suffix in ('.deb', '.whl', '.gz', '.list')}
    write(arm / 'scorer.json', dict(evaluator=revision, image=image, network='none', archive_sha256=expected,
                                    manifest_sha256=digest(manifest_path), test_revision=TEST_REV, test_blobs=checksums,
                                    dependency_artifacts=packages))
    from programbench.container import ContainerEnvironment
    from programbench.cli.main import app

    original = ContainerEnvironment.__init__

    @wraps(original)
    def offline(self, *, image, run_args=None, env=None, **rest):
        run = ['--network', 'none', '--label', f'local.freeswarm-score={arm.parent.name}-{arm.name}',
               '-v', f'{deps / "wheels"}:/judge-wheels:ro']
        if image.startswith('programbench-compiled/'):
            run.extend(('-v', f'{deps / "debs"}:/judge-debs:ro',
                        '-v', f'{deps / "offline.list"}:/etc/apt/sources.list:ro',
                        '-v', f'{deps / "empty"}:/etc/apt/sources.list.d:ro'))
        environment = {**(env or {}), 'PIP_NO_INDEX': '1', 'PIP_FIND_LINKS': '/judge-wheels'}
        original(self, image=image, run_args=run + list(run_args or ()), env=environment, **rest)

    ContainerEnvironment.__init__ = offline
    app(['eval', str(arm / 'submission'), '--force', '--branch-workers', '2', '--docker-cpus', '6'],
        standalone_mode=False)
    raw_path = archive.with_name(TASK + '.eval.json')
    if not raw_path.is_file():
        raise RuntimeError('Official evaluator did not write a receipt')
    summary = only_official(json.loads(raw_path.read_text()), manifest)
    write(arm / 'score.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


def add_arguments(parser):
    parser.add_argument('arm', type=Path, nargs='?')
    parser.add_argument('--evaluator', type=Path, default=EVALUATOR)
    parser.add_argument('--blobs', type=Path, default=BLOBS)
    parser.add_argument('--deps', type=Path, default=DEPS)
    parser.add_argument('--prepare-deps', action='store_true')


def execute(args):
    if args.prepare_deps:
        prepare_dependencies(args.deps)
    elif args.arm:
        manifest = args.arm.resolve().parent / 'manifest.json'
        if manifest.is_file() and json.loads(manifest.read_text()).get('task') == circles.TASK:
            from bench.circles.score import grade as grade_circles
            return grade_circles(args.arm.resolve())
        # The evaluator keeps its dependencies in a separate Python environment.
        venv = args.evaluator.resolve() / '.venv'
        if Path(sys.prefix).resolve() != venv.resolve():
            command = [str(venv / 'bin/python'), '-m', 'freeswarm', 'score', str(args.arm),
                       '--evaluator', str(args.evaluator), '--blobs', str(args.blobs), '--deps', str(args.deps)]
            return subprocess.run(command, env=child_env()).returncode
        grade(args)
    else:
        args.command_parser.error('provide an arm to score or use --prepare-deps')
