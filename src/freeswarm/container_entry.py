"""Launch the pinned standalone FreeHand loop and move its evidence off the shared tree."""

import json
from math import ceil
import os
from pathlib import Path
import socket
import sys
import time
from urllib.request import urlopen


def run_session(instance, continue_seconds):
    deadline = time.monotonic() + continue_seconds
    exit_code = instance.run()
    if not continue_seconds or exit_code or instance.meta['status'] != 'done':
        return exit_code
    while (remaining := deadline - time.monotonic()) > 0:
        prompt = f'距离截止还有约 {ceil(remaining / 60)} 分钟。请继续完善当前交付，直到时间用完。'
        instance.observe('process', action='continuation_prompt', text=prompt)
        status, summary = instance.submit(prompt)
        if status != 'replied':
            instance.finish(status, summary)
            return 1
    return 0


def main():
    peer = sys.argv[1]
    continue_seconds = int(os.environ.pop('FREEHAND_CONTINUE_SECONDS', '0'))
    os.umask(0o002)
    sys.path.insert(0, '/opt/trial/runtime')
    os.environ.update(FREEHAND_SESSION=f'/sessions/{peer}', FREEHAND_RELAY='local',
                      HOME='/tmp', PYTHONDONTWRITEBYTECODE='1')
    from agent import Agent, _trace

    create_connection = socket.create_connection

    class RelaySocket(socket.socket):
        def setsockopt(self, level, option, *args):
            if level == socket.IPPROTO_TCP and option == socket.TCP_NODELAY:
                return
            return super().setsockopt(level, option, *args)

    def connect(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
        if address != ('127.0.0.1', 18741):
            return create_connection(address, timeout, source_address)
        channel = RelaySocket(socket.AF_UNIX)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                channel.settimeout(timeout)
            channel.connect('/relay/provider.sock')
            return channel
        except BaseException:
            channel.close()
            raise

    socket.create_connection = connect
    with urlopen('http://127.0.0.1:18741/health', timeout=5) as health:
        if health.status != 204:
            raise RuntimeError('Model relay failed its offline health check')
    proof = Path('/proof') / peer
    _trace.trace_dir = lambda _: proof

    class ObservedAgent(Agent):
        def __init__(self):
            self.tool_id = None
            self.tool_seq = 0
            super().__init__(Path(os.environ['FREEHAND_SESSION']))

        def observe(self, kind, **data):
            if kind not in ('tool_start', 'tool_end', 'transcript_edit', 'compact', 'retry', 'process'):
                return
            if kind == 'tool_start':
                self.tool_seq += 1
                self.tool_id = f'{peer}:{self.tool_seq}'
            event = dict(ts_ns=time.time_ns(), mono_ns=time.monotonic_ns(), kind=kind,
                         turn=self.meta['turn'], tool_id=self.tool_id, request=self._req, **data)
            with (proof / 'tools.jsonl').open('a', encoding='utf-8') as out:
                out.write(json.dumps(event, ensure_ascii=False) + '\n')
            if kind == 'tool_end':
                self.tool_id = None

    instance = ObservedAgent()
    instance.user = 'sandbox user (UID 20000)'
    print('READY', flush=True)
    if sys.stdin.buffer.read(1) != b'1':
        return 2
    instance.observe('process', action='start', pid=os.getpid())
    try:
        status = run_session(instance, continue_seconds)
        instance.observe('process', action='finish', exit_code=status, status=instance.meta['status'])
        return status
    except BaseException as error:
        instance.observe('process', action='error', error=type(error).__name__)
        raise


if __name__ == '__main__':
    sys.exit(main())
