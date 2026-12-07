"""Orchestrates one Desktop Audit: fetch -> analyse -> site-level conclusions. Produces a SiteContext
that the map and report writers consume."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date

from shapely.geometry import Point
from shapely.ops import unary_union

from . import analysis, profile
from .evidence import EvidenceLog
from .geo import ring, to_utm, ft, m
from .inputs import SiteRow
from .sources import arcgis, fcc_asr, http
from .sources import elevation
from .sources.elevation import sample_ring, elev_at_wgs, elev_many, EPQS, BATCH
from .sources.http import SourceUnavailable
from .zoning_kb import load_all, Provision

log = logging.getLogger("da")
# What each source is for, and what the audit can still say without it (docs/FAULT_TOLERANCE.md).
#   critical  -> no recommendation without it (result INCOMPLETE)
#   degrading -> affected dispositions are capped at Unresolved / flagged (result PROVISIONAL)
SOURCE_ROLE = {
    "parcels": ("critical", "No parcel list: no parcel can be assessed and no recommendation is possible."),
    "municipal": ("critical", "City limits unknown: no parcel's governing ordinance can be fixed; every parcel is "
                              "Unresolved."),
    "county_zoning": ("degrading", "County districts taken from the parcel record only (no spatial cross-check)."),
    "cb_zoning": ("degrading", "Council Bluffs districts taken from the parcel record only (no spatial cross-check)."),
    "buildings": ("degrading", "Separation from dwellings/structures not tested: Pursue parcels become Unresolved."),
    "flood": ("degrading", "Floodplain not checked: each Pursue parcel carries a 'floodplain not checked' condition."),
    "wetlands": ("degrading", "Wetlands not checked: each Pursue parcel carries a 'wetlands not checked' condition."),
    "airports": ("degrading", "Airport screening not done: FAA notice need is listed as Unresolved."),
    "asr": ("degrading", "Existing towers unknown: tower counts and the 'tower already on parcel' check are missing."),
    "elevation": ("degrading", "Ground elevations unknown: tower heights are not adjusted per candidate."),
}
NO_RULES_FAIL = 50        # % of the ring in jurisdictions with no zoning rules at or above which no recommendation
COVERAGE_WARN = 0.80      # share of the ring covered by county parcels below which part of the ring is unanalysed
COVERAGE_FAIL = 0.30      # below this the ring is mostly outside the county data -> no recommendation
GROUND_CONFLICT_FT = 20   # input ground vs USGS difference that is reported as a data conflict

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
    ev_client_zoning: object = None                  # client zoning map (client_data/), if any
    map_sources: dict = field(default_factory=dict)   # map key -> what is drawn on it and where it comes from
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
    sources: dict = field(default_factory=dict)       # key -> {status, retrieved, error, role, effect, n}
    completeness: str = "COMPLETE"                    # COMPLETE | PROVISIONAL | INCOMPLETE
    completeness_notes: list = field(default_factory=list)
    overrides: dict = field(default_factory=dict)     # reviewer-supplied facts (inputs/overrides.yaml) for this site
    coverage: float | None = None                     # share of the ring covered by county parcel polygons
    # client-supplied data (client_data/, docs/CLIENT_DATA.md)
    answers: object = None                            # client_data.Answers read from the fill-in workbook
    client_values: dict = field(default_factory=dict) # site value key -> {"value", "source", "where", "replaced"}
    client_layers: dict = field(default_factory=dict) # kind -> client_data.ClientLayer
    client_problems: list = field(default_factory=list)
    client_zoning: list = field(default_factory=list) # district polygons from a client zoning map
    compound_ft: float = 100.0
    fixed_tower: bool = False                         # the client fixed the tower height (no per-candidate change)
    place: dict = field(default_factory=dict)         # Census: county, city, places
    county_key: str = "pottawattamie_county"          # jurisdiction of land outside every city
    needs: list = field(default_factory=list)         # what the client should supply next (client_data.needs)
    ev_answers: object = None

    def cite_prov(self, p: Provision) -> str:
        j = self.kb[p.jurisdiction]
        src = j.source
        url = src["url"] + (f"#page={p.found_page or p.page}" if src["url"].endswith(".pdf") and (p.found_page or p.page) else "")
        ev = self.ev.add("document", f"{j.name} § {p.section}", key=f"prov:{p.id}", source=url,
                         locator=f"§ {p.section}" + (f", PDF page {p.found_page or p.page}" if (p.found_page or p.page) else ""),
                         quote=p.anchor, retrieved=src.get("retrieved", ""), verified=p.verified)
        return ev.id


def _source(ctx, key, status, retrieved="", error="", n=None, cache_files=()):
    role, effect = SOURCE_ROLE.get(key, ("degrading", ""))
    ctx.sources[key] = {"status": status, "retrieved": retrieved, "error": error, "role": role,
                        "effect": effect if status == "failed" else "", "n": n, "cache_files": list(cache_files)}


def _fetch(ctx: SiteContext, key: str, geom_wgs, label: str, done=None):
    """Register one layer's answer as evidence and source status. `done` is the (result | exception) of a query
    already run in parallel by run(); without it the layer is queried here."""
    layer = arcgis.LAYERS[key]
    try:
        if done is None:
            q = arcgis.query(layer, geom_wgs)
        elif isinstance(done, BaseException):
            raise done
        else:
            q = done
        feats = [{"props": f["props"], "geom_utm": to_utm(f["geom"])} for f in q.features]
        status = "stale cache" if q.stale else "cache" if q.from_cache else "live"
        note = (" (served from local cache" + (f" after a network error: {q.network_error[:120]}" if q.network_error
                                                else "") + ")") if q.from_cache else ""
        ev = ctx.ev.add("dataset", layer.name, key=f"ds:{key}", source=layer.url,
                        locator=f"{label}; {len(feats)} features{note}", quote=q.query_desc, retrieved=q.retrieved)
        ev.raw = list(q.cache_files)
        _source(ctx, key, status, q.retrieved, q.network_error, len(feats), q.cache_files)
        if q.stale:
            ctx.warnings.append(f"{layer.name}: the source could not be reached and the cached copy from "
                                f"{q.retrieved} (older than {http.CACHE_MAX_AGE_DAYS} days) was used")
        if q.truncated:
            ctx.warnings.append(f"{layer.name}: more features exist than the query limit - the list is incomplete")
        return feats, ev
    except Exception as e:  # noqa: BLE001 - any failure of one source must not stop the audit
        ctx.warnings.append(f"{layer.name} unavailable: {e}")
        ev = ctx.ev.add("dataset", layer.name + " (UNAVAILABLE)", key=f"ds:{key}", source=layer.url,
                        locator="query failed", quote=str(e)[:300], retrieved="")
        _source(ctx, key, "failed", error=str(e)[:300])
        return [], ev


def _place_lookup(row, area_wgs) -> dict:
    """County and incorporated places from the US Census (nationwide). Informational: a failure only means the
    report cannot name the county; the Pottawattamie defaults then apply as before."""
    out = {}
    try:
        q = arcgis.query(arcgis.CENSUS["county"], Point(row.lon, row.lat).buffer(1e-5))
        if q.features:
            out["county"] = q.features[0]["props"].get("NAME")
            out["retrieved"] = q.retrieved
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:200]
    try:
        q = arcgis.query(arcgis.CENSUS["places"], area_wgs)
        out["places"] = q.features
        c = Point(row.lon, row.lat)
        out["city"] = next((f["props"].get("BASENAME") for f in q.features if f["geom"].contains(c)), None)
    except Exception as e:  # noqa: BLE001
        out.setdefault("error", str(e)[:200])
    return out


def _county_norm(s):
    return re.sub(r"[^a-z]", "", re.sub(r"\s+county$", "", (s or "").strip(), flags=re.I).lower())


def _apply_place_and_client_layers(ctx: SiteContext, area_parcels, area_city):
    """Client files replace the public layer of the same kind; outside Pottawattamie County the Census places stand
    in for city limits (unless the client gave city limits) and the county's own rules come from the client."""
    from . import client_data as cd
    county = ctx.place.get("county")
    outside = bool(county) and _county_norm(county) != "pottawattamie"
    if outside:
        key = next((k for k, j in ctx.kb.items() if _county_norm(j.raw.get("county_name")) == _county_norm(county)), None)
        ctx.county_key = key or f"other_county:{county}"
    opp = ctx.row.opp_id
    spec = [("parcels", "parcels_all", "ev_parcels", "parcels", area_parcels, "parcel boundaries"),
            ("city_limits", "municipal", "ev_municipal", "municipal", area_city, "city limits"),
            ("buildings", "buildings", "ev_buildings", "buildings", area_parcels, "building footprints"),
            ("zoning_map", "client_zoning", "ev_client_zoning", None, area_city, "zoning districts")]
    for kind, attr, ev_attr, skey, area, label in spec:
        lay = cd.load_layer(opp, kind, area)
        ctx.client_layers[kind] = lay
        ctx.client_problems += [f"{p_['path']}: {p_['error']}" for p_ in lay.problems]
        if not lay.files:
            continue
        feats = [{"props": f["props"], "geom_utm": to_utm(f["geom"])} for f in lay.features]
        setattr(ctx, attr, feats)
        desc = "; ".join(f"{f['path']} ({f['format']}, {f['crs']}, {f['n']} of {f['n_file']} features near the ring"
                         + (f", fields {', '.join(f'{k}={v}' for k, v in f['fields'].items() if v)}" if f["fields"] else "")
                         + (f"; {f['note']}" if f["note"] else "") + f"; sha256 {f['sha']})" for f in lay.files)
        ev = ctx.ev.add("input", f"Client-supplied {label} (replaces the public layer)",
                        source=", ".join(f["path"] for f in lay.files), locator=desc,
                        quote=f"{len(feats)} features used", retrieved=date.today().isoformat())
        if ev_attr:
            setattr(ctx, ev_attr, ev)
        if skey:
            _source(ctx, skey, "client file", date.today().isoformat(), n=len(feats))
    if outside and not ctx.client_layers["city_limits"].files and ctx.place.get("places") is not None:
        ctx.municipal = [{"props": {"City": f["props"].get("BASENAME")}, "geom_utm": to_utm(f["geom"])}
                         for f in ctx.place["places"]]
        ctx.ev_municipal = ctx.ev.add("dataset", "US Census TIGERweb incorporated places (city limits outside "
                                      "Pottawattamie County)", source=arcgis.CENSUS["places"].url,
                                      retrieved=ctx.place.get("retrieved", ""),
                                      locator=f"{len(ctx.municipal)} places near the ring",
                                      quote=", ".join(sorted({m_["props"]["City"] for m_ in ctx.municipal})) or "none")
        _source(ctx, "municipal", "Census fallback", ctx.place.get("retrieved", ""), n=len(ctx.municipal))
    if outside and not ctx.client_layers["buildings"].files and "buildings" in ctx.sources:
        # the public footprint layer is Pottawattamie County's: zero buildings there means 'no data', not 'no buildings'
        ctx.buildings = []
        ctx.sources["buildings"].update(status="not covered", effect=SOURCE_ROLE["buildings"][1],
                                        error=f"the public layer covers Pottawattamie County only; the ring is in {county}")
    if outside:
        ctx.warnings.append(f"The ring is in {county} (US Census). This tool's built-in GIS covers Pottawattamie "
                            f"County only; parcels, zoning and buildings there must be supplied in client_data/.")


def _parallel(jobs: dict) -> dict:
    """Run {name: (fn, args)} in threads. Returns {name: (result or the exception it raised, seconds)}; one job's
    failure never cancels another."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    def timed(fn, args):
        t = time.perf_counter()
        try:
            r = fn(*args)
        except Exception as e:  # noqa: BLE001 - handled by the caller per source
            r = e
        return r, time.perf_counter() - t
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        futs = {k: ex.submit(timed, fn, args) for k, (fn, args) in jobs.items()}
        return {k: f.result() for k, f in futs.items()}


def run(row: SiteRow, overrides: dict | None = None) -> SiteContext:
    import dataclasses
    from . import client_data as cd
    with profile.stage("setup (KB load + quote check)"):
        kb = load_all()
        client_kb, rule_problems = cd.load_rules()
        kb.update(client_kb)
        answers = cd.read_answers(row.opp_id)
    # client site values replace the sheet / defaults before anything is computed from them
    client_values = {}
    for k in ("radius_ft", "rad_ft", "ground_ft"):
        if k in answers.site:
            a = answers.site[k]
            client_values[k] = {**a, "replaced": getattr(row, k)}
            row = dataclasses.replace(row, **{k: a["value"]})
    center, ring_u, ring_w = ring(row.lat, row.lon, row.radius_ft)
    H = analysis.tower_height(row.rad_ft)
    if "tower_h_ft" in answers.site:
        client_values["tower_h_ft"] = {**answers.site["tower_h_ft"], "replaced": H}
        H = float(answers.site["tower_h_ft"]["value"])
    elevation.reset()
    ctx = SiteContext(row=row, tower_h=H, center_utm=center, ring_utm=ring_u, ring_wgs=ring_w, kb=kb,
                      ev=EvidenceLog(), overrides=overrides or {})
    ctx.answers, ctx.client_values = answers, client_values
    ctx.client_problems = list(answers.problems) + list(rule_problems)
    ctx.fixed_tower = "tower_h_ft" in client_values
    ctx.compound_ft = analysis.COMPOUND_FT
    if "compound_ft" in answers.site:
        client_values["compound_ft"] = {**answers.site["compound_ft"], "replaced": analysis.COMPOUND_FT}
        ctx.compound_ft = float(answers.site["compound_ft"]["value"])
    for k in ("flood_policy", "oak_radio"):
        if k in answers.site:
            client_values[k] = {**answers.site[k], "replaced": "Unresolved (not decided)"}
    if (row.state or "IA").strip().upper() not in ("IA", "IOWA"):
        ctx.warnings.append(f"State is '{row.state}': the knowledge base covers Iowa (Pottawattamie County) only")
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
    for pin, o in (ctx.overrides.get("parcels") or {}).items():
        o["ev"] = ctx.ev.add("input", f"Reviewer-supplied fact for parcel {pin}", source=o.get("source", "?"),
                             locator="inputs/overrides.yaml", quote=", ".join(f"{k}: {v}" for k, v in o.items()
                                                                              if k in ("district", "note")))
    from .trace import code_version
    ctx.ev.add("derived", "Run record", source="this tool",
               locator=f"code version {code_version()}; cache mode {http.MODE}",
               quote="Data-source requests and raw responses for this run are in data/cache (see trace.json); "
                     "re-running with --mode offline replays them exactly.")
    ctx.ev_assumptions = ctx.ev.add(
        "assumption", "Design assumptions",
        quote=(f"Tower height at ring-centre ground = RAD rounded up to 5 ft + {analysis.TOWER_ADD_FT} ft = {H:.0f} ft "
               f"(client SCIP 'Max Allowed Tower Height'); each candidate is re-tested at the height its own ground needs "
               f"to hold the target antenna AMSL (SCIP 'Proposed RAD'); lightning rod excluded; type "
               f"{analysis.tower_type(H)}; {ctx.compound_ft:.0f}x{ctx.compound_ft:.0f} ft compound centred on the tower; "
               f"guy anchors at {int(analysis.GUY_RADIUS_FRAC * 100)}% of height for guyed towers; access assumed from the "
               f"nearest public road (not tested); building footprints stand in for 'dwellings or structures'."))
    for k, v in client_values.items():
        v["ev"] = ctx.ev.add("input", f"Client-supplied value: {k.replace('_', ' ')}", source=v["source"],
                             locator=v["where"], quote=f"{v['value']} (replaces {v['replaced']})")
    # client answers per parcel (fill-in workbook) - a district answer works like a reviewer override and wins over it
    if answers.parcels or answers.field_visit:
        n_q = sum(len(v) for v in answers.parcels.values())
        ctx.ev_answers = ctx.ev.add("input", "Client answers (fill-in workbook)", source=answers.path,
                                    locator=f"{n_q} parcel answer(s), {len(answers.field_visit)} field-visit entr(ies)",
                                    quote="Each answer names its own source in the workbook; see the parcel notes.")
        for pin, kinds in answers.parcels.items():
            if "district" in kinds:
                d = kinds["district"]
                ctx.overrides.setdefault("parcels", {})[pin] = {"district": d["value"], "source": d["source"],
                                                               "ev": ctx.ev_answers}

    rw = lambda d_ft: ring(row.lat, row.lon, row.radius_ft + d_ft)[2]  # noqa: E731
    layers = [   # key, query area, evidence label - registration order is fixed so evidence ids are stable
        ("parcels", rw(H + 150), f"parcels within ring + {H + 150:.0f} ft"),
        ("municipal", rw(row.radius_ft * 0.5), "municipal boundaries near ring"),
        ("county_zoning", rw(row.radius_ft * 0.3), "county zoning near ring"),
        ("cb_zoning", rw(row.radius_ft * 0.3), "Council Bluffs zoning near ring"),
        ("buildings", rw(H + 150), f"building footprints within ring + {H + 150:.0f} ft"),
        ("flood", rw(row.radius_ft * 0.3), "flood hazard zones near ring"),
        ("wetlands", rw(row.radius_ft * 0.3), "wetlands near ring"),
        ("airports", ring(row.lat, row.lon, 20000)[2], "airports within 20,000 ft of ring centre"),
    ]
    state = row.state or "IA"

    def asr():
        towers, retrieved = fcc_asr.towers_near(row.lat, row.lon, 10560, state=state)
        # for reconciling counts with human audits: gone registrations inside 2 mi, live ones just outside it
        near_all, _ = fcc_asr.towers_near(row.lat, row.lon, 11616, state=state, include_gone=True)
        return towers, retrieved, near_all

    # The ten sources are independent and network-bound, so they are queried at the same time: a cold run waits for
    # the slowest source instead of the sum of all of them. Each answer (or its exception) is collected here, and
    # evidence / status / warnings are registered afterwards in the fixed order above.
    log.info("fetching 8 GIS layers, FCC ASR and USGS ground samples in parallel")
    with profile.stage("fetch all sources (parallel)") as st:
        jobs = {f"fetch {k}": (arcgis.query, (arcgis.LAYERS[k], g)) for k, g, _ in layers}
        jobs["fcc_asr (bulk file + scan)"] = (asr, ())
        jobs["elevation grid (USGS)"] = (sample_ring, (center, ring_u, 9))
        jobs["census county / city"] = (_place_lookup, (row, rw(row.radius_ft * 0.5)))
        done = _parallel(jobs)
        for name, (_, secs) in done.items():
            profile.add_sub(name, secs)
    for k, g, label in layers:
        feats, ev = _fetch(ctx, k, g, label, done=done[f"fetch {k}"][0])
        setattr(ctx, {"parcels": "parcels_all"}.get(k, k), feats)
        setattr(ctx, "ev_" + k, ev)
    res = done["census county / city"][0]
    ctx.place = {} if isinstance(res, BaseException) else res
    _apply_place_and_client_layers(ctx, rw(H + 150), rw(row.radius_ft * 0.5))
    ctx.parcels = [p for p in ctx.parcels_all if p["geom_utm"].intersects(ring_u)]

    res = done["fcc_asr (bulk file + scan)"][0]
    if not isinstance(res, BaseException):
        ctx.towers, retrieved, near_all = res
        ctx.towers_gone = [t for t in near_all if t["status_code"] in fcc_asr.GONE and t["dist_ft"] <= 10560]
        ctx.towers_edge = [t for t in near_all if t["status_code"] not in fcc_asr.GONE and t["dist_ft"] > 10560]
        ctx.ev_asr = ctx.ev.add("dataset", "FCC Antenna Structure Registration (weekly bulk file r_tower.zip)",
                                source=fcc_asr.URL, retrieved=retrieved,
                                locator=f"registrations in {row.state} within 2 mi of ring centre; dismantled/terminated excluded",
                                quote=f"{len(ctx.towers)} structures")
        _source(ctx, "asr", "live", retrieved, n=len(ctx.towers))
    else:
        e = res
        ctx.warnings.append(f"FCC ASR unavailable: {e}")
        ctx.ev_asr = ctx.ev.add("dataset", "FCC ASR (UNAVAILABLE)", source=fcc_asr.URL, quote=str(e)[:300])
        _source(ctx, "asr", "failed", error=str(e)[:300])

    res = done["elevation grid (USGS)"][0]
    ctx.elev, retrieved, asked = ([], "", 0) if isinstance(res, BaseException) else res
    ctx.ev_elev = ctx.ev.add("dataset", "USGS 3DEP 1 m elevation (Point Query Service / 3DEP ImageServer getSamples)",
                             source=f"{EPQS} ; {BATCH}", retrieved=retrieved,
                             locator=f"{len(ctx.elev)} of {asked} grid samples inside the ring returned a value")
    if not ctx.elev:
        ctx.warnings.append("USGS elevation service returned no samples")
        _source(ctx, "elevation", "failed", error="no sample returned a value")
    else:
        _source(ctx, "elevation", "live", retrieved, n=len(ctx.elev))
        if len(ctx.elev) < 0.5 * asked:
            ctx.warnings.append(f"USGS elevation: only {len(ctx.elev)} of {asked} samples returned a value")
    with profile.stage("coverage check"):
        _coverage(ctx)

    log.info("analysing %d parcels", len(ctx.parcels))
    profile.count("parcels", len(ctx.parcels))
    profile.count("buildings", len(ctx.buildings))
    with profile.stage("analyse parcels"):
        ctx.results = analysis.analyse_parcels(ctx)
        ctx.airport_flags = analysis.airport_flags(ctx)
    pins = {r.pin for r in ctx.results}
    for pin in (ctx.overrides.get("parcels") or {}):
        if pin not in pins:
            ctx.warnings.append(f"Override for parcel {pin} not used: no parcel with that PIN intersects the ring")
    with profile.stage("base ground (USGS at centre)"):
        _base_ground(ctx)
    with profile.stage("per-candidate height (USGS per candidate + re-test)"):
        _per_candidate_height(ctx)
    profile.count("pursue", sum(r.disposition == "Pursue" for r in ctx.results))
    with profile.stage("degrade + site level + ranking"):
        _check_city_limits(ctx)
        _check_buildings(ctx)
        _degrade(ctx)
        _site_level(ctx)
        from . import ranking
        ranking.rank(ctx)
        _candidate_count(ctx)
    from . import client_data
    ctx.needs = client_data.needs(ctx)
    return ctx


def _elev_at(pt_utm):
    """Ground (ft AMSL) at a UTM point, or None when USGS has no value (no-data sentinel, outage)."""
    from .geo import to_wgs
    w = to_wgs(pt_utm)
    return elev_at_wgs(w.x, w.y)[0]


ROW_GAP_M = 60     # gaps between parcels narrower than 2 x this (~400 ft: streets, highways, rail) are not "missing"


def _coverage(ctx: SiteContext):
    """Share of the ring covered by county parcel data. Rights-of-way are not parcels: in downtown Council Bluffs
    streets and rail are ~40% of a ring (TI-OPP-90001 dry run: 62% raw), so narrow gaps between parcels are closed
    first (dilate then erode by ROW_GAP_M). A large gap still counts: part of the ring outside the county's data -
    another county, another state (Council Bluffs faces Omaha across the Missouri River), or a river. That part is
    not analysed, and the report says so."""
    if ctx.sources.get("parcels", {}).get("status") == "failed":
        return
    if not ctx.parcels:
        ctx.coverage = 0.0
    else:
        land = unary_union([p["geom_utm"].buffer(0) for p in ctx.parcels]).buffer(ROW_GAP_M).buffer(-ROW_GAP_M)
        ctx.coverage = min(1.0, land.intersection(ctx.ring_utm).area / ctx.ring_utm.area)
    if ctx.coverage < COVERAGE_WARN:
        ctx.site_unresolved.append({
            "missing": "Parcels for part of the ring",
            "why": f"County parcel data covers only {100 * ctx.coverage:.0f}% of the ring. The rest may be outside "
                   f"Pottawattamie County or Iowa, or water; it was not analysed, so candidates there are unknown.",
            "next": "Check the ring on the aerial; for land outside the county, obtain that county's parcel data "
                    "and zoning ordinance."})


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
        if usgs is not None and abs(usgs - ctx.row.ground_ft) > GROUND_CONFLICT_FT:
            ctx.warnings.append(f"Data conflict: input ground elevation {ctx.row.ground_ft:,.0f} ft vs USGS "
                                f"{usgs:,.0f} ft at ring centre ({abs(usgs - ctx.row.ground_ft):.0f} ft apart). The "
                                f"input (client value) is used; check the existing-site coordinates and ground.")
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
    if ctx.fixed_tower:      # the client fixed the tower height: every parcel was tested at it
        for r in ctx.results:
            if r.candidate_pt is not None:
                r.conditions.append(f"Tower height fixed at {ctx.tower_h:.0f} ft by the client "
                                    f"({ctx.client_values['tower_h_ft']['source']}); not adjusted for this parcel's ground.")
        return
    order = {"Pursue": 0, "Unresolved": 1, "Do not pursue": 2}
    # USGS takes 1-30 s per point when asked one at a time. All parcels advance round by round: each round's
    # candidate points (the first round, then only the points that moved after a height change) go out as one
    # batch request, so a site costs at most 3 elevation requests here instead of one call per point.
    from .geo import to_wgs
    st = [{"first": f, "r": f, "tried": [], "ground": None, "done": f.candidate_pt is None} for f in ctx.results]
    for _ in range(3):
        active = [x for x in st if not x["done"]]
        if not active:
            break
        pts = [to_wgs(x["r"].candidate_pt) for x in active if x["r"].candidate_pt is not None]
        elev_many([(p.x, p.y) for p in pts], point_fn=lambda x, y: elev_at_wgs(x, y))
        for x in active:
            r = x["r"]
            g = _elev_at(r.candidate_pt) if r.candidate_pt is not None else None
            if g is None:
                x["done"] = True
                continue
            x["ground"] = round(g)
            h = analysis.candidate_rad(ctx.target_amsl, x["ground"]) + analysis.TOWER_ADD_FT
            if h == r.tower_h:
                x["done"] = True
                continue
            x["tried"].append(h)
            x["r"] = analysis.analyse_one(ctx, x["first"].feature, max(x["tried"]))
            x["r"].letter = x["first"].letter
    out = []
    for x in st:
        first, r, tried, ground = x["first"], x["r"], x["tried"], x["ground"]
        if first.candidate_pt is None:
            out.append(first)
            continue
        if ground is None:
            first.conditions.append("Ground elevation at the candidate point unavailable - tower height not adjusted.")
            out.append(first)
            continue
        h = r.tower_h
        if tried and h != analysis.candidate_rad(ctx.target_amsl, ground) + analysis.TOWER_ADD_FT:
            r.conditions.append(f"The buildable point shifts with tower height; the tallest height tried ({h:.0f} ft) "
                                f"is used - confirm the point and height in the SCIP.")
        rf = analysis._answer(ctx, first.pin, "rf_lower")
        if first.disposition == "Pursue" and order.get(r.disposition, 3) > 0 and rf:
            blocker = r.reasons[-1] if r.reasons else "a rule fails at that height"
            if rf["value"] == "Yes":       # RF accepts the lower antenna: keep the existing-site height
                first.conditions.append(f"RF accepts a lower antenna here (client answer: {rf['source']}); tower "
                                        f"kept at {first.tower_h:.0f} ft instead of {r.tower_h:.0f} ft.")
                r = first
                h = r.tower_h
            else:
                r.reasons.append(f"RF needs the antenna AMSL held (client answer: {rf['source']}); at {h:.0f} ft: "
                                 f"{blocker}")
                r.disposition = "Do not pursue"
        elif first.disposition == "Pursue" and order.get(r.disposition, 3) > 0:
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


CENSUS_CITY_MIN = 0.10     # share of the ring a Census place must cover before its absence from the county layer counts


def _check_city_limits(ctx: SiteContext):
    """An empty or partial answer from the county city-limit layer is not proof that the ring is unincorporated.
    The US Census places (fetched for every ring) are an independent record: a city that covers at least 10% of
    the ring in the Census but does not appear in the county layer at all means the county answer is incomplete.
    The layer is then 'suspect' and treated as unavailable (every parcel Unresolved), instead of county rules being
    applied to city land."""
    src = ctx.sources.get("municipal")
    places = ctx.place.get("places")
    if not src or src["status"] not in ("live", "cache", "stale cache") or not places:
        return
    have = {str(m_["props"].get("City") or "").strip().lower() for m_ in ctx.municipal
            if m_["geom_utm"].intersects(ctx.ring_utm)}
    ring_a = ctx.ring_utm.area
    missing = []
    for f in places:
        name = str(f["props"].get("BASENAME") or "").strip()
        share = to_utm(f["geom"]).intersection(ctx.ring_utm).area / ring_a if ring_a else 0
        if name and share >= CENSUS_CITY_MIN and name.lower() not in have:
            missing.append(f"{name} ({100 * share:.0f}% of the ring)")
    if missing:
        src.update(status="suspect", effect=SOURCE_ROLE["municipal"][1],
                   error=f"the US Census places {', '.join(missing)} in the ring, but the county city-limit layer "
                         f"does not - the layer is treated as unavailable")
        ctx.warnings.append(f"City limits: the US Census places {', '.join(missing)} in the ring, but the county layer "
                            f"does not show it; city or county rules cannot be assigned with confidence.")


def _check_buildings(ctx: SiteContext):
    """A building layer that answers is not proof that no building is there. The county assessor records a dwelling
    value per parcel; a parcel with a dwelling value but no footprint on it is a house the footprint layer misses
    (new construction, or a layer problem). Two consequences:
      * the layer returned no buildings at all although the ring area has dwellings -> the layer is 'suspect' and
        treated like a failed source (every Pursue becomes Unresolved);
      * a Pursue parcel whose tower spot is within tower height of such a parcel -> Unresolved: the separation
        from that dwelling is not proven."""
    src = ctx.sources.get("buildings")
    if not src or src["status"] in ("failed", "not covered", "suspect"):
        return
    fp = [b["geom_utm"] for b in ctx.buildings]
    ghosts = [p for p in ctx.parcels if float(p["props"].get("DWELLVALUE") or 0) > 0
              and not any(b.intersects(p["geom_utm"]) for b in fp)]
    if not ghosts:
        return
    if not fp:
        src.update(status="suspect", effect=SOURCE_ROLE["buildings"][1],
                   error=f"no building footprints returned, but the assessor records a dwelling on {len(ghosts)} "
                         f"parcel(s) in the area - the layer is treated as unavailable")
        ctx.warnings.append(f"Building footprints: the layer returned none, but {len(ghosts)} parcel(s) nearby have an "
                            f"assessed dwelling; separation was not counted as passed.")
        return
    for r in ctx.results:
        if r.disposition != "Pursue" or r.candidate_pt is None:
            continue
        near = [p for p in ghosts if p["geom_utm"].distance(r.candidate_pt) < m(r.tower_h)]
        ans = ((ctx.answers.parcels if ctx.answers else {}).get(r.pin) or {}).get("dwelling_sep")
        if near and ans and ans["value"] == "Yes":
            r.conditions.append(f"An assessed dwelling the footprint layer does not show is near the tower spot; it is "
                                f"at least {r.tower_h:.0f} ft away (client answer: {ans['source']}).")
        elif near and ans:
            r.disposition = "Do not pursue"
            r.reasons.append(f"A dwelling the footprint layer does not show is within {r.tower_h:.0f} ft of the tower "
                             f"spot (client answer: {ans['source']}).")
        elif near:
            pins = ", ".join(str(p["props"].get("PIN")) for p in near[:3])
            r.unresolved.append({
                "missing": "Separation from a dwelling the footprint layer does not show",
                "why": f"The assessor records a dwelling on parcel(s) {pins} within {r.tower_h:.0f} ft (tower height) "
                       f"of the tower spot, but the building footprint layer has no building there, so the separation "
                       f"test could not see it.",
                "next": "Find the house on the aerial (or on the ring drive) and measure its distance to the tower spot."})
            r.disposition = "Unresolved"


def _degrade(ctx: SiteContext):
    """Cap each conclusion at what the available data supports. A test that could not run is never counted as
    passed: the parcel becomes Unresolved (with the missing source named) instead of Pursue."""
    failed = {k for k, v in ctx.sources.items() if v["status"] in ("failed", "not covered", "suspect")}

    def cap(r, missing, why, nxt):
        r.unresolved.append({"missing": missing, "why": why, "next": nxt})
        if r.disposition == "Pursue":
            r.disposition = "Unresolved"

    for r in ctx.results:
        if "municipal" in failed:
            cap(r, "City limits (municipal boundary layer unavailable)",
                "Without city limits the governing ordinance of the parcel is unknown; the county rules were "
                "applied provisionally.", "Re-run when the county GIS answers, or check the city limits by hand.")
        if "buildings" in failed and r.disposition == "Pursue":
            cap(r, "Separation from dwellings / structures (building footprints unavailable)",
                "The separation test could not run, so the parcel is not known to pass it.",
                "Re-run when the county GIS answers, or measure the distance to buildings on the aerial.")
        if r.disposition == "Pursue":
            for k, label in (("flood", "FEMA floodplain"), ("wetlands", "NWI wetlands")):
                if k in failed:
                    r.conditions.append(f"{label} not checked (source unavailable) - check before outreach.")
            if ("county_zoning" in failed and r.jurisdiction == "pottawattamie_county") or \
                    ("cb_zoning" in failed and r.jurisdiction == "council_bluffs"):
                r.conditions.append("District from the parcel record only - the zoning layer was unavailable, so it "
                                    "could not be cross-checked.")
    if "airports" in failed:
        ctx.site_unresolved.append({"missing": "Airport screening (FAA airport layer unavailable)",
                                    "why": "Whether an FAA notice or height limit applies is unknown.",
                                    "next": "Run the FAA Notice Criteria Tool for the candidate points."})
    if "asr" in failed:
        ctx.site_unresolved.append({"missing": "Existing registered towers (FCC ASR unavailable)",
                                    "why": "Tower counts, collocation options and 'tower already on the parcel' are "
                                           "unknown.", "next": "Re-run later or search the FCC ASR site by hand."})

    # overall completeness
    notes = []
    crit = [k for k in failed if SOURCE_ROLE.get(k, ("",))[0] == "critical"]
    if crit:
        notes += [f"{k}: {SOURCE_ROLE[k][1]}" for k in crit]
    if ctx.coverage is not None and ctx.coverage < COVERAGE_FAIL:
        notes.append(f"Only {100 * ctx.coverage:.0f}% of the ring has county parcel data - the ring is mostly outside "
                     f"the area this tool covers.")
    if notes:
        ctx.completeness, ctx.completeness_notes = "INCOMPLETE", notes
        return
    deg = [f"{k}: {SOURCE_ROLE[k][1]}" for k in sorted(failed)]
    deg += [f"{v['status']} data for {k} (retrieved {v['retrieved']})" for k, v in ctx.sources.items()
            if v["status"] == "stale cache"]
    if ctx.coverage is not None and ctx.coverage < COVERAGE_WARN:
        deg.append(f"Only {100 * ctx.coverage:.0f}% of the ring has county parcel data.")
    # a rule whose quote was not re-found in the ordinance: built-in KB ("anchor ... not found") or a client rules
    # workbook ("quote for ... not found in the ordinance files" / "none given")
    deg += [w for w in ctx.warnings if ("anchor" in w and "not found" in w) or ": quote for " in w]
    if deg:
        ctx.completeness, ctx.completeness_notes = "PROVISIONAL", deg


def _candidate_count(ctx: SiteContext):
    """Tinlam aims for three candidates per ring; with fewer the SCIP must explain why (training, 2022 DA session).
    Count distinct landlords (letters) among Pursue parcels."""
    rec = ctx.recommendation
    n = len({r.letter for r in ctx.results if r.disposition == "Pursue"})
    rec["n_landlords"] = n
    if rec.get("proceed") is None:
        return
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
        ck = ctx.county_key
        label = ("Pottawattamie County (unincorporated)" if ck == "pottawattamie_county" else
                 ctx.kb[ck].name if ck in ctx.kb else f"{ck.split(':', 1)[1]} (unincorporated)")
        groups.append((ck, label, uninc))
    from .zoning_kb import city_index
    cities = city_index(ctx.kb)
    for city, gs in muni.items():
        key = cities.get(city.strip().lower(), f"other:{city}")
        groups.append((key, ctx.kb[key].name if key in ctx.kb else f"City of {city}", unary_union(gs)))
    for key, label, geom in groups:
        if ctx.client_zoning:
            layer, fld = ctx.client_zoning, "district"
        else:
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
            "district_source": ("client zoning map" if ctx.client_zoning else
                                "county zoning GIS" if key == "pottawattamie_county" else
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
    # road access stays open until the field visit has confirmed it for every Pursue parcel
    fv = ctx.answers.field_visit if ctx.answers else {}
    pursue = [r for r in ctx.results if r.disposition == "Pursue"]
    if not pursue or any(fv.get(r.pin, {}).get("access") is not True for r in pursue):
        ctx.site_unresolved.append({
            "missing": "Road access / frontage for each Pursue parcel",
            "why": "Access was assumed, not tested; a landlocked parcel or a long access road can make a parcel unworkable.",
            "next": "Check frontage on the aerial and confirm during the ring drive."})

    # jurisdictions with no zoning rules at all (not built in, none supplied by the client)
    no_rules = [(r["label"], r["share"]) for r in rows if r["key"] not in ctx.kb]
    if no_rules and sum(sh for _, sh in no_rules) >= NO_RULES_FAIL and ctx.completeness != "INCOMPLETE":
        ctx.completeness = "INCOMPLETE"
        ctx.completeness_notes = [f"No zoning rules for {', '.join(f'{n} ({sh:.0f}% of the ring)' for n, sh in no_rules)}: "
                                  f"whether a tower is allowed there is unknown."] + list(ctx.completeness_notes)

    # recommendation
    if ctx.completeness == "INCOMPLETE":
        ctx.recommendation = {"proceed": None, "reason": "Cannot conclude", "level": None,
                              "summary": "no recommendation - " + "; ".join(ctx.completeness_notes)}
        return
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
