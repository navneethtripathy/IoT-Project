"""
Protects the unauthenticated API from web pages open in the same browser.

Binding to loopback keeps other machines out, but any page the user visits can still make their browser
send requests to 127.0.0.1. Two checks close that:
  * Host must be an IP address, localhost or listed in ALLOWED_HOSTS. A DNS-rebinding page arrives
    under its own domain name, so it is refused.
  * Requests that change something must not come from another site's page.
Scripts, curl and Node-RED send no Origin header and are not affected.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def host_name(value: str) -> str:
    try:
        return (urlsplit(f"//{value}").hostname or "").lower()
    except ValueError:
        return ""


def is_allowed_host(value: str, allowed: set[str]) -> bool:
    name = host_name(value)
    if name == "localhost" or name in allowed:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


class RequestGuard:
    def __init__(self, app, allowed_hosts: list[str], trusted_origins: list[str]):
        self.app = app
        self.allowed_hosts = {h.lower() for h in allowed_hosts}
        self.trusted_origins = {o.rstrip("/").lower() for o in trusted_origins}

    def _refusal(self, method: str, headers: Headers) -> str | None:
        host = headers.get("host", "")
        if not is_allowed_host(host, self.allowed_hosts):
            return "Host not allowed. Add it to ALLOWED_HOSTS if this address is intended."
        if method in SAFE_METHODS:
            return None
        origin = headers.get("origin")
        if origin is None:
            cross_site = headers.get("sec-fetch-site") == "cross-site"
            return "Request came from another site." if cross_site else None
        if origin.lower() in self.trusted_origins:
            return None
        try:
            same_origin = urlsplit(origin).netloc.lower() == host.lower()
        except ValueError:
            same_origin = False
        return None if same_origin else "Request came from another site."

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            reason = self._refusal(scope["method"], Headers(scope=scope))
            if reason:
                await JSONResponse({"detail": reason}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
