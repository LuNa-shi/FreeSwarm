"""Maximize the sum of the radii of 26 circles in a unit square."""

from pathlib import Path

IMAGE = 'freeswarm/circles:26-v1'
TASK = 'circles26'
CHECKER = Path(__file__).with_name('check.py')
