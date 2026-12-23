"""The phone remote's TV protocols, end to end, against stand-in TVs on loopback.

Compiles the Android app's remote core (android/src/com/reelmedia/reel/remote, plain Java) with
android/tests/RemoteTest.java and runs it against tests/phone_remote_standins.py: a Roku
speaking ECP over HTTP (normal and Limited mode), an LG speaking SSAP over a TLS WebSocket
and a plain one (unsigned registration allowed, declined or left unanswered), and an
SSDP responder. No real TV is contacted.

    Set JAVA_HOME to the JDK 17 installation, then run
    python tests/phone-remote.py
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from phone_remote_standins import Standins  # noqa: E402


def main():
    if not os.environ.get('JAVA_HOME'):
        raise SystemExit('Set JAVA_HOME to your JDK 17 installation.')
    java_home = pathlib.Path(os.environ['JAVA_HOME'])
    exe = '.exe' if os.name == 'nt' else ''
    javac, java = java_home / 'bin' / ('javac' + exe), java_home / 'bin' / ('java' + exe)
    sources = sorted((ROOT / 'android' / 'src' / 'com' / 'reelmedia' / 'reel' / 'remote').glob('*.java'))
    out = pathlib.Path(tempfile.mkdtemp(prefix='reel-remote-test-'))
    try:
        subprocess.run([str(javac), '--release', '8', '-Xlint:all', '-Werror', '-encoding', 'UTF-8', '-d', str(out),
                        *map(str, sources), str(ROOT / 'android' / 'tests' / 'RemoteTest.java')], check=True)
        standins = Standins('127.0.0.1', 0, 0, 0, 0)
        ports = standins.ports()
        result = subprocess.run([str(java), '-cp', str(out), 'com.reelmedia.reel.remote.RemoteTest', 'standins',
                                 str(ports['control']), str(ports['roku']), str(ports['lg_secure']), str(ports['lg_plain']),
                                 str(ports['ssdp'])], timeout=240)
        sys.exit(result.returncode)
    finally:
        shutil.rmtree(out, ignore_errors=True)


if __name__ == '__main__':
    main()
