"""Traceability: everything needed to take any conclusion in a report back to its original data.

trace.json (one per site) holds, for every parcel, the disposition and each statement behind it with the evidence
records it rests on; each evidence record carries its URL / file, query or section, retrieval date and - for API
data - the raw cached response file (data/cache/<sha1>.json) that the run actually read. The run manifest records
the code version, cache mode and inputs, so a run can be repeated exactly (`--mode offline` replays the cache).
"""
from __future__ import annotations

import platform
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def code_version() -> str:
    """git commit (+ '-dirty' when the working tree has uncommitted code changes), or 'unknown'."""
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "da", "kb", "calibration"], cwd=ROOT,
                               capture_output=True, text=True, timeout=10).stdout.strip()
        return (rev + ("-dirty" if dirty else "")) if rev else "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def manifest(ctx, mode: str) -> dict:
    row = ctx.row
    return {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_version": code_version(),
        "cache_mode": mode,
        "python": platform.python_version(),
        "input": {"file": row.source_file, "sheet": row.sheet, "row": row.row_number, "opp_id": row.opp_id,
                  "lat": row.lat, "lon": row.lon, "rad_ft": row.rad_ft, "radius_ft": row.radius_ft,
                  "ground_ft": row.ground_ft,
                  "filled_from_supplements": {k: v.get("source") for k, v in (row.filled or {}).items()}},
        "overrides": {pin: {k: v for k, v in o.items() if k != "ev"}
                      for pin, o in (ctx.overrides.get("parcels") or {}).items()},
        "kb_problems": [p for j in ctx.kb.values() for p in j.problems],
    }


def build(ctx, mode: str) -> dict:
    ev = {e.id: {k: v for k, v in asdict(e).items() if v not in (None, "", [])} for e in ctx.ev.items}
    parcels = []
    for r in ctx.results:
        parcels.append({
            "letter": r.letter, "pin": r.pin, "owner": r.owner, "disposition": r.disposition,
            "jurisdiction": r.jurisdiction, "district": r.district, "district_sources": r.district_sources,
            "permission": r.permission, "level": r.level, "tower_h_ft": r.tower_h, "rad_ft": r.rad_ft,
            "candidate_ground_ft": r.candidate_elev_ft, "setback_ft": r.setback_ft, "setback_basis": r.setback_basis,
            "buildable_acres": round(r.candidate_area_sqft / 43560, 3),
            "straddle": r.straddle, "district_conflict": r.district_conflict,
            "statements": ([{"kind": "evidence", "text": x} for x in r.reasons] +
                           [{"kind": "condition", "text": x} for x in r.conditions] +
                           [{"kind": "unresolved", **u} for u in r.unresolved]),
            "evidence": list(dict.fromkeys(r.cites)),
        })
    return {
        "manifest": manifest(ctx, mode),
        "result": {"completeness": ctx.completeness, "completeness_notes": ctx.completeness_notes,
                   "recommendation": ctx.recommendation, "tower_h_ft": ctx.tower_h,
                   "base_ground_ft": ctx.base_ground_ft, "target_amsl": ctx.target_amsl,
                   "coverage": ctx.coverage, "warnings": ctx.warnings, "site_unresolved": ctx.site_unresolved},
        "sources": ctx.sources,
        "parcels": parcels,
        "evidence": ev,
    }
