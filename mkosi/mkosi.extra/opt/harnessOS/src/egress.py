"""Egress policy compiler (SPEC v3, M51): network reachability compiled
from the grant, enforced at the enforcement point.

The monitor's `allow_domains` check answers "may this run ASK for this
fetch?" — but an allowlisted process can still open its own socket, so
decision-time checking alone leaves exfiltration open (ADR-0002's gap).
The edge answer is to compile the grant into an ACL artifact and enforce
it where packets actually leave: an OS-level proxy on a gateway, or the
in-process check wired into the effector (configuration, like read_roots
— the effector still never evaluates policy, it is handed the compiled
artifact).

compile_acl(allow_domains) is pure; render_proxy_conf emits the
deployable config text; url_allowed is the enforcement predicate.
"""

import ipaddress
from urllib.parse import urlparse

ACL_FORMAT = "harnessos-egress/1"


def compile_acl(allow_domains) -> dict:
    """Grant -> ACL artifact. An entry "host" allows any port on that
    host (mirroring the monitor's matching rule); "host:port" allows that
    port. Default deny."""
    entries = []
    for entry in allow_domains if isinstance(allow_domains, list) else []:
        host, _, port = str(entry).partition(":")
        entries.append({"host": host,
                        "port": int(port) if port.isdigit() else None})
    return {"format": ACL_FORMAT, "default": "deny", "allow": entries}


def render_proxy_conf(acl: dict) -> str:
    """The deployable artifact: ACL rendered as proxy/firewall config
    text. The exact wire format is deployment-specific; what is frozen is
    that the artifact is derived from the grant and default-deny."""
    lines = [f"# harnessOS egress policy ({acl.get('format', ACL_FORMAT)})",
             "# compiled from allow_domains; default deny"]
    for entry in acl.get("allow", []):
        port = entry.get("port")
        lines.append(f"allow host={entry['host']}"
                     + (f" port={port}" if port else " port=any"))
    lines.append("deny all")
    return "\n".join(lines) + "\n"


def url_allowed(acl: dict, url) -> tuple:
    """(ok, reason). True iff (host, port) matches an entry — allowlist
    only; private ranges pass exactly when explicitly granted, same rule
    as the monitor. Fail-closed on parse errors."""
    if not isinstance(url, str) or not url:
        return False, "no url"
    try:
        parsed = urlparse(url)
    except ValueError:
        return False, "unparseable url"
    if parsed.scheme not in ("http", "https"):
        return False, f"scheme {parsed.scheme!r} not allowed"
    host = parsed.hostname
    if not host:
        return False, "no host"
    try:
        port = parsed.port or (80 if parsed.scheme == "http" else 443)
    except ValueError:
        return False, "invalid port"
    for entry in acl.get("allow", []):
        if entry.get("host") != host:
            continue
        if entry.get("port") is None or entry.get("port") == port:
            # an explicit grant wins even for loopback (fixtures depend
            # on this, same as the monitor)
            return True, f"{host}:{port} allowed by grant"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            return False, f"private host {host} not explicitly granted"
    except ValueError:
        pass
    return False, f"{host}:{port} not in egress ACL"
