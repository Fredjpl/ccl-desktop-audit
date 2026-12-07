"""Primary pursuit ranking: which Pursue landlords to approach first.

Ranking only orders outreach; it never changes a parcel's disposition. Each factor comes from data already in the
audit and is shown in the report with its value, so a reviewer can re-weigh it by hand.

Factors follow the reasons the client's SCIP recommendations give for a top candidate (SCIP training, 2026-06-03:
"proximity to the center of the search ring ... borders the relo tower parcel ... shortest access, utilities are
closest") plus the DA training's elevation rule (no more than ~30 ft below the existing site).
"""
from __future__ import annotations

import re

from shapely.ops import unary_union

from .analysis import ELEV_CONCERN_FT
from .geo import ft

WEIGHTS = {            # sum = 1.0
    "proximity": 0.30,   # closest buildable point to ring centre, as a share of the ring radius
    "zoning": 0.20,      # Level 2 (by right) beats Level 4 (hearing)
    "elevation": 0.15,   # ground at or above the existing site; falls to 0 at 2 x the 30 ft concern line
    "room": 0.15,        # buildable area for the tower base; 1 acre or more scores full
    "access": 0.10,      # proxy: the parcel has an assessor situs address (road frontage likely)
    "clean": 0.10,       # fewer conditions (fall-zone letter, flood/wetland edge, elevation note)
}
BORDERS_RELO_BONUS = 0.05     # +5 points when the parcel borders the parcel under the existing (relo) tower
TOP_N = 3
TOWER_ON_PARCEL_FACTOR = 0.6   # whole score scaled down when a registered tower already stands on the parcel
PUBLIC = re.compile(r"\b(CITY OF|COUNTY|STATE OF|SCHOOL|DISTRICT|TOWNSHIP|UNITED STATES|DEPT|DEPARTMENT)\b|, CITY O", re.I)


def _score(ctx, r, centre_parcel_geom) -> dict:
    d_ft = ft(r.candidate_pt.distance(ctx.center_utm))
    prox = max(0.0, 1 - d_ft / ctx.row.radius_ft)
    zoning = {2: 1.0, 3: 0.6, 4: 0.4}.get(r.level, 0.3)
    if r.candidate_elev_ft is not None and ctx.base_ground_ft is not None:
        diff = r.candidate_elev_ft - ctx.base_ground_ft
        elev = 1.0 if diff >= 0 else max(0.0, 1 + diff / (2 * ELEV_CONCERN_FT))
    else:
        diff, elev = None, 0.5
    room = min(1.0, r.candidate_area_sqft / 43560)
    access = 1.0 if r.site_address else 0.4
    tower_here = _towers_on(ctx, r)
    clean = max(0.0, 1 - 0.34 * len(r.conditions))
    parts = {"proximity": prox, "zoning": zoning, "elevation": elev, "room": room, "access": access, "clean": clean}
    total = sum(WEIGHTS[k] * v for k, v in parts.items())
    # SCIP training names "borders the relo tower parcel" as a reason for a top candidate: a small bonus that breaks
    # near-ties; it does not outweigh proximity, which already credits a neighbour of the centre parcel
    borders = centre_parcel_geom is not None and r.geom.buffer(1).intersects(centre_parcel_geom) \
        and not r.geom.contains(ctx.center_utm)
    if borders:
        total += BORDERS_RELO_BONUS
    if tower_here:   # SCIP training: "We stay away from towers being already on the property"
        total *= TOWER_ON_PARCEL_FACTOR
    return {"score": round(100 * total), "parts": parts, "dist_ft": d_ft, "ground_diff_ft": diff, "borders_relo": borders,
            "towers_here": tower_here}


def _towers_on(ctx, r) -> list[str]:
    from shapely.geometry import Point
    from .geo import to_utm
    out = []
    for t in ctx.towers:
        if r.geom.contains(to_utm(Point(t["lon"], t["lat"]))):
            out.append(f"ASR {t['reg']}")
    return out


def _why(ctx, r, s) -> str:
    """Only what the table's other columns do not already show (distance, level, ground, tower, score)."""
    bits = [f"{r.candidate_area_sqft / 43560:.1f} ac buildable"]
    if s["borders_relo"]:
        bits.append(f"borders the relo-tower parcel (+{round(BORDERS_RELO_BONUS * 100)})")
    if s["towers_here"]:
        bits.append(f"tower already on parcel ({', '.join(s['towers_here'])}; score x{TOWER_ON_PARCEL_FACTOR})")
    if PUBLIC.search(r.owner):
        bits.append("public owner - lease needs a council/board vote")
    if not r.site_address:
        bits.append("no situs address - check access")
    if r.conditions:
        bits.append(f"{len(r.conditions)} condition(s)")
    return "; ".join(bits)


def rank(ctx) -> list[dict]:
    centre = [x.geom for x in ctx.results if x.geom.contains(ctx.center_utm)]
    centre_geom = unary_union(centre) if centre else None
    best: dict[str, tuple] = {}
    for r in ctx.results:
        if r.disposition != "Pursue" or r.candidate_pt is None:
            continue
        s = _score(ctx, r, centre_geom)
        if r.letter not in best or s["score"] > best[r.letter][1]["score"]:
            best[r.letter] = (r, s)
    rows = []
    for letter, (r, s) in best.items():
        n_parcels = sum(1 for x in ctx.results if x.letter == letter and x.disposition == "Pursue")
        rows.append({"letter": letter, "owner": r.owner, "pin": r.pin, "jurisdiction": r.jurisdiction,
                     "district": r.district, "level": r.level, "tower_h": r.tower_h, "score": s["score"],
                     "parts": {k: round(v, 2) for k, v in s["parts"].items()}, "dist_ft": round(s["dist_ft"]),
                     "ground_diff_ft": None if s["ground_diff_ft"] is None else round(s["ground_diff_ft"]),
                     "acres": round(r.candidate_area_sqft / 43560, 2), "n_pursue_parcels": n_parcels,
                     "why": _why(ctx, r, s)})
    rows.sort(key=lambda x: (-x["score"], x["dist_ft"]))
    for i, x in enumerate(rows, 1):
        x["rank"] = i
    ctx.ranking = rows
    return rows
