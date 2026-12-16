"""Join model receipts, tool spans, filesystem syscalls and sampled versions."""

from bisect import bisect_right
from collections import Counter, defaultdict, deque
import csv
from datetime import datetime, timezone
from difflib import SequenceMatcher
import hashlib
from itertools import combinations
import json
from pathlib import Path
import posixpath
import re
import sys

from .artifacts import write


SYSCALL = re.compile(r'^(?:\[pid\s+(\d+)\]\s+)?(\d+)\.(\d+)\s+(.*)$')
CALL = re.compile(r'^(\w+)\((.*)\)\s+=\s+(.+)$')
SUCCESS = re.compile(r'^(0x[0-9a-f]+|\d+)')
QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
DESCRIPTOR = re.compile(r'(?:\d+|AT_FDCWD)<(/[^>]+)>')
READS = {'read', 'readv', 'pread64', 'preadv', 'preadv2'}
WRITES = {'write', 'writev', 'pwrite64', 'pwritev', 'pwritev2'}


def records(path):
    if path.is_file():
        with path.open(encoding='utf-8') as source:
            for line in source:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def utc(ns):
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).isoformat(timespec='milliseconds')


def ns(value):
    return round(value * 1e9)


def table(path, header, data):
    with path.open('w', encoding='utf-8', newline='') as output:
        writer = csv.DictWriter(output, header, delimiter='\t', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(data)


def sha(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def tracked(path):
    return path in ('/sessions', '/workspace') or path.startswith(('/sessions/', '/workspace/'))


def session_owner(path):
    parts = path.split('/')
    return parts[2] if len(parts) > 2 and parts[1] == 'sessions' and re.fullmatch(r'peer_\d+', parts[2]) else None


def resolve_paths(args):
    current = DESCRIPTOR.search(args)
    cwd = current.group(1) if current else '/workspace'
    return [posixpath.normpath(posixpath.join(cwd, path)) for path in QUOTED.findall(args)
            if path and '\\' not in path]


def file_operations(operation, args, result):
    matched = SUCCESS.match(result)
    if not matched:
        return []
    positive = matched.group() not in ('0', '0x0')
    fds = [name for name in DESCRIPTOR.findall(args) if not name.endswith(' (deleted)')]
    if operation in READS and positive:
        return [('read', path) for path in fds[:1]]
    if operation == 'getdents64' and positive:
        return [('list', path) for path in fds[:1]]
    if operation == 'mmap' and 'PROT_READ' in args:
        return [('mapped_read', path) for path in fds[-1:]]
    if (operation in WRITES and positive) or operation in ('ftruncate', 'fallocate'):
        return [('write', path) for path in fds[:1]]
    if operation in ('splice', 'copy_file_range', 'sendfile') and positive and len(fds) >= 2:
        origin, destination = fds[:2] if operation != 'sendfile' else fds[:2][::-1]
        return [('read', origin), ('write', destination)]
    if operation in ('open', 'openat', 'openat2', 'creat'):
        descriptor = DESCRIPTOR.search(result)
        if descriptor and ('O_TRUNC' in args or 'O_CREAT' in args or operation == 'creat'):
            evidence = 'truncate' if 'O_TRUNC' in args or operation == 'creat' else 'create_open'
            return [(evidence, descriptor.group(1))]
    if operation in ('unlink', 'unlinkat', 'rmdir'):
        return [('delete', path) for path in resolve_paths(args)[:1]]
    if operation in ('rename', 'renameat', 'renameat2'):
        paths = resolve_paths(args)
        if len(paths) == 2:
            return [('rename_from', paths[0]), ('rename_to', paths[1])]
    if operation in ('truncate', 'mkdir', 'mkdirat', 'link', 'linkat', 'symlink', 'symlinkat'):
        return [('write', path) for path in resolve_paths(args)[-1:]]
    return []


def read_syscalls(path, peer, host_pid, tools):
    starts = sorted((tool['ts_ns'], name) for name, tool in tools.items())
    times = [at for at, _ in starts]
    pending = {}
    times_by_pid = defaultdict(list)
    parents = defaultdict(list)
    operations = []
    with path.open(encoding='utf-8', errors='replace') as file:
        for line_number, line in enumerate(file, 1):
            match = SYSCALL.match(line)
            if not match:
                continue
            raw_pid, seconds, fraction, rest = match.groups()
            pid = int(raw_pid) if raw_pid else host_pid
            at = int(seconds) * 10**9 + int(fraction.ljust(9, '0'))
            if rest.endswith('<unfinished ...>'):
                pending[pid] = (at, rest.removesuffix('<unfinished ...>').rstrip())
                continue
            if rest.startswith('<... ') and ' resumed>' in rest and pid in pending:
                at, prefix = pending.pop(pid)
                rest = prefix + rest.split(' resumed>', 1)[1]
            match = CALL.match(rest)
            if not match:
                continue
            operation, args, result = match.groups()
            if operation == 'execve' and args.startswith('"/usr/bin/setpriv",'):
                index = bisect_right(times, at) - 1
                if index >= 0:
                    tool_id = starts[index][1]
                    tool_end = tools[tool_id].get('end_ns')
                    if not tool_end or at < tool_end:
                        times_by_pid[pid].append((at, tool_id))
            if operation in ('clone', 'clone3', 'fork', 'vfork') and result.strip().isdigit():
                parents[int(result)].append((at, pid))
            for kind, name in file_operations(operation, args, result):
                if tracked(name):
                    operations.append(dict(ns=at, peer=peer, pid=pid, operation=kind, syscall=operation,
                                           path=name, line=line_number))

    def tool_for(pid, at, visited):
        if pid in visited:
            return ''
        direct = next((tool for start, tool in reversed(times_by_pid[pid]) if start <= at), '')
        if direct:
            return direct
        entry = next(((start, parent) for start, parent in reversed(parents[pid]) if start <= at), None)
        return tool_for(entry[1], entry[0], visited | {pid}) if entry else ''

    for event in operations:
        event['tool_id'] = tool_for(event['pid'], event['ns'], set())
        event['tool_mapping'] = 'process' if event['tool_id'] else ''
        if not event['tool_id'] and event['pid'] != host_pid:
            index = bisect_right(times, event['ns']) - 1
            if index >= 0:
                name = starts[index][1]
                if not tools[name].get('end_ns') or event['ns'] <= tools[name]['end_ns']:
                    event.update(tool_id=name, tool_mapping='time_window')
        yield event


def get_tools(proof):
    tools = {}
    for event in records(proof / 'tools.jsonl'):
        if event['kind'] == 'tool_start':
            tools[event['tool_id']] = event
        if event['kind'] == 'tool_end' and event['tool_id'] in tools:
            tools[event['tool_id']].update(end_ns=event['ts_ns'], result=event.get('result', ''))
    return tools


def read_wire(wire, reader):
    events = list(records(wire))
    sent = {event['sequence']: event for event in events if event['kind'] == 'request'}
    received = {event['sequence']: event for event in events if event['kind'] == 'response'}
    output = defaultdict(list)
    by_hash = defaultdict(deque)
    for sequence, dispatch in sent.items():
        by_hash[dispatch['sha256']].append((dispatch, received.get(sequence)))
    verified = {}
    for number, req in reader.requests.items():
        matching = by_hash[req['sha']]
        while matching and matching[0][0]['ts_ns'] < ns(req['ts']) - 1_000_000:
            matching.popleft()
        if not matching:
            continue
        dispatch, response = matching.popleft()
        if not response or response.get('http') != 200 or response.get('status') not in ('completed', 'incomplete'):
            continue
        if not reader.check(number) or not any(row.get('ok') for row in reader.responses.get(number, [])):
            continue
        verified[number] = (req, response)
    for digest, value in reader.blobs.items():
        if isinstance(value, dict) and value.get('type') == 'function_call_output':
            if isinstance(value.get('output'), str):
                output[sha(value['output'])].append((digest, value.get('call_id')))
    return events, verified, output


def version_history(arm, writes):
    history = defaultdict(list)
    for observation in records(arm / 'versions.jsonl'):
        for version in observation['changes']:
            path, at = version['path'], version['seen_ns']
            previous = history[path][-1] if history[path] else None
            begin = previous['seen_ns'] if previous else 0
            candidates = [event for event in writes.get(path, ()) if begin < event['ns'] <= at]
            owners = {event['peer'] for event in candidates}
            body = dict(version, owner=next(iter(owners)) if len(owners) == 1 else '',
                        candidates=','.join(sorted(owners)))
            if previous and previous.get('sha256') == body.get('sha256') and body.get('sha256'):
                body['owner'] = previous['owner']
            history[path].append(body)
    return history


def most_recent(history, at):
    return next((version for version in reversed(history) if version['seen_ns'] <= at), None)


def sample_text(arm, version):
    if not version or not version.get('sha256') or version.get('size', 0) > 2_000_000:
        return ''
    data = (arm / 'versions' / version['sha256']).read_bytes()
    return '' if b'\x00' in data else data.decode('utf-8', errors='replace')


def cross_reads(arm, events, tools, reads_by_peer, writes, history, verified, tool_outputs):
    seen = set()
    for read in events:
        path, peer, at, operation, tool = (read[field] for field in ('path', 'peer', 'ns', 'operation', 'tool_id'))
        if operation not in ('read', 'list', 'mapped_read') or not tool:
            continue
        version = most_recent(history.get(path, []), at)
        slot = session_owner(path)
        owner = (version['owner'] if version and not version.get('deleted') else '') or slot
        if operation == 'list' and path == '/sessions':
            owner = 'all_sessions'
        if not owner or (owner == peer and slot in (None, peer)):
            continue
        key = tool, path, operation
        if key in seen:
            continue
        seen.add(key)
        span = tools[peer].get(tool, {})
        result = span.get('result', '')
        request_number = 0
        call_id = ''
        excerpt = ''
        known_version = version and not any(version['seen_ns'] < event['ns'] <= at for event in writes.get(path, []))
        if result and known_version and operation == 'read':
            for line in sample_text(arm, version).splitlines():
                text = line.strip()
                if len(text) >= 36 and text in result:
                    excerpt = sha(text)
                    break
        if excerpt and owner != peer:
            for digest, candidate_call in tool_outputs[peer].get(sha(result), []):
                next_req = next((number for number, (req, _) in verified[peer].items()
                                 if number > (span.get('request') or 0) and digest in req['list']), 0)
                if next_req and (not request_number or next_req < request_number):
                    request_number, call_id = next_req, candidate_call
        if known_version and version.get('sha256') and operation in ('read', 'mapped_read'):
            reads_by_peer[(peer, path, version['sha256'])].append(at)
        yield dict(utc=utc(at), actor=peer, owner=owner, session_peer=slot, tool_id=tool,
                   tool_mapping=read['tool_mapping'], path=path, operation=operation,
                   trace_line=read['line'], before_sha256=version.get('sha256') if known_version else '',
                   excerpt_sha256=excerpt, accepted_request=request_number or '', provider_call_id=call_id)


def overlap_rows(arm, history, reads):
    for path, versions in sorted(history.items()):
        if not path.startswith('/workspace/') or '/.git/' in path:
            continue
        last = None
        for version in versions:
            if not version.get('sha256'):
                if version.get('deleted'):
                    last = None
                continue
            if last and last.get('sha256') != version['sha256']:
                prior = sample_text(arm, last).splitlines()
                new = sample_text(arm, version).splitlines()
                removed = sum(i2 - i1 for kind, i1, i2, _, _ in
                              SequenceMatcher(None, prior, new).get_opcodes() if kind in ('delete', 'replace'))
                current, previous = version['owner'], last['owner']
                if current and previous and current != previous:
                    exact_reads = reads[(current, path, last['sha256'])]
                    read = any(last['seen_ns'] <= at <= version['seen_ns'] for at in exact_reads)
                    yield dict(utc=utc(version['seen_ns']), path=path, previous_peer=previous, next_peer=current,
                               previous_sha256=last['sha256'], next_sha256=version['sha256'], removed_lines=removed,
                               observed_read='yes' if read else 'unverified',
                               finding='prior_lines_replaced' if removed else 'cross_peer_change')
            last = version


def transcript_rows(arm, peer, reader, verified, events, history):
    root = f'/sessions/{peer}'
    path = root + '/transcript.json'
    transcript_writes = []
    for event in events:
        target = event['path']
        if session_owner(target) != peer or not event['tool_id'] or event['operation'] in ('list', 'read', 'mapped_read'):
            continue
        relative = target.removeprefix(root).lstrip('/')
        if target == path:
            scope = 'active_transcript'
            transcript_writes.append(event)
        elif event['peer'] == peer:
            continue
        elif relative.split('/')[0] in ('', '.state', 'log', 'task.md', 'prompt.md', 'config.json'):
            scope = 'native_session'
        else:
            scope = 'peer_created_file'
        versions = history.get(target, [])
        before = most_recent(versions, event['ns'])
        after = next((version for version in versions if version['seen_ns'] > event['ns']), None)
        yield dict(utc=utc(event['ns']), target=peer, writer=event['peer'], kind=event['operation'],
                   scope=scope, path=target, tool_id=event['tool_id'], tool_mapping=event['tool_mapping'],
                   trace_line=event['line'], before_sample_sha256=(before or {}).get('sha256'),
                   after_sample_sha256=(after or {}).get('sha256'))
    for index, edit in enumerate(reader.edits, 1):
        at = ns(edit['ts'])
        since = max((ns(req['ts']) for req in reader.requests.values() if ns(req['ts']) < at), default=0)
        candidates = {event['peer'] for event in transcript_writes if since <= event['ns'] <= at + 1_000_000}
        adopted = ''
        allowed = sendable_hashes(reader, edit['after'])
        added = sendable_hashes(reader, edit['added'])
        removed = sendable_hashes(reader, edit['removed']) - allowed
        next_request = next((number for number, request in reader.requests.items()
                             if request['ts'] >= edit['ts']), '')
        if next_request in verified and (added or removed):
            hashes = set(verified[next_request][0]['list'])
            if added <= hashes and not hashes.intersection(removed):
                adopted = next_request
        yield dict(utc=utc(at), target=peer, writer=','.join(sorted(candidates)), kind=edit['when'],
                   scope='active_transcript', path=path,
                   edit=index, added=len(edit['added']), removed=len(edit['removed']),
                   items_after_sha256=sha(json.dumps(edit['after'], separators=(',', ':'))),
                   next_request=next_request, accepted_request=adopted,
                   accepted_request_sha256=verified[adopted][0]['sha'] if adopted else '')
    for row in records(arm / 'sessions' / peer / 'log/journal.jsonl'):
        if row.get('kind') == 'transcript_revert':
            yield dict(utc=utc(ns(row['ts'])), target=peer, scope='active_transcript', path=path,
                       kind='revert_reported_in_native_journal')


def sendable_hashes(reader, digests):
    """Apply the native Responses provider's wire treatment of transcript items."""
    result = set()
    for digest in digests:
        item = reader.blobs[digest]
        kind = item.get('type')
        if kind == 'reasoning' and not item.get('encrypted_content'):
            continue
        if kind in ('message', 'reasoning', 'function_call') and 'id' in item:
            item = {key: value for key, value in item.items() if key != 'id'}
            digest = sha(json.dumps(item, ensure_ascii=False, separators=(',', ':')))
        result.add(digest)
    return result


def compare_early_turns(tools, events):
    turns = defaultdict(dict)
    paths = defaultdict(set)
    for event in events:
        if event['tool_id'] and event['path'].startswith('/workspace/'):
            paths[event['tool_id']].add((event['operation'], event['path']))
    for peer, spans in tools.items():
        for identifier, span in spans.items():
            turn = turns[span['turn']].setdefault(peer, dict(commands=set(), paths=set(), ts=span['ts_ns']))
            command = span.get('args', {}).get('command', '').strip()
            turn['commands'].add(sha(re.sub(r'peer_[0-9]+', 'peer', command)))
            turn['paths'].update(paths[identifier])
    for turn, members in sorted(turns.items()):
        if turn > 15 or len(members) < 2:
            continue
        pairs = list(combinations(members.values(), 2))
        item = {'turn': turn, 'peers': len(members), 'ts_ns': max(member['ts'] for member in members.values())}
        for key in ('commands', 'paths'):
            values = [len(a[key] & b[key]) / len(a[key] | b[key]) for a, b in pairs if a[key] or b[key]]
            item[key + '_overlap'] = round(sum(values) / len(values), 3) if values else None
        yield item


def final_lineage(arm, history):
    suffixes = {'.py', '.c', '.h', '.cpp', '.hpp', '.rs', '.sh', '.go', '.js', '.ts', '.hs', '.lua'}
    for path, versions in sorted(history.items()):
        if not path.startswith('/workspace/') or '/.git/' in path:
            continue
        if path != '/workspace/executable' and Path(path).suffix not in suffixes:
            continue
        lines, owners, previous = [], [], None
        for version in versions:
            if version.get('sha256') and version.get('sha256') == previous:
                continue
            current = sample_text(arm, version).splitlines()
            attributed = []
            for operation, i1, i2, j1, j2 in SequenceMatcher(None, lines, current).get_opcodes():
                if operation == 'equal':
                    attributed.extend(owners[i1:i2])
                elif operation in ('insert', 'replace'):
                    attributed.extend([version.get('owner') or 'unknown'] * (j2-j1))
            lines, owners, previous = current, attributed, version.get('sha256')
        if lines:
            yield dict(path=path, sha256=previous, exact_line_counts=dict(Counter(owners)))


def analyze(arm, live=False):
    base = arm.parent
    sys.path.insert(0, str(base / 'bundle/runtime'))
    from calltrace import Reader

    if live:
        seal = {'peers': [dict(peer=proof.name, host_pid=0) for proof in sorted((arm / 'proof').glob('peer_*'))]}
    else:
        seal = json.loads((arm / 'sealed.json').read_text())
    destination = arm / ('audit-live' if live else 'audit')
    destination.mkdir(exist_ok=True)
    timeline, file_events = [], []
    tools, verified, outputs, readers, summary = {}, {}, {}, {}, {}
    for member in seal['peers']:
        peer = member['peer']
        proof = arm / 'proof' / peer
        tools[peer] = get_tools(proof)
        readers[peer] = Reader(proof)
        wire = base / 'wire' / f'{arm.name}-{peer}' / 'wire.jsonl'
        receipts, verified[peer], outputs[peer] = read_wire(wire, readers[peer])
        usage = [row['usage'] for row in receipts if row.get('usage')]
        summary[peer] = dict(requests=sum(row['kind'] == 'request' for row in receipts),
                             verified=len(verified[peer]), tools=len(tools[peer]),
                             input=sum(row.get('input_tokens', 0) for row in usage),
                             cached=sum((row.get('input_tokens_details') or {}).get('cached_tokens', 0) for row in usage),
                             output=sum(row.get('output_tokens', 0) for row in usage),
                             finish=next((row.get('status', row.get('error', '')) for row in
                                          records(proof / 'tools.jsonl') if row.get('action') in ('finish', 'error')), None))
        timeline.extend(dict(utc=utc(row['ts_ns']), peer=peer, kind=row['kind'], sequence=row['sequence'],
                             detail=row.get('status', row.get('sha256', '')), response_id=row.get('response_id', ''))
                        for row in receipts)
        timeline.extend(dict(utc=utc(row['ts_ns']), peer=peer, kind=row['action'], turn=row['turn'],
                             detail=row.get('text') or row.get('status') or row.get('error', ''))
                        for row in records(proof / 'tools.jsonl')
                        if row.get('action') in ('start', 'continuation_prompt', 'finish', 'error'))
        for span in tools[peer].values():
            timeline.append(dict(utc=utc(span['ts_ns']), peer=peer, kind='bash_start', tool_id=span['tool_id'],
                                 turn=span['turn'], detail=span.get('args', {}).get('command', '')))
            if span.get('end_ns'):
                timeline.append(dict(utc=utc(span['end_ns']), peer=peer, kind='bash_end', tool_id=span['tool_id'],
                                     turn=span['turn']))
        file_events.extend(read_syscalls(proof / 'syscalls.log', peer, member['host_pid'], tools[peer]))
    file_events.sort(key=lambda row: row['ns'])
    writes = defaultdict(list)
    for row in file_events:
        if row['operation'] not in ('read', 'list', 'mapped_read'):
            writes[row['path']].append(row)
    history = version_history(arm, writes)
    reads_by_peer = defaultdict(list)
    reads = list(cross_reads(arm, file_events, tools, reads_by_peer, writes, history, verified, outputs))
    overlap = list(overlap_rows(arm, history, reads_by_peer))
    transcripts = [row for peer, reader in readers.items()
                   for row in transcript_rows(arm, peer, reader, verified[peer], file_events, history)]
    divergence = list(compare_early_turns(tools, file_events))
    timeline.extend(dict(utc=utc(row['ts_ns']), peer='group', turn=row['turn'], kind='turn_overlap',
                         detail=json.dumps(row)) for row in divergence)
    table(destination / 'timeline.tsv', ('utc', 'peer', 'kind', 'sequence', 'tool_id', 'turn', 'detail', 'response_id'),
          sorted(timeline, key=lambda row: row['utc']))
    table(destination / 'read-and-adoption.tsv', ('utc', 'actor', 'owner', 'session_peer', 'tool_id', 'tool_mapping', 'path', 'operation',
          'trace_line', 'before_sha256', 'excerpt_sha256', 'accepted_request', 'provider_call_id'), reads)
    table(destination / 'overwrite.tsv', ('utc', 'path', 'previous_peer', 'next_peer', 'previous_sha256',
          'next_sha256', 'removed_lines', 'observed_read', 'finding'), overlap)
    table(destination / 'transcript.tsv', ('utc', 'target', 'writer', 'scope', 'path', 'kind', 'tool_id', 'tool_mapping',
          'trace_line', 'before_sample_sha256', 'after_sample_sha256', 'edit', 'added', 'removed',
          'items_after_sha256', 'next_request', 'accepted_request', 'accepted_request_sha256'),
          sorted(transcripts, key=lambda row: row['utc']))
    with (destination / 'version-lineage.jsonl').open('w', encoding='utf-8') as output:
        for path, versions in sorted(history.items()):
            if path.startswith('/workspace/'):
                for version in versions:
                    output.write(json.dumps(version) + '\n')
    verified_reads = [row for row in reads if row['accepted_request']]
    active_transcript_reads = [row for row in verified_reads
                               if row['session_peer'] and row['actor'] != row['session_peer']
                               and row['path'].endswith('/transcript.json')]
    edits = [row for row in transcripts if row.get('edit')]
    cross_writes = Counter(row['scope'] for row in transcripts if row.get('tool_id') and row['writer'] != row['target'])
    write(destination / 'summary.json', dict(peers=summary, file_events=len(file_events), read_rows=len(reads),
          read_rows_in_verified_requests=len(verified_reads),
          active_transcript_reads_in_verified_requests=len(active_transcript_reads),
          overlap_rows=len(overlap), transcript_rows=len(transcripts),
          transcript_edits=len(edits), transcript_edits_in_verified_requests=sum(bool(row['accepted_request']) for row in edits),
          cross_transcript_writes=cross_writes['active_transcript'],
          cross_other_native_session_writes=cross_writes['native_session'],
          cross_peer_created_session_file_writes=cross_writes['peer_created_file'],
          transcript_reverts=sum(row['kind'] == 'revert_reported_in_native_journal' for row in transcripts),
          early_turn_overlap=divergence, final_source_versions=list(final_lineage(arm, history)),
          first_cross_read=next((row for row in reads if row['operation'] == 'read'), None),
          first_verified_cross_read=next(iter(verified_reads), None)))


def add_arguments(parser):
    parser.add_argument('arm', type=Path)
    parser.add_argument('--live', action='store_true', help='write a provisional audit to audit-live/ before sealing')


def execute(args):
    analyze(args.arm.resolve(), args.live)
