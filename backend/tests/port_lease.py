"""A 127.0.0.1 port for a test that starts a server later, or says none runs (#1976).

Binding port 0, reading the number and closing the socket borrows a port nobody holds:
under pytest-xdist another worker got the same one before the listener bound it, twice
(an "Address already in use", then a "no listener" test answered by another's listener).

``lease_port`` keeps the number to this process until it ends:

- the lock is a UDP socket bound to the same number. The kernel gives it to one process
  at a time and frees it when the process ends, however it ends; UDP and TCP ports are
  apart, so the TCP port stays free for the test's own server;
- the numbers are below the range the kernel hands out for port 0 and for outgoing
  connections (Linux 32768+, macOS and Windows 49152+), so neither can take a leased one;
- a number some other program uses is passed over.

Not covered: a program that asks for a leased number by name after the lease.
A test that serves from its own process needs no lease: bind port 0 and keep the server.
"""

from __future__ import annotations

import os
import socket

HOST = "127.0.0.1"
PORTS = range(20000, 30000)
# The locks, open until the process ends.
_held: list[socket.socket] = []


def _bound(kind: socket.SocketKind, port: int) -> socket.socket | None:
    """A socket bound to PORT alone (no SO_REUSEADDR), or None when it is in use."""
    sock = socket.socket(socket.AF_INET, kind)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((HOST, port))
    except OSError:
        sock.close()
        return None
    return sock


def lease_port(first: int | None = None) -> int:
    """A free TCP port no other lease_port caller gets while this process lives.

    The search starts at FIRST; by default at a number of this process's own, so the
    workers do not all try the same ones."""
    start = os.getpid() * 97 if first is None else first - PORTS.start
    for step in range(len(PORTS)):
        port = PORTS[(start + step) % len(PORTS)]
        lock = _bound(socket.SOCK_DGRAM, port)
        if lock is None:
            continue  # another test has it
        probe = _bound(socket.SOCK_STREAM, port)
        if probe is None:
            lock.close()
            continue  # a program that is no test uses it
        probe.close()
        _held.append(lock)
        return port
    raise RuntimeError(f"no free port in {PORTS.start}-{PORTS.stop - 1}")
