<p align="center">
  <img src="docs/assets/freeswarm.svg" alt="FreeSwarm — four FreeHand peers share one workspace and deliver one submission" width="820">
</p>

[中文说明](README.zh-CN.md) · [Quick start](#quick-start) · [Experiment setup](#run-an-experiment) · [Apache-2.0](LICENSE)

**What happens when four coding agents start in the same empty directory?**

FreeSwarm runs [FreeHand](https://github.com/microsoft/FreeHand) agents side by side. Each gets the same task, a Bash tool, and read/write access to the shared files and each other's sessions. The agents decide how to divide the work. FreeSwarm freezes one submission, scores it offline, and builds a replay so you can see who read, changed, or overwrote what.

## Quick start

With Python 3.11+ and [uv](https://docs.astral.sh/uv/), inspect the actual Chinese prompts and verify a saved result. These commands need no Docker, model account, or benchmark downloads.

```bash
git clone https://github.com/LuNa-shi/FreeSwarm.git
cd FreeSwarm
uv sync --locked
uv run freeswarm prompt G1
uv run freeswarm prompt G3 --peer 2
uv run python bench/circles/check.py examples/packing.json
```

The checker should print `"valid": true` with a radius sum starting with `2.6359830849`. It checks all 26 boundaries and 325 pairs using exact decimal arithmetic.

## Two experiments

<img align="right" width="230" src="docs/assets/packing.svg" alt="Verified packing of 26 circles in a unit square">

**[Reimplement Pandoc](bench/pandoc/task.txt).** Agents can query a reference executable and read its public docs. In one four-agent GPT-6.2 Sol run, the team passed **3,407 of 5,214** scored tests in 59.68 minutes. The agents created their own coordination file.

| Reads matched to subsequent model requests | Count |
| --- | ---: |
| Shared coordination file written by another agent | 37 |
| Another agent's transcript | 12 |

These counts measure exposure to a teammate's work. Establishing whether it helped requires examining subsequent changes. See the [audit method](docs/evidence.md) for matching rules and limitations.

**[Pack 26 circles](bench/circles/README.md).** Four agents submitted [these coordinates](examples/packing.json) for circles in a unit square. The verified radius sum gives a feasible lower bound. Both examples are individual runs.

<br clear="right">

## Run an experiment

Use a dedicated Linux host with Docker. Follow the [pinned setup instructions](bench/pandoc/README.md) for FreeHand, the task image, offline evaluator, and host credentials. Detailed guides and task prompts are in Chinese. The CLI lists supported model IDs in `uv run freeswarm run --help`.

Check container isolation first. Use a fresh run directory each time.

```bash
uv run freeswarm run runs/check-01 --preflight-only
```

Both G1 and G3 should report `true` for `empty_workspace`, `offline`, `sessions_read_write`, and `relay_hidden`. Preflight skips model calls and scoring.

| Pandoc group | Agents | Wall time limit | Output |
| --- | --- | --- | --- |
| G1 | One | 4 hours | One submission |
| G3 | Four by default, also supports 8 or 16 | 1 hour | One shared submission |

**The following run uses paid model calls.** Both groups start together and may finish early. There is no spending cap in the runner. Solver shells are offline, but the host sends model inputs to your configured provider. Keep credentials outside the checkout and review traces before sharing them.

```bash
uv run freeswarm run runs/pandoc-01 --model gpt-6.2-sol
uv run freeswarm finish runs/pandoc-01
uv run freeswarm progress runs/pandoc-01 --markdown runs/pandoc-01/report.md
uv run freeswarm replay runs/pandoc-01 runs/pandoc-01/replay.html
```

Open `report.md` for scores and elapsed time, then `replay.html` for the timeline. Compare the [audit code](src/freeswarm/audit.py) with the generated `G3/audit/read-and-adoption.tsv` to trace reads into later requests.

## Development

```bash
uv run pytest -q
uv run pyflakes src bench test
uv build --wheel
```

FreeSwarm is licensed under [Apache-2.0](LICENSE). External runtimes, images, and benchmark data are obtained separately under their own terms.
