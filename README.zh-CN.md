[English](README.md) · [Apache-2.0](LICENSE)

<p align="center">
  <img src="docs/assets/freeswarm.svg" alt="FreeSwarm · 四个 FreeHand 实例共享一个工作区，交付一份源码" width="820">
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="bench/pandoc/README.md">Pandoc 实验</a> ·
  <a href="bench/circles/README.md">26 圆装填</a> ·
  <a href="docs/evidence.md">审计与回放</a> ·
  <a href="#开发">开发</a>
</p>

**把四个 [FreeHand](https://github.com/microsoft/FreeHand) 放进同一个空目录，它们会怎么一起写程序？**

FreeSwarm 用 [ProgramBench](https://github.com/facebookresearch/ProgramBench) 的 Pandoc 重实现任务观察这个问题。四个实例同时出发，只有 Bash、参考程序和公开文档。它们能读写相同的源码和彼此的会话。启动器告知身份、目标、可见目录和时限，分工与沟通方式由实例自己决定。

一次 GPT-6.2 Sol 运行中，实例自发创建了 `COORDINATION.md`，也读取了彼此的实时会话。我们在后续模型请求中核实了 **37 条协调文档读取记录和 12 条跨实例 transcript 读取记录**。[这些数字是怎么数的？](docs/evidence.md#从一次读取追到后续请求)

## 快速开始

在仓库根目录用 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/) 查看实际发给模型的首条用户消息。这一步无需 Docker、模型凭据或评测数据。

```bash
git clone https://github.com/LuNa-shi/FreeSwarm.git
cd FreeSwarm
uv sync --locked
uv run freeswarm prompt G3 --peer 2
uv run freeswarm prompt G1
uv run freeswarm --help
uv run python bench/circles/check.py examples/packing.json
```

最后一条命令会验算[四个实例交付的 26 圆构造](docs/assets/packing.svg)。预期输出包含 `"valid": true`，半径之和约为 2.6359830849。

按 [Pandoc 环境准备](bench/pandoc/README.md#准备环境) 下载固定版本的依赖后，先做离线预检。它会检查两个容器的初始目录、网络和读写权限，不会调用模型。

```bash
uv run freeswarm run runs/check-01 --preflight-only
```

## 运行一次对照

| 组别 | 启动方式 | 墙钟时限 | 交付 |
| --- | --- | --- | --- |
| G1 · 单会话 | 一个 FreeHand，独立工作区 | 最多 4 小时 | 一份源码 |
| G3 · 共享组 | 四个同模型 FreeHand，共享工作区和会话目录 | 最多 1 小时 | 一份源码 |

两组默认同时启动，分别在断网容器里求解。默认允许自然结束。要让 G1 在提前作答后沿用原会话继续，请给 `run` 加上 `--continue-g1`。两种停止规则应分开报告。

> **正式运行会消耗模型额度。** 先[配置宿主机上的模型服务](bench/pandoc/README.md#配置模型服务)。除墙钟时限外，没有额外的轮数或费用上限。

```bash
uv run freeswarm run runs/pandoc-01 --model gpt-6.2-sol
uv run freeswarm finish runs/pandoc-01
uv run freeswarm progress runs/pandoc-01 --markdown runs/pandoc-01/report.md
uv run freeswarm replay runs/pandoc-01 runs/pandoc-01/replay.html
```

运行时可在另一个终端执行 `uv run freeswarm progress runs/pandoc-01`。结束后打开 `report.md` 看得分和实际耗时，打开 `replay.html` 按时间查看每个实例的操作。[审计指南](docs/evidence.md) 说明如何判读跨实例读取、文件覆盖和会话编辑。

如需单独运行 16 人 Pandoc 组，使用 `run` 的 `--g3-only --peers 16`。请同时检查实际收到完整回复的实例数和服务容量错误。数学任务的构造格式和精确验算规则见 [26 圆装填](bench/circles/README.md)。

## 开发

| 目录 | 从这里读起 |
| --- | --- |
| [src/freeswarm/](src/freeswarm/) | [命令入口](src/freeswarm/cli.py)、[进程与容器](src/freeswarm/runner.py)、[取证](src/freeswarm/capture.py)、[审计](src/freeswarm/audit.py) |
| [bench/pandoc/](bench/pandoc/) | [题面](bench/pandoc/task.txt)、[首条消息](bench/pandoc/prompt.py)、[离线评分](bench/pandoc/score.py) |
| [test/](test/) | 命令行、会话生命周期、版本采样、跨实例读取核验、源码归档与评分测试 |

```bash
uv run pytest -q
uv run pyflakes src bench test
uv build --wheel
```

运行数据默认留在本地的 `runs/`。回放可能包含完整命令、输出与源码，分享前请检查敏感信息。
