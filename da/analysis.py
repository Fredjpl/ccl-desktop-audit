"""Deterministic site analysis: jurisdiction + zoning per parcel, rule application, and a geometric
"can the in-ring part of this parcel hold the tower?" test. No model calls happen here."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from shapely.geometry import Point
from shapely.ops import nearest_points, unary_union

from .geo import ft, m, to_wgs, bearing_label

# ---------------------------------------------------------------- assumptions (all reported in the DA)
# Tower height follows the client's SCIP form (12 client SCIPs checked, 2026-12-04):
#   Target AMSL = existing ground (AMSL) + requested RAD
#   Proposed RAD = Target AMSL - candidate ground, rounded UP to the nearest 5 ft
#   Max allowed tower height = proposed RAD + 5 ft
TOWER_ADD_FT = 5
COMPOUND_FT = 100          # 100 x 100 ft lease area; tower at centre
GUY_RADIUS_FRAC = 0.80     # guy anchors at 80% of tower height (training deck)
MIN_INRING_ACRES = 0.05    # below this the in-ring piece is a sliver
ELEV_CONCERN_FT = 30       # training: ground more than ~30 ft below the existing site is an elevation concern
SFHA_ZONES = {"A", "AE", "AH", "AO", "AR", "A99", "V", "VE"}


def round5(x: float) -> float:
    return 5 * math.ceil(round(x, 6) / 5)


def tower_height(rad_ft: float) -> float:
    """Max allowed tower height for an antenna RAD (SCIP: RAD rounded up to 5 ft, plus 5 ft)."""
    return round5(rad_ft) + TOWER_ADD_FT


def candidate_rad(target_amsl: float, ground_ft: float) -> float:
    """SCIP 'Proposed RAD AGL': keep the antenna at the target AMSL from this ground level."""
    return round5(target_amsl - ground_ft)


def tower_type(h_ft: float) -> str:
    """Tinlam standard per the 2026 SCIP training: monopole up to 150 ft, self-support up to 274 ft, guyed from
    275 ft. Client SCIPs show self-support at 295-300 ft too, so 275-300 ft is reported as either."""
    if h_ft <= 150:
        return "monopole"
    if h_ft < 275:
        return "self-support"
    if h_ft <= 300:
        return "self-support or guyed"
    return "guyed"


@dataclass
class ParcelResult:
    pin: str
    owner: str
    site_address: str
    owner_address: str
    acres: float
    prop_class: str
    dwelling_value: float
    geom: object                 # UTM polygon
    in_ring: object              # UTM polygon
    in_ring_acres: float
    pct_in_ring: float
    jurisdiction: str            # "pottawattamie_county" | "council_bluffs" | "other:<city>"
    city: str
    district: str
    district_sources: dict = field(default_factory=dict)   # {"spatial": code, "parcel_attr": code}
    permission: str = ""         # by_right | conditional | not_listed | exceeds_max | unknown
    level: int | None = None
    setback_ft: float = 0
    setback_basis: str = ""
    candidate_area_sqft: float = 0
    candidate_pt: object = None  # UTM point
    candidate_elev_ft: float | None = None
    tower_h: float = 0           # tower height tested for this parcel (per-candidate, SCIP formula)
    rad_ft: float = 0            # antenna RAD at this parcel's ground to hold the target AMSL
    disposition: str = ""        # Pursue | Do not pursue | Unresolved
    reasons: list[str] = field(default_factory=list)       # supporting evidence statements
    conditions: list[str] = field(default_factory=list)
    unresolved: list[dict] = field(default_factory=list)   # {"missing", "why", "next"}
    letter: str = ""
    cites: list[str] = field(default_factory=list)
    feature: object = None       # source parcel feature (for per-candidate re-runs)


def _largest(geom):
    if geom.is_empty:
        return geom
    if geom.geom_type == "MultiPolygon":
        return max(geom.geoms, key=lambda g: g.area)
    return geom


def _max_overlap(geom, polys, key):
    best, best_a = None, 0.0
    for p in polys:
        a = geom.intersection(p["geom_utm"]).area if geom.intersects(p["geom_utm"]) else 0
        if a > best_a:
            best, best_a = p["props"].get(key), a
    return best


def _shared(ctx) -> dict:
    """Site-wide layers prepared once and reused for every parcel (and for per-candidate re-runs)."""
    from .zoning_kb import city_index
    return {
        "bldgs": ctx.buildings,
        "flood": unary_union([f["geom_utm"] for f in ctx.flood if (f["props"].get("FLD_ZONE") or "") in SFHA_ZONES])
        if ctx.flood else None,
        "wet": unary_union([f["geom_utm"] for f in ctx.wetlands]) if ctx.wetlands else None,
        "cities": city_index(ctx.kb),
        "dwell_pins": {f["props"].get("PIN") for f in ctx.parcels_all if (f["props"].get("DWELLVALUE") or 0) > 0},
    }


def analyse_parcels(ctx) -> list[ParcelResult]:
    """ctx: SiteContext from pipeline (has ring, layers in UTM, kb, tower height, center, etc.).
    First pass: every parcel is tested at the ring-centre tower height ctx.tower_h."""
    sh = _shared(ctx)
    ctx._shared = sh
    out = [r for f in ctx.parcels if (r := analyse_one(ctx, f, ctx.tower_h, sh)) is not None]
    _assign_letters(ctx, out)
    return out


def analyse_one(ctx, f, H, sh=None) -> ParcelResult | None:
    """Run every rule and the geometric fit for one parcel at tower height H."""
    sh = sh or ctx._shared
    county, cb = ctx.kb["pottawattamie_county"], ctx.kb["council_bluffs"]
    cities = sh["cities"]
    pr = f["props"]
    g = f["geom_utm"].buffer(0)
    inr = g.intersection(ctx.ring_utm)
    if inr.is_empty:
        return None
    res = ParcelResult(
        pin=pr.get("PIN") or "", owner=(pr.get("OWNER") or "UNKNOWN").strip(),
        site_address=(pr.get("ADDRESS") or "").strip(), owner_address=(pr.get("TaxAddress") or "").strip(),
        # NETACRES (assessor) when published; the county dropped it on 2026-12-04, so fall back to GIS area
        acres=float(pr.get("NETACRES") or 0) or round(ft(1) ** 2 * g.area / 43560, 2),
        prop_class=pr.get("PROPCLASS") or "", dwelling_value=float(pr.get("DWELLVALUE") or 0),
        geom=g, in_ring=inr, in_ring_acres=ft(1) ** 2 * inr.area / 43560,
        pct_in_ring=100 * inr.area / g.area if g.area else 0,
        jurisdiction="", city="", district="", tower_h=H, rad_ft=H - TOWER_ADD_FT)
    res.feature = f
    res.cites.append(ctx.ev_parcels.id)

    # ---- jurisdiction
    city = _max_overlap(inr, ctx.municipal, "City")
    if city:  # the unincorporated remainder competes too: a parcel that merely touches a city stays county
        in_city = sum(inr.intersection(m_["geom_utm"]).area for m_ in ctx.municipal if inr.intersects(m_["geom_utm"]))
        if in_city < 0.5 * inr.area:
            city = None
    res.city = city or ""
    if not city:
        res.jurisdiction = "pottawattamie_county"
    else:
        res.jurisdiction = cities.get(city.strip().lower(), f"other:{city}")
    res.cites.append(ctx.ev_municipal.id)

    # ---- zoning district (spatial layer first, parcel attribute as a cross-check)
    if res.jurisdiction == "pottawattamie_county":
        sp = _max_overlap(inr, ctx.county_zoning, "zoningcode")
        at = (pr.get("PRIMARYRURALZONING") or "").strip() or None
        res.cites.append(ctx.ev_county_zoning.id)
    elif res.jurisdiction == "council_bluffs":
        sp = _max_overlap(inr, ctx.cb_zoning, "Zoning")
        at = (pr.get("PRIMARYCBZONING") or "").strip() or None
        res.cites.append(ctx.ev_cb_zoning.id)
    else:
        sp, at = None, None
    res.district_sources = {"spatial": sp, "parcel_attr": at}
    res.district = sp or at or ""

    # ---- rule application
    jk = ctx.kb.get(res.jurisdiction)
    if jk is not None and res.jurisdiction not in ("pottawattamie_county", "council_bluffs"):
        _city_without_layer(ctx, res, jk, H)
    elif res.jurisdiction.startswith("other:"):
        res.permission = "unknown"
        res.unresolved.append({
            "missing": f"Zoning rules for the City of {city}",
            "why": "The parcel lies inside another municipality whose ordinance is not in the knowledge base, "
                   "so neither the use permission nor the height limit is known.",
            "next": f"Obtain the {city} zoning ordinance/map and add it to kb/; or call the city clerk."})
    elif not res.district:
        res.permission = "unknown"
        res.unresolved.append({
            "missing": "Zoning district",
            "why": "Neither the zoning layer nor the parcel record gives a district, so the use permission cannot be applied.",
            "next": "Check the jurisdiction's official zoning map or ask planning staff."})
    elif res.jurisdiction == "pottawattamie_county":
        d = county.districts.get(res.district)
        if d is None:
            res.permission = "unknown"
            res.unresolved.append({
                "missing": f"County rules for district {res.district}",
                "why": "District not captured in the knowledge base.",
                "next": "Read the district chapter in the county ordinance and add it to kb/pottawattamie_county.yaml."})
        elif not d.get("listed"):
            res.permission, res.level = "not_listed", 4
            res.reasons.append(f"{res.district} ({d['name']}): {d.get('note', 'towers are not a listed use')}")
        elif H <= d.get("by_right_max_ft", 0):
            res.permission, res.level = "by_right", 2
            res.cites.append(ctx.cite_prov(d["by_right_prov"]))
            res.reasons.append(f"Towers up to {d['by_right_max_ft']} ft are a principal (by-right) use in "
                               f"{res.district} (§{d['by_right_prov'].section}); proposed {H:.0f} ft fits.")
        else:
            res.permission, res.level = "conditional", 4
            res.cites.append(ctx.cite_prov(d["conditional_prov"]))
            cap = d.get("by_right_max_ft", 0)
            why = f"exceeds the {cap} ft by-right cap" if cap else "is only a conditional use in this district"
            res.reasons.append(f"Proposed {H:.0f} ft tower {why}; conditional use permit required "
                               f"(§{d['conditional_prov'].section}).")
    elif res.jurisdiction == "council_bluffs":
        res.cites.append(ctx.cite_prov(cb.provision("cb_020_applicability")))
        if H <= cb.raw["max_height_ft"]:
            res.permission, res.level = "conditional", 4
            res.reasons.append(f"Council Bluffs allows towers up to 200 ft in every district only by conditional "
                               f"use permit (CBMC 15.31.020); proposed {H:.0f} ft.")
        else:
            res.permission, res.level = "exceeds_max", 4
            res.reasons.append(f"Proposed {H:.0f} ft exceeds the 200 ft maximum in CBMC 15.31.020; "
                               f"would need a height variance or a shorter tower.")

    # ---- geometric fit
    _fit(ctx, res, H, sh["bldgs"], sh["dwell_pins"], sh["flood"], sh["wet"])
    return res


def _city_without_layer(ctx, res: ParcelResult, j, H):
    """A city in the KB whose zoning districts are not published as GIS (e.g. Oakland). The rules are known,
    the parcel's district is not, so the parcel is Unresolved with the best and worst paths stated."""
    g, c = j.general, ctx.cite_prov
    res.permission, res.level = "unknown", j.process["special_use"]["level"]
    for pid in ("oak_m1_towers", "oak_c1_no_towers", "oak_su_council", "oak_su_radio", "oak_height_exempt"):
        if pid in g:
            res.cites.append(c(g[pid]))
    res.reasons.append(
        f"{j.name}: towers are a by-right use only in M-1 ({g['oak_m1_towers'].section}); C-1 expressly excludes "
        f"them ({g['oak_c1_no_towers'].section}); in any other district the City Council may grant a special use "
        f"permit for a 'Radio tower or broadcasting station' by ordinance, using the rezoning procedure (Sec. 5). "
        f"Height is not limited for towers (Sec. 6.A.1).")
    res.unresolved.append({
        "missing": f"{j.name} zoning district of the parcel",
        "why": "The city publishes no zoning GIS layer, so it is unknown whether the parcel is M-1 (by right, Level 2) "
               "or another district (special use / text amendment, Level 4).",
        "next": j.raw.get("permitting", {}).get("zoning_map", "Request the zoning map from the city.")})
    res.unresolved.append({
        "missing": "Whether a cellular tower counts as a 'Radio tower' special use (Oakland Sec. 5.A.7)",
        "why": "If yes, a Council special use permit is available in any district; if no, only M-1 allows towers and "
               "elsewhere a text amendment is needed (the client's 2026 DA assumed the latter).",
        "next": "Ask the Zoning Official for a written interpretation before outreach."})
    if res.prop_class == "R" or res.dwelling_value > 0:
        res.cites.append(c(g["oak_su_residential"]))
        res.reasons.append("If the parcel is residentially zoned, Sec. 5.B bars a commercial special use unless it is of "
                           "limited duration or compatible with the Oakland Land Use Plan - a likely denial ground.")


def _fit(ctx, res: ParcelResult, H, bldgs, dwell_pins, flood, wet):
    half = COMPOUND_FT / 2
    county = ctx.kb["pottawattamie_county"]
    if res.in_ring_acres < MIN_INRING_ACRES:
        res.setback_basis = "sliver"
        _decide(res, None, "Only a sliver of this parcel is inside the ring "
                f"({res.in_ring_acres:.2f} ac); it cannot hold a {COMPOUND_FT}x{COMPOUND_FT} ft compound.")
        return

    # Setback of the tower base from the host parcel's lines
    letter_needed = False
    if res.jurisdiction == "pottawattamie_county":
        d = county.districts.get(res.district) or {}
        sb = d.get("setbacks") or {}
        district_sb = max([v for k, v in sb.items() if k in ("front", "side", "rear", "road")] or [50])
        if H > 50:
            s_cons, s_letter = max(H, district_sb), district_sb
            basis = (f"county §8.004.220.12: fall-distance setback; conservative = tower height ({H:.0f} ft), "
                     f"with engineered fall-zone letter = district yard setback ({district_sb} ft, §{sb.get('section', '?')})")
        else:
            s_cons = s_letter = district_sb
            basis = f"district yard setback {district_sb} ft"
        res.cites.append(ctx.cite_prov(county.provision("county_220_12")))
    elif res.jurisdiction == "council_bluffs":
        s_cons = s_letter = 20
        basis = "CBMC 15.31.050(D)(2): 20 ft to adjoining non-residential lots"
        res.cites.append(ctx.cite_prov(ctx.kb["council_bluffs"].provision("cb_050_lot_setback")))
    elif res.jurisdiction in ctx.kb and ctx.kb[res.jurisdiction].raw.get("default_setback_ft"):
        s_cons = s_letter = ctx.kb[res.jurisdiction].raw["default_setback_ft"]
        basis = (f"{ctx.kb[res.jurisdiction].name}: district unknown - largest district yard setback "
                 f"({s_cons} ft) used; the ordinance has no tower-specific setback")
    else:
        s_cons = s_letter = H
        basis = "unknown jurisdiction - tower height used as a placeholder setback"
    res.setback_basis = basis

    def base_area(setback):
        return res.in_ring.intersection(res.geom.buffer(-m(max(setback, half))))

    def empty(g):
        return g.is_empty or g.area < 1

    t_cons, t_letter = base_area(s_cons), base_area(s_letter)
    if empty(t_letter):
        res.setback_ft = s_letter
        _decide(res, None, f"No point in the in-ring portion is at least {max(s_letter, half):.0f} ft inside the "
                           f"parcel lines (setback basis: {basis}); the compound/tower cannot fit.")
        return

    # Separation from buildings (county: dwellings or structures; CB: residential dwellings)
    if res.jurisdiction == "pottawattamie_county":
        rel = bldgs
        sep_txt = "county §8.004.220.13 (tower height from adjacent dwellings or structures; all mapped buildings used)"
        res.cites.append(ctx.cite_prov(county.provision("county_220_13")))
    elif res.jurisdiction == "council_bluffs":
        rel = [b for b in bldgs if b["props"].get("taxpin") in dwell_pins]
        sep_txt = ("CBMC 15.31.050(D)(1) (100% of tower height to residential dwellings; dwelling = building on a "
                   "parcel with assessed dwelling value)")
        res.cites.append(ctx.cite_prov(ctx.kb["council_bluffs"].provision("cb_050_res_setback")))
    else:
        rel, sep_txt = [], ""
    res.cites.append(ctx.ev_buildings.id)
    near = [b["geom_utm"] for b in rel if b["geom_utm"].distance(t_letter) < m(H)]
    keep_out = unary_union(near).buffer(m(H)) if near else None

    def sep(g):
        return g.difference(keep_out) if keep_out is not None else g

    t_cons_sep, t_letter_sep = sep(t_cons), sep(t_letter)
    if not empty(t_cons_sep):
        t_sep, res.setback_ft = t_cons_sep, s_cons
    elif not empty(t_letter_sep):
        t_sep, res.setback_ft, letter_needed = t_letter_sep, s_letter, True
    else:
        t_sep, res.setback_ft = t_letter_sep, s_letter
    if empty(t_sep):
        n = len(near)
        if res.jurisdiction == "council_bluffs":
            res.unresolved.append({
                "missing": "Whether the Zoning Board of Adjustment would reduce the dwelling setback",
                "why": f"Every candidate base point is within {H:.0f} ft of {n} dwelling footprint(s) ({sep_txt}).",
                "next": "Pre-application meeting with Community Development; CBMC 15.31.050(D) allows the board to reduce setbacks."})
            _decide(res, "Unresolved", None)
        else:
            _decide(res, None, f"Every candidate base point is within {H:.0f} ft of {n} building footprint(s) "
                               f"({sep_txt}).")
        return

    # Floodplain / wetlands - constraints, not prohibitions (client policy dependent)
    t_dry = t_sep
    flood_hit = flood is not None and not flood.is_empty and t_sep.intersects(flood)
    wet_hit = wet is not None and not wet.is_empty and t_sep.intersects(wet)
    if flood_hit:
        t_dry = t_dry.difference(flood)
    if wet_hit:
        t_dry = t_dry.difference(wet)
    if t_dry.is_empty or t_dry.area < 1:
        res.unresolved.append({
            "missing": "Client policy on building in the mapped floodplain / wetlands",
            "why": "The only base locations that meet zoning lie in a FEMA special flood hazard area or NWI wetland.",
            "next": "Confirm client policy; if allowed, budget for elevated compound / USACE wetland review."})
        _decide(res, "Unresolved", None)
        t_final = t_sep
    else:
        t_final = t_dry
        if flood_hit or wet_hit:
            what = " and ".join(x for x, hit in (("FEMA special flood hazard area", flood_hit),
                                                   ("NWI-mapped wetland", wet_hit)) if hit)
            res.conditions.append(f"Part of the buildable area is {what} - keep the compound and access road "
                                  f"outside it (verify in the field).")
        elif wet is not None and not wet.is_empty and t_final.distance(wet) < m(150):
            # SCIP training: NWI misses wetlands that the later environmental report finds near ponds/streams
            res.conditions.append("An NWI wetland or water body lies within 150 ft of the buildable area - possible "
                                  "unmapped wetlands; flag for the environmental review.")

    # Guyed tower: anchors at 80% of height must fit on land of the same owner (contiguous parcels count)
    if tower_type(H) == "guyed":
        owner_land = unary_union([f["geom_utm"].buffer(0.5) for f in ctx.parcels_all
                                  if (f["props"].get("OWNER") or "").strip() == res.owner]).buffer(-0.5)
        t_guy = t_final.intersection(owner_land.buffer(-m(GUY_RADIUS_FRAC * H)))
        if t_guy.is_empty or t_guy.area < 1:
            res.unresolved.append({
                "missing": "Room for guy anchors",
                "why": f"A guyed tower of {H:.0f} ft needs anchors about {GUY_RADIUS_FRAC * H:.0f} ft out; they do not "
                       f"fit on this owner's land.",
                "next": "Ask the owner/neighbours about anchor easements, or price a self-support tower."})
            if not res.disposition:
                _decide(res, "Unresolved", None)
        else:
            t_final = t_guy

    res.candidate_area_sqft = ft(1) ** 2 * t_final.area
    res.candidate_pt = nearest_points(_largest(t_final), ctx.center_utm)[0]
    if letter_needed:
        res.conditions.append("Needs an engineered fall-zone (breakpoint) letter to use the reduced setback "
                              "(county §8.004.220.12 measures the setback by the manufacturer's designed fall distance).")
    if not res.disposition:
        if res.permission in ("not_listed", "exceeds_max"):
            _decide(res, "Do not pursue", None)
        elif res.permission == "unknown":
            _decide(res, "Unresolved", None)
        else:
            _decide(res, "Pursue", None)


def _decide(res: ParcelResult, disp, reason):
    if reason:
        res.reasons.append(reason)
    if disp is None:
        disp = "Do not pursue"
    # zoning prohibitions dominate geometry outcomes; unknown zoning makes everything unresolved
    if res.permission in ("not_listed", "exceeds_max"):
        disp = "Do not pursue"
    elif res.permission == "unknown" and disp == "Pursue":
        disp = "Unresolved"
    res.disposition = disp


def _assign_letters(ctx, results):
    """Same owner -> same letter (training tip #2); lettered clockwise from north (tip #1)."""
    c = ctx.center_utm
    groups: dict[str, list[ParcelResult]] = {}
    for r in results:
        groups.setdefault(r.owner, []).append(r)

    def angle(rs):
        p = unary_union([r.in_ring for r in rs]).representative_point()
        return (math.degrees(math.atan2(p.x - c.x, p.y - c.y)) + 360) % 360

    order = sorted(groups.values(), key=lambda rs: (angle(rs), rs[0].owner))
    for i, rs in enumerate(order):
        letter = _letters(i)
        for r in rs:
            r.letter = letter


def _letters(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        s = chr(65 + rem) + s
    return s


def airport_flags(ctx) -> list[dict]:
    """Screen FAA Part 77 notice criteria (14 CFR 77.9) using airport reference points. Approximate."""
    H = ctx.tower_h
    flags = []
    if H > 200:
        flags.append({"airport": "-", "text": f"Tower height {H:.0f} ft > 200 ft AGL: FAA Form 7460-1 notice required "
                                                f"(14 CFR 77.9(a)) regardless of airports."})
    for a in ctx.airports:
        p = a["props"]
        d = ft(a["geom_utm"].distance(ctx.center_utm))
        public = (p.get("PRIVATEUSE") == 0) or (p.get("MIL_CODE") == "MIL")
        if p.get("TYPE_CODE") == "HP":
            if public and d <= 5000 and H > d / 25:
                flags.append({"airport": f"{p.get('NAME')} ({p.get('IDENT')})",
                              "text": f"Heliport {d:,.0f} ft away; 25:1 surface allows ~{d / 25:.0f} ft - notice likely required."})
            continue
        if d <= 20000 and public:
            allow = d / 100
            txt = (f"Public-use airport {d:,.0f} ft from ring centre ({bearing_label(ctx.center_utm, a['geom_utm'])}); "
                   f"100:1 notice surface allows ~{allow:.0f} ft at that distance")
            txt += " - proposed tower exceeds it: FAA notice required, possible height limit." if H > allow else "."
            flags.append({"airport": f"{p.get('NAME')} ({p.get('IDENT')})", "text": txt})
        elif d <= 20000:
            flags.append({"airport": f"{p.get('NAME')} ({p.get('IDENT')})",
                          "text": f"Private-use airfield {d:,.0f} ft away (no Part 77 notice trigger for private fields, "
                                  f"but check for local airport zoning)."})
    return flags
