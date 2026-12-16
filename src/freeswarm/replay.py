"""Render an offline replay from a frozen campaign's host evidence."""

import csv
from datetime import datetime
import json
import os
from pathlib import Path

from bench import circles

from .audit import records, utc
from .progress import info


def table(path):
    with path.open(encoding='utf-8', newline='') as source:
        yield from csv.DictReader(source, delimiter='\t')


def fields(row, fields_to_show):
    return '\n'.join(f'{label}  {row[key]}' for key, label in fields_to_show if row.get(key) is not None
                     and row[key] != '')


def collect(row, output):
    arm = Path(row['path'])
    start = row['sealed']['start_ns']
    events = []

    def append(at, peer, kind, title, body):
        events.append(dict(timestamp=at, at=round((at - start) / 1e6), utc=utc(at), peer=peer,
                           kind=kind, title=title, body=body))

    for peer in row['peers']:
        proof = arm / 'proof' / peer
        session = arm / 'sessions' / peer
        launch = next(member['release_ns'] for member in row['sealed']['peers'] if member['peer'] == peer)
        append(launch, peer, '消息', '首条 User 提示词', (proof / 'launch-prompt.txt').read_text())
        for event in records(arm.parent / 'wire' / f'{arm.name}-{peer}' / 'wire.jsonl'):
            if event['kind'] == 'request':
                title = f"请求 #{event['sequence']}"
            else:
                title = f"回执 #{event['sequence']} · HTTP {event.get('http')} · {event.get('status') or '未知'}"
            body = fields(event, (('model', '模型'), ('effort', '推理强度'), ('tools', '工具'),
                                  ('sha256', '请求 SHA-256'), ('response_id', '回执 ID'),
                                  ('error', '转发错误'), ('provider_error', '服务错误')))
            append(event['ts_ns'], peer, '模型请求', title, body)
        tool_log = list(records(proof / 'tools.jsonl'))
        ends = {event['tool_id']: event for event in tool_log if event['kind'] == 'tool_end'}
        for event in tool_log:
            if event['kind'] == 'tool_start':
                description = event['args'].get('description') or event.get('name', '工具')
                end = ends.get(event['tool_id'])
                title = f"{event['tool_id']} · {description}"
                timing = f"结束 {utc(end['ts_ns'])}" if end else '缺少工具结束记录'
                body = '\n\n'.join((f"轮次 {event['turn']} · 原生请求 #{event['request']} · {timing}",
                                    '命令\n' + event['args'].get('command', ''),
                                    '模型收到的输出\n' + (end or {}).get('result', '')))
                append(event['ts_ns'], peer, 'Bash', title, body)
            if event.get('action') in ('continuation_prompt', 'error', 'finish'):
                append(event['ts_ns'], peer, '消息', event['action'],
                       event.get('text') or event.get('status') or event.get('error', ''))
        for event in records(session / 'log/journal.jsonl'):
            if event['kind'] in ('assistant', 'user'):
                append(round(event['ts'] * 1e9), peer, '消息', f"{event['kind']} · 第 {event['turn']} 轮",
                       event.get('text') or event.get('content', ''))

    audit = arm / 'audit'
    for event in table(audit / 'read-and-adoption.tsv'):
        title = event['path']
        if event['accepted_request']:
            title += f" → 核验请求 #{event['accepted_request']}"
        append(round(datetime.fromisoformat(event['utc']).timestamp() * 1e9), event['actor'], '跨 peer 读取', title,
               fields(event, (('owner', '前版来源'), ('tool_id', '工具'), ('operation', '操作'),
                              ('before_sha256', '采样版本 SHA-256'), ('excerpt_sha256', '匹配文本 SHA-256'),
                              ('provider_call_id', '调用 ID'), ('trace_line', '系统调用日志行'))))
    for event in table(audit / 'overwrite.tsv'):
        append(round(datetime.fromisoformat(event['utc']).timestamp() * 1e9), event['next_peer'], '版本替换', event['path'],
               fields(event, (('previous_peer', '前版来源'), ('previous_sha256', '上一版 SHA-256'),
                              ('next_sha256', '下一版 SHA-256'), ('removed_lines', '移除行数'),
                              ('observed_read', '前版读取'), ('finding', '观测类别'))))
    for event in table(audit / 'transcript.tsv'):
        append(round(datetime.fromisoformat(event['utc']).timestamp() * 1e9), event['writer'] or event['target'],
               '会话文件', f"{event['kind']} · {event['path']}",
               fields(event, (('target', '会话'), ('scope', '文件范围'), ('tool_id', '工具'),
                              ('edit', '原生编辑编号'), ('added', '新增项目'), ('removed', '移除项目'),
                              ('before_sample_sha256', '前次采样 SHA-256'), ('after_sample_sha256', '下次采样 SHA-256'),
                              ('next_request', '下一次请求'), ('accepted_request', '已核验请求'),
                              ('accepted_request_sha256', '已核验请求 SHA-256'))))
    score = row['score']
    if row['task'] == circles.TASK:
        grade = score['sum_radii'] or '构造无效'
    else:
        grade = f"{score['passed']:,} / {score['eligible']:,}（{score['score']:.2%}）" if score['score'] is not None else '构建失败'
    links = {label: os.path.relpath(arm / target, output.parent) for label, target in
             (('时间线', 'audit/timeline.tsv'), ('跨 peer 读取', 'audit/read-and-adoption.tsv'),
              ('版本覆盖', 'audit/overwrite.tsv'), ('Session 核验', 'audit/transcript.tsv'), ('评分回执', 'score.json'))}
    events.sort(key=lambda event: event['timestamp'])
    for event in events:
        del event['timestamp']
    return dict(name=f"{row['model']} · {len(row['peers'])} peers · {row['arm']}", grade=grade, links=links, events=events)


def add_arguments(parser):
    parser.add_argument('campaign', type=Path)
    parser.add_argument('output', type=Path)


def execute(args):
    runs = [collect(row, args.output.resolve()) for row in info(args.campaign.resolve())
            if row['sealed'] and row['score'] and row['audit']]
    if not runs:
        args.command_parser.error('No frozen runs have both an audit and a score')
    data = json.dumps(runs, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    args.output.write_text(PAGE.replace('<!-- RUN DATA -->', data), encoding='utf-8')


PAGE = '''<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FreeSwarm · 协作回放</title>
<style>
  :root { color-scheme: light dark; font: 16px/1.5 system-ui, sans-serif; }
  body { max-width: 70rem; margin: 0 auto; padding: 1.25rem; }
  h1 { font-size: 1.7rem; margin: 0; }
  header p { margin: .5rem 0 1rem; }
  .toolbar, nav { display: flex; flex-wrap: wrap; gap: .65rem; align-items: end; }
  .toolbar label { display: grid; gap: .25rem; }
  .toolbar label:last-child { flex: 1 1 15rem; }
  select, input, button { font: inherit; padding: .4rem .55rem; }
  #sources { margin: .75rem 0; }
  #sources a { margin-inline-end: .8rem; }
  nav { margin: .9rem 0; align-items: center; }
  details { border-top: 1px solid GrayText; padding: .65rem 0; }
  summary { cursor: pointer; overflow-wrap: anywhere; }
  .meta { color: GrayText; font: .85rem ui-monospace, monospace; margin-inline-end: .6rem; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; margin: .7rem 0 .3rem; padding: .7rem;
        border-inline-start: 2px solid GrayText; font: .875rem/1.55 ui-monospace, monospace; }
</style>
<header>
  <h1>协作回放</h1>
  <p>时间以各组启动为零点。展开事件查看命令、模型收到的工具输出和审计字段。</p>
</header>
<section class="toolbar" aria-label="筛选事件">
  <label>分组<select id="run"></select></label>
  <label>实例<select id="peer"></select></label>
  <label>事件<select id="kind"></select></label>
  <label>搜索<input id="query" type="search" placeholder="路径、命令或工具编号"></label>
</section>
<p id="sources"></p>
<nav aria-label="翻页">
  <button id="previous">上一页</button><button id="next">下一页</button><span id="count" role="status"></span>
</nav>
<main id="events"></main>
<script type="application/json" id="data"><!-- RUN DATA --></script>
<script>
  const runs = JSON.parse(document.getElementById('data').textContent);
  const $ = id => document.getElementById(id);
  const pageSize = 60;
  let pageIndex = 0;
  function choices(select, values) {
    select.replaceChildren(...values.map(([value, label]) => new Option(label, value)));
  }
  function elapsed(ms) {
    const seconds = Math.floor(ms / 1000);
    return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}.${String(ms % 1000).padStart(3, '0')}`;
  }
  function render() {
    const run = runs[Number($('run').value)];
    const needle = $('query').value.trim().toLowerCase();
    const rows = run.events.filter(event => (!$('peer').value || event.peer === $('peer').value)
      && (!$('kind').value || event.kind === $('kind').value)
      && (!needle || `${event.title} ${event.body} ${event.peer} ${event.utc}`.toLowerCase().includes(needle)));
    $('previous').disabled = pageIndex === 0;
    const start = pageIndex * pageSize;
    $('next').disabled = start + pageSize >= rows.length;
    $('count').textContent = rows.length ? `${start + 1}–${Math.min(start + pageSize, rows.length)} / ${rows.length} 条` : '无匹配事件';
    $('events').replaceChildren(...rows.slice(start, start + pageSize).map(event => {
      const detail = document.createElement('details');
      const summary = document.createElement('summary');
      const meta = document.createElement('span');
      meta.className = 'meta';
      meta.textContent = `${elapsed(event.at)} · ${event.peer} · ${event.kind}`;
      summary.append(meta, document.createTextNode(event.title));
      const body = document.createElement('pre');
      body.textContent = `${event.utc}\n\n${event.body}`;
      detail.append(summary, body);
      return detail;
    }));
  }
  function reset() {
    const run = runs[Number($('run').value)];
    const peers = [...new Set(run.events.map(event => event.peer))].sort();
    const kinds = [...new Set(run.events.map(event => event.kind))];
    choices($('peer'), [['', '全部'], ...peers.map(value => [value, value])]);
    choices($('kind'), [['', '全部'], ...kinds.map(value => [value, value])]);
    $('sources').replaceChildren(document.createTextNode(`${run.grade} · `));
    for (const [label, href] of Object.entries(run.links)) {
      const link = document.createElement('a');
      link.textContent = label;
      link.href = href;
      $('sources').append(link);
    }
  }
  choices($('run'), runs.map((run, index) => [index, run.name]));
  const locationQuery = new URLSearchParams(location.hash.slice(1));
  const selected = runs.findIndex(run => run.name === locationQuery.get('run'));
  $('run').value = Math.max(0, selected === -1 ? runs.findIndex(run => run.name.endsWith('G3')) : selected);
  reset();
  $('query').value = locationQuery.get('q') || '';
  if (locationQuery.has('kind')) $('kind').value = locationQuery.get('kind');
  $('run').addEventListener('change', () => { reset(); pageIndex = 0; render(); });
  for (const id of ['query', 'peer', 'kind']) {
    $(id).addEventListener('input', () => { pageIndex = 0; render(); });
  }
  $('previous').addEventListener('click', () => { pageIndex--; render(); });
  $('next').addEventListener('click', () => { pageIndex++; render(); });
  render();
</script>
</html>
'''
