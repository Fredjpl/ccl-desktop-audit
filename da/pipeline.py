"""Orchestrates one Desktop Audit: fetch -> analyse -> site-level conclusions. Produces a SiteContext
that the map and report writers consume."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

from shapely.geometry import Point
from shapely.ops import unary_union

from . import analysis
from .evidence import EvidenceLog
from .geo import ring, to_utm, ft, m
from .inputs import SiteRow
from .sources import arcgis, fcc_asr
from .sources.elevation import sample_ring, get_json, EPQS
from .sources.http import SourceUnavailable
from .zoning_kb import load_all, Provision

log = logging.getLogger("da")
LEVEL_LABEL = {1: "Level 1 - No zoning", 2: "Level 2 - Admin review", 3: "Level 3 - Admin review with counsel",
               4: "Level 4 - CUP / SUP / variance"}


@dataclass
class SiteContext:
    row: SiteRow
    tower_h: float
    center_utm: object
    ring_utm: object
    ring_wgs: object
    kb: dict
    ev: EvidenceLog
    run_date: str = field(default_factory=lambda: date.today().isoformat())
    warnings: list[str] = field(default_factory=list)
    parcels: list = field(default_factory=list)
    parcels_all: list = field(default_factory=list)
    county_zoning: list = field(default_factory=list)
    cb_zoning: list = field(default_factory=list)
    municipal: list = field(default_factory=list)
    buildings: list = field(default_factory=list)
    flood: list = field(default_factory=list)
    wetlands: list = field(default_factory=list)
    airports: list = field(default_factory=list)
    towers: list = field(default_factory=list)
    elev: list = field(default_factory=list)
    results: list = field(default_factory=list)
    airport_flags: list = field(default_factory=list)
    jurisdictions: list = field(default_factory=list)     # site-level zoning summary rows
    site_unresolved: list = field(default_factory=list)
    recommendation: dict = field(default_factory=dict)
    ev_input: object = None
    ev_parcels: object = None
    ev_municipal: object = None
    ev_county_zoning: object = None
    ev_cb_zoning: object = None
    ev_buildings: object = None
    ev_flood: object = None
    ev_wetlands: object = None
    ev_airports: object = None
    ev_asr: object = None
    ev_elev: object = None
    ev_assumptions: object = None
    ev_filled: dict = field(default_factory=dict)
    base_ground_ft: float | None = None   # existing-site ground AMSL (input if given, else USGS at ring centre)
    base_ground_src: str = ""
    target_amsl: float | None = None      # base ground + requested RAD (SCIP "Target AMSL")
    ev_ground: object = None
    ranking: list = field(default_factory=list)   # primary pursuit candidates (ranking.py)
    towers_gone: list = field(default_factory=list)   # dismantled/terminated/cancelled registrations within 2 mi
    towers_edge: list = field(default_factory=list)   # live registrations 2.0-2.2 mi out (boundary cases)

    def cite_prov(self, p: Provision) -> str:
        j = self.kb[p.jurisdiction]
        src = j.source
        url = src["url"] + (f"#page={p.found_page or p.page}" if src["url"].endswith(".pdf") and (p.found_page or p.page) else "")
        ev = self.ev.add("document", f"{j.name} § {p.section}", key=f"prov:{p.id}", source=url,
                         locator=f"§ {p.section}" + (f", PDF page {p.found_page or p.page}" if (p.found_page or p.page) else ""),
                         quote=p.anchor, retrieved=src.get("retrieved", ""), verified=p.verified)
        return ev.id


def _fetch(ctx: SiteContext, key: str, geom_wgs, label: str):
    layer = arcgis.LAYERS[key]
    try:
        q = arcgis.query(layer, geom_wgs)
        feats = [{"props": f["props"], "geom_utm": to_utm(f["geom"])} for f in q.features]
        ev = ctx.ev.add("dataset", layer.name, key=f"ds:{key}", source=layer.url,
                        locator=f"{label}; {len(feats)} features" + (" (served from local cache)" if q.from_cache else ""),
                        quote=q.query_desc, retrieved=q.retrieved)
        return feats, ev
    except SourceUnavailable as e:
        ctx.warnings.append(f"{layer.name} unavailable: {e}")
        ev = ctx.ev.add("dataset", layer.name + " (UNAVAILABLE)", key=f"ds:{key}", source=layer.url,
                        locator="query failed", quote=str(e)[:300], retrieved="")
        return [], ev


def run(row: SiteRow) -> SiteContext:
    center, ring_u, ring_w = ring(row.lat, row.lon, row.radius_ft)
    H = analysis.tower_height(row.rad_ft)
    ctx = SiteContext(row=row, tower_h=H, center_utm=center, ring_utm=ring_u, ring_wgs=ring_w, kb=load_all(),
                      ev=EvidenceLog())
    for j in ctx.kb.values():
        ctx.warnings.extend(j.problems)
    ctx.ev_input = ctx.ev.add("input", f"Tranche row {row.opp_id}", source=row.source_file,
                              locator=f"sheet {row.sheet}, row {row.row_number}",
                              quote=f"lat {row.lat}, lon {row.lon}, Requested RAD {row.rad_ft:g} ft, "
                                    f"Search Ring Radius {row.radius_ft:g} ft, FA {row.fa_number}")
    ctx.ev_filled = {}
    for k, f in (row.filled or {}).items():
        ctx.ev_filled[k] = ctx.ev.add("input", f"Blank tranche cell '{k}' filled from a client document",
                                      source=f["source"], locator=f.get("also", ""), quote=f.get("quote", ""))
    ctx.ev_assumptions = ctx.ev.add(
        "assumption", "Design assumptions",
        quote=(f"Tower height at ring-centre ground = RAD rounded up to 5 ft + {analysis.TOWER_ADD_FT} ft = {H:.0f} ft "
               f"(client SCIP 'Max Allowed Tower Height'); each candidate is re-tested at the height its own ground needs "
               f"to hold the target antenna AMSL (SCIP 'Proposed RAD'); lightning rod excluded; type "
               f"{analysis.tower_type(H)}; {analysis.COMPOUND_FT}x{analysis.COMPOUND_FT} ft compound centred on the tower; "
               f"guy anchors at {int(analysis.GUY_RADIUS_FRAC * 100)}% of height for guyed towers; access assumed from the "
               f"nearest public road (not tested); building footprints stand in for 'dwellings or structures'."))

    rw = lambda d_ft: ring(row.lat, row.lon, row.radius_ft + d_ft)[2]  # noqa: E731
    log.info("fetching parcels / zoning / boundaries")
    ctx.parcels_all, ctx.ev_parcels = _fetch(ctx, "parcels", rw(H + 150), f"parcels within ring + {H + 150:.0f} ft")
    ctx.parcels = [p for p in ctx.parcels_all if p["geom_utm"].intersects(ring_u)]
    ctx.municipal, ctx.ev_municipal = _fetch(ctx, "municipal", rw(row.radius_ft * 0.5), "municipal boundaries near ring")
    ctx.county_zoning, ctx.ev_county_zoning = _fetch(ctx, "county_zoning", rw(row.radius_ft * 0.3), "county zoning near ring")
    ctx.cb_zoning, ctx.ev_cb_zoning = _fetch(ctx, "cb_zoning", rw(row.radius_ft * 0.3), "Council Bluffs zoning near ring")
    log.info("fetching buildings / flood / wetlands / airports")
    ctx.buildings, ctx.ev_buildings = _fetch(ctx, "buildings", rw(H + 150), f"building footprints within ring + {H + 150:.0f} ft")
    ctx.flood, ctx.ev_flood = _fetch(ctx, "flood", rw(row.radius_ft * 0.3), "flood hazard zones near ring")
    ctx.wetlands, ctx.ev_wetlands = _fetch(ctx, "wetlands", rw(row.radius_ft * 0.3), "wetlands near ring")
    ap_area = ring(row.lat, row.lon, 20000)[2]
    ctx.airports, ctx.ev_airports = _fetch(ctx, "airports", ap_area, "airports within 20,000 ft of ring centre")

    log.info("FCC ASR towers within 2 miles")
    try:
        ctx.towers, retrieved = fcc_asr.towers_near(row.lat, row.lon, 10560, state=row.state or "IA")
        # for reconciling counts with human audits: gone registrations inside 2 mi, live ones just outside it
        near_all, _ = fcc_asr.towers_near(row.lat, row.lon, 11616, state=row.state or "IA", include_gone=True)
        ctx.towers_gone = [t for t in near_all if t["status_code"] in fcc_asr.GONE and t["dist_ft"] <= 10560]
        ctx.towers_edge = [t for t in near_all if t["status_code"] not in fcc_asr.GONE and t["dist_ft"] > 10560]
        ctx.ev_asr = ctx.ev.add("dataset", "FCC Antenna Structure Registration (weekly bulk file r_tower.zip)",
                                source=fcc_asr.URL, retrieved=retrieved,
                                locator=f"registrations in {row.state} within 2 mi of ring centre; dismantled/terminated excluded",
                                quote=f"{len(ctx.towers)} structures")
    except Exception as e:  # noqa: BLE001
        ctx.warnings.append(f"FCC ASR unavailable: {e}")
        ctx.ev_asr = ctx.ev.add("dataset", "FCC ASR (UNAVAILABLE)", source=fcc_asr.URL, quote=str(e)[:300])

    log.info("USGS elevation samples")
    ctx.elev, retrieved = sample_ring(center, ring_u, 9)
    ctx.ev_elev = ctx.ev.add("dataset", "USGS 3DEP Elevation Point Query Service", source=EPQS, retrieved=retrieved,
                             locator=f"{len(ctx.elev)} grid samples inside the ring")
    if not ctx.elev:
        ctx.warnings.append("USGS elevation service returned no samples")

    log.info("analysing %d parcels", len(ctx.parcels))
    ctx.results = analysis.analyse_parcels(ctx)
    ctx.airport_flags = analysis.airport_flags(ctx)
    _base_ground(ctx)
    _per_candidate_height(ctx)
    _site_level(ctx)
    from . import ranking
    ranking.rank(ctx)
    _candidate_count(ctx)
    return ctx


def _elev_at(pt_utm):
    from .geo import to_wgs
    w = to_wgs(pt_utm)
    try:
        d, _, _ = get_json(EPQS, {"x": round(w.x, 6), "y": round(w.y, 6), "units": "Feet", "wkid": 4326}, timeout=30)
        return float(d["value"])
    except Exception:  # noqa: BLE001
        return None


def _base_ground(ctx: SiteContext):
    """The SCIP's 'Existing Ground Elevation (AMSL)' anchors the target antenna AMSL. Use the input value when the
    tranche row (or a sourced supplement) gives it; otherwise sample USGS 3DEP at ring centre (the existing site)."""
    usgs = _elev_at(ctx.center_utm)
    ctx.center_elev = usgs
    if ctx.row.ground_ft is not None:
        ctx.base_ground_ft = ctx.row.ground_ft
        ctx.base_ground_src = "input"
        ev = ctx.ev_filled.get("ground_ft") or ctx.ev_input
        note = f"; USGS 3DEP at ring centre reads {usgs:,.0f} ft" if usgs is not None else ""
        ctx.ev_ground = ctx.ev.add("input", "Existing ground elevation (AMSL)", source=ev.source,
                                   quote=f"{ctx.base_ground_ft:,.0f} ft{note}", locator=f"see [{ev.id}]")
    elif usgs is not None:
        ctx.base_ground_ft = round(usgs)   # whole feet, as the SCIP records it
        ctx.base_ground_src = "usgs"
        ctx.ev_ground = ctx.ev.add("dataset", "Existing ground elevation (AMSL) - USGS 3DEP at ring centre",
                                   source=EPQS, quote=f"{usgs:,.1f} ft",
                                   locator="ring-centre point; tranche sheet has no ground-elevation column")
    else:
        ctx.warnings.append("No existing-site ground elevation (input blank and USGS unavailable): "
                            "per-candidate tower heights not computed")
        return
    ctx.target_amsl = ctx.base_ground_ft + ctx.row.rad_ft


def _per_candidate_height(ctx: SiteContext):
    """SCIP logic: Proposed RAD = Target AMSL - candidate ground (whole feet, rounded up to 5 ft); tower = RAD + 5.
    A parcel whose candidate needs a different height is re-tested at that height (caps, setbacks, separation and
    tower type all depend on it). The re-test can move the buildable point, so it repeats (max 3 times) until the
    height matches the ground of the final point; if it does not settle, the tallest height tried is used.

    If the parcel passed at the existing-site height but fails at the height its lower ground needs, it becomes
    Unresolved (not Do not pursue): whether RF accepts a lower antenna there is a question for the RF engineer
    (DA training: lower ground is a concern, but 'we're going to give them the option')."""
    if ctx.target_amsl is None:
        return
    order = {"Pursue": 0, "Unresolved": 1, "Do not pursue": 2}
    out = []
    for first in ctx.results:
        if first.candidate_pt is None:
            out.append(first)
            continue
        r, tried, ground = first, [], None
        for _ in range(3):
            g = _elev_at(r.candidate_pt) if r.candidate_pt is not None else None
            if g is None:
                break
            ground = round(g)
            h = analysis.candidate_rad(ctx.target_amsl, ground) + analysis.TOWER_ADD_FT
            if h == r.tower_h:
                break
            tried.append(h)
            r = analysis.analyse_one(ctx, first.feature, max(tried))
            r.letter = first.letter
        if ground is None:
            first.conditions.append("Ground elevation at the candidate point unavailable - tower height not adjusted.")
            out.append(first)
            continue
        h = r.tower_h
        if tried and h != analysis.candidate_rad(ctx.target_amsl, ground) + analysis.TOWER_ADD_FT:
            r.conditions.append(f"The buildable point shifts with tower height; the tallest height tried ({h:.0f} ft) "
                                f"is used - confirm the point and height in the SCIP.")
        if first.disposition == "Pursue" and order.get(r.disposition, 3) > 0:
            # passes at the existing-site height, fails at the height its own ground needs -> RF question
            blocker = r.reasons[-1] if r.reasons else "a rule fails at that height"
            first.unresolved.append({
                "missing": "RF tolerance for lower ground at this parcel",
                "why": f"At {first.tower_h:.0f} ft the parcel passes every test, but its ground is "
                       f"{ctx.base_ground_ft - ground:.0f} ft below the existing site, so holding the antenna AMSL "
                       f"needs {h:.0f} ft, where it fails: {blocker}",
                "next": f"Ask RF engineering whether a lower antenna is acceptable here; at {first.tower_h:.0f} ft the "
                        f"parcel would be Pursue."})
            first.disposition = "Unresolved"
            r = first
        r.candidate_elev_ft = ground
        r.tower_h = h
        r.rad_ft = h - analysis.TOWER_ADD_FT
        r.cites.append(ctx.ev_ground.id)
        diff = ground - ctx.base_ground_ft
        if diff < -analysis.ELEV_CONCERN_FT:
            r.conditions.append(f"Elevation concern: ground at the candidate point is {-diff:.0f} ft below the existing "
                                f"site (training rule: more than ~{analysis.ELEV_CONCERN_FT} ft lower may be rejected by RF); "
                                f"a {h:.0f} ft tower is needed to hold the antenna AMSL.")
        out.append(r)
    ctx.results = out


def _candidate_count(ctx: SiteContext):
    """Tinlam aims for three candidates per ring; with fewer the SCIP must explain why (training, 2022 DA session).
    Count distinct landlords (letters) among Pursue parcels."""
    rec = ctx.recommendation
    n = len({r.letter for r in ctx.results if r.disposition == "Pursue"})
    rec["n_landlords"] = n
    if rec.get("proceed") and n < 3:
        rec["summary"] += (f"; only {n} distinct landlord(s) have a Pursue parcel - below the target of three "
                           f"candidates, so the ring carries an exhaust risk if outreach fails")
    elif not rec.get("proceed"):
        rec["summary"] += "; recommend exhaust unless the Unresolved items above open a parcel"


def _site_level(ctx: SiteContext):
    ring_u = ctx.ring_utm
    total = ring_u.area
    muni = {}
    for f in ctx.municipal:
        inter = f["geom_utm"].intersection(ring_u)
        if not inter.is_empty:
            muni.setdefault(f["props"].get("City") or "?", []).append(inter)
    rows = []
    covered = unary_union([g for gs in muni.values() for g in gs]) if muni else None
    uninc = ring_u.difference(covered) if covered is not None else ring_u
    groups = []
    if uninc.area / total > 0.001:
        groups.append(("pottawattamie_county", "Pottawattamie County (unincorporated)", uninc))
    from .zoning_kb import city_index
    cities = city_index(ctx.kb)
    for city, gs in muni.items():
        key = cities.get(city.strip().lower(), f"other:{city}")
        groups.append((key, ctx.kb[key].name if key in ctx.kb else f"City of {city}", unary_union(gs)))
    for key, label, geom in groups:
        layer = ctx.county_zoning if key == "pottawattamie_county" else ctx.cb_zoning if key == "council_bluffs" else []
        fld = "zoningcode" if key == "pottawattamie_county" else "Zoning"
        dists = {}
        for z in layer:
            a = z["geom_utm"].intersection(geom).area
            if a > 0:
                code = z["props"].get(fld) or "?"
                dists[code] = dists.get(code, 0) + a
        res = [r for r in ctx.results if r.jurisdiction == key]
        lvls = [r.level for r in res if r.disposition == "Pursue" and r.level]
        all_lvls = [r.level for r in res if r.level]
        rows.append({
            "key": key, "label": label, "share": 100 * geom.area / total,
            "districts": {k: 100 * v / geom.area for k, v in sorted(dists.items(), key=lambda kv: -kv[1])},
            "n_parcels": len(res),
            "n_pursue": sum(r.disposition == "Pursue" for r in res),
            "level": min(lvls) if lvls else (min(all_lvls) if all_lvls else None),
            "district_source": ("county zoning GIS" if key == "pottawattamie_county" else
                                "Council Bluffs zoning GIS" if key == "council_bluffs" else "not published"),
        })
    ctx.jurisdictions = rows

    # site-level unresolved items
    if any(r["key"] == "council_bluffs" for r in rows):
        for nr in ctx.kb["council_bluffs"].raw.get("not_reviewed", []):
            ctx.site_unresolved.append({"missing": nr["item"], "why": nr["why"],
                                        "next": "Read the chapter on the city code site and add any limits to kb/council_bluffs.yaml."})
    for w in ctx.warnings:
        ctx.site_unresolved.append({"missing": "Data source problem", "why": w,
                                    "next": "Re-run with --refresh later or supply the data manually."})
    if not ctx.wetlands and not any("Wetlands" in w for w in ctx.warnings):
        pass
    ctx.site_unresolved.append({
        "missing": "Road access / frontage for each Pursue parcel",
        "why": "Access was assumed, not tested; a landlocked parcel or a long access road can make a parcel unworkable.",
        "next": "Check frontage on the aerial and confirm during the ring drive."})

    # recommendation
    pursue = [r for r in ctx.results if r.disposition == "Pursue"]
    unres = [r for r in ctx.results if r.disposition == "Unresolved"]
    if pursue:
        best = min(r.level for r in pursue if r.level) if any(r.level for r in pursue) else None
        ctx.recommendation = {"proceed": True, "reason": "", "level": best,
                              "summary": f"{len(pursue)} parcel(s) can hold a tower of the height their ground "
                                         f"needs ({_hrange(pursue)}) inside the ring under the stated assumptions"}
    else:
        if unres:
            reason = "Other"
            note = f"no parcel clears every test; {len(unres)} parcel(s) are unresolved"
        elif all(r.permission in ("not_listed", "exceeds_max") for r in ctx.results if r.in_ring_acres >= analysis.MIN_INRING_ACRES):
            reason, note = "Preclusive Zoning", "towers are not allowed at this height anywhere in the ring"
        else:
            reason, note = "No parcels with space available for a tower", "no parcel fits the tower after setbacks/separation"
        ctx.recommendation = {"proceed": False, "reason": reason, "level": None, "summary": note}


def _hrange(rs) -> str:
    hs = sorted({r.tower_h for r in rs})
    return f"{hs[0]:.0f} ft" if len(hs) == 1 else f"{hs[0]:.0f}-{hs[-1]:.0f} ft"
