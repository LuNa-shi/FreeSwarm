"""Show live progress or write a Markdown report from host receipts."""

import json
import os
from pathlib import Path

from bench import circles
from bench.pandoc import VARIANT_MODELS

from .audit import records, utc


def info(run):
    manifests = (run, *(run.with_name(run.name + '-' + model) for model in VARIANT_MODELS))
    result = []
    for directory in manifests:
        manifest_file = directory / 'manifest.json'
        if not manifest_file.is_file():
            continue
        manifest = json.loads(manifest_file.read_text())
        for arm in manifest['arms']:
            name = arm['name']
            path = directory / name
            peers = {}
            starts = []
            for index in range(arm['peers']):
                peer = f'peer_{index}'
                wire = directory / 'wire' / f'{name}-{peer}' / 'wire.jsonl'
                rows = list(records(wire))
                responses = [row for row in rows if row['kind'] == 'response']
                requests = [row for row in rows if row['kind'] == 'request']
                usage = [row['usage'] for row in responses if row.get('usage')]
                if requests:
                    starts.append(requests[0]['ts_ns'])
                finish = next((row.get('status') or row.get('error') for row in
                               records(path / 'proof' / peer / 'tools.jsonl')
                               if row.get('action') in ('finish', 'error')), None)
                completed = [r for r in responses if r.get('http') == 200 and r.get('status') == 'completed']
                peers[peer] = dict(requests=len(requests), replies=sum(row.get('http') == 200 for row in responses),
                                   completed=len(completed), unavailable=sum(r.get('http') == 503 for r in responses),
                                   first_reply_utc=utc(completed[0]['ts_ns']) if completed else None,
                                   input=sum(row.get('input_tokens', 0) for row in usage),
                                   output=sum(row.get('output_tokens', 0) for row in usage), finish=finish)
            sealed = path / 'sealed.json'
            score_file = path / 'score.json'
            audit_file = path / 'audit/summary.json'
            result.append(dict(task=manifest.get('task', 'pandoc'), model=manifest['model'], arm=name, path=str(path), limit_seconds=arm['seconds'],
                               first_request_utc=utc(min(starts)) if starts else None,
                               first_request_spread_ms=(max(starts)-min(starts))/10**6 if starts else None,
                               sealed=json.loads(sealed.read_text()) if sealed.is_file() else None, peers=peers,
                               score=json.loads(score_file.read_text()) if score_file.is_file() else None,
                               audit=json.loads(audit_file.read_text()) if audit_file.is_file() else None))
    return result


def add_arguments(parser):
    parser.add_argument('initial_run', type=Path)
    parser.add_argument('--markdown', type=Path)


def execute(args):
    rows = info(args.initial_run.resolve())
    if args.markdown:
        args.markdown.write_text(markdown(rows, args.markdown.parent.resolve()), encoding='utf-8')
    else:
        print(json.dumps(rows, ensure_ascii=False, indent=2))


def markdown(rows, relative_to):
    math = bool(rows) and rows[0]['task'] == circles.TASK
    title = '26 圆装填' if math else 'ProgramBench Pandoc'
    metric = '半径之和' if math else '官方有效用例'
    lines = [
        f'# FreeSwarm · {title}',
        '',
        f'| 模型 | 组 | 时限 | 实测耗时 | {metric} | 已核验请求 | 输入 tokens | 输出 tokens |',
        '|---|---|---:|---:|---:|---:|---:|---:|',
    ]
    for row in rows:
        if row['score'] and row['task'] == circles.TASK:
            grade = row['score']['sum_radii'] or '构造无效'
        elif row['score'] and row['score']['score'] is not None:
            score = row['score']
            grade = f"{score['passed']:,}/{score['eligible']:,}（{score['score']:.2%}）"
        elif row['score'] and row['score']['error'] == 'compile_failed':
            grade = '0（编译失败，用例未运行）'
        elif row['score'] and row['score']['error']:
            grade = row['score']['error']
        else:
            grade = '待评分'
        seal = row['sealed']
        elapsed = (seal['frozen_ns']-seal['start_ns'])/6e10 if seal else None
        elapsed_text = f'{elapsed:.2f} min' if elapsed is not None else '运行中'
        peers = list(row['peers'].values())
        verified = f"{sum(peer['verified'] for peer in row['audit']['peers'].values()):,}" if row['audit'] else '待核验'
        lines.append(f"| {row['model']} | {row['arm']} × {len(peers)} | {row['limit_seconds']//60} min | {elapsed_text} | {grade} | "
                     f"{verified} | {sum(peer['input'] for peer in peers):,} | "
                     f"{sum(peer['output'] for peer in peers):,} |")
    lines.extend(('', '输入 token 包含缓存命中。G3 从空工作区启动，组内所有实例共同交付一份结果。'))
    for row in rows:
        arm = Path(row['path'])
        relative = os.path.relpath(arm, relative_to)
        lines.extend(('', f"## {row['model']} · {row['arm']}", ''))
        group = row['peers']
        responded = sum(bool(p['completed']) for p in group.values())
        errors = [name for name, p in group.items() if p['finish'] == 'error']
        failures = sum(p['unavailable'] for p in group.values())
        lines.append(f"启动 {len(group)} 个实例，其中 {responded} 个收到过完整模型回复。"
                     f"共 {failures} 次 HTTP 503，{len(errors)} 个实例因错误退出。")
        if errors or failures:
            lines.extend(('', '| 实例 | 完整回复 | HTTP 503 | 首次完整回复（UTC） | 状态 |',
                          '|---|---:|---:|---|---|'))
            for name, peer in group.items():
                state = peer['finish'] or ('已冻结' if row['sealed'] else '运行中')
                lines.append(f"| {name} | {peer['completed']} | {peer['unavailable']} | "
                             f"{peer['first_reply_utc'] or '—'} | {state} |")
        lines.append('')
        if row['score']:
            lines.append(f"[评分回执]({relative}/score.json) · [源码归档清单]({relative}/candidate.json)")
        if row['task'] == circles.TASK and row['score']:
            lines.extend(('', f"[历次采样构造]({relative}/packing-history.tsv) · 仅以冻结时的 packing.json 计分。"))
            if (arm / 'packing.svg').is_file():
                lines.extend(('', f'![最终装填图]({relative}/packing.svg)'))
        if row['sealed']:
            seal = row['sealed']
            reason = ('所有进程退出后冻结。' if seal['finish_reason'] == 'all_native_sessions_finished'
                      else '达到运行时限后冻结。')
            lines.extend(('', reason))
        if row['audit']:
            audit = row['audit']
            lines.extend(('', f"跨目录或跨来源读取 {audit['read_rows']} 条，已核实进入实际请求 "
                          f"{audit['read_rows_in_verified_requests']} 条。检测到 {audit['overlap_rows']} 条可归因的"
                          '跨 peer 版本替换。版本替换需结合差异判断影响。'))
            if 'transcript_edits' in audit:
                lines.extend(('', f"有 {audit['active_transcript_reads_in_verified_requests']} 条跨 peer 实时 transcript 读取"
                              f"进入实际请求。原生运行时记录 {audit['transcript_edits']} 次 transcript 编辑，"
                              f"其中 {audit['transcript_edits_in_verified_requests']} 次进入下一次已核验请求，"
                              f"{audit['transcript_reverts']} 次回滚。工具成功写入其他 peer 实时 transcript "
                              f"的记录数为 {audit['cross_transcript_writes']}。"))
            if 'cross_other_native_session_writes' in audit:
                lines.extend(('', f"另有 {audit['cross_other_native_session_writes']} 条对其他 peer 原生会话文件的写操作，"
                              f"以及 {audit['cross_peer_created_session_file_writes']} 条对其他 peer 会话目录内自建文件的写操作。"))
            lines.extend(('',
                          f"[时间线]({relative}/audit/timeline.tsv) · "
                          f"[读取与请求]({relative}/audit/read-and-adoption.tsv) · "
                          f"[覆盖]({relative}/audit/overwrite.tsv) · [Session]({relative}/audit/transcript.tsv)"))
    lines.extend(('', '时间线中以工具时间窗关联的记录需要用请求内容或具体命令复核。'
                  '哈希来自宿主机约每 350 毫秒进行的文件采样，短暂版本可能只留下系统调用。'
                  '进入请求的读取记录需要和后续动作配对，才能确认协作采用。'
                  '分数和互动指标来自每个模型的一次运行。'))
    return '\n'.join(lines) + '\n'
