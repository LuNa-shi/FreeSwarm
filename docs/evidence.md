# 怎样读一次 FreeSwarm 运行

[首页](../README.zh-CN.md) · [实验条件](../bench/pandoc/README.md) · [审计实现](../src/freeswarm/audit.py)

先读 `report.md` 确认模型、组别、实测耗时和得分，再用 `replay.html` 定位感兴趣的工具调用。要判断一个实例是否采用了另一个实例的成果，还需要沿着工具输出、模型请求和后续修改逐步核对。

## 从一次读取追到后续请求

以一次 GPT-6.2 Sol 的 G3 运行为例。四个实例从空目录启动，自发使用 `COORDINATION.md`。它们在 59.68 分钟内结束，交付通过了 5,214 个有效用例中的 3,407 个。该次运行使用早期的 `replace` 会话写入设置。

| 在已核验请求中找到的读取记录 | 条数 |
| --- | ---: |
| 另一个实例写过的 `/workspace/COORDINATION.md` | 37 |
| 另一个实例的 `/sessions/peer_*/transcript.json` | 12 |

要复核同类数字，打开 `G3/audit/read-and-adoption.tsv`，筛选 `accepted_request` 非空的行，再按 `path` 分组。对 transcript 还需确认 `actor` 与 `session_peer` 不同。审计按工具调用、路径和操作类型去重，一条记录可能只涉及文件的一小段，同一次模型请求也可能对应多条读取记录。

1. **看到了什么**。用 `tool_id` 对齐 `timeline.tsv` 的命令，结合 `before_sha256` 确定当时文件的采样版本。
2. **哪些内容进入了请求**。审计查找在工具输出中出现、去除首尾空白后至少 36 个字符的文件行，核对输出摘要与后续请求。最早匹配到的请求序号写入 `accepted_request`。超过 2,000,000 字节或包含空字节的版本不做文本比对。空值表示缺少这条证据。
3. **后来做了什么**。检查该实例接下来的命令、源码差异或测试结果。若只看到了别人的内容，尚不能据此认定采用、纠错或得分提升。

以上数字来自单次本地实测。仓库没有收录该次运行的原始会话和提交。

## 产物索引

以 `runs/pandoc-01/` 为根目录。表中以 G3 为例，G1 的目录结构相同。

| 路径 | 主要用途 |
| --- | --- |
| `manifest.json`、`G3/sealed.json` | 检查版本、组别、时限、实际起止时间与退出码 |
| `G3/candidate.json`、`G3/submission/` | 对照提交归档的 SHA-256 与源码内容 |
| `G3/scorer.json`、`G3/score.json` | 核对评分器版本、评测依赖、有效用例和异常 |
| `wire/`、`G3/proof/` | 宿主机保存的请求回执、工具调用和系统调用记录 |
| `G3/audit/timeline.tsv` | 用 UTC 时间串联请求、回复和 Bash 调用，比较早期轮次的行为 |
| `G3/audit/read-and-adoption.tsv` | 追查跨实例读取及其后续请求 |
| `G3/audit/overwrite.tsv` | 检查不同实例相继写入同一文件的版本、删行和已观察到的读取 |
| `G3/audit/transcript.tsv` | 区分原生会话自编辑、其他实例写入、请求核验及回滚 |
| `G3/audit/version-lineage.jsonl`、`G3/versions/` | 按时间和哈希还原采样到的文件版本 |
| `G3/audit/summary.json` | 汇总各实例请求数、工具数、跨实例事件与最终源码的行级归属 |

运行中执行 `uv run freeswarm audit runs/pandoc-01/G3 --live` 可将临时结果写入 `audit-live/`。冻结后由 `finish` 生成正式审计，也可单独执行 `uv run freeswarm audit runs/pandoc-01/G3` 重建。

## 解释边界

- 版本采样间隔约 350 毫秒。短暂版本、超过 16 MiB 的文件和不可读文件可能缺少快照。没有观察到读取，不能证明从未读取。
- 两个实例相继写同一文件可能是合并，也可能是覆盖。需要比对差异、后续编译或测试，再判断改动是否丢失。
- 评分分母排除评测清单中忽略的项。回执缺项、重复或有系统错误时，`score` 为空。报告会单独标明编译失败。
- 回放含真实命令、输出和源码。原始运行目录、凭据以及离线评测数据应保存在本地。
