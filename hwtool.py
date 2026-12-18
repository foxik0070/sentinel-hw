#!/usr/bin/env python3
"""Small helpers that need no hardware: `python3 hwtool.py version | hash-password | make-cert [config.yaml]`."""
import getpass
import os
import socket
import subprocess
import sys

import webauth
from version import VERSION


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('192.0.2.1', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:                                  # noqa: BLE001
        return '127.0.0.1'


def make_cert(config_path='config.yaml'):
    """Self-signed certificate for the web UI, written next to the config; the key is readable by the owner only."""
    d = os.path.join(os.path.dirname(os.path.abspath(config_path)), 'tls')
    os.makedirs(d, mode=0o700, exist_ok=True)
    cert, key = os.path.join(d, 'web.pem'), os.path.join(d, 'web.key')
    name = socket.gethostname()
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert, '-days', '825',
                    '-subj', '/CN=%s' % name, '-addext', 'subjectAltName=DNS:%s,IP:%s' % (name, local_ip())], check=True)
    os.chmod(key, 0o600)
    print('Certificate: %s\nKey: %s\nAdd to the config:\n  web_ui:\n    tls: {enabled: true, cert: %s, key: %s}' % (cert, key, cert, key))


def hash_password():
    pw = getpass.getpass('New web UI password (at least %d characters): ' % webauth.MIN_LENGTH)
    if len(pw) < webauth.MIN_LENGTH or pw in webauth.DEFAULT_PASSWORDS:
        sys.exit('Too weak.')
    if getpass.getpass('Again: ') != pw:
        sys.exit('The two entries differ.')
    print('Put this into the config as web_ui.password_hash (and delete web_ui.password):\n  ' + webauth.hash_password(pw))


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ''
    if cmd in ('version', '--version'):
        print(VERSION)
    elif cmd == 'hash-password':
        hash_password()
    elif cmd == 'make-cert':
        make_cert(argv[2] if len(argv) > 2 else 'config.yaml')
    else:
        sys.exit('usage: hwtool.py version | hash-password | make-cert [config.yaml]')


if __name__ == '__main__':
    main(sys.argv)
