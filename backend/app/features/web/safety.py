"""URL hygiene for an agent that fetches whatever the model (or a web page it read) tells it to.

Two jobs: refuse anything that would reach this machine or its network (SSRF), and give every URL one canonical form so the same
page found twice is recognised as one source.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "metadata", "instance-data"}
BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet")
TRACKING = ("utm_", "mc_", "pk_", "hsa_", "vero_", "_hs")
TRACKING_EXACT = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "igshid",
    "yclid",
    "ref",
    "ref_src",
    "ref_url",
    "spm",
    "si",
    "feature",
    "gbraid",
    "wbraid",
}


class UnsafeURL(ValueError):
    pass


def _bad_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return True
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return (
        a.is_private
        or a.is_loopback
        or a.is_link_local
        or a.is_multicast
        or a.is_reserved
        or a.is_unspecified
        or not a.is_global
    )


def host_looks_internal(host: str) -> bool:
    """Cheap, no-DNS check used on every sub-request a rendered page makes."""
    h = host.strip("[]").lower().rstrip(".")
    if not h or h in BLOCKED_HOSTS or h.endswith(BLOCKED_SUFFIXES) or "." not in h and ":" not in h:
        return True
    try:
        ipaddress.ip_address(h)
        return _bad_ip(h)
    except ValueError:
        return False


def normalize(url: str) -> str:
    """Add a scheme if missing, trim, strip credentials. Raises UnsafeURL for anything that is not a plain http(s) address."""
    url = (url or "").strip().strip("<>\"'")
    if not url:
        raise UnsafeURL("Empty address.")
    if "://" not in url:
        url = "https://" + url.lstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURL(f"Only http(s) addresses can be read, not {parts.scheme}:.")
    if not parts.hostname:
        raise UnsafeURL("The address has no host name.")
    netloc = parts.hostname + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


async def check(url: str) -> str:
    """normalize() plus the network check: the host must resolve only to public addresses. Returns the cleaned URL."""
    url = normalize(url)
    host = urlsplit(url).hostname or ""
    if host_looks_internal(host):
        raise UnsafeURL("That address points at this machine or a private network, so it is blocked.")
    try:
        ipaddress.ip_address(host)
        return url  # a literal public IP: host_looks_internal already vetted it
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURL(f"Could not resolve {host}.") from exc
    for info in infos:
        if _bad_ip(info[4][0]):
            raise UnsafeURL("That address resolves to a private network, so it is blocked.")
    return url


def canonical(url: str) -> str:
    """One stable form per page: no fragment, no tracking parameters, sorted query, no trailing slash, no leading www."""
    try:
        p = urlsplit(url)
    except ValueError:
        return url
    q = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=False)
        if k.lower() not in TRACKING_EXACT and not k.lower().startswith(TRACKING)
    ]
    host = (p.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    path = p.path.rstrip("/") or "/"
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return urlunsplit((p.scheme.lower(), host + port, path, urlencode(sorted(q)), ""))


def domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def absolute(base: str, href: str) -> str | None:
    href = (href or "").strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    try:
        out = urljoin(base, href)
    except ValueError:
        return None
    return out if out.startswith(("http://", "https://")) else None
