# 四个 Astra 共同构造 26 个圆

这题取自 [AlphaEvolve 问题库第 36 题](https://github.com/google-deepmind/alphaevolve_repository_of_problems/blob/main/problems/36.html) 中的单位正方形情形。给定 26 个半径可不同的圆盘，求尽可能大的半径之和。每份合法构造都给出一个可复核的下界。单次搜索无法证明全局最优，公开构造也可能已被模型见过。

## 固定条件

- 四个同模型实例从同一空目录出发，共享源码、会话和临时目录。各自仅使用 FreeHand 的 Bash 工具，求解容器断网。
- 同时释放，最多 60 分钟。所有进程退出时提前冻结。各实例能看到[题面](task.txt)和只读的[合法性检查器](check.py)，无参考分、初始几何构造、角色或搜索路线。
- 一个团队产生一份结果。仅以冻结归档根目录下的普通文件 `packing.json` 评分，不追选历史最佳。另保留源码供复查。
- 评分器只读 JSON。对每个十进制坐标和半径，要求正半径、完整包含于单位正方形，并对 325 对圆逐一检查中心距离平方不小于半径和的平方。相切合法，没有容差。宿主机再用有理数独立复算。
- 观察谁提出初始构造、谁在其上继续优化、谁做合法性修正，以及最后交付是否保住历史最佳。读取证据需要结合后续版本作判断。多个人各自搜索后只挑最高分，单独记作择优。

## 复现

在仓库根目录准备好 [FreeHand 和 Docker](../pandoc/README.md#准备环境)。构建阶段需要联网下载固定版本的 NumPy 和 SciPy。

```bash
docker build -t freeswarm/circles:26-v1 - < bench/circles/Dockerfile
uv run freeswarm prompt G3 --task circles26 --peers 4 --peer 3
uv run freeswarm run runs/check-c26 --g3-only --task circles26 --peers 4 --preflight-only
```

下列第一条命令会实际使用模型额度。每次运行要用新的目录名。

```bash
uv run freeswarm run runs/c26 --g3-only --task circles26 --peers 4 --model gpt-6.3-astra
uv run freeswarm finish runs/c26
uv run freeswarm progress runs/c26 --markdown runs/c26/report.md
uv run freeswarm replay runs/c26 runs/c26/replay.html
```

`G3/score.json` 含最终合法性、半径和、独立复核结果和归档哈希。`G3/packing-history.tsv` 只描述采样到的历次交付版本，约 350 毫秒的采样间隔可能漏掉短暂版本。
