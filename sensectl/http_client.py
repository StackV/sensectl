"""Origin-locked URL resolution and stdlib HTTP client."""

from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import posixpath
import socket
import ssl
import time
from typing import Any, IO, Mapping, Optional, Sequence, Tuple, Union
import urllib.error
from urllib.parse import quote, unquote, urlencode, urlsplit
import urllib.request

from sensectl import EXIT_NETWORK, EXIT_USAGE, SensectlError, __version__
from sensectl.config import normalize_orch_url

DEFAULT_TIMEOUT = 30.0
RESTAPI_PREFIX = "/StackV-web/restapi"
CONTEXT_ROOT = "/StackV-web"
# RFC 3986 pchar plus '/' and '%', so already-encoded paths are left as they are.
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = _PATH_SAFE + "?"

HeaderInput = Union[Mapping[str, str], Sequence[Tuple[str, str]]]
BodyInput = Union[bytes, IO[bytes]]


@dataclass(frozen=True)
class HttpResponse:
    """Result of an HTTP request, including non-2xx responses."""

    status: int
    reason: str
    headers: tuple[tuple[str, str], ...]
    body: bytes
    elapsed: float

    def get_header(self, name: str, default: Optional[str] = None) -> Optional[str]:
        target = name.lower()
        for key, value in reversed(self.headers):
            if key.lower() == target:
                return value
        return default

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never follow redirects automatically so tokens cannot cross origins."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def url_origin(url: str) -> str:
    """Return lowercased scheme://host[:port] without default ports.

    URLs without a scheme default to https, matching system.properties keycloakURL entries.
    """
    raw = url.strip()
    if not raw:
        raise SensectlError("URL must not be empty", EXIT_USAGE)
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        raise SensectlError(f"invalid URL '{url}'", EXIT_USAGE)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError as exc:
        raise SensectlError(f"invalid port in URL '{url}'", EXIT_USAGE) from exc
    if port is not None and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def resolve_api_url(
    orch_url: str,
    path: str,
    query_params: Optional[Sequence[tuple[str, str]]] = None,
) -> tuple[str, str]:
    """Resolve a relative API path against the orchestrator origin.

    Paths starting with /StackV-web/ resolve against <orch_url>; all other relative
    paths resolve against <orch_url>/StackV-web/restapi. Absolute URLs and path
    traversal segments that escape /StackV-web/ are rejected.
    """
    base_url = normalize_orch_url(orch_url)
    if not path:
        raise SensectlError("API path must not be empty", EXIT_USAGE)
    if any(ord(ch) < 0x20 for ch in path):
        raise SensectlError(f"API path contains control characters: {path!r}", EXIT_USAGE)

    if "://" in path.split("?", 1)[0] or path.startswith("//"):
        raise SensectlError(f"path must be relative to the target, not a URL: {path}", EXIT_USAGE)

    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc:
        raise SensectlError(f"path must be relative to the target, not a URL: {path}", EXIT_USAGE)
    if parsed.fragment:
        raise SensectlError(f"API path must not contain a fragment: {path}", EXIT_USAGE)

    raw_path = parsed.path
    if "\\" in raw_path or "\\" in unquote(raw_path):
        raise SensectlError(f"API path must not contain backslashes: {path}", EXIT_USAGE)

    if raw_path == CONTEXT_ROOT or raw_path.startswith(f"{CONTEXT_ROOT}/"):
        combined = raw_path
    elif raw_path.startswith("/"):
        combined = f"{RESTAPI_PREFIX}{raw_path}"
    else:
        combined = f"{RESTAPI_PREFIX}/{raw_path}"

    # Verify both raw and percent-decoded segments never escape /StackV-web/.
    _ensure_within_context_root(combined, path)
    _ensure_within_context_root(unquote(combined), path)

    trailing_slash = combined.endswith("/") and combined != CONTEXT_ROOT
    normalized_path = posixpath.normpath(combined)
    if trailing_slash and not normalized_path.endswith("/"):
        normalized_path += "/"

    if normalized_path != CONTEXT_ROOT and not normalized_path.startswith(f"{CONTEXT_ROOT}/"):
        raise SensectlError(f"path escapes {CONTEXT_ROOT}/: {path}", EXIT_USAGE)

    # Percent-encode spaces and non-ASCII so urllib can send them; existing %XX escapes pass through.
    normalized_path = quote(normalized_path, safe=_PATH_SAFE)

    query_parts: list[str] = []
    if parsed.query:
        query_parts.append(quote(parsed.query, safe=_QUERY_SAFE))
    if query_params:
        query_parts.append(urlencode(list(query_params)))

    request_target = f"{normalized_path}?{'&'.join(query_parts)}" if query_parts else normalized_path
    full_url = f"{base_url}{request_target}"

    if url_origin(full_url) != url_origin(base_url):
        raise SensectlError(f"resolved URL escaped target origin: {path}", EXIT_USAGE)

    return full_url, request_target


def _ensure_within_context_root(candidate_path: str, original_path: str) -> None:
    stack: list[str] = []
    for segment in candidate_path.split("/"):
        if segment == "" or segment == ".":
            continue
        if segment == "..":
            if len(stack) <= 1:
                raise SensectlError(f"path escapes {CONTEXT_ROOT}/: {original_path}", EXIT_USAGE)
            stack.pop()
            continue
        stack.append(segment)
    if not stack or stack[0] != "StackV-web":
        raise SensectlError(f"path escapes {CONTEXT_ROOT}/: {original_path}", EXIT_USAGE)


def build_ssl_context(insecure_tls: bool = False) -> ssl.SSLContext:
    """Build a TLS context, disabling verification only when insecure_tls is True."""
    context = ssl.create_default_context()
    if insecure_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def _prepare_body(data: Optional[BodyInput]) -> Optional[bytes]:
    if data is None:
        return None
    if isinstance(data, bytes):
        return data
    raw = data.read()
    return raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)


def _iter_headers(headers: Optional[HeaderInput]) -> list[tuple[str, str]]:
    if headers is None:
        return []
    if isinstance(headers, Mapping):
        return [(str(k), str(v)) for k, v in headers.items()]
    return [(str(k), str(v)) for k, v in headers]


def http_request(
    method: str,
    url: str,
    *,
    headers: Optional[HeaderInput] = None,
    data: Optional[BodyInput] = None,
    insecure_tls: bool = False,
    timeout: Optional[float] = DEFAULT_TIMEOUT,
) -> HttpResponse:
    """Send an HTTP request without following redirects and map transport errors to exit code 5.

    A timeout of None waits for the response however long the server takes.
    """
    upper_method = method.strip().upper()
    body_bytes = _prepare_body(data)
    header_list = _iter_headers(headers)
    has_user_agent = any(k.lower() == "user-agent" for k, _ in header_list)

    req = urllib.request.Request(url, data=body_bytes, method=upper_method)
    if not has_user_agent:
        req.add_header("User-Agent", f"sensectl/{__version__}")
    for key, value in header_list:
        req.add_unredirected_header(key, value)

    handlers: list[urllib.request.BaseHandler] = [_NoRedirectHandler()]
    if url.lower().startswith("https://"):
        handlers.append(urllib.request.HTTPSHandler(context=build_ssl_context(insecure_tls)))
    opener = urllib.request.build_opener(*handlers)

    started = time.monotonic()
    try:
        with opener.open(req, timeout=timeout) as resp:
            payload = resp.read()
            elapsed = time.monotonic() - started
            resp_headers = tuple((k, v) for k, v in resp.headers.items())
            return HttpResponse(
                status=int(resp.status),
                reason=str(getattr(resp, "reason", "")),
                headers=resp_headers,
                body=payload,
                elapsed=elapsed,
            )
    except urllib.error.HTTPError as exc:
        elapsed = time.monotonic() - started
        try:
            payload = exc.read()
        except OSError:
            payload = b""
        resp_headers = tuple((k, v) for k, v in exc.headers.items()) if exc.headers else ()
        exc.close()
        return HttpResponse(
            status=int(exc.code),
            reason=str(exc.reason or ""),
            headers=resp_headers,
            body=payload,
            elapsed=elapsed,
        )
    except (socket.timeout, TimeoutError) as exc:
        # urllib wraps failures while sending in URLError, so a bare timeout means the request was sent.
        raise SensectlError(
            f"sent {upper_method} {url} but got no response within {timeout:g}s; the server may still be "
            "acting on it, so check its state before retrying a write",
            EXIT_NETWORK,
        ) from exc
    except (http.client.HTTPException, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise SensectlError(f"could not reach {url}: {reason}", EXIT_NETWORK) from exc
