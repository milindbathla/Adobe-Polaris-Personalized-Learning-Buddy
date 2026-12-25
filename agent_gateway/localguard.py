"""Browser protection for the local APIs when they run without a key.

A server bound to 127.0.0.1 is still reachable from any web page open in the same browser: a cross-site "simple"
POST needs no CORS preflight, and DNS rebinding turns a foreign page into a same-origin one. So with no API key a
request must name a local (or compose service) host, and a request that carries an Origin must come from the API's
own pages (/docs) or an origin listed on purpose. With a key set, the key already stops both.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional
from urllib.parse import urlsplit

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "testserver", "gateway", "orchestrator", "api")


def listed(name: str) -> list[str]:
    return [x.strip() for x in (os.getenv(name) or "").split(",") if x.strip()]


def refusal(headers: Mapping[str, str], origins: list[str]) -> Optional[str]:
    """Why an unauthenticated request is refused, or None. ``LOCAL_API_HOSTS`` adds host names."""
    host = headers.get("host") or ""
    name = urlsplit(f"//{host}").hostname or ""
    if name not in LOCAL_HOSTS and name not in listed("LOCAL_API_HOSTS"):
        return f"host {name!r} is not a local name; set an API key to serve other hosts"
    origin = headers.get("origin")
    if origin and "*" not in origins and origin not in origins and urlsplit(origin).netloc != host:
        return "cross-site browser requests are refused while the API has no key"
    return None
