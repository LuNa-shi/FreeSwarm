# Pandoc 重实现

[返回 FreeSwarm](../../README.zh-CN.md) · [任务说明](task.txt) · [提示词](prompt.py) · [评分代码](score.py) · [证据说明](../../docs/evidence.md)

任务 ID 为 `jgm__pandoc.5caad90`。实例可以把输入交给参考程序，观察输出、错误信息和退出状态。交付目录须含原创源码和根目录下的 `compile.sh`。评测器离线执行 `./compile.sh`，然后调用生成的 `./executable`。

## 准备环境

以下命令从 **FreeSwarm 仓库根目录** 运行。宿主机需要 Linux、Python 3.11+、uv、Git 和本地 Docker Engine。正式采集需要能通过 `sudo -n strace` 附加到容器进程，准备离线软件包还需要 `dpkg-scanpackages`。运行目录请用较短的本地路径，以免超过 Unix socket 的路径长度限制。

### 1. 准备求解容器

```bash
uv sync --locked
mkdir -p .deps
git clone https://github.com/microsoft/FreeHand.git .deps/FreeHand
git -C .deps/FreeHand checkout --detach 67a968330f376e5b3791e2778caf27cd908c5781
docker pull programbench/jgm_1776_pandoc.5caad90:task_cleanroom_v6
uv run freeswarm run runs/preflight-01 --preflight-only
```

成功时会打印两条 `preflight` 记录，分别对应 G1 和 G3。确认 `empty_workspace`、`offline`、`sessions_read_write` 和 `relay_hidden` 均为 `true`。预检不会连接模型，也不检查正式运行需要的 strace 权限。每次启动请指定一个尚不存在的目录。

### 2. 准备评测器

准备阶段需要联网。下列命令把测试包放入 Hugging Face 默认缓存，把评测所需的 APT 包和 Python wheels 放入 `runs/scorer-deps/`。首次准备后可复用。已检出相同版本时，可以将现有检出链接到对应的 `.deps/` 路径。

```bash
git clone https://github.com/facebookresearch/ProgramBench.git .deps/ProgramBench
git -C .deps/ProgramBench checkout --detach 895f65916bc5ba34a915d36da321fde0301125ad
uv sync --project .deps/ProgramBench --frozen --no-dev
.deps/ProgramBench/.venv/bin/python - <<'PY'
from huggingface_hub import hf_hub_download
from bench.pandoc import TASK

for branch in ('08afe9ff1778', 'ea7a9f0674dc'):
    hf_hub_download('programbench/ProgramBench-Tests',
                    f'{TASK}/tests/{branch}.tar.gz',
                    repo_type='dataset', revision='5954a1957b5e0d770ec2c5523506abd212806315')
PY
uv run freeswarm score --prepare-deps
```

启用自定义 Hugging Face 缓存时，单独执行 `freeswarm score` 并用 `--blobs` 指向包含任务 ID 子目录的测试快照。使用其他仓库路径时，`run` 接受 `--freehand PATH`，`finish` 和 `score` 接受 `--evaluator PATH`。评测器使用该检出下的 `.venv/bin/python`。

## 配置模型服务

默认读取宿主机 `~/.pi/agent/models.json` 中的 `providers.gpt_proxy`。也可以用 `--profile PATH --provider NAME` 选取现有配置。选中条目需包含以下字段。

| 字段 | 含义 |
| --- | --- |
| `api` | `openai-responses` |
| `baseUrl` | API 根地址，通常以 `/v1` 结尾 |
| `apiKey` | 已解析的凭据字符串，不能使用环境变量引用或命令占位符 |

将文件保存在仓库外，限制为当前用户可读。上游凭据只供宿主机中继使用。求解容器内的 FreeHand 运行时通过 Unix socket 请求模型，Bash 没有对外网络或中继访问权。

## 运行与评测

下列命令会实际调用模型。两组同时启动的完整流程见[首页](../../README.zh-CN.md#运行一次对照)。单独运行某一组时可以选用以下命令。

```bash
uv run freeswarm run runs/team-01 --g3-only --model gpt-6.2-sol
uv run freeswarm run runs/single-01 --g1-only --continue-g1 --model gpt-6.2-sol
```

运行目录出现 `manifest.json` 后即可另开终端启动 `finish`。它会等待各组独立冻结，随后并行启动审计与评分。也可等全部求解结束后再执行。

```bash
uv run freeswarm finish runs/team-01
uv run freeswarm progress runs/team-01 --markdown runs/team-01/report.md
uv run freeswarm replay runs/team-01 runs/team-01/replay.html
```

| 实验条件 | 实际行为 |
| --- | --- |
| 首条消息 | `freeswarm prompt G3 --peer 0` 与运行时共用同一个生成函数。G1 省略同伴信息 |
| 可见目录 | G3 四个实例共享空的 `/workspace` 和可读写的 `/sessions/peer_0` 至 `/sessions/peer_3`。参考程序和公开文档在只读的 `/opt/programbench` |
| 上下文 | 窗口为 262,144 tokens，自动压缩关闭。实例仍可自行编辑会话 |
| 默认停止 | 完整的无工具回复可结束该实例。组内所有进程退出或达到时限后冻结，检查退出码区分正常结束与错误 |
| `--continue-g1` | 单实例自然作答后，向同一进程的同一会话追加剩余时间与继续完善的要求。错误退出时不重启 |
| `--session-write-mode` | 新运行默认 `direct`。早期实验使用 `replace`，部分原生记录需替换目录项才能更新。对照时保持一致 |

[variants.py](variants.py) 保留了早期的多模型实验顺序。`uv run freeswarm variants runs/team-01 --check-models` 只查询服务的模型列表。去掉该选项会等待初始 G3 冻结，再依次启动 GPT-6.2 Sol 和 GPT-6 Luna 的新 G3 并评分，会产生额外用量。
