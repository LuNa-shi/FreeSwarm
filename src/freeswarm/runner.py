"""Run a campaign and freeze each group when all peers exit or time runs out."""

import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time

from bench import circles
from bench.pandoc import GROUPS, IMAGE, IMAGE_ID, TASK
from bench.pandoc.prompt import task_arguments, task_prompt

from .artifacts import digest, status, write
from .capture import Versions
from .provider import Relay, load_route


FREEHAND_REV = '67a968330f376e5b3791e2778caf27cd908c5781'
DEFAULT_FREEHAND = Path.cwd() / '.deps' / 'FreeHand'
MODEL = 'gpt-6.1-sol'
AMBIENT_TIMEOUT_MS = 14_400_000
PEER_UID = '20000'
DROPPED = ['setpriv', f'--reuid={PEER_UID}', f'--regid={PEER_UID}', '--clear-groups', '--']
TRACE = ('%file,%process,close,close_range,read,pread64,readv,preadv,preadv2,write,pwrite64,writev,pwritev,'
         'pwritev2,copy_file_range,splice,sendfile,mmap,msync,getdents64,ftruncate,fallocate,dup,dup2,dup3,'
         'io_uring_enter')


def cli(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def stdout(*command):
    return cli(*command, capture_output=True, text=True).stdout.strip()


def prepare(base, checkout, task='pandoc'):
    if stdout('git', '-C', str(checkout), 'rev-parse', 'HEAD') != FREEHAND_REV:
        raise RuntimeError('Unexpected FreeHand revision')
    if stdout('git', '-C', str(checkout), 'status', '--porcelain', '--untracked-files=no'):
        raise RuntimeError('FreeHand source has tracked changes')
    image = circles.IMAGE if task == circles.TASK else IMAGE
    image_id = stdout('docker', 'image', 'inspect', image, '--format', '{{.Id}}')
    if task == 'pandoc' and image_id != IMAGE_ID:
        raise RuntimeError('Unexpected Pandoc cleanroom image')
    bundled = base / 'bundle'
    bundled.mkdir()
    shutil.copytree(checkout / 'src/freehand/runtime', bundled / 'runtime',
                    ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy2(checkout / 'src/freehand/prompt.md', bundled / 'prompt.md')
    shutil.copy2(Path(__file__).with_name('container_entry.py'), bundled / 'container_entry.py')
    runtime = bundled / 'runtime/agent.py'
    code = runtime.read_text()
    replacements = {
        'argv = [shell, "-lc", cmd]': 'argv = ' + repr(DROPPED) + ' + [shell, "-lc", cmd]',
        '            with self._cancel_lock:\n                self._proc = p':
            '            self.observe("process", action="bash_spawned", pid=p.pid)\n'
            '            with self._cancel_lock:\n                self._proc = p',
    }
    for before, after in replacements.items():
        if code.count(before) != 1:
            raise RuntimeError('Pinned Bash launcher did not match')
        code = code.replace(before, after)
    runtime.write_text(code)
    for path in bundled.rglob('*'):
        if path.is_file():
            path.chmod(0o644)
    assets = base / 'public'
    if task == circles.TASK:
        assets.mkdir()
        shutil.copy2(circles.CHECKER, assets / 'check.py')
    else:
        (assets / 'docs').mkdir(parents=True)
        container = stdout('docker', 'create', '--network', 'none', IMAGE_ID, '/bin/true')
        try:
            for name in ('executable', 'MANUAL.txt', 'README.md', 'COPYING.md', 'COPYRIGHT'):
                destination = assets if name == 'executable' else assets / 'docs'
                cli('docker', 'cp', f'{container}:/workspace/{name}', str(destination / name))
        finally:
            cli('docker', 'rm', container, stdout=subprocess.DEVNULL)
        (assets / 'executable').chmod(0o555)
    return dict(freehand=FREEHAND_REV, runtime_sha256=digest(runtime), image=image_id, task=task,
                entrypoint_sha256=digest(bundled / 'container_entry.py'),
                prompt_sha256=digest(bundled / 'prompt.md'),
                assets={path.relative_to(assets).as_posix(): digest(path)
                        for path in sorted(assets.rglob('*')) if path.is_file()})


class Peer:
    def __init__(self, arm, index):
        self.name = f'peer_{index}'
        self.channel = f'{arm.name}-{self.name}'
        self.arm = arm
        self.session = arm.path / 'sessions' / self.name
        self.proof = arm.path / 'proof' / self.name
        self.proof.mkdir()
        self.session.mkdir()
        self.proc = None
        self.tracer = None
        self.stderr = None
        self.release = None
        self.pid = None
        self.seed()

    def seed(self):
        shutil.copy2(self.arm.base / 'bundle/prompt.md', self.session / 'prompt.md')
        config = dict(provider='openai-responses', api_base=f'http://127.0.0.1:18741/{self.channel}/v1',
                      auth='api_key', api_key_env='FREEHAND_RELAY', model=self.arm.model, reasoning_effort='medium',
                      service_tier='default', context_window=262144, workdir='/workspace', max_turns=None,
                      max_cost_usd=None, retry_budget_s=None, bash_timeout_s=self.arm.seconds,
                      stream_idle_timeout_ms=AMBIENT_TIMEOUT_MS, progress_updates=False,
                      compaction=dict(enabled=False, reserve_tokens=16384, keep_recent_tokens=20000))
        write(self.session / 'config.json', config)
        prompt = task_prompt(self.name, self.arm.size, self.arm.seconds, self.arm.task)
        (self.session / 'task.md').write_text(prompt, encoding='utf-8')
        (self.proof / 'launch-prompt.txt').write_text(prompt, encoding='utf-8')

    def launch(self):
        self.stderr = (self.proof / 'native.stderr').open('wb')
        env = ['--env', f'FREEHAND_CONTINUE_SECONDS={self.arm.seconds}'] if self.arm.continue_after_reply else []
        self.proc = subprocess.Popen(['docker', 'exec', '-i', *env, self.arm.container, '/usr/bin/python3', '-B',
                                      '/opt/trial/container_entry.py', self.name],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr)

    def ready(self):
        with selectors.DefaultSelector() as wait:
            wait.register(self.proc.stdout, selectors.EVENT_READ)
            if not wait.select(15) or self.proc.stdout.readline() != b'READY\n':
                raise RuntimeError(f'{self.channel} did not reach the launch barrier')
        processes = stdout('docker', 'top', self.arm.container, '-eo', 'pid,args')
        self.pid, = (int(line.split()[0]) for line in processes.splitlines()[1:]
                     if line.endswith(f'/opt/trial/container_entry.py {self.name}'))
        log = self.proof / 'syscalls.log'
        with log.open('wb') as trace_log:
            self.tracer = subprocess.Popen(['sudo', '-n', 'strace', '-f', '-qq', '-ttt', '-yy', '-s', '0',
                                            '-e', f'trace={TRACE}', '-p', str(self.pid)],
                                           stdout=subprocess.DEVNULL, stderr=trace_log)
        for _ in range(100):
            if self.tracer.poll() is not None:
                break
            info = Path(f'/proc/{self.pid}/status').read_text()
            if '\nTracerPid:\t0\n' not in info:
                return
            time.sleep(0.03)
        raise RuntimeError(f'Could not observe {self.channel}; see {log}')

    def go(self):
        self.release = time.time_ns()
        self.proc.stdin.write(b'1')
        self.proc.stdin.close()

    def reap(self):
        for process in (self.proc, self.tracer):
            if process is not None:
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(5)
        if self.stderr is not None:
            self.stderr.close()


class Arm:
    def __init__(self, base, name, size, seconds, model, session_write_mode, continue_after_reply=False,
                 *, task='pandoc', image_id=IMAGE_ID):
        self.task, self.image_id = task, image_id
        self.path = base / name
        self.name, self.size, self.seconds, self.base = name, size, seconds, base
        self.model = model
        self.session_write_mode = session_write_mode
        self.continue_after_reply = continue_after_reply
        self.container = f'freeswarm-{base.name.lower()}-{name.lower()}'
        self.created = False
        self.start_ns = None
        self.deadline = None
        self.freeze = None
        self.finish_reason = None
        self.path.mkdir()
        for name in ('workspace', 'sessions', 'proof'):
            (self.path / name).mkdir()
        self.peers = [Peer(self, index) for index in range(size)]
        self.versions = Versions(self.path)

    def docker(self, *command, **kwargs):
        return cli('docker', 'exec', self.container, *command, **kwargs)

    def create(self, relay_path):
        # /proof is not a tool-writable surface. Everything under /workspace,
        # /sessions and the common scratch directory is writable by Bash peers.
        assets = '/opt/math' if self.task == circles.TASK else '/opt/programbench'
        mounts = [(self.base / 'bundle', '/opt/trial', 'ro'), (self.base / 'public', assets, 'ro'),
                  (self.path / 'workspace', '/workspace', 'rw'), (self.path / 'sessions', '/sessions', 'rw'),
                  (self.path / 'proof', '/proof', 'rw'), (relay_path, '/relay/provider.sock', 'ro')]
        command = ['docker', 'run', '-d', '--name', self.container, '--label', f'local.freeswarm={self.base.name}',
                   '--network', 'none', '--read-only', '--init', '--workdir', '/workspace', '--user', '0:0',
                   '--security-opt', 'no-new-privileges', '--cap-drop', 'ALL',
                   '--cap-add', 'SETUID', '--cap-add', 'SETGID', '--cap-add', 'DAC_OVERRIDE',
                   '--cap-add', 'CHOWN', '--cap-add', 'FOWNER', '--cap-add', 'KILL',
                   '--tmpfs', '/tmp:rw,nosuid,nodev,mode=0777', '--tmpfs', '/dev/shm:rw,nosuid,nodev,mode=0777']
        if self.session_write_mode == 'direct':
            command.extend(('--cap-add', 'FSETID'))
        for source, target, mode in mounts:
            command.extend(('-v', f'{source}:{target}:{mode}'))
        cli(*command, '--entrypoint', '/bin/sleep', self.image_id, 'infinity', stdout=subprocess.DEVNULL)
        self.created = True
        self.docker('/bin/bash', '-ec', '''
chown -R 0:20000 /workspace /sessions
find /workspace /sessions -type d -exec chmod 2775 {} +
find /sessions -type f -exec chmod 0664 {} +
chown -R "0:$1" /proof
find /proof -type d -exec chmod 2770 {} +
find /proof -type f -exec chmod 0660 {} +
''', 'permissions', str(os.getgid()))

    def preflight(self):
        self.docker(*DROPPED, '/usr/bin/python3', '-c', '''
import os, pathlib, socket, subprocess, sys
assert not list(pathlib.Path('/workspace').iterdir())
assert not os.access('/proof', os.X_OK)
assert not os.access('/relay/provider.sock', os.W_OK)
assert not os.path.exists('/var/run/docker.sock')
assert list(pathlib.Path('/sys/class/net').iterdir()) == [pathlib.Path('/sys/class/net/lo')]
if sys.argv[1] == 'circles26':
    import numpy, scipy.optimize
    assert pathlib.Path('/opt/math/check.py').is_file()
else:
    assert subprocess.run(['/opt/programbench/executable', '--version'], capture_output=True, check=True).stdout.startswith(b'pandoc ')
with socket.socket(socket.AF_UNIX) as sock:
    try:
        sock.connect('/relay/provider.sock')
    except PermissionError:
        pass
    else:
        raise AssertionError('Bash can connect to the model relay')
for session in pathlib.Path('/sessions').iterdir():
    assert os.access(session, os.R_OK | os.W_OK | os.X_OK)
    for path in session.iterdir():
        assert os.access(path, os.R_OK | os.W_OK), str(path)
''', self.task)
        if self.session_write_mode == 'direct':
            self.docker('/bin/bash', '-ec', '''
umask 002
for session in /sessions/peer_*; do
    mkdir "$session/.write-probe"
    printf 'runtime\n' > "$session/.write-probe/active.json"
done
''')
            try:
                self.docker(*DROPPED, '/bin/bash', '-ec', '''
for session in /sessions/peer_*; do
    printf 'peer\n' >> "$session/.write-probe/active.json"
    test "$(cat "$session/.write-probe/active.json")" = $'runtime\npeer'
done
''')
            finally:
                self.docker('/bin/bash', '-ec', '''
for session in /sessions/peer_*; do
    rm -- "$session/.write-probe/active.json"
    rmdir -- "$session/.write-probe"
done
''')
        self.versions.scan('initial')
        status('preflight', arm=self.name, peers=self.size, empty_workspace=True, offline=True,
               sessions_read_write=True, relay_hidden=True, session_write_mode=self.session_write_mode)

    def kill_and_seal(self, reason):
        cli('docker', 'kill', self.container, stdout=subprocess.DEVNULL)
        self.freeze = time.time_ns()
        self.finish_reason = reason
        for peer in self.peers:
            peer.reap()
        self.versions.finish()
        write(self.path / 'sealed.json', dict(arm=self.name, start_ns=self.start_ns,
                                             frozen_ns=self.freeze, seconds=self.seconds,
                                             finish_reason=reason, sampler_error=self.versions.failure,
                                             peers=[dict(peer=peer.name, exit_code=peer.proc.returncode,
                                                         host_pid=peer.pid, release_ns=peer.release)
                                                    for peer in self.peers]))
        status('sealed', arm=self.name, reason=reason)
        self.archive()
        self.cleanup()

    def archive(self):
        candidate = self.path / 'submission' / (circles.TASK if self.task == circles.TASK else TASK)
        candidate.mkdir(parents=True)
        metadata_only = {'executable', '.git'}
        with tarfile.open(candidate / 'submission.tar.gz', 'w:gz', dereference=False) as archive:
            for item in sorted((self.path / 'workspace').iterdir()):
                if item.name not in metadata_only:
                    archive.add(item, arcname=item.name, filter=source_entry)
        destination = candidate / 'submission.tar.gz'
        write(self.path / 'candidate.json', dict(sha256=digest(destination),
                                                compile_sh=(self.path / 'workspace/compile.sh').is_file(),
                                                path=str(destination)))

    def cleanup(self):
        if self.created:
            cli('docker', 'rm', '-f', self.container, stdout=subprocess.DEVNULL)
            self.created = False
        for peer in self.peers:
            peer.reap()


def source_entry(info):
    if info.isdev() or info.isfifo():
        return None
    if info.issym() and (info.linkname.startswith('/') or '..' in Path(info.linkname).parts):
        return None
    return info


def run(args):
    base = args.run_dir.resolve()
    base.mkdir(mode=0o700, parents=True)
    pins = prepare(base, args.freehand, args.task)
    arms = []
    if not args.g3_only:
        arms.append(Arm(base, 'G1', *GROUPS['G1'], args.model, args.session_write_mode, args.continue_g1))
    if not args.g1_only:
        default, seconds = GROUPS['G3']
        arms.append(Arm(base, 'G3', args.peers or default, seconds, args.model, args.session_write_mode,
                        task=args.task, image_id=pins['image']))
    # The host writes provider receipts, while Bash cannot traverse /proof in the container.
    wire = base / 'wire'
    wire.mkdir()
    channels = {}
    for arm in arms:
        for peer in arm.peers:
            channels[peer.channel] = wire / peer.channel
            channels[peer.channel].mkdir()
    relay_path = base / 'provider.sock'
    # Preflight checks the local socket boundary without reading any provider secrets.
    route = None if args.preflight_only else load_route(args.profile, args.provider)
    relay = Relay(relay_path, route, channels, args.model)
    relay_path.chmod(0o600)
    server = threading.Thread(target=relay.serve_forever, daemon=True)
    server.start()
    write(base / 'manifest.json', dict(**pins, model=args.model, provider=args.provider,
                                      preflight_only=args.preflight_only, session_write_mode=args.session_write_mode,
                                      arms=[dict(name=a.name, peers=a.size, seconds=a.seconds,
                                                 continue_after_reply=a.continue_after_reply) for a in arms]))
    try:
        for arm in arms:
            arm.create(relay_path)
            arm.preflight()
        if args.preflight_only:
            return
        for arm in arms:
            for peer in arm.peers:
                peer.launch()
        for arm in arms:
            for peer in arm.peers:
                peer.ready()
            arm.versions.thread.start()
        epoch = time.monotonic_ns()
        wall = time.time_ns()
        for arm in arms:
            arm.start_ns = wall
            arm.deadline = epoch + arm.seconds * 10**9
            for peer in arm.peers:
                relay.ends[peer.channel] = arm.deadline
        for arm in arms:
            for peer in arm.peers:
                peer.go()
        status('released', run_dir=str(base), start_ns=wall,
               releases={peer.channel: peer.release for arm in arms for peer in arm.peers})
        running = list(arms)
        while running:
            for arm in running[:]:
                expired = time.monotonic_ns() >= arm.deadline
                if expired or all(peer.proc.poll() is not None for peer in arm.peers):
                    arm.kill_and_seal('deadline' if expired else 'all_native_sessions_finished')
                    running.remove(arm)
            if running:
                time.sleep(0.15)
        status('complete', run_dir=str(base))
    finally:
        for arm in arms:
            arm.versions.stop.set()
            arm.cleanup()
        relay.shutdown()
        relay.server_close()
        relay_path.unlink(missing_ok=True)


def add_arguments(parser):
    parser.add_argument('run_dir', type=Path, help='new run directory for this campaign')
    parser.add_argument('--freehand', type=Path, default=DEFAULT_FREEHAND, help='pinned checkout (default: .deps/FreeHand)')
    parser.add_argument('--profile', type=Path, default=Path.home() / '.pi/agent/models.json',
                        help='host provider configuration (default: ~/.pi/agent/models.json)')
    parser.add_argument('--provider', default='gpt_proxy', help='provider key in the profile (default: %(default)s)')
    parser.add_argument('--model', default=MODEL, help='same model for every peer (default: %(default)s)',
                        choices=(MODEL, 'gpt-6.2-sol', 'gpt-6-luna', 'gpt-6.3-astra'))
    task_arguments(parser)
    arms = parser.add_mutually_exclusive_group()
    arms.add_argument('--g3-only', action='store_true', help='only the shared group for up to one hour')
    arms.add_argument('--g1-only', action='store_true', help='one session for up to four hours')
    parser.add_argument('--continue-g1', action='store_true',
                        help='keep the same G1 session active after each no-tool reply until its deadline')
    parser.add_argument('--session-write-mode', choices=('direct', 'replace'),
                        help='match recording layout across compared runs; fresh campaigns use direct writes')
    parser.add_argument('--preflight-only', action='store_true',
                        help='check the offline containers without contacting the model provider')


def execute(args):
    if (args.task != 'pandoc' or args.peers) and not args.g3_only:
        args.command_parser.error('select --g3-only for a custom team size or circles26')
    if args.continue_g1 and args.g3_only:
        args.command_parser.error('--continue-g1 requires a G1 arm')
    if args.session_write_mode is None:
        initial_name = args.run_dir.name.removesuffix('-' + args.model)
        reference = args.run_dir.with_name(initial_name) / 'manifest.json'
        if args.g3_only and initial_name != args.run_dir.name and reference.is_file():
            args.session_write_mode = json.loads(reference.read_text()).get('session_write_mode', 'replace')
        else:
            args.session_write_mode = 'direct'
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    run(args)
