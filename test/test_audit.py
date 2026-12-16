"""A syscall alone cannot establish which content reached a model request."""

from collections import defaultdict

import pytest

from freeswarm.audit import cross_reads, sha


@pytest.mark.parametrize(('sequence', 'changed', 'accepted'), [(4, False, 4), (2, False, ''), (4, True, '')])
def test_cross_read_needs_a_stable_version_and_a_later_verified_request(tmp_path, sequence, changed, accepted):
    path = '/sessions/peer_1/transcript.json'
    content = 'This distinct line is long enough to match the sampled version.'
    digest = sha(content)
    (tmp_path / 'versions').mkdir()
    (tmp_path / 'versions' / digest).write_text(content)
    history = {path: [dict(owner='peer_1', seen_ns=10, sha256=digest)]}
    writes = {path: [dict(ns=15)]} if changed else {}
    event = dict(path=path, peer='peer_0', ns=20, operation='read', tool_id='read-1',
                 line=10, tool_mapping='process')
    tools = {'peer_0': {'read-1': dict(result=content, request=2)}}
    outputs = {'peer_0': {digest: [('output-hash', 'call-1')]}}
    verified = {'peer_0': {sequence: ({'list': ['output-hash']}, {})}}

    row, = cross_reads(tmp_path, [event, event], tools, defaultdict(list), writes, history, verified, outputs)
    assert row['actor'] == 'peer_0'
    assert row['session_peer'] == 'peer_1'
    assert row['accepted_request'] == accepted
