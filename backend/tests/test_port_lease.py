"""port_lease.py: the tests of one run never get the same port (#1976)."""

from __future__ import annotations

import ast
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import port_lease
from port_lease import HOST, PORTS, lease_port

TESTS = Path(__file__).resolve().parent
# Numbers of this file's own, so no other worker's lease changes what a test here sees.
CROWD = range(30000, 30400)
SPARE = range(30400, 30410)
TAKEN = range(30410, 30420)
# Leases COUNT ports of FIRST..STOP, prints them and holds them until its stdin closes.
LEASER = (
    "import sys; sys.path.insert(0, sys.argv[1]); import port_lease\n"
    "first, stop, count = map(int, sys.argv[2:])\n"
    "port_lease.PORTS = range(first, stop)\n"
    "print(*[port_lease.lease_port(first) for _ in range(count)], flush=True)\n"
    "sys.stdin.read()"
)


def _leaser(ports: range, count: int) -> subprocess.Popen:
    numbers = (str(n) for n in (ports.start, ports.stop, count))
    return subprocess.Popen(
        [sys.executable, "-c", LEASER, str(TESTS), *numbers],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def test_two_hundred_ports_leased_by_eight_processes_are_all_different() -> None:
    """All eight start at the same number, so they compete for every port."""
    leasers = [_leaser(CROWD, 25) for _ in range(8)]
    try:
        ports = [int(p) for one in leasers for p in one.stdout.readline().split()]
    finally:
        for one in leasers:
            one.communicate(timeout=30)
    assert len(ports) == 200
    assert len(set(ports)) == 200


def test_a_lease_ends_with_its_process() -> None:
    """A killed worker leaves no lock behind."""
    one = _leaser(SPARE, 1)
    port = int(one.stdout.readline())
    assert port_lease._bound(socket.SOCK_DGRAM, port) is None
    one.kill()
    one.communicate(timeout=30)
    lock = port_lease._bound(socket.SOCK_DGRAM, port)
    assert lock is not None
    lock.close()


def test_a_port_another_program_uses_is_passed_over(monkeypatch) -> None:
    monkeypatch.setattr(port_lease, "PORTS", TAKEN)
    with socket.socket() as program:
        program.bind((HOST, TAKEN[0]))
        program.listen()
        assert lease_port(TAKEN[0]) == TAKEN[1]


def test_the_kernel_never_hands_out_a_leased_number() -> None:
    """Port 0 and outgoing connections take their numbers above PORTS."""
    setting = Path("/proc/sys/net/ipv4/ip_local_port_range")
    if not setting.exists():
        pytest.skip("Linux only: macOS and Windows start at 49152")
    lowest = int(setting.read_text().split()[0])
    assert PORTS.stop <= lowest, f"port_lease.PORTS reaches the kernel's {lowest}+"


def _borrowed(source: str) -> list[int]:
    """The lines that read a socket's number: a port to give away after closing it."""
    if "getsockname" not in source:
        return []  # parsing every test file takes seconds
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute) and node.attr == "getsockname"
    ]


def test_no_test_borrows_a_port_of_its_own() -> None:
    found = [
        f"{path.name}:{line}"
        for path in sorted(TESTS.glob("*.py"))
        for line in _borrowed(path.read_text(encoding="utf-8"))
    ]
    assert not found, (
        f"{found}: a port read with getsockname and closed goes to another test (#1976); "
        "use port_lease.lease_port, or keep the server and read its server_address"
    )


def test_the_check_finds_the_old_pattern() -> None:
    old = (
        "def _free_port():\n"
        "    with socket.socket() as probe:\n"
        "        probe.bind(('127.0.0.1', 0))\n"
        "        return probe.getsockname()[1]\n"
    )
    assert _borrowed(old) == [4]
    assert (
        _borrowed("server = HTTPServer(('127.0.0.1', 0), H)\nserver.server_address[1]")
        == []
    )
