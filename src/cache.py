from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

CACHE_DIR = Path(
    os.environ.get("RESEARCH_MCP_CACHE_DIR", Path.home() / ".cache" / "research-mcp")
).expanduser()
API_DIR = CACHE_DIR / "api"
PDF_DIR = CACHE_DIR / "pdf"

MAX_CACHED_BYTES = 5 * 1024 * 1024


def _api_path(url: str, params: dict | None) -> Path:
    raw = "\x1f".join(["GET", url, json.dumps(params or {}, sort_keys=True)])
    key = hashlib.sha256(raw.encode()).hexdigest()
    return API_DIR / f"{key}.json"


def _custom_path(namespace: str, key: str) -> Path:
    h = hashlib.sha256(f"{namespace}:{key}".encode()).hexdigest()
    return API_DIR / f"c-{h}.json"


def read_custom(namespace: str, key: str, ttl: float) -> tuple[object, float | None] | None:
    """Read a namespaced custom cache entry. Returns (payload, age) if fresh, else None."""
    path = _custom_path(namespace, key)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    age = time.time() - data["cached_at"]
    if age <= ttl:
        return data["payload"], age
    return None


def write_custom(namespace: str, key: str, payload: object) -> None:
    API_DIR.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload)
    if len(raw.encode()) > MAX_CACHED_BYTES:
        return
    path = _custom_path(namespace, key)
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"cached_at": time.time(), "payload": payload}))
        tmp.replace(path)
    except OSError:
        pass


def read_api(url: str, params: dict | None, ttl: float) -> tuple[object, float | None]:
    """Return (payload, age) if a fresh cached entry exists, else (None, age)."""
    path = _api_path(url, params)
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None, None
    age = time.time() - data["cached_at"]
    if age <= ttl:
        return data["payload"], age
    return None, age


def read_stale_api(url: str, params: dict | None) -> tuple[object, float | None] | None:
    """Return (payload, age) from cache ignoring TTL, or None."""
    path = _api_path(url, params)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    return data["payload"], time.time() - data["cached_at"]


def write_api(url: str, params: dict | None, payload: object) -> None:
    API_DIR.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload)
    if len(raw.encode()) > MAX_CACHED_BYTES:
        return
    path = _api_path(url, params)
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"cached_at": time.time(), "payload": payload}))
        tmp.replace(path)
    except OSError:
        pass
