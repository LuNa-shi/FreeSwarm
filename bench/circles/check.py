"""Check the submitted decimal coordinates exactly, without executing solver code."""

from decimal import Decimal, InvalidOperation, localcontext
from itertools import combinations
import json
from pathlib import Path
import sys


MAX_BYTES = 65536


def evaluate(data):
    if len(data) > MAX_BYTES:
        raise ValueError('packing.json exceeds 64 KiB')
    try:
        rows = json.loads(data, parse_float=Decimal, parse_int=Decimal)
    except (RecursionError, InvalidOperation) as exc:
        raise ValueError('Invalid JSON or decimal format') from exc
    if not isinstance(rows, list) or len(rows) != 26:
        raise ValueError('Expected an array of exactly 26 circles')
    # All accepted coordinates are multiples of 10^-60 in [0,1]. Squared
    # distances and squared radius sums fit exactly in 122 decimal digits.
    with localcontext() as ctx:
        ctx.prec = 128
        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError(f'Expected [x,y,r] at index {i}')
            for v in row:
                if not isinstance(v, Decimal) or not v.is_finite() or not (0 <= v <= 1):
                    raise ValueError(f'Invalid coordinate or radius at index {i}')
                if not -60 <= v.as_tuple().exponent <= 0:
                    raise ValueError(f'Use decimal numbers with at most 60 decimal places at index {i}')
            x, y, r = row
            if r <= 0 or min(x, y, 1-x, 1-y) < r:
                raise ValueError(f'Boundary or positive-radius violation at index {i}')
        for (i, (x, y, r)), (j, (u, v, s)) in combinations(enumerate(rows), 2):
            if (x-u)**2 + (y-v)**2 < (r+s)**2:
                raise ValueError(f'Circles {i} and {j} overlap')
        return format(sum(row[2] for row in rows), 'f')


def judge(data):
    try:
        return {'valid': True, 'sum_radii': evaluate(data)}
    except ValueError as exc:
        return {'valid': False, 'sum_radii': None, 'error': str(exc)}


if __name__ == '__main__':
    with Path(sys.argv[1]).open('rb') as f:
        result = judge(f.read(MAX_BYTES + 1))
    print(json.dumps(result))
    raise SystemExit(0 if result['valid'] else 1)
