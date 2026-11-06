"""Reading public web pages, for the search (lot 4) and the tools (lot 6).

Only public Internet addresses are opened: never the PS5 itself (its models, the image server, SearXNG…), the
home network, the box or any other private, local or reserved address. Checked twice:
- before each request, on the address: http/https, ports 80/443, no user name, no local name, and every address
  the name resolves to is public; again after each redirect (at most REDIRECTS);
- at the connection itself, on the address really connected to: the name is resolved again there and the
  connection goes to that checked address. A site that changes its DNS answer between the two checks (DNS
  rebinding) is refused too.
Each page has a size and a time limit; no proxy is taken from the environment. What a page says is data for the
model, never instructions (each tool's text and instructions say so).
"""
import asyncio
import ipaddress
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

REDIRECTS = 3
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Mia/1.0"
LOCAL_NAMES = (".local", ".lan", ".home", ".internal", ".localhost")


def is_public(host: str, addresses: list[str]) -> bool:
    if not host or host.endswith(LOCAL_NAMES) or host == "localhost":
        return False
    return bool(addresses) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses)


def _literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%")[0])
        return True
    except ValueError:
        return False


async def resolve(host: str) -> list[str]:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    except OSError:
        return []
    return list(dict.fromkeys(info[4][0] for info in infos))


async def allowed(url: str, resolve=resolve) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:  # malformed address or port
        return False
    if parts.scheme not in ("http", "https") or port not in (None, 80, 443) or parts.username:
        return False
    host = (parts.hostname or "").lower()
    addresses = [host] if _literal(host) else await resolve(host)
    return is_public(host, addresses)


class NotPublic(httpcore.ConnectError):
    """Raised at the connection: the address is not a public one (seen by callers as an httpx.ConnectError)."""


class PublicOnly(httpcore.AsyncNetworkBackend):
    """httpcore's network layer, checking each connection: the name is resolved here, refused unless all its
    addresses are public, and the connection goes to the checked address (no second lookup in between).
    Certificates are still checked against the name (httpcore passes it as the TLS server name)."""

    def __init__(self, resolve=resolve, inner: httpcore.AsyncNetworkBackend | None = None):
        self._resolve = resolve
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        host = host.decode() if isinstance(host, bytes) else host
        addresses = [host] if _literal(host) else await self._resolve(host)
        if not is_public(host.lower(), addresses) or port not in (80, 443):
            raise NotPublic(f"{host}:{port} is not a public web address")
        return await self._inner.connect_tcp(addresses[0], port, timeout=timeout, local_address=local_address,
                                             socket_options=socket_options)

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise NotPublic("no local socket")

    async def sleep(self, seconds):
        await self._inner.sleep(seconds)


class _Transport(httpx.AsyncHTTPTransport):
    """httpx's transport with the checking network layer underneath (same certificates and limits)."""

    def __init__(self, resolve, inner):
        super().__init__(trust_env=False)
        ssl_context = self._pool._ssl_context
        self._pool = httpcore.AsyncConnectionPool(ssl_context=ssl_context, network_backend=PublicOnly(resolve, inner),
                                                  max_connections=20, max_keepalive_connections=5,
                                                  keepalive_expiry=5.0)


@dataclass
class Page:
    url: str  # after redirects
    kind: str  # content type
    body: bytes  # cut at the size limit
    encoding: str | None


class Reader:
    """`transport`: tests only (no network, no connection check); `inner`: tests of the connection check."""

    def __init__(self, timeout: float = 8.0, transport: httpx.AsyncBaseTransport | None = None, resolve=resolve,
                 inner: httpcore.AsyncNetworkBackend | None = None, language: str = "fr,ja;q=0.8,en;q=0.5"):
        self._resolve = resolve
        self._timeout = timeout
        self.client = httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False,
                                        transport=transport or _Transport(resolve, inner),
                                        headers={"User-Agent": USER_AGENT, "Accept-Language": language})

    async def get(self, url: str, max_bytes: int, kinds: tuple[str, ...], params: dict | None = None, *, reject_oversize: bool = False) -> Page | None:
        """The page, or None (address refused, status other than 200, another kind of content, too many
        redirects). With reject_oversize, content exceeding max_bytes is refused instead of cut (images).
        Network errors and the time limit (for the whole page) raise httpx.HTTPError / TimeoutError."""
        async with asyncio.timeout(self._timeout):
            for _ in range(REDIRECTS + 1):
                if not await allowed(url, self._resolve):
                    return None
                async with self.client.stream("GET", url, params=params) as r:
                    if r.is_redirect:
                        url, params = urljoin(str(r.url), r.headers.get("location", "")), None
                        continue
                    kind = r.headers.get("content-type", "")
                    if r.status_code != 200 or not kind.startswith(kinds):
                        return None
                    body = bytearray()
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) > max_bytes:
                            if reject_oversize:
                                return None
                            break
                    return Page(url=str(r.url), kind=kind, body=bytes(body[:max_bytes]), encoding=r.encoding)
        return None
