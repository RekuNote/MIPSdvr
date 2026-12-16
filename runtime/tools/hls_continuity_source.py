"""Private bounded MPEG-TS HLS observer used only for tuner reconnect proof.

Unencrypted, single-rendition TS leaves are eligible. Other HLS forms bypass
before FFmpeg input is changed. URLs, headers and media never enter diagnostics.
"""
from collections import OrderedDict
import hashlib
import threading
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from urllib.request import HTTPRedirectHandler, build_opener
import secrets
from tuner_overlap import Pes, P

MAX_PLAYLIST = 512 * 1024
MAX_SEGMENT = 8 * 1024 * 1024
MAX_SEGMENTS = 16


def identity(url):
    value = urlsplit(url)
    return hashlib.sha256(repr((value.scheme.lower(), value.hostname,
                               value.port, value.path)).encode()).digest()


def parse(data, base):
    if len(data) > MAX_PLAYLIST:
        raise ValueError('HLS playlist bound exceeded')
    lines = data.decode('utf-8-sig').splitlines()
    if not lines or lines[0].strip() != '#EXTM3U':
        raise ValueError('Invalid HLS playlist')
    forbidden = ('#EXT-X-MAP:', '#EXT-X-BYTERANGE:', '#EXT-X-MEDIA:',
                 '#EXT-X-STREAM-INF:', '#EXT-X-I-FRAMES-ONLY')
    if any(line.startswith(forbidden) or line.startswith('#EXT-X-KEY:') and line.partition(':')[2].strip() != 'METHOD=NONE' for line in lines):
        return None
    sequence = discontinuity = 0
    segments = []
    for at, line in enumerate(lines):
        line = line.strip()
        if line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
            sequence = int(line.partition(':')[2])
        elif line.startswith('#EXT-X-DISCONTINUITY-SEQUENCE:'):
            discontinuity = int(line.partition(':')[2])
        elif line == '#EXT-X-DISCONTINUITY':
            discontinuity += 1
        elif line and not line.startswith('#'):
            address = urljoin(base, line)
            value = urlsplit(address)
            if value.scheme not in ('http', 'https') or not value.path.lower().endswith('.ts'):
                return None
            segments.append((at, sequence, discontinuity, address))
            sequence += 1
    if not segments or len(segments) > MAX_SEGMENTS:
        return None
    if any(not 0 <= item[1] < 2**63 or not 0 <= item[2] < 2**63 for item in segments):
        raise ValueError('Invalid HLS sequence')
    return lines, segments


class Ledger:
    def __init__(self):
        self.lock = threading.RLock()
        self.version = 0
        self.rendition = None
        self.first = None
        self.records = OrderedDict()
        self.index = {}
        self.content = {}

    def reset(self):
        self.version += 1
        self.records.clear()
        self.index.clear()
        self.content.clear()

    def playlist(self, rendition, first):
        with self.lock:
            if self.rendition != rendition or self.first is not None and (first[0] < self.first[0] or first[1] < self.first[1]):
                self.reset()
            self.rendition, self.first = rendition, first
            return self.version

    def segment(self, rendition, sequence, discontinuity, uri, data):
        if (not data or len(data) > MAX_SEGMENT or len(data) % P or
                data[::P] != b'G' * (len(data) // P)):
            with self.lock:
                self.reset()
            return
        key = (rendition, sequence, discontinuity)
        provenance = (*key, identity(uri), hashlib.sha256(data).digest())
        found = []
        parser = Pes(lambda signature, began, end: found.append(signature) if len(found) < 512 else None)
        try:
            parser.feed(data)
        except ValueError:
            return
        with self.lock:
            prior = self.records.get(key)
            if prior is not None:
                if prior[0] != provenance:
                    self.reset()
                else:
                    return
            if rendition != self.rendition:
                return
            signatures = tuple(found[:2048])
            self.records[key] = (provenance, signatures)
            for signature in signatures:
                self.index.setdefault(signature, set()).add(provenance)
                self.content.setdefault((signature[0], signature[2]), set()).add((signature[1], provenance))
            while len(self.records) > MAX_SEGMENTS:
                _, (retired, signatures) = self.records.popitem(last=False)
                for signature in signatures:
                    self.index[signature].discard(retired)
                    if not self.index[signature]:
                        self.index.pop(signature)
                    content = (signature[0], signature[2])
                    self.content[content].discard((signature[1], retired))
                    if not self.content[content]:
                        self.content.pop(content)

    def lookup(self, signature):
        with self.lock:
            found = self.index.get(signature, ())
            return next(iter(found)) if len(found) == 1 else None

    def calibrate(self, signature):
        with self.lock:
            found = self.content.get((signature[0], signature[2]), ())
            return next(iter(found))[0] - signature[1] if len(found) == 1 else None


class Proxy:
    def __init__(self, address, headers, ledger, account_origin=None, *, initial=None):
        self.headers = headers
        self.account_origin = account_origin
        self.ledger = ledger
        self.address = address
        self.routes = OrderedDict()
        self.lock = threading.Lock()
        self.serial = 0
        self.server = None
        self.slots = threading.BoundedSemaphore(2)
        self.prefix = '/' + secrets.token_hex(16)
        data, base = initial if initial is not None else self.fetch(address, MAX_PLAYLIST)
        # Reload the resolved rendition, not its possibly intermittent gateway.
        self.address = base
        parsed = parse(data, base)
        if parsed is None:
            raise ValueError('Unsupported HLS continuity source')
        self.first = (parsed, base)
        from http.server import BaseHTTPRequestHandler, HTTPServer
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(10)
            def log_message(self, *ignored):
                pass
            def do_GET(self):
                if not owner.slots.acquire(blocking=False):
                    self.send_error(503)
                    return
                try:
                    if self.path == owner.prefix + '/playlist.m3u8':
                        data = owner.playlist()
                        kind = 'application/vnd.apple.mpegurl'
                    else:
                        with owner.lock:
                            route = owner.routes.get(self.path)
                        if route is None:
                            self.send_error(404)
                            return
                        rendition, sequence, discontinuity, address = route
                        data, _ = owner.fetch(address, MAX_SEGMENT)
                        owner.ledger.segment(rendition, sequence, discontinuity, address, data)
                        kind = 'video/mp2t'
                    self.send_response(200)
                    self.send_header('Content-Type', kind)
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    self.wfile.write(data)
                except (OSError, ValueError, UnicodeError):
                    try:
                        self.send_error(502)
                    except OSError:
                        pass
                finally:
                    owner.slots.release()
        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:%d%s/playlist.m3u8' % (self.server.server_port, self.prefix)

    def fetch(self, address, limit):
        # Preserve the already-authorized source headers, never client input.
        headers = dict(self.headers)
        if self.account_origin is not None:
            value = urlsplit(address)
            origin = (value.scheme, value.hostname, value.port or (443 if value.scheme == 'https' else 80))
            if origin != self.account_origin:
                headers.pop('Authorization', None)
        owner = self
        class Redirect(HTTPRedirectHandler):
            def redirect_request(self, request, fp, code, message, response_headers, newurl):
                redirected = super().redirect_request(request, fp, code, message, response_headers, newurl)
                value = urlsplit(newurl)
                destination = (value.scheme, value.hostname, value.port or (443 if value.scheme == 'https' else 80))
                if redirected is not None and owner.account_origin is not None and destination != owner.account_origin:
                    redirected.remove_header('Authorization')
                return redirected
        with build_opener(Redirect()).open(Request(address, headers=headers), timeout=8) as response:
            chunks=[];size=0;deadline=time.monotonic()+10
            while True:
                chunk=response.read1(min(65536,limit+1-size))
                if not chunk:break
                chunks.append(chunk);size+=len(chunk)
                if size>limit:raise ValueError('HLS resource bound exceeded')
                if time.monotonic()>=deadline:raise TimeoutError('HLS resource deadline exceeded')
            return b''.join(chunks), response.geturl()

    def playlist(self):
        if self.first is not None:
            parsed, base = self.first
            self.first = None
        else:
            data, base = self.fetch(self.address, MAX_PLAYLIST)
            parsed = parse(data, base)
        if parsed is None:
            self.ledger.reset()
            raise ValueError('HLS source form changed')
        lines, segments = parsed
        rendition = identity(base)
        self.ledger.playlist(rendition, (segments[0][1], segments[0][2]))
        with self.lock:
            for at, sequence, discontinuity, address in segments:
                route = self.prefix + '/segment-%s-%d-%d.ts' % (rendition.hex()[:16], sequence, discontinuity)
                self.routes[route] = (rendition, sequence, discontinuity, address)
                lines[at] = route
            while len(self.routes) > 128:
                self.routes.popitem(last=False)
        return ('\n'.join(lines) + '\n').encode()

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def eligible_target(original, selected):
    if selected is None:
        return original
    lines = selected.decode().splitlines()
    if any(line.startswith('#EXT-X-MEDIA:') for line in lines):
        return None
    addresses = [line.strip() for line in lines if line.strip() and not line.startswith('#')]
    return addresses[0] if len(addresses) == 1 else None
