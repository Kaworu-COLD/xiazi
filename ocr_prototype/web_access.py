"""Explicit public origins while preserving the desktop loopback defaults."""

import ipaddress
import hmac
import re
from urllib.parse import urlsplit


def public_origin(value):
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        raise ValueError("Public origin must be an http(s) origin without whitespace.")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError as exc:
        raise ValueError("Invalid public origin.") from exc
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.password is not None or url.path not in ("", "/")
            or url.query or url.fragment or "*" in url.netloc or "\\" in value
            or (port is not None and not 1 <= port <= 65535)
            or url.netloc.endswith(":")):
        raise ValueError("Use an exact HTTPS origin, e.g. https://xiazi.example.com.")
    try:
        hostname = url.hostname.encode("idna").decode("ascii").lower()
        if ":" in hostname:
            ipaddress.IPv6Address(hostname)
        else:
            labels = hostname.rstrip(".").split(".")
            if (len(hostname) > 253 or any(not re.fullmatch(
                    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
                raise ValueError("Invalid website hostname.")
    except (UnicodeError, ValueError) as exc:
        raise ValueError("Invalid website hostname.") from exc
    if ":" in hostname:
        hostname = f"[{hostname}]"
    default_port = 443 if url.scheme == "https" else 80
    return f"{url.scheme}://{hostname}" + (f":{port}" if port and port != default_port else "")


class RequestPolicy:
    def __init__(self, origins=()):
        self.origins = frozenset(public_origin(value) for value in origins)

    def check(self, headers, port, proxy_token=None, client_host=None):
        hosts = {"127.0.0.1", "localhost", f"127.0.0.1:{port}", f"localhost:{port}"}
        hosts.update(urlsplit(origin).netloc for origin in self.origins)
        # Host parsing must not disagree between a proxy and this server.
        supplied_hosts = headers.get_all("Host", [])
        if len(supplied_hosts) != 1 or supplied_hosts[0].lower() not in hosts:
            return "Untrusted Host."
        supplied_origins = headers.get_all("Origin", [])
        allowed_origins = self.origins | {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if len(supplied_origins) > 1 or (supplied_origins and supplied_origins[0] not in allowed_origins):
            return "Cross-origin requests are disabled."
        if headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
            return "Cross-site requests are disabled."
        if proxy_token and client_host:
            try:
                loopback = ipaddress.ip_address(client_host).is_loopback
            except ValueError:
                loopback = False
            if not loopback:
                tokens = headers.get_all("X-Xiazi-Proxy-Token", [])
                if len(tokens) != 1 or not hmac.compare_digest(tokens[0], proxy_token):
                    return "A trusted HTTPS proxy is required."
        return None
