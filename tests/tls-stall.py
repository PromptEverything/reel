"""A client that never finishes its TLS handshake must not block other connections.

Checks both the Reel server and the TV companion gateway with a throwaway self-signed
certificate in a temporary folder. Nothing installed is used.
Usage: python tests/tls-stall.py --openssl PATH
"""
import argparse
import importlib.util
import pathlib
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server


def https_status(port, path):
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    started = time.monotonic()
    with urllib.request.urlopen(f'https://127.0.0.1:{port}{path}', context=context, timeout=8) as response:
        return response.status, time.monotonic() - started


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--openssl', required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('reel_tv_gateway', ROOT / 'tv-companion' / 'gateway.py')
    gateway = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gateway)
    checks = 0
    with tempfile.TemporaryDirectory(prefix='tls-stall-') as name:
        folder = pathlib.Path(name)
        cert, key = folder / 'cert.pem', folder / 'key.pem'
        subprocess.run([args.openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=127.0.0.1',
                        '-keyout', str(key), '-out', str(cert)], check=True, capture_output=True, timeout=60)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        app = Reel(folder / 'data')
        reel = Server(('127.0.0.1', 0), app)
        # Wrapped the same way server.main() and gateway.main() do.
        reel.socket = context.wrap_socket(reel.socket, server_side=True, do_handshake_on_connect=False)
        companion = gateway.TVServer(('127.0.0.1', 0), f'http://127.0.0.1:{reel.server_port}')
        companion.socket = context.wrap_socket(companion.socket, server_side=True, do_handshake_on_connect=False)
        stalled = []
        try:
            for server in (reel, companion):
                threading.Thread(target=server.serve_forever, daemon=True).start()
            for label, server, path in (('Reel server', reel, '/api/status'), ('TV gateway', companion, '/tv/')):
                silent = socket.create_connection(('127.0.0.1', server.server_address[1]))
                stalled.append(silent)  # Connects, then never sends a TLS ClientHello.
                time.sleep(.5)
                status, seconds = https_status(server.server_address[1], path)
                assert status == 200 and seconds < 5, (label, status, seconds)
                checks += 1
                print(f'PASS {label} answers in {seconds:.2f}s while another client stalls its handshake', flush=True)
        finally:
            for connection in stalled:
                connection.close()
            for server in (companion, reel):
                server.shutdown()
                server.server_close()
            app.close()
    print(f'{checks} TLS stall checks passed', flush=True)


if __name__ == '__main__':
    main()
