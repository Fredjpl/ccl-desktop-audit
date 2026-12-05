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
    H = row.rad_ft + analysis.TOWER_ADD_FT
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
        quote=(f"Tower height = RAD + {analysis.TOWER_ADD_FT} ft = {H:.0f} ft (lightning rod excluded); type "
               f"{analysis.tower_type(H)}; {analysis.COMPOUND_FT}x{analysis.COMPOUND_FT} ft compound centred on the tower; "
               f"guy anchors at {int(analysis.GUY_RADIUS_FRAC * 100)}% of height for guyed towers; access assumed from the "
               f"nearest public road (not tested); building footprints stand in for 'dwellings or structures'."))

    rw = lambda d_ft: ring(row.lat, row.lon, row.radius_ft + d_ft)[2]  # noqa: E731
    log.info("fetching parcels / zoning / boundaries")
    ctx.parcels_all, ctx.ev_parcels = _fetch(ctx, "parcels", rw(H + 50), f"parcels within ring + {H + 50:.0f} ft")
    ctx.parcels = [p for p in ctx.parcels_all if p["geom_utm"].intersects(ring_u)]
    ctx.municipal, ctx.ev_municipal = _fetch(ctx, "municipal", rw(row.radius_ft * 0.5), "municipal boundaries near ring")
    ctx.county_zoning, ctx.ev_county_zoning = _fetch(ctx, "county_zoning", rw(row.radius_ft * 0.3), "county zoning near ring")
    ctx.cb_zoning, ctx.ev_cb_zoning = _fetch(ctx, "cb_zoning", rw(row.radius_ft * 0.3), "Council Bluffs zoning near ring")
    log.info("fetching buildings / flood / wetlands / airports")
    ctx.buildings, ctx.ev_buildings = _fetch(ctx, "buildings", rw(H + 50), f"building footprints within ring + {H + 50:.0f} ft")
    ctx.flood, ctx.ev_flood = _fetch(ctx, "flood", rw(row.radius_ft * 0.3), "flood hazard zones near ring")
    ctx.wetlands, ctx.ev_wetlands = _fetch(ctx, "wetlands", rw(row.radius_ft * 0.3), "wetlands near ring")
    ap_area = ring(row.lat, row.lon, 20000)[2]
    ctx.airports, ctx.ev_airports = _fetch(ctx, "airports", ap_area, "airports within 20,000 ft of ring centre")

    log.info("FCC ASR towers within 2 miles")
    try:
        ctx.towers, retrieved = fcc_asr.towers_near(row.lat, row.lon, 10560, state=row.state or "IA")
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
    _candidate_elevations(ctx)
    _site_level(ctx)
    return ctx


def _elev_at(pt_utm):
    from .geo import to_wgs
    w = to_wgs(pt_utm)
    try:
        d, _, _ = get_json(EPQS, {"x": round(w.x, 6), "y": round(w.y, 6), "units": "Feet", "wkid": 4326}, timeout=30)
        return float(d["value"])
    except Exception:  # noqa: BLE001
        return None


def _candidate_elevations(ctx: SiteContext):
    """Training tip: a lower ground elevation at the tower base means a taller tower for the same antenna AMSL."""
    centre = _elev_at(ctx.center_utm)
    ctx.center_elev = centre
    county = ctx.kb["pottawattamie_county"]
    for r in ctx.results:
        if r.disposition != "Pursue" or r.candidate_pt is None:
            continue
        r.candidate_elev_ft = _elev_at(r.candidate_pt)
        if centre is None or r.candidate_elev_ft is None:
            continue
        drop = centre - r.candidate_elev_ft
        if drop > 15:
            need = ctx.tower_h + drop
            msg = (f"Ground at the closest buildable point is ~{drop:.0f} ft lower than ring centre; holding antenna "
                   f"elevation would need a ~{need:.0f} ft tower")
            cap = None
            if r.jurisdiction == "pottawattamie_county":
                cap = (county.districts.get(r.district) or {}).get("by_right_max_ft")
            elif r.jurisdiction == "council_bluffs":
                cap = 200
            if cap and ctx.tower_h <= cap < need:
                msg += f", which exceeds the {cap} ft limit for this path - confirm with RF whether RAD can drop."
                r.unresolved.append({"missing": "RF tolerance for lower ground at this parcel",
                                     "why": msg, "next": "Ask RF engineering for the minimum RAD at this location."})
                r.disposition = "Unresolved"
            else:
                r.conditions.append(msg + ".")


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
                              "summary": f"{len(pursue)} parcel(s) can hold a {ctx.tower_h:.0f} ft tower inside the ring "
                                         f"under the stated assumptions"}
    else:
        if unres:
            reason = "Other"
            note = f"no parcel clears every test; {len(unres)} parcel(s) are unresolved"
        elif all(r.permission in ("not_listed", "exceeds_max") for r in ctx.results if r.in_ring_acres >= analysis.MIN_INRING_ACRES):
            reason, note = "Preclusive Zoning", "towers are not allowed at this height anywhere in the ring"
        else:
            reason, note = "No parcels with space available for a tower", "no parcel fits the tower after setbacks/separation"
        ctx.recommendation = {"proceed": False, "reason": reason, "level": None, "summary": note}
