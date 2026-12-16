"""Exercise the command line without a Docker daemon or provider credentials."""

import json
import subprocess
import sys

import pytest

from bench.pandoc.prompt import task_prompt
from freeswarm.cli import main
from freeswarm.processes import child_env


def test_module_finds_bundled_task_outside_checkout(tmp_path):
    result = subprocess.run([sys.executable, '-m', 'freeswarm', 'prompt', 'G3', '--peer', '2'],
                            cwd=tmp_path, env=child_env(), capture_output=True, text=True, check=True)
    assert result.stdout == task_prompt('peer_2', 4, 3600)


@pytest.mark.parametrize('options', [('--g3-only', '--continue-g1'), ('--g3-only', '--g1-only')])
def test_invalid_group_combination_never_launches(tmp_path, options):
    with pytest.raises(SystemExit) as exc:
        main(['run', str(tmp_path / 'campaign'), *options])
    assert exc.value.code == 2
    assert not list(tmp_path.iterdir())


def test_finish_rejects_preflight_without_waiting(tmp_path, capsys):
    (tmp_path / 'manifest.json').write_text(json.dumps({'preflight_only': True, 'arms': []}))
    with pytest.raises(SystemExit) as exc:
        main(['finish', str(tmp_path)])
    assert exc.value.code == 2
    assert 'preflight' in capsys.readouterr().err


def test_progress_distinguishes_launched_from_responding(tmp_path):
    from freeswarm.progress import info, markdown

    (tmp_path / 'manifest.json').write_text(json.dumps({
        'model': 'test', 'arms': [{'name': 'G3', 'peers': 2, 'seconds': 3600}]}))
    for index, code in enumerate((200, 503)):
        wire = tmp_path / 'wire' / f'G3-peer_{index}'
        wire.mkdir(parents=True)
        row = dict(kind='response', http=code, status='completed' if code == 200 else None, ts_ns=10)
        (wire / 'wire.jsonl').write_text(json.dumps(row) + '\n')
    proof = tmp_path / 'G3/proof/peer_1'
    proof.mkdir(parents=True)
    (proof / 'tools.jsonl').write_text(json.dumps(dict(action='finish', status='error')) + '\n')
    report = markdown(info(tmp_path), tmp_path)
    assert '启动 2 个实例，其中 1 个收到过完整模型回复' in report
    assert '| peer_1 | 0 | 1 | — | error |' in report


def test_eight_peer_prompt_has_the_right_identity_and_session_range(capsys):
    main(['prompt', 'G3', '--peers', '8', '--peer', '7'])
    prompt = capsys.readouterr().out
    assert '你是 peer_7。8个实例共享 /workspace' in prompt
    assert '/sessions/peer_0 至 /sessions/peer_7。' in prompt
    assert 'peer_8' not in prompt
    with pytest.raises(SystemExit) as exc:
        main(['prompt', 'G3', '--peers', '8', '--peer', '8'])
    assert exc.value.code == 2
