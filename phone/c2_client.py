#!/usr/bin/env python3
"""C2 hardware sessions: drive the phone Lisp server line by line.

usage: c2_client.py <session-file> <log-file> [line-timeout]
Connects to 127.0.0.1:18777 (lisp_server.py) and feeds the
session file to the TangLisp REPL. After each line it waits
for either the ready prompt '> ' (form complete) or the
continuation prompt '... ' (form spans more lines: send the
next line right away). All received bytes go to the log
(binary safe). A session line starting with ';WAIT ' sets
the timeout for the following line.
"""
import socket
import sys
import time

READY = b'> '
CONT = b'... '


def wait_state(sock, buf, timeout):
    """Read until buf ends with READY or CONT (plus a short
    silence). Returns (buf, 'ready'|'cont'|'timeout')."""
    deadline = time.time() + timeout
    last_data = time.time()
    while time.time() < deadline:
        tail = buf[-8:]
        if time.time() - last_data > 0.6:
            if tail.endswith(READY):
                return buf, 'ready'
            if tail.endswith(CONT):
                return buf, 'cont'
        sock.settimeout(0.4)
        try:
            data = sock.recv(65536)
        except socket.timeout:
            continue
        if not data:
            return buf, 'timeout'
        buf += data
        last_data = time.time()
    tail = buf[-8:]
    if tail.endswith(READY):
        return buf, 'ready'
    if tail.endswith(CONT):
        return buf, 'cont'
    return buf, 'timeout'


def main():
    sess_path, log_path = sys.argv[1], sys.argv[2]
    default_timeout = float(sys.argv[3]) if len(sys.argv) > 3 else 120
    lines = []
    timeout = default_timeout
    for raw in open(sess_path, 'r', encoding='utf-8'):
        line = raw.rstrip('\n')
        if line.startswith(';WAIT '):
            timeout = float(line.split()[1])
            continue
        lines.append((line, timeout))
        timeout = default_timeout
    log = open(log_path, 'wb')
    sock = socket.socket()
    for _ in range(60):
        try:
            sock.connect(('127.0.0.1', 18777))
            break
        except OSError:
            time.sleep(1)
    else:
        print('CONNECT FAILED', flush=True)
        return 1
    print('connected', flush=True)
    # sacrificial newline wakes the REPL and eats the
    # first-byte glitch; then wait for a ready prompt
    sock.sendall(b'\n')
    buf, state = wait_state(sock, b'', 30)
    log.write(buf)
    log.flush()
    print(f'initial state: {state}, {len(buf)} bytes', flush=True)
    forms = 0
    for i, (line, tmo) in enumerate(lines):
        sock.sendall(line.encode('utf-8') + b'\n')
        buf, state = wait_state(sock, b'', tmo)
        log.write(buf)
        log.flush()
        if state == 'ready':
            forms += 1
            print(f'line {i + 1}/{len(lines)} form {forms} done',
                  flush=True)
        elif state == 'cont':
            print(f'line {i + 1}/{len(lines)} continuation',
                  flush=True)
        else:
            print(f'line {i + 1}/{len(lines)} TIMEOUT - aborting',
                  flush=True)
            return 2
    print('SESSION COMPLETE', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
