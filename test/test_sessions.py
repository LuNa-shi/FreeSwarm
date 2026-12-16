"""The native and continued baselines must keep distinct stopping rules."""

import json
from unittest.mock import Mock, patch

from freeswarm.container_entry import run_session
from freeswarm.runner import Arm


def test_g3_has_one_empty_workspace_and_equal_peer_settings(tmp_path):
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    (bundle / 'prompt.md').write_text('system')
    group = Arm(tmp_path, 'G3', 4, 3600, 'test-model', 'direct')
    assert not list((group.path / 'workspace').iterdir())
    configs = []
    for peer in group.peers:
        config = json.loads((peer.session / 'config.json').read_text())
        assert peer.channel in config.pop('api_base')
        assert config['model'] == 'test-model'
        assert config['workdir'] == '/workspace'
        assert config['max_turns'] is None and config['max_cost_usd'] is None
        assert not config['compaction']['enabled']
        assert (peer.session / 'task.md').read_bytes() == (peer.proof / 'launch-prompt.txt').read_bytes()
        configs.append(config)
    assert configs == [configs[0]] * 4


def test_no_extra_turn_for_native_stop_or_error():
    for limit, status, exit_code in [(0, 'done', 0), (120, 'error', 1)]:
        agent = Mock(meta={'status': status})
        agent.run.return_value = exit_code
        assert run_session(agent, limit) == exit_code
        agent.submit.assert_not_called()


def test_continuation_keeps_one_agent_until_deadline():
    agent = Mock(meta={'status': 'done'})
    agent.run.return_value = 0
    agent.submit.return_value = ('replied', 'partial')
    with patch('freeswarm.container_entry.time.monotonic', side_effect=[0, 1, 61, 120]):
        assert run_session(agent, 120) == 0
    agent.run.assert_called_once()
    assert agent.submit.call_count == 2
    assert '2 分钟' in agent.submit.call_args_list[0].args[0]
    assert '1 分钟' in agent.submit.call_args_list[1].args[0]
