"""Outgoing connections a person can point somewhere: the AI's model address (ai/providers.py) and publishing
targets (publish/targets.py, cloud.py, sftp.py).

On a server, such an address must never reach the server's own surroundings that no person should talk to:
link-local addresses, above all the cloud metadata service at 169.254.169.254, which hands out the host's
credentials. Private and loopback addresses stay allowed on purpose, for a local model or a NAS in the same network.
The check runs on the address actually connected to, after DNS and after every redirect, so neither a host name
that points there nor a redirect gets around it. The desktop app is left alone: it serves one person, and a NAS
on a direct cable may well have a link-local address.
"""
import http.client
import ipaddress
import urllib.error
import urllib.request

METADATA = {ipaddress.ip_address("fd00:ec2::254")}


class Blocked(urllib.error.URLError):
    """Raised like an unreachable host, so callers show their usual "not reachable" message."""


def active():
    from archive import plan

    return not plan.is_client()


def check_address(address):
    """Raises Blocked for a link-local or metadata address (a string as getpeername gives it)."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip in METADATA:
        raise Blocked(f"address {ip} is not allowed from a server")


def check_socket(sock):
    """After connect: the peer of a socket (also used for FTP and SFTP)."""
    if not active() or sock is None:
        return
    try:
        peer = sock.getpeername()
    except (AttributeError, OSError):
        return  # not a connected network socket
    if isinstance(peer, tuple) and peer:
        check_address(peer[0])


class _HTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        check_socket(self.sock)


class _HTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        check_socket(self.sock)


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_HTTPSConnection, req, context=self._context)


def urlopen(request, timeout, context=None):
    """urllib.request.urlopen with the check on every connection it makes, redirects included."""
    opener = urllib.request.build_opener(_HTTPHandler(), _HTTPSHandler(context=context))
    return opener.open(request, timeout=timeout)
