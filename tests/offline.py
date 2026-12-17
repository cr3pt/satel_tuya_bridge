"""Network policy for pytest. Install before importing application modules."""
import ipaddress
import os
import socket
from functools import wraps


blocked = []


class ExternalNetworkBlocked(PermissionError):
    pass


def _local(host, family=socket.AF_UNSPEC):
    if isinstance(host, bytes):
        host = host.decode("ascii")
    if host == "localhost":
        return "::1" if family == socket.AF_INET6 else "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if address.is_loopback and "%" not in str(host):
            return str(address)
    message = f"{os.environ.get('PYTEST_CURRENT_TEST', 'collection')}: {host!r}"
    blocked.append(message)
    raise ExternalNetworkBlocked(message)


def _guard_method(method):
    @wraps(method)
    def checked(sock, *args, **kwargs):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            # connect, connect_ex, bind and sendto receive the address last.
            if method.__name__ == "sendmsg" and len(args) < 4:
                return method(sock, *args, **kwargs)
            address = args[-1]
            if address is not None:
                # Libraries can request a wildcard source. Bind only to loopback.
                host = address[0]
                if method.__name__ == "bind" and host in ("", "0.0.0.0", "::"):
                    host = "localhost"
                host = _local(host, sock.family)
                args = (*args[:-1], (host, *address[1:]))
        return method(sock, *args, **kwargs)
    return checked


def _guard_lookup(method):
    @wraps(method)
    def checked(host, *args, **kwargs):
        if method.__name__ == "getaddrinfo":
            family = args[1] if len(args) > 1 else kwargs.get("family", socket.AF_UNSPEC)
            host = _local(host, family)
            return method(host, *args, **kwargs)
        if method.__name__ == "getnameinfo":
            host = (_local(host[0]), *host[1:])
            flags = args[0] | socket.NI_NUMERICHOST
            return method(host, flags)
        host = _local(host)
        if method.__name__ == "gethostbyname":
            return host
        return "localhost", [], [host]
    return checked


def install(patches):
    # Process-wide patches also cover worker threads and module collection.
    for name in ("connect", "connect_ex", "sendto", "sendmsg", "bind"):
        if hasattr(socket.socket, name):
            patches.setattr(socket.socket, name, _guard_method(getattr(socket.socket, name)))
    for name in ("getaddrinfo", "getnameinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
        patches.setattr(socket, name, _guard_lookup(getattr(socket, name)))
