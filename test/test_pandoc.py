"""Pandoc task parity, source-only submissions and complete grading receipts."""

import json
import tarfile

from bench.pandoc import TASK
from bench.pandoc.prompt import task_prompt
from bench.pandoc.score import only_official
from freeswarm.artifacts import digest
from freeswarm.runner import Arm


def test_same_task_for_all_peers():
    prompts = [task_prompt(f'peer_{i}', 4, 3600) for i in range(4)]
    normalized = [p.replace(f'你是 peer_{i}', '你是 peer_N') for i, p in enumerate(prompts)]
    assert len(set(normalized)) == 1
    baseline = task_prompt('peer_0', 1, 14400)
    assert 'peer_' not in baseline
    assert '240 分钟' in baseline
    assert '60 分钟' in prompts[0]
    assert baseline.split('\n\n', 1)[1] == prompts[0].split('\n\n', 1)[1]


def test_source_archive_omits_generated_entry_and_git(tmp_path):
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    (bundle / 'prompt.md').write_text('test')
    arm = Arm(tmp_path, 'G1', 1, 14400, 'test', 'direct')
    workspace = arm.path / 'workspace'
    (workspace / '.git').mkdir()
    (workspace / 'executable').write_text('old build')
    (workspace / 'compile.sh').write_text('echo build')
    (workspace / 'source.py').write_text('print(1)')
    (workspace / 'outside').symlink_to('../sessions')
    arm.archive()
    archive = arm.path / 'submission' / TASK / 'submission.tar.gz'
    with tarfile.open(archive) as tar:
        assert sorted(tar.getnames()) == ['compile.sh', 'source.py']
    assert json.loads((arm.path / 'candidate.json').read_text())['sha256'] == digest(archive)


def test_grading_filters_ignored_tests_and_rejects_partial_receipts():
    manifest = {'branches': {'a': {'tests': ['one', 'two', 'skip'],
                                   'ignored_tests': [{'name': 'skip'}]}}}
    one = dict(branch='a', name='one', status='passed')
    two = dict(branch='a', name='two', status='failure')
    skip = dict(branch='a', name='skip', status='passed')
    assert only_official({'test_results': [one, two, skip]}, manifest)['score'] == 0.5
    for rows in ([one], [one, one, two], [one, dict(two, status='system_error')]):
        assert only_official({'test_results': rows}, manifest)['score'] is None
