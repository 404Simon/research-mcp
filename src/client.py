from __future__ import annotations

import json
import time

import httpx

import cache as disk_cache

USER_AGENT = "research-mcp/0.1 (mailto:research-mcp@example.com)"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 5
BASE_BACKOFF = 1.0
MAX_BACKOFF = 30.0
TTL_DEFAULT = 24 * 3600


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class RequestFailed(ApiError):
    """Permanently failed after exhausting retries."""


class CachedResponse:
    """Read-only stand-in for an httpx.Response served from the local cache."""

    def __init__(self, text: str, *, stale: bool = False):
        self._text = text
        self.status_code = 200
        self.headers = httpx.Headers({"content-type": "text/plain; charset=utf-8"})
        self.stale = stale

    @property
    def text(self) -> str:
        return self._text

    @property
    def content(self) -> bytes:
        return self._text.encode()

    def json(self):
        return json.loads(self._text)


_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=True,
        )
    return _client


def _sleep_backoff(attempt: int, retry_after: float | None = None) -> None:
    if retry_after is not None:
        time.sleep(min(retry_after, MAX_BACKOFF))
        return
    time.sleep(min(BASE_BACKOFF * (2**attempt), MAX_BACKOFF))


def _request(
    client: httpx.Client,
    url: str,
    params: dict | None,
    headers: dict | None,
    max_retries: int,
    api_key: str | None,
) -> httpx.Response:
    request_headers = dict(headers or {})
    if api_key:
        request_headers.setdefault("x-api-key", api_key)

    last_error: httpx.HTTPError | None = None
    for attempt in range(max_retries):
        try:
            resp = client.get(url, params=params, headers=request_headers)
        except httpx.HTTPError as e:
            last_error = e
            if attempt == max_retries - 1:
                break
            _sleep_backoff(attempt)
            continue

        if resp.status_code not in RETRY_STATUS:
            if resp.status_code >= 400:
                raise ApiError(
                    f"HTTP {resp.status_code} from {url}: {resp.text[:200]}",
                    resp.status_code,
                )
            return resp

        if attempt == max_retries - 1:
            raise RequestFailed(
                f"Rate-limited ({resp.status_code}) by {url} after {max_retries} attempts; "
                f"treating as permanently unavailable."
            )
        retry_after = None
        if ra := resp.headers.get("Retry-After"):
            try:
                retry_after = float(ra)
            except ValueError:
                pass
        _sleep_backoff(attempt, retry_after)

    raise RequestFailed(f"Request to {url} failed after {max_retries} attempts: {last_error}")


def http_get(
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    max_retries: int = MAX_RETRIES,
    api_key: str | None = None,
    cache: bool = True,
    ttl: float = TTL_DEFAULT,
) -> CachedResponse | httpx.Response:
    """GET with retry/backoff and disk caching. Serves stale cache if the API is down."""
    if cache:
        payload, _ = disk_cache.read_api(url, params, ttl)
        if payload is not None:
            return CachedResponse(payload if isinstance(payload, str) else json.dumps(payload))

    try:
        resp = _request(_get_client(), url, params, headers, max_retries, api_key)
    except ApiError:
        if cache:
            stale = disk_cache.read_stale_api(url, params)
            if stale is not None:
                payload, age = stale
                return CachedResponse(
                    payload if isinstance(payload, str) else json.dumps(payload),
                    stale=True,
                )
        raise

    if cache and _cacheable(resp):
        disk_cache.write_api(url, params, resp.text)
    return resp


def http_get_bytes(url: str, *, max_retries: int = MAX_RETRIES) -> bytes:
    """GET raw bytes without caching (used for PDF downloads)."""
    resp = _request(_get_client(), url, None, None, max_retries, None)
    return resp.content


def _cacheable(resp: httpx.Response) -> bool:
    ctype = resp.headers.get("content-type", "").lower()
    if "pdf" in ctype or "application/octet-stream" in ctype:
        return False
    return len(resp.content) <= disk_cache.MAX_CACHED_BYTES
