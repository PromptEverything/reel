"""Reel must stop with a clear message when its port is taken, on Windows too."""
import pathlib, socket, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER = [str(ROOT / 'server.py')]
GATEWAY = [str(ROOT / 'tv-companion' / 'gateway.py')]


def start(command, port, *extra):
    return subprocess.Popen([sys.executable, '-u', *command, '--port', str(port), *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')


def must_stop(process, label):
    try:
        output, _ = process.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        raise SystemExit(f'FAIL {label}: it shared the port.')
    assert process.returncode and 'in use' in output.lower(), (label, output)
    print('PASS', label)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, socket.socket() as holder:
    holder.bind(('127.0.0.1', 0))
    holder.listen()
    taken = holder.getsockname()[1]
    data = lambda name: ('--data', str(pathlib.Path(folder, name)))
    must_stop(start(SERVER, taken, *data('all'), '--host', '0.0.0.0', '--allow-peer', '100.64.0.10'),
              'a network server stops when a local program has the port')

    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    first = start(SERVER, port, *data('first'))
    try:
        while 'Open on this computer' not in (line := first.stdout.readline()):
            assert line, 'The first server did not start.'
        must_stop(start(SERVER, port, *data('second')), 'a second server stops on the same port')
        must_stop(start(GATEWAY, port), 'the TV companion stops on the same port')
    finally:
        first.kill()
        first.wait()
