"""Regression tests for the network policy. Never use a real remote endpoint."""
import socket
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests import offline


@pytest.fixture
def denied(monkeypatch):
    # Isolate expected denials from the session's unexpected-operation report.
    records = []
    monkeypatch.setattr(offline, "blocked", records)
    return records


@pytest.mark.parametrize("host", ["192.0.2.10", "10.0.0.1", "192.168.0.1", "255.255.255.255",
                                  "224.0.0.251", "2001:db8::1", "fe80::1", "::ffff:192.0.2.1",
                                  "example.invalid", "0.0.0.0", "::"])
def test_no_external_resolution(host, denied):
    with pytest.raises(offline.ExternalNetworkBlocked):
        socket.getaddrinfo(host, 6668)
    assert len(denied) == 1


@pytest.mark.parametrize("method", ["connect", "connect_ex", "sendto", "sendmsg", "bind"])
def test_block_before_socket_operation(method, denied):
    if not hasattr(socket.socket, method):
        pytest.skip("Unsupported socket operation")
    # Use a closed descriptor so a regression cannot transmit any packet.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if method.startswith("send") else socket.SOCK_STREAM)
    sock.close()
    address = ("192.0.2.10", 6668)
    args = {"sendto": (b"x", address), "sendmsg": ([b"x"], [], 0, address)}
    with pytest.raises(offline.ExternalNetworkBlocked):
        getattr(sock, method)(*args.get(method, (address,)))
    assert len(denied) == 1


def test_worker_thread_obeys_same_policy(denied):
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(socket.gethostbyname, "example.invalid")
        with pytest.raises(offline.ExternalNetworkBlocked):
            future.result()
    assert len(denied) == 1


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_loopback_resolution(host):
    result = socket.getaddrinfo(host, 6668)
    assert all(item[4][0] in ("127.0.0.1", "::1") for item in result)
