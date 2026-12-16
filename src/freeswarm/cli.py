"""Observe FreeHand agents solving the same task in a shared workspace."""

import argparse

from bench.pandoc import prompt, score, variants

from . import audit, finish, progress, replay, runner


def main(argv=None):
    parser = argparse.ArgumentParser(prog='freeswarm', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, module in (
        ('prompt', prompt),
        ('run', runner),
        ('progress', progress),
        ('finish', finish),
        ('replay', replay),
        ('audit', audit),
        ('score', score),
        ('variants', variants),
    ):
        command = commands.add_parser(name, help=module.__doc__, description=module.__doc__)
        module.add_arguments(command)
        command.set_defaults(handler=module.execute, command_parser=command)
    args = parser.parse_args(argv)
    return args.handler(args)
