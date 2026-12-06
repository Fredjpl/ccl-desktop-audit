"""HTTP with an on-disk cache. Every cached response stores its retrieval date so the report can state *when*
a dataset was read, including when it is served from cache.

Fault handling (see docs/FAULT_TOLERANCE.md):
  * retries with back-off for timeouts, connection errors, HTTP 429/5xx and ArcGIS error payloads;
    other 4xx errors are not retried (the request itself is wrong);
  * an expired cache entry (older than CACHE_MAX_AGE_DAYS) is re-fetched in "auto" mode; if the source is down the
    stale copy is used and flagged `stale`, so the report can say how old the data is;
  * a circuit breaker: after BREAKER_LIMIT failed calls in a row to one host, further calls to that host fail fast
    (cache still served) instead of each waiting out its own timeouts - one dead service cannot stall a run;
  * cache files are written atomically; an unreadable cache file is treated as missing, never as data.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import logging

import requests

from .. import profile

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
log = logging.getLogger(__name__)
UA = {"User-Agent": "desktop-audit-prototype/0.5 (research use)"}

# Set by the CLI: "auto" (cache if fresh, else network, else stale cache), "refresh" (network, else cache),
# "offline" (cache only)
MODE = "auto"
CACHE_MAX_AGE_DAYS = 30
BREAKER_LIMIT = 3
RETRY_STATUS = {429, 500, 502, 503, 504}
SLEEP = time.sleep            # patched in tests

_lock = threading.Lock()
_fails: dict[str, int] = {}   # host -> consecutive failed calls
_this_run: set = set()        # cache files written by this process: fresh even in "refresh" mode


class SourceUnavailable(RuntimeError):
    pass


class _ServerAnswered(SourceUnavailable):
    """The server answered, but with an error about this request (ArcGIS error payload, HTTP 4xx). Retried (ArcGIS
    'Unable to complete operation' is often transient) but it does not count towards the circuit breaker: the
    host is up, so the other layers on it must still be queried."""


@dataclass
class Fetched:
    data: object
    retrieved: str               # ISO date the data was read from the source
    from_cache: bool
    stale: bool = False          # served from a cache entry older than CACHE_MAX_AGE_DAYS
    cache_file: str = ""         # raw response on disk (for tracing a result back to the source)
    error: str = ""              # network error when a cached copy was served instead


def reset_breaker():
    with _lock:
        _fails.clear()
        _this_run.clear()


def breaker_state() -> dict:
    with _lock:
        return dict(_fails)


def _key(url: str, params: dict) -> Path:
    raw = url + "?" + json.dumps(params, sort_keys=True)
    return CACHE_DIR / (hashlib.sha1(raw.encode()).hexdigest() + ".json")


def _read_cache(path: Path):
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
        return blob["data"], blob["retrieved"]
    except (OSError, ValueError, KeyError):
        return None          # missing or corrupt (e.g. a run killed mid-write before v0.5) -> not data


def _age_days(retrieved: str) -> float:
    try:
        d = datetime.strptime(retrieved[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return 1e9
    return (datetime.now(timezone.utc) - d).total_seconds() / 86400


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def fetch_json(url: str, params: dict, method: str = "GET", timeout: int = 60, retries: int = 2) -> Fetched:
    path = _key(url, params)
    cached = _read_cache(path)
    if cached is not None:
        stale = _age_days(cached[1]) > CACHE_MAX_AGE_DAYS
        if MODE == "offline" or (MODE == "auto" and not stale) or str(path) in _this_run:
            profile.http_call(urlparse(url).netloc, "cache", 0.0)
            return Fetched(cached[0], cached[1], True, stale, str(path))
    host = urlparse(url).netloc
    if MODE == "offline":
        profile.http_call(host, "failed", 0.0)
        raise SourceUnavailable(f"offline mode and no cache for {url}")
    t_call, slept, attempts = time.perf_counter(), 0.0, 0
    host_down = False
    with _lock:
        open_breaker = _fails.get(host, 0) >= BREAKER_LIMIT
    last = None
    if open_breaker:
        last = SourceUnavailable(f"{host} skipped: {BREAKER_LIMIT} failed calls in a row this run")
    else:
        for attempt in range(retries + 1):
            attempts = attempt + 1
            try:
                if method == "POST":
                    r = requests.post(url, data=params, headers=UA, timeout=(10, timeout))
                else:
                    r = requests.get(url, params=params, headers=UA, timeout=(10, timeout))
                if r.status_code >= 400 and r.status_code not in RETRY_STATUS:
                    last = _ServerAnswered(f"{url}: HTTP {r.status_code}")
                    host_down = False
                    break                                   # a bad request will not get better by retrying
                r.raise_for_status()
                data = r.json()
                if isinstance(data, dict) and "error" in data:
                    raise _ServerAnswered(f"{url}: {data['error']}")
                retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                try:
                    _write_atomic(path, json.dumps({"url": url, "params": params, "retrieved": retrieved,
                                                    "data": data}))
                    _this_run.add(str(path))
                except OSError as e:      # disk full / folder removed / OneDrive lock: keep the answer, lose the cache
                    path = Path("")
                    log.warning("could not cache %s: %s", url, e)
                with _lock:
                    _fails[host] = 0
                profile.http_call(host, "network", time.perf_counter() - t_call, attempts, slept, len(getattr(r, "content", b"") or b""))
                return Fetched(data, retrieved, False, False, str(path) if str(path) != "." else "")
            except Exception as e:  # noqa: BLE001 - timeouts, connection errors, bad JSON, ArcGIS errors
                last = e
                host_down = not isinstance(e, _ServerAnswered)
                if attempt < retries:
                    SLEEP(1.5 * (attempt + 1))
                    slept += 1.5 * (attempt + 1)
        with _lock:
            _fails[host] = _fails.get(host, 0) + 1 if host_down else 0
    profile.http_call(host, "breaker" if open_breaker else "failed", time.perf_counter() - t_call, attempts, slept)
    if cached is not None:      # network failed: the cached copy (possibly stale) is better than nothing
        return Fetched(cached[0], cached[1], True, _age_days(cached[1]) > CACHE_MAX_AGE_DAYS, str(path), str(last))
    raise SourceUnavailable(str(last) if isinstance(last, SourceUnavailable) else f"{url}: {last}")


def cached(url: str, params: dict):
    """(data, retrieved) from the cache when the current mode would serve it without a network call, else None."""
    path = _key(url, params)
    c = _read_cache(path)
    if c is None:
        return None
    if MODE == "offline" or (MODE == "auto" and _age_days(c[1]) <= CACHE_MAX_AGE_DAYS) or str(path) in _this_run:
        profile.http_call(urlparse(url).netloc, "cache", 0.0)
        return c
    return None


def get_json(url: str, params: dict, method: str = "GET", timeout: int = 60, retries: int = 2) -> tuple[dict, str, bool]:
    """Return (json, retrieved_iso, from_cache). See fetch_json for the full record."""
    f = fetch_json(url, params, method, timeout, retries)
    return f.data, f.retrieved, f.from_cache


def download(url: str, dest: Path, max_age_days: float = 14) -> tuple[Path, str]:
    """Download a file unless a fresh copy exists. Returns (path, retrieved_iso). A failed download keeps the
    previous copy (with its own retrieval date) rather than leaving a half-written file."""
    meta = dest.with_suffix(dest.suffix + ".meta.json")
    info = None
    if dest.exists() and meta.exists():
        try:
            info = json.loads(meta.read_text())
        except ValueError:
            info = None
    if dest.exists() and info:
        age = (time.time() - info.get("ts", 0)) / 86400
        if MODE == "offline" or (MODE == "auto" and age < max_age_days) or str(dest) in _this_run:
            profile.http_call(urlparse(url).netloc, "cache", 0.0)
            return dest, info["retrieved"]
    if dest.exists() and not info and MODE != "refresh":
        retrieved = datetime.fromtimestamp(dest.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d")
        meta.write_text(json.dumps({"retrieved": retrieved, "ts": dest.stat().st_mtime, "url": url}))
        return dest, retrieved
    if MODE == "offline":
        raise SourceUnavailable(f"offline mode and no local copy of {url}")
    t_call = time.perf_counter()
    try:
        r = requests.get(url, headers=UA, timeout=(10, 300))
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        profile.http_call(urlparse(url).netloc, "failed", time.perf_counter() - t_call, 1)
        if dest.exists() and info:
            return dest, info["retrieved"]
        raise SourceUnavailable(f"{url}: {e}") from e
    profile.http_call(urlparse(url).netloc, "network", time.perf_counter() - t_call, 1, 0.0, len(r.content))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(r.content)
    os.replace(tmp, dest)
    retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    meta.write_text(json.dumps({"retrieved": retrieved, "ts": time.time(), "url": url}))
    _this_run.add(str(dest))
    return dest, retrieved
