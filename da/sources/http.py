"""HTTP with an on-disk cache. Every cached response stores its retrieval timestamp so the
report can state *when* a dataset was read, including when it is served from cache."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "desktop-audit-prototype/0.1 (research use)"}

# Set by the CLI: "auto" (network, fall back to cache), "refresh" (network only), "offline" (cache only)
MODE = "auto"


class SourceUnavailable(RuntimeError):
    pass


def _key(url: str, params: dict) -> Path:
    raw = url + "?" + json.dumps(params, sort_keys=True)
    return CACHE_DIR / (hashlib.sha1(raw.encode()).hexdigest() + ".json")


def get_json(url: str, params: dict, method: str = "GET", timeout: int = 60, retries: int = 2) -> tuple[dict, str, bool]:
    """Return (json, retrieved_iso, from_cache)."""
    path = _key(url, params)
    if MODE in ("auto", "offline") and path.exists():
        blob = json.loads(path.read_text(encoding="utf-8"))
        return blob["data"], blob["retrieved"], True
    if MODE == "offline":
        raise SourceUnavailable(f"offline mode and no cache for {url}")
    last = None
    for attempt in range(retries + 1):
        try:
            if method == "POST":
                r = requests.post(url, data=params, headers=UA, timeout=timeout)
            else:
                r = requests.get(url, params=params, headers=UA, timeout=timeout)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and "error" in data:
                raise SourceUnavailable(f"{url}: {data['error']}")
            retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            path.write_text(json.dumps({"url": url, "params": params, "retrieved": retrieved, "data": data}),
                            encoding="utf-8")
            return data, retrieved, False
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
    if path.exists():
        blob = json.loads(path.read_text(encoding="utf-8"))
        return blob["data"], blob["retrieved"], True
    raise SourceUnavailable(f"{url}: {last}")


def download(url: str, dest: Path, max_age_days: float = 14) -> tuple[Path, str]:
    """Download a file unless a fresh copy exists. Returns (path, retrieved_iso)."""
    meta = dest.with_suffix(dest.suffix + ".meta.json")
    if dest.exists() and meta.exists():
        info = json.loads(meta.read_text())
        age = (time.time() - info.get("ts", 0)) / 86400
        if MODE == "offline" or (MODE == "auto" and age < max_age_days):
            return dest, info["retrieved"]
    if dest.exists() and not meta.exists() and MODE != "refresh":
        retrieved = datetime.fromtimestamp(dest.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d")
        meta.write_text(json.dumps({"retrieved": retrieved, "ts": dest.stat().st_mtime, "url": url}))
        return dest, retrieved
    if MODE == "offline":
        raise SourceUnavailable(f"offline mode and no local copy of {url}")
    r = requests.get(url, headers=UA, timeout=300)
    r.raise_for_status()
    dest.write_bytes(r.content)
    retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    meta.write_text(json.dumps({"retrieved": retrieved, "ts": time.time(), "url": url}))
    return dest, retrieved
