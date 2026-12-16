"""Forward byte-identical Responses requests. Credentials stay on the host."""

from collections import defaultdict
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler
import json
from socketserver import ThreadingUnixStreamServer
import threading
import time
from urllib.parse import urlsplit


def load_route(profile_file, provider):
    profile = json.loads(profile_file.read_text())['providers'][provider]
    if profile['api'] != 'openai-responses':
        raise ValueError('Selected route must support Responses')
    url = urlsplit(profile['baseUrl'])
    if url.scheme not in {'http', 'https'} or not url.hostname or url.username or url.query:
        raise ValueError('Invalid Responses route')
    key = profile['apiKey']
    if not isinstance(key, str) or not key or key.startswith(('!', '$')):
        raise ValueError('The selected host profile needs an existing API credential')
    headers = {**profile.get('headers', {}), 'Authorization': f'Bearer {key}',
               'Content-Type': 'application/json', 'Accept-Encoding': 'identity'}
    return url, headers


class Relay(ThreadingUnixStreamServer):
    request_queue_size = 64
    daemon_threads = True

    def __init__(self, path, route, channels, model):
        self.route = route
        self.channels = channels
        self.model = model
        self.sequences = defaultdict(int)
        self.ends = {}
        self.lock = threading.Lock()
        super().__init__(str(path), Handler)

    def record(self, channel, event):
        with self.lock, (self.channels[channel] / 'wire.jsonl').open('a', encoding='utf-8') as out:
            out.write(json.dumps(dict(ts_ns=time.time_ns(), mono_ns=time.monotonic_ns(), **event)) + '\n')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != '/health':
            self.send_error(404)
            return
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        channel, _, suffix = self.path.lstrip('/').partition('/')
        if suffix != 'v1/responses' or channel not in self.server.channels:
            self.send_error(404)
            return
        if time.monotonic_ns() >= self.server.ends.get(channel, 0):
            self.send_error(503, 'Run window closed')
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size <= 0:
                raise ValueError('empty request')
            body = self.rfile.read(size)
            payload = json.loads(body)
        except (TypeError, ValueError):
            self.send_error(400)
            return
        if payload.get('model') != self.server.model:
            self.send_error(400, 'Unexpected model')
            return
        with self.server.lock:
            self.server.sequences[channel] += 1
            sequence = self.server.sequences[channel]
        self.server.record(channel, dict(kind='request', sequence=sequence,
                                        sha256=hashlib.sha256(body).hexdigest(),
                                        model=payload['model'], effort=payload.get('reasoning', {}).get('effort'),
                                        tools=[tool.get('name') for tool in payload.get('tools', [])]))
        url, headers = self.server.route
        connection = (http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection)(
            url.hostname, url.port, timeout=None)
        response = None
        sent = False
        terminal = {}
        remainder = b''
        error = None
        try:
            connection.request('POST', url.path.rstrip('/') + '/responses', body, headers)
            response = connection.getresponse()
            self.send_response(response.status)
            content_type = response.getheader('Content-Type', 'application/json')
            self.send_header('Content-Type', content_type)
            self.end_headers()
            sent = True
            while chunk := response.read1(65536):
                self.wfile.write(chunk)
                if 'event-stream' not in content_type:
                    remainder += chunk
                    continue
                lines = (remainder + chunk).split(b'\n')
                remainder = lines.pop()
                for line in lines:
                    if not line.startswith(b'data: {'):
                        continue
                    event = json.loads(line[6:])
                    if event.get('type') in ('response.completed', 'response.incomplete', 'response.failed'):
                        terminal = event.get('response') or {}
            if 'event-stream' not in content_type:
                terminal = json.loads(remainder) if remainder else {}
        except (OSError, ValueError, http.client.HTTPException) as exc:
            error = type(exc).__name__
            if not sent:
                self.send_error(502)
        finally:
            connection.close()
            self.server.record(channel, dict(kind='response', sequence=sequence,
                                            http=response.status if response else None,
                                            request_id=response.getheader('x-request-id') if response else None,
                                            response_id=terminal.get('id'), model=terminal.get('model'),
                                            status=terminal.get('status'), usage=terminal.get('usage'),
                                            error=error, provider_error=terminal.get('error')))
