"""Evaluate only the frozen packing. Replay sampled candidates separately."""

import csv
from decimal import Decimal
from fractions import Fraction
import json
import tarfile

from freeswarm.artifacts import digest, write
from freeswarm.audit import records, utc

from . import TASK, CHECKER
from .check import MAX_BYTES, judge
from .plot import render


def confirm_exact(data, expected):
    """Independently repeat every comparison with rational arithmetic."""
    rows = json.loads(data, parse_float=Fraction, parse_int=Fraction)
    total = Fraction()
    for i, (x, y, r) in enumerate(rows):
        if not (0 < r <= x <= 1-r and r <= y <= 1-r):
            raise ArithmeticError('Rational boundary check failed')
        for a, b, c in rows[:i]:
            if (x-a)**2 + (y-b)**2 < (r+c)**2:
                raise ArithmeticError('Rational overlap check failed')
        total += r
    if len(rows) != 26 or total != Fraction(expected):
        raise ArithmeticError('Rational score mismatch')


def history(arm):
    best = Decimal(0)
    track = arm / 'packing-history.tsv'
    with track.open('w', newline='') as out:
        writer = csv.writer(out, delimiter='\t')
        writer.writerow(['utc', 'sha256', 'valid', 'sum_radii', 'new_best', 'error'])
        for snapshot in records(arm / 'versions.jsonl'):
            for item in snapshot['changes']:
                if item['path'] != '/workspace/packing.json' or not item.get('sha256'):
                    continue
                path = arm / 'versions' / item['sha256']
                result = judge(path.read_bytes())
                score = Decimal(result['sum_radii'] or '0')
                writer.writerow([utc(item['seen_ns']), item['sha256'], result['valid'], result['sum_radii'],
                                 score > best, result.get('error', '')])
                best = max(best, score)
    return format(best, 'f') if best else None


def grade(arm):
    if not (arm / 'sealed.json').is_file():
        raise RuntimeError('The solve window has not been sealed')
    manifest = json.loads((arm.parent / 'manifest.json').read_text())
    if manifest['task'] != TASK or digest(CHECKER) != manifest['assets']['check.py']:
        raise RuntimeError('Task or checker differs from launch')
    archive = arm / 'submission' / TASK / 'submission.tar.gz'
    expected = json.loads((arm / 'candidate.json').read_text())['sha256']
    if digest(archive) != expected:
        raise RuntimeError('Sealed archive digest mismatch')
    result = dict(valid=False, sum_radii=None, error='Missing regular packing.json')
    with tarfile.open(archive) as tar:
        files = [entry for entry in tar if entry.name == 'packing.json']
        if len(files) == 1 and files[0].isfile():
            data = tar.extractfile(files[0]).read(MAX_BYTES + 1)
            result = judge(data)
            if result['valid']:
                confirm_exact(data, result['sum_radii'])
                (arm / 'packing.svg').write_text(render(data), encoding='utf-8')
    result.update(task=TASK, archive_sha256=expected, checker_sha256=digest(CHECKER),
                  rational_verified=result['valid'], best_sampled=history(arm))
    write(arm / 'score.json', result)
    print(json.dumps(result))
