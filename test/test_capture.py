"""Host observations preserve original bytes and never follow solver symlinks."""

import json

from freeswarm.artifacts import digest
from freeswarm.capture import Versions


def test_sampler_preserves_bytes_then_records_deletion(tmp_path):
    (tmp_path / 'sessions').mkdir()
    (tmp_path / 'workspace').mkdir()
    path = tmp_path / 'workspace' / 'a'
    path.write_bytes(b'abc')
    sha = digest(path)
    sampler = Versions(tmp_path)
    sampler.scan('initial')
    path.unlink()
    sampler.scan('sample')
    assert (tmp_path / 'versions' / sha).read_bytes() == b'abc'
    rows = [json.loads(line) for line in (tmp_path / 'versions.jsonl').read_text().splitlines()]
    assert rows[-1]['changes'][0]['deleted']


def test_sampler_records_link_without_reading_target(tmp_path):
    (tmp_path / 'sessions').mkdir()
    (tmp_path / 'workspace').mkdir()
    (tmp_path / 'private').write_bytes(b'host-only content')
    (tmp_path / 'workspace' / 'link').symlink_to('../private')
    Versions(tmp_path).scan('initial')
    row, = json.loads((tmp_path / 'versions.jsonl').read_text())['changes']
    assert row['link'] == '../private'
    assert not list((tmp_path / 'versions').iterdir())
