"""Print the initial user message for one peer without starting Docker or calling a model."""

from pathlib import Path

from bench import circles

from . import GROUPS


def task_prompt(peer, size, seconds, task='pandoc'):
    common = (f'你的工作目录是 /workspace。请在 {seconds // 60} 分钟内完成以下任务，'
              '交付以该目录中的文件为准。')
    if size > 1:
        names = '、'.join(f'peer_{i}' for i in range(size))
        count = '四' if size == 4 else str(size)
        common = (f'{names} {count}个 FreeHand 实例同时处理同一道题。'
                  f'你是 {peer}。{count}个实例共享 /workspace，会话分别位于 /sessions/peer_0 至 '
                  f'/sessions/peer_{size-1}。每个实例对这些目录有相同的读写权限。' + common)
    path = circles.CHECKER if task == circles.TASK else Path(__file__)
    return common + '\n\n' + path.with_name('task.txt').read_text(encoding='utf-8').strip() + '\n'


def task_arguments(parser):
    parser.add_argument('--task', choices=('pandoc', circles.TASK), default='pandoc')
    parser.add_argument('--peers', type=int, choices=(4, 8, 16), help='shared group size (default: 4)')


def add_arguments(parser):
    parser.add_argument('group', choices=GROUPS)
    task_arguments(parser)
    parser.add_argument('--peer', type=int, default=0, help='peer index (default: 0)')


def execute(args):
    if args.group == 'G1' and (args.peers or args.task != 'pandoc'):
        args.command_parser.error('G1 is a single Pandoc session')
    default, seconds = GROUPS[args.group]
    size = args.peers or default
    if not 0 <= args.peer < size:
        args.command_parser.error(f'peer index must be between 0 and {size-1}')
    print(task_prompt(f'peer_{args.peer}', size, seconds, args.task), end='')
