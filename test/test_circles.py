"""A real archive must pass both decimal and rational geometry checks."""

import json
from decimal import Decimal

import pytest

from bench.circles import CHECKER, TASK
from bench.circles.check import judge
from bench.circles.score import grade, confirm_exact
from bench.pandoc.prompt import task_prompt
from freeswarm.artifacts import digest, write
from freeswarm.runner import Arm


def grid():
    return json.dumps([[(2 * (i % 6) + 1) / 16, (2 * (i // 6) + 1) / 16, 0.0625]
                       for i in range(26)]).encode()


def test_tangent_circles_and_boundary_are_exact():
    data = grid()
    result = judge(data)
    assert result['valid'] and Decimal(result['sum_radii']) == Decimal('1.625')
    confirm_exact(data, result['sum_radii'])
    assert not judge(data.replace(b'0.1875', b'0.1874999999999999999999999999999999999999999999999', 1))['valid']
    with pytest.raises(ArithmeticError):
        confirm_exact(data, '1.626')


@pytest.mark.parametrize('value', [b'-0.1', b'NaN', b'1e999', b'null', b'true', b'"0.0625"'])
def test_invalid_number(value):
    assert not judge(grid().replace(b'0.0625', value, 1))['valid']


def test_final_is_distinct_from_best_sample(tmp_path):
    (tmp_path / 'bundle').mkdir()
    (tmp_path / 'bundle/prompt.md').write_text('test')
    write(tmp_path / 'manifest.json', dict(task=TASK, assets={'check.py': digest(CHECKER)}))
    arm = Arm(tmp_path, 'G3', 4, 3600, 'test', 'direct', task=TASK)
    path = arm.path / 'workspace/packing.json'
    path.write_bytes(grid())
    arm.versions.scan('sample')
    path.write_bytes(b'[]')
    arm.versions.scan('frozen')
    arm.archive()
    write(arm.path / 'sealed.json', {})
    grade(arm.path)
    result = json.loads((arm.path / 'score.json').read_text())
    assert Decimal(result['best_sampled']) == Decimal('1.625')
    assert not result['valid'] and result['sum_radii'] is None


def test_actual_size_and_task_reach_every_peer():
    prompts = [task_prompt(f'peer_{i}', 16, 3600) for i in range(16)]
    assert len({s.replace(f'你是 peer_{i}。', '你是 peer_N。') for i, s in enumerate(prompts)}) == 1
    assert all('16个' in s and '/sessions/peer_15' in s and '四个' not in s for s in prompts)
    math = task_prompt('peer_0', 4, 3600, TASK)
    assert 'packing.json' in math and 'Pandoc' not in math and '2.635' not in math


def test_plot_uses_every_verified_circle():
    from xml.etree import ElementTree
    from bench.circles.plot import render

    svg = ElementTree.fromstring(render(grid()))
    assert len(svg.findall('{http://www.w3.org/2000/svg}circle')) == 26
    with pytest.raises(ValueError):
        render(b'[]')
