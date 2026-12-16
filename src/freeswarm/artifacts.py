"""Hash files, publish JSON receipts atomically and emit launcher events."""

import hashlib
import json
import time


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def write(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def status(kind, **fields):
    print(json.dumps(dict(kind=kind, ts_ns=time.time_ns(), **fields), ensure_ascii=False), flush=True)
