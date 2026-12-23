#!/usr/bin/env python3
"""Reel TV companion. Fixed-upstream, authenticated streaming; Python 3.11+."""
import argparse
import contextlib
import gzip
import hashlib
import http.client
import ipaddress
import json
import mimetypes
import pathlib
import os
import time
import re
import socket
import ssl
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent
READ = re.compile(r"^/api/(status|pair/image/[A-F0-9]{8}\.png|me|home|books|series|subsections|items(?:/[a-zA-Z0-9_-]+(?:/(?:next|stream|preview/(?:sheet|[0-9]{1,3})|subtitles/[a-zA-Z0-9_-]+))?)?|art/[a-f0-9]{32}(?:/backdrop)?|hls/[a-f0-9]{32}/(?:index\.m3u8|[0-9]{6}\.ts))$")
WRITE = re.compile(r"^/api/(login|pair/(?:start|poll)|logout|activity|connect/poll|cast/receiver/(?:register|poll)|items/[a-zA-Z0-9_-]+/(?:play|progress|favorite))$")
DELETE = re.compile(r"^/api/hls/[a-f0-9]{32}$")
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"


class TVServer(ThreadingHTTPServer):
    daemon_threads = True
    # Address reuse on Windows would let a second gateway share the port without an error.
    allow_reuse_address = os.name != 'nt'

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, upstream, allow_peers=(), diagnostics=False):
        parsed = urllib.parse.urlsplit(upstream)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ValueError('Upstream must be an http(s) origin, without a path or credentials.')
        self.upstream = parsed
        self.diagnostics = diagnostics
        self.allowed = [ipaddress.ip_network(value, strict=False) for value in ('127.0.0.0/8', *allow_peers)]
        # Load the static player once. Both representations are shared across
        # TV sessions, including clients which cannot negotiate compression.
        self.player_gzip = (ROOT / 'web/vendor/hls.min.js.gz').read_bytes()
        self.player = gzip.decompress(self.player_gzip)
        self.player_tag = '"' + hashlib.sha256(self.player).hexdigest()[:24] + '"'
        self.moves_expire=0
        self.moves={}
        self.state_path=pathlib.Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Reel Household'/'network-status.json'
        self.slots = threading.BoundedSemaphore(48)
        super().__init__(address, TVHandler)

    def verify_request(self, request, address):
        if os.name=='nt' and time.monotonic()>self.moves_expire:
            self.moves_expire=time.monotonic()+3
            try:
                rows=json.loads(self.state_path.read_text(encoding='utf-8-sig')).get('devices',[])
                self.moves={ipaddress.IPv4Address(r['original']):ipaddress.IPv4Address(r['address']) for r in rows}
            except (ValueError,KeyError,OSError):pass
        peer=ipaddress.ip_address(address[0])
        allowed=any((peer==self.moves.get(net.network_address,net.network_address)) if net.prefixlen==32 and net.version==4 else peer in net for net in self.allowed)
        self.trace(event='connection', peer=address[0], allowed=allowed)
        return allowed

    def trace(self, **fields):
        if self.diagnostics:
            # Only callers' fixed metadata fields belong here, never request data.
            with contextlib.suppress(OSError):
                print('Reel TV diagnostic ' + json.dumps(fields), file=sys.stderr, flush=True)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            with contextlib.suppress(OSError):
                request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        if not isinstance(sys.exc_info()[1], (ssl.SSLError, TimeoutError, ConnectionError)):
            super().handle_error(request, address)


class TVHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'ReelTV/0.1'

    def setup(self):
        super().setup()
        self.connection.settimeout(30)
        # Handshake on this connection's thread, under its timeout, so one stalled TLS client
        # cannot block the accept loop for the TVs.
        if isinstance(self.connection, ssl.SSLSocket):
            self.connection.do_handshake()

    def log_message(self, *args):
        pass  # Never log cookies, passwords, queries, or media URLs.

    def handle(self):
        with contextlib.suppress(ConnectionResetError, BrokenPipeError, TimeoutError):
            super().handle()

    def headers_out(self, status, length, mime='application/json', extra=(), cache='no-store'):
        self.server.trace(event='response', peer=self.client_address[0], status=status)
        self.send_response(status)
        self.send_header('Content-Type', mime)
        if status != 304:
            self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('X-Frame-Options', 'DENY')
        for name, value in extra:
            if name.lower() == 'set-cookie' and isinstance(self.connection, ssl.SSLSocket) and '; secure' not in value.lower():
                value += '; Secure'
            self.send_header(name, value)
        self.end_headers()

    def error(self, status, message):
        self.close_connection = True
        body = json.dumps({'error': message}).encode()
        self.headers_out(status, len(body))
        if self.command != 'HEAD':
            self.wfile.write(body)

    def route(self):
        parts = urllib.parse.urlsplit(self.path)
        if parts.scheme or parts.netloc or '%' in parts.path or '\\' in parts.path or '..' in parts.path:
            return self.error(400, 'Invalid request path.')
        path = parts.path
        read = self.command in ('GET', 'HEAD')
        if path.startswith('/api/'):
            pattern = READ if read else WRITE if self.command == 'POST' else DELETE if self.command == 'DELETE' else None
            if not pattern or not pattern.fullmatch(path):
                return self.error(404, 'This operation is not available on Reel TV.')
            return self.proxy()
        if not read:
            return self.error(405, 'Method not supported.')
        if path in ('/', '/tv', '/tv/'):
            path = '/tv/index.html'
        if not path.startswith('/tv/'):
            return self.error(404, 'Page not found.')
        if path == '/tv/vendor/hls.min.js':
            tag = self.server.player_tag
            extra = [('Vary', 'Accept-Encoding'), ('ETag', 'W/' + tag)]
            if any(t.strip().removeprefix('W/') in (tag, '*')
                   for t in self.headers.get('If-None-Match', '').split(',')):
                return self.headers_out(304, 0, 'application/javascript', extra, 'private, no-cache')
            body = self.server.player
            for item in self.headers.get('Accept-Encoding', '').lower().split(','):
                match = re.fullmatch(r'\s*gzip\s*(?:;\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?\s*', item)
                if match and float(match[1] or 1):
                    body = self.server.player_gzip
                    extra.append(('Content-Encoding', 'gzip'))
                    break
            self.headers_out(200, len(body), 'application/javascript', extra, 'private, no-cache')
            if self.command != 'HEAD':
                self.wfile.write(body)
            return
        relative = pathlib.PurePosixPath(path[4:])
        file = (ROOT / 'web' / str(relative)).resolve()
        if file.suffix == '.gz' or not file.is_relative_to((ROOT / 'web').resolve()) or not file.is_file():
            return self.error(404, 'Page not found.')
        mime = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        if self.command == 'HEAD':
            return self.headers_out(200, file.stat().st_size, mime)
        body = file.read_bytes()
        self.headers_out(200, len(body), mime)
        self.wfile.write(body)

    def proxy(self):
        if self.headers.get('Transfer-Encoding'):
            return self.error(400, 'Chunked request bodies are not supported.')
        lengths = self.headers.get_all('Content-Length', [])
        try:
            if len(lengths) > 1:
                raise ValueError()
            length = int(lengths[0]) if lengths else 0
        except ValueError:
            return self.error(400, 'Invalid request length.')
        if not 0 <= length <= 65536:
            return self.error(413, 'Request is too large.')
        if self.command in ('GET', 'HEAD') and length:
            return self.error(400, 'Unexpected request body.')
        host = self.headers.get('Host', '')
        scheme = 'https' if isinstance(self.connection, ssl.SSLSocket) else 'http'
        origin = self.headers.get('Origin')
        if origin and origin != scheme + '://' + host:
            return self.error(403, 'Cross-site request rejected.')
        if self.command not in ('GET', 'HEAD') and self.headers.get('X-Reel-Request') != '1':
            return self.error(403, 'Missing request protection header.')
        body = self.rfile.read(length) if length else None
        upstream = self.server.upstream
        forwarded = {key: self.headers[key] for key in ('Cookie', 'X-Reel-Request', 'X-Reel-CSRF', 'Content-Type', 'Range', 'If-Range') if key in self.headers}
        if origin:
            forwarded['Origin'] = upstream.scheme + '://' + upstream.netloc
        if self.path == '/api/pair/start':
            forwarded['X-Reel-Display-Interface']=self.connection.getsockname()[0]
        if self.path == '/api/cast/receiver/register':
            # Reel can later open itself on this TV at the address its receiver connected from.
            # A TV cannot set this itself: only the headers listed above are forwarded.
            forwarded['X-Reel-TV-Peer'] = self.client_address[0]
        connection_type = http.client.HTTPSConnection if upstream.scheme == 'https' else http.client.HTTPConnection
        connection = connection_type(upstream.hostname, upstream.port, timeout=25)
        try:
            connection.request(self.command, self.path, body=body, headers=forwarded)
            response = connection.getresponse()
            content_length = response.getheader('Content-Length')
            if content_length is None:
                return self.error(502, 'Reel returned an unsupported response.')
            forwarded_headers = [(k, v) for k, v in response.getheaders() if k.lower() in ('set-cookie', 'content-range', 'accept-ranges')]
            remaining = int(content_length)
            self.headers_out(response.status, remaining, response.getheader('Content-Type', 'application/octet-stream'), forwarded_headers)
            if self.command == 'HEAD' or remaining <= 0:
                return
            # Reuse one buffer per response. The socket writer consumes each
            # view synchronously, so the next read can overwrite its contents.
            buffer = memoryview(bytearray(min(remaining, 64 * 1024)))
            while remaining:
                count = response.readinto(buffer if remaining >= len(buffer) else buffer[:remaining])
                if not count:
                    # A truncated stream must not absorb the next HTTP response.
                    self.close_connection = True
                    break
                self.wfile.write(buffer if count == len(buffer) else buffer[:count])
                remaining -= count
        except (OSError, http.client.HTTPException):
            if 'response' not in locals():
                self.error(502, 'Reel is not reachable. Start your Reel server and try again.')
            self.close_connection = True
        finally:
            connection.close()

    def handle_request(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    do_GET = do_HEAD = do_POST = do_DELETE = do_OPTIONS = handle_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8098)
    parser.add_argument('--upstream', default='http://127.0.0.1:8097')
    parser.add_argument('--allow-peer', action='append', default=[], help='TV IPv4 address or trusted LAN CIDR. Repeat for each TV.')
    parser.add_argument('--diagnostics', action='store_true', help='Log only connection IPs, access decisions and response codes to stderr; no URLs, headers or credentials.')
    parser.add_argument('--tls-cert')
    parser.add_argument('--tls-key')
    args = parser.parse_args()
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error('Provide both --tls-cert and --tls-key.')
    if args.host != '127.0.0.1' and not args.allow_peer:
        parser.error('Add --allow-peer for each TV when listening on the network.')
    try:
        server = TVServer((args.host, args.port), args.upstream, args.allow_peer, diagnostics=args.diagnostics)
    except OSError:
        raise SystemExit('The port is already in use. Stop the other gateway or choose --port.')
    if args.tls_cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(args.tls_cert, args.tls_key)
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    print(f'Reel TV: {"https" if args.tls_cert else "http"}://{args.host}:{args.port}/tv/', flush=True)
    print('Keep your existing Reel server running. TV access is limited to the allowed peers.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
