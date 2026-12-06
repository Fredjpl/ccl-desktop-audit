"""Per-stage timing for one site run (written to output/<id>/profile.json) and a batch report
(output/profile_report.md) that says where time goes and whether each stage's time is within its expected budget.

Two clocks are kept:
  * stages: wall time of each pipeline / output stage (nested stages are shown indented);
  * HTTP calls: every call through http.fetch_json / http.download, by host, split into cache hits, network calls,
    retries (with the back-off time slept) and failures. Calls made in parallel (USGS grid samples) overlap, so
    the sum of call times can exceed the stage's wall time.
"""
from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_lock = threading.Lock()
_current: "Profiler | None" = None


class Profiler:
    def __init__(self, site: str, mode: str):
        self.site, self.mode = site, mode
        self.t0 = time.perf_counter()
        self.stages: list[dict] = []      # {"name", "depth", "seconds", "order"}
        self._depth = 0
        self.http: list[dict] = []        # {"host", "kind", "seconds", "attempts", "slept", "bytes"}
        self.counts: dict = {}

    @contextmanager
    def stage(self, name: str):
        rec = {"name": name, "depth": self._depth, "seconds": None, "order": len(self.stages)}
        self.stages.append(rec)
        self._depth += 1
        t = time.perf_counter()
        try:
            yield rec
        finally:
            rec["seconds"] = round(time.perf_counter() - t, 3)
            self._depth -= 1

    def add_sub(self, name: str, seconds: float):
        """A sub-task of the stage now open that ran in parallel with its siblings (wall time of that task)."""
        self.add_stage(name + "  [parallel]", seconds)

    def add_stage(self, name: str, seconds: float, depth: int = None):
        self.stages.append({"name": name, "depth": self._depth if depth is None else depth,
                            "seconds": round(seconds, 3), "order": len(self.stages)})

    def http_call(self, host: str, kind: str, seconds: float, attempts: int = 0, slept: float = 0.0, nbytes: int = 0):
        with _lock:
            self.http.append({"host": host, "kind": kind, "seconds": round(seconds, 3), "attempts": attempts,
                              "slept": round(slept, 2), "bytes": nbytes})

    def total(self) -> float:
        return round(time.perf_counter() - self.t0, 3)

    def http_summary(self) -> dict:
        out: dict = {}
        for c in self.http:
            h = out.setdefault(c["host"], {"calls": 0, "cache": 0, "network": 0, "failed": 0, "network_seconds": 0.0,
                                           "max_seconds": 0.0, "retries": 0, "slept": 0.0, "bytes": 0})
            h["calls"] += 1
            h[c["kind"] if c["kind"] in ("cache", "network") else "failed"] += 1
            if c["kind"] != "cache":
                h["network_seconds"] = round(h["network_seconds"] + c["seconds"], 3)
                h["max_seconds"] = max(h["max_seconds"], c["seconds"])
            h["retries"] += max(0, c["attempts"] - 1)
            h["slept"] = round(h["slept"] + c["slept"], 2)
            h["bytes"] += c["bytes"]
        return out

    def to_json(self) -> dict:
        return {"site": self.site, "mode": self.mode, "total_seconds": self.total(), "stages": self.stages,
                "http": self.http_summary(), "counts": self.counts}


# ---------------------------------------------------------------- module-level hooks (no-ops when not profiling)
def start(site: str, mode: str) -> Profiler:
    global _current
    _current = Profiler(site, mode)
    return _current


def stop() -> "Profiler | None":
    global _current
    p, _current = _current, None
    return p


@contextmanager
def stage(name: str):
    if _current is None:
        yield None
    else:
        with _current.stage(name) as r:
            yield r


def add_sub(name: str, seconds: float):
    if _current is not None:
        _current.add_sub(name, seconds)


def http_call(*a, **k):
    if _current is not None:
        _current.http_call(*a, **k)


def count(key: str, n):
    if _current is not None:
        _current.counts[key] = n


# ---------------------------------------------------------------- expected budgets and the report
# Wall-time budgets per stage, (warm = every API answer cached, cold = first run, all live). A stage over its
# budget is flagged in the report with the likely cause. Budgets come from the measured runs in docs/PERFORMANCE.md.
BUDGET = {                      # stage: (warm s, cold s, what drives it)
    "setup (KB load + quote check)": (3, 3, "reads every ordinance source and re-finds each quoted anchor"),
    "fetch all sources": (3, 45, "8 ArcGIS layers + FCC ASR + USGS grid at the same time: the slowest one decides "
                                 "(cold: the USGS batch, 14-18 s, or the 38 MB FCC file)"),
    "analyse parcels": (5, 5, "geometry per parcel; grows with parcel and building count"),
    "per-candidate height": (2, 60, "at most 3 USGS batch requests (13-18 s each when cold) + re-tests"),
    "maps": (10, 30, "9-10 maps at ~0.5 s each; cold adds basemap tile downloads"),
    "report": (5, 5, ".docx build; grows with parcel count (43986, 305 parcels: ~3 s)"),
}


def _budget_for(name: str):
    for k, v in BUDGET.items():
        if name.startswith(k):
            return v
    return None


def site_markdown(p: dict) -> list[str]:
    tot = p["total_seconds"] or 1e-9
    cold = any(h["network"] for h in p["http"].values())
    lines = [f"### {p['site']}  ({p['mode']} mode, {'network used' if cold else 'all API answers from cache'}) - "
             f"total {p['total_seconds']:.1f} s", ""]
    c = p.get("counts") or {}
    if c:
        lines += ["Size: " + ", ".join(f"{k} {v}" for k, v in c.items()), ""]
    lines += ["| Stage | Seconds | Share | Budget | Within? |", "|---|---:|---:|---:|---|"]
    for s in sorted(p["stages"], key=lambda s: s["order"]):
        b = _budget_for(s["name"]) if s["depth"] == 0 else None
        bud = (b[1] if cold else b[0]) if b else None
        ok = "" if bud is None else ("yes" if s["seconds"] <= bud else "**over**")
        name = ("&nbsp;&nbsp;&nbsp;&nbsp;" * s["depth"]) + s["name"]
        lines.append(f"| {name} | {s['seconds']:.2f} | {100 * s['seconds'] / tot:.0f}% | "
                     f"{'' if bud is None else bud} | {ok} |")
    if p["http"]:
        lines += ["", "| Host | Calls | Cache | Network | Failed | Network s (sum) | Slowest call s | Retries | "
                      "Back-off slept s | MB |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for host, h in sorted(p["http"].items(), key=lambda kv: -kv[1]["network_seconds"]):
            lines.append(f"| {host} | {h['calls']} | {h['cache']} | {h['network']} | {h['failed']} | "
                         f"{h['network_seconds']:.1f} | {h['max_seconds']:.1f} | {h['retries']} | {h['slept']:.1f} | "
                         f"{h['bytes'] / 1e6:.1f} |")
    return lines + [""]


def batch_report(profiles: list[dict], path: Path):
    lines = ["# Run-time profile", "",
             "Generated by `da.cli generate` (one block per site; rebuild for all sites with `da.cli profile`). "
             "Budgets and the reasoning behind them: docs/PERFORMANCE.md.", "",
             "| Site | Mode | Network used | Parcels | Total s | Slowest stage |", "|---|---|---|---:|---:|---|"]
    for p in profiles:
        top = max((s for s in p["stages"] if s["depth"] == 0), key=lambda s: s["seconds"], default=None)
        cold = any(h["network"] for h in p["http"].values())
        top_txt = f"{top['name']} ({top['seconds']:.1f} s)" if top else ""
        lines.append(f"| {p['site']} | {p['mode']} | {'yes' if cold else 'no'} | "
                     f"{(p.get('counts') or {}).get('parcels', '')} | {p['total_seconds']:.1f} | {top_txt} |")
    lines.append("")
    for p in profiles:
        lines += site_markdown(p)
    path.write_text("\n".join(lines), encoding="utf-8")


def load_all(out_root: Path) -> list[dict]:
    res = []
    for f in sorted(out_root.glob("*/profile.json")):
        try:
            res.append(json.loads(f.read_text(encoding="utf-8")))
        except ValueError:
            pass
    return res
