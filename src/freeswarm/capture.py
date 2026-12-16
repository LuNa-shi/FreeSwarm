"""Version sampling from the host alongside a separate per-peer syscall trace."""

import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import time


VERSION_LIMIT = 16 * 1024 * 1024


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


class Versions:
    def __init__(self, arm):
        self.arm = arm
        self.blobs = arm / 'versions'
        self.blobs.mkdir()
        self.previous = {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.monitor)
        self.failure = None

    def content(self, folder, name, info):
        if info.st_size > VERSION_LIMIT:
            return {'sample': 'oversize'}
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, 'rb') as file:
                if fingerprint(os.fstat(file.fileno())) != fingerprint(info):
                    return {'sample': 'changed_during_sample'}
                content = file.read(VERSION_LIMIT + 1)
                if len(content) != info.st_size or fingerprint(os.fstat(file.fileno())) != fingerprint(info):
                    return {'sample': 'changed_during_sample'}
        except OSError as error:
            return {'sample': type(error).__name__}
        digest = hashlib.sha256(content).hexdigest()
        destination = self.blobs / digest
        if not destination.exists():
            destination.write_bytes(content)
        return {'sha256': digest}

    def scan(self, label):
        started = time.time_ns()
        current = {}
        changes = []
        errors = []
        for scope in ('workspace', 'sessions'):
            root = self.arm / scope
            for directory, folders, files, fd in os.fwalk(root, follow_symlinks=False,
                                                          onerror=lambda error: errors.append(str(error))):
                for name in folders + files:
                    try:
                        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    except OSError:
                        continue
                    path = '/' + (Path(directory) / name).relative_to(self.arm).as_posix()
                    key = fingerprint(info)
                    previous = self.previous.get(path)
                    if previous and previous[0] == key and previous[1].get('sample') != 'changed_during_sample':
                        current[path] = previous
                        continue
                    row = dict(path=path, inode=info.st_ino, device=info.st_dev, mode=info.st_mode,
                               mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns, size=info.st_size,
                               seen_ns=time.time_ns())
                    if stat.S_ISREG(info.st_mode):
                        row.update(self.content(fd, name, info))
                    elif stat.S_ISLNK(info.st_mode):
                        try:
                            row['link'] = os.readlink(name, dir_fd=fd)
                        except OSError:
                            row['sample'] = 'changed_during_sample'
                    current[path] = (key, row)
                    changes.append(row)
        changes.extend(dict(path=path, deleted=True, seen_ns=time.time_ns())
                       for path in sorted(self.previous.keys() - current.keys()))
        if changes or errors or label != 'sample':
            with (self.arm / 'versions.jsonl').open('a', encoding='utf-8') as file:
                file.write(json.dumps(dict(kind=label, started_ns=started, finished_ns=time.time_ns(),
                                           changes=changes, errors=errors)) + '\n')
        self.previous = current

    def monitor(self):
        try:
            while not self.stop.wait(0.35):
                self.scan('sample')
        except Exception as error:
            self.failure = repr(error)

    def finish(self):
        self.stop.set()
        self.thread.join()
        self.scan('frozen')
