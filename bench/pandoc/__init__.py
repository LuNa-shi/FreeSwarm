"""Pandoc cleanroom identity and follow-up models."""

IMAGE = 'programbench/jgm_1776_pandoc.5caad90:task_cleanroom_v6'
IMAGE_ID = 'sha256:02add2de637e9b5f42ecb3600944a15f7a6311107a872f2a95b31eb97c279681'
TASK = 'jgm__pandoc.5caad90'
GROUPS = {'G1': (1, 4 * 3600), 'G3': (4, 3600)}  # peer count, wall-clock seconds
VARIANT_MODELS = ('gpt-6.2-sol', 'gpt-6-luna')
