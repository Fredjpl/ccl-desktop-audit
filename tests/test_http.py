"""HTTP layer: retries, timeouts, cache modes, stale cache, corrupt cache, circuit breaker. The network is
simulated by replacing requests.get/post with scripted fakes."""
import json
import time

import pytest
import requests

from da.sources import http

URL = "https://gis.example.gov/arcgis/rest/services/X/FeatureServer/0/query"


class Resp:
    def __init__(self, status=200, body=None, bad_json=False):
        self.status_code, self._body, self._bad = status, body if body is not None else {"features": []}, bad_json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        if self._bad:
            raise ValueError("not JSON (HTML error page)")
        return self._body


def script(monkeypatch, *answers):
    """Each call pops the next answer: a Resp, or an exception to raise."""
    calls = []

    def fake(url, **kw):
        calls.append(url)
        a = answers[min(len(calls) - 1, len(answers) - 1)]
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(requests, "get", fake)
    monkeypatch.setattr(requests, "post", fake)
    return calls


def test_success_is_cached_and_reused(tmp_cache, monkeypatch):
    calls = script(monkeypatch, Resp(body={"features": [1]}))
    f1 = http.fetch_json(URL, {"a": 1})
    f2 = http.fetch_json(URL, {"a": 1})
    assert f1.data == f2.data == {"features": [1]} and not f1.from_cache and f2.from_cache
    assert len(calls) == 1 and (tmp_cache / f2.cache_file.split("\\")[-1].split("/")[-1]).exists()


def test_timeout_then_success_retries(tmp_cache, monkeypatch):
    calls = script(monkeypatch, requests.Timeout("read timed out"), Resp(body={"ok": 1}))
    assert http.fetch_json(URL, {}).data == {"ok": 1} and len(calls) == 2


@pytest.mark.parametrize("bad", [Resp(503), Resp(429), Resp(200, bad_json=True),
                                 Resp(200, {"error": {"code": 400, "message": "Unable to complete operation"}}),
                                 requests.ConnectionError("DNS failure")])
def test_retryable_failures_exhaust_and_raise(tmp_cache, monkeypatch, bad):
    calls = script(monkeypatch, bad)
    with pytest.raises(http.SourceUnavailable):
        http.fetch_json(URL, {}, retries=2)
    assert len(calls) == 3                      # first try + 2 retries


def test_client_error_is_not_retried(tmp_cache, monkeypatch):
    calls = script(monkeypatch, Resp(404))
    with pytest.raises(http.SourceUnavailable, match="404"):
        http.fetch_json(URL, {})
    assert len(calls) == 1


def test_failure_falls_back_to_cache_and_reports_error(tmp_cache, monkeypatch):
    script(monkeypatch, Resp(body={"v": 1}))
    http.fetch_json(URL, {"q": 1})
    http._this_run.clear()                       # a later run: the cached copy is from before it
    monkeypatch.setattr(http, "MODE", "refresh")
    script(monkeypatch, requests.Timeout("down"))
    f = http.fetch_json(URL, {"q": 1})
    assert f.data == {"v": 1} and f.from_cache and "down" in f.error


def test_stale_cache_is_refreshed_in_auto_mode(tmp_cache, monkeypatch):
    p = http._key(URL, {"q": 2})
    p.write_text(json.dumps({"retrieved": "2020-01-01", "data": {"old": 1}}))
    script(monkeypatch, Resp(body={"new": 1}))
    f = http.fetch_json(URL, {"q": 2})
    assert f.data == {"new": 1} and not f.stale


def test_stale_cache_used_and_flagged_when_source_down(tmp_cache, monkeypatch):
    p = http._key(URL, {"q": 3})
    p.write_text(json.dumps({"retrieved": "2020-01-01", "data": {"old": 1}}))
    script(monkeypatch, requests.ConnectionError("down"))
    f = http.fetch_json(URL, {"q": 3})
    assert f.data == {"old": 1} and f.stale and f.retrieved == "2020-01-01"


def test_corrupt_cache_file_is_ignored(tmp_cache, monkeypatch):
    p = http._key(URL, {"q": 4})
    p.write_text('{"retrieved": "2026-12-01", "data": {"trunc')          # a run killed mid-write
    script(monkeypatch, Resp(body={"fresh": 1}))
    assert http.fetch_json(URL, {"q": 4}).data == {"fresh": 1}


def test_offline_mode_never_touches_network(tmp_cache, monkeypatch):
    monkeypatch.setattr(http, "MODE", "offline")
    calls = script(monkeypatch, Resp())
    with pytest.raises(http.SourceUnavailable, match="offline"):
        http.fetch_json(URL, {"q": 5})
    assert calls == []


def test_circuit_breaker_fails_fast_after_repeated_failures(tmp_cache, monkeypatch):
    calls = script(monkeypatch, requests.Timeout("slow"))
    for i in range(http.BREAKER_LIMIT):
        with pytest.raises(http.SourceUnavailable):
            http.fetch_json(URL, {"i": i}, retries=0)
    n = len(calls)
    t0 = time.time()
    with pytest.raises(http.SourceUnavailable, match="skipped"):
        http.fetch_json(URL, {"i": 99})
    assert len(calls) == n and time.time() - t0 < 0.5     # no further network call
    # a different host is unaffected
    script(monkeypatch, Resp(body={"ok": 1}))
    assert http.fetch_json("https://other.example.gov/x", {}).data == {"ok": 1}


def test_breaker_still_serves_cache(tmp_cache, monkeypatch):
    p = http._key(URL, {"c": 1})
    p.write_text(json.dumps({"retrieved": "2020-01-01", "data": {"cached": 1}}))
    script(monkeypatch, requests.Timeout("slow"))
    for i in range(http.BREAKER_LIMIT):
        with pytest.raises(http.SourceUnavailable):
            http.fetch_json(URL, {"x": i}, retries=0)
    assert http.fetch_json(URL, {"c": 1}).data == {"cached": 1}


def test_success_resets_breaker(tmp_cache, monkeypatch):
    script(monkeypatch, requests.Timeout("slow"))
    for i in range(http.BREAKER_LIMIT - 1):
        with pytest.raises(http.SourceUnavailable):
            http.fetch_json(URL, {"x": i}, retries=0)
    script(monkeypatch, Resp(body={}))
    http.fetch_json(URL, {"ok": 1})
    assert http.breaker_state()["gis.example.gov"] == 0


def test_download_keeps_previous_copy_on_failure(tmp_cache, monkeypatch):
    dest = tmp_cache / "f.zip"
    dest.write_bytes(b"old")
    (tmp_cache / "f.zip.meta.json").write_text(json.dumps({"retrieved": "2026-01-01", "ts": 0, "url": "u"}))
    script(monkeypatch, requests.ConnectionError("down"))
    path, retrieved = http.download("https://x/f.zip", dest)
    assert path.read_bytes() == b"old" and retrieved == "2026-01-01"


def test_download_without_copy_raises(tmp_cache, monkeypatch):
    script(monkeypatch, requests.ConnectionError("down"))
    with pytest.raises(http.SourceUnavailable):
        http.download("https://x/g.zip", tmp_cache / "g.zip")
    assert not (tmp_cache / "g.zip").exists()


def test_profiler_counts_cache_network_retries_and_backoff(tmp_cache, monkeypatch):
    from da import profile
    script(monkeypatch, requests.Timeout("slow"), Resp(body={"ok": 1}))
    p = profile.start("T", "auto")
    try:
        http.fetch_json(URL, {"p": 1})            # timeout, back-off 1.5 s (not slept: SLEEP patched), then success
        http.fetch_json(URL, {"p": 1})            # cache hit
    finally:
        profile.stop()
    h = p.http_summary()["gis.example.gov"]
    assert (h["calls"], h["cache"], h["network"], h["retries"], h["slept"]) == (2, 1, 1, 1, 1.5)
    assert profile.stop() is None                 # profiling is off outside a run: hooks are no-ops
    http.fetch_json(URL, {"p": 1})


@pytest.mark.parametrize("answer", [Resp(200, {"error": {"code": 400, "message": "Unable to complete operation."}}),
                                    Resp(400)])
def test_query_errors_do_not_trip_the_breaker(tmp_cache, monkeypatch, answer):
    """Found on TI-OPP-36565 (2026-12-05): the county parcel server rejected one query ('Unable to complete
    operation'). v0.5 counted it as the host being down, opened the breaker, and skipped the county's municipal,
    zoning and building layers too. The server had answered; only that query failed."""
    script(monkeypatch, answer)
    for i in range(http.BREAKER_LIMIT + 2):
        with pytest.raises(http.SourceUnavailable) as e:
            http.fetch_json(URL, {"i": i}, retries=0)
        assert "skipped" not in str(e.value) and str(e.value).count(URL) == 1   # message names the URL once
    assert http.breaker_state().get("gis.example.gov", 0) == 0


def test_cache_write_failure_keeps_the_answer(tmp_cache, monkeypatch):
    script(monkeypatch, Resp(body={"ok": 1}))

    def disk_full(path, text):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(http, "_write_atomic", disk_full)
    f = http.fetch_json(URL, {"w": 1})
    assert f.data == {"ok": 1} and not f.from_cache and f.cache_file == ""


def test_refresh_mode_fetches_each_query_once_per_run(tmp_cache, monkeypatch):
    calls = script(monkeypatch, Resp(body={"ok": 1}))
    monkeypatch.setattr(http, "MODE", "refresh")
    http.fetch_json(URL, {"r": 1}); http.fetch_json(URL, {"r": 1})
    assert len(calls) == 1


def test_refresh_mode_downloads_a_bulk_file_once_per_run(tmp_cache, monkeypatch):
    """The FCC ASR file (38 MB) is read twice per site; refresh mode downloaded it twice (found by the profile)."""
    class R:
        content = b"zip"
        def raise_for_status(self): pass
    n = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: n.append(1) or R())
    monkeypatch.setattr(http, "MODE", "refresh")
    http.download("https://data.example.gov/r.zip", tmp_cache / "r.zip")
    http.download("https://data.example.gov/r.zip", tmp_cache / "r.zip")
    assert len(n) == 1
