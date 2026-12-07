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
    fit_area: object = None      # part of in_ring governed by the assigned jurisdiction (parcels split by a city limit)
    straddle: dict | None = None # {"assigned", "other", "other_share", "other_acres"} when split by a city limit
    district_conflict: bool = False   # zoning layer and parcel record give districts with different permissions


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

    # ---- jurisdiction. Zoning applies to the land inside each jurisdiction, so a parcel split by a city limit is
    # governed by the city in one part and by the county in the other. The parcel is listed under the jurisdiction
    # holding most of its in-ring area, and the tower base is only placed in that part (see _straddle).
    city = _max_overlap(inr, ctx.municipal, "City")
    touching = [m_ for m_ in ctx.municipal if inr.intersects(m_["geom_utm"])]
    in_city_geom = unary_union([inr.intersection(m_["geom_utm"]) for m_ in touching]) if touching else None
    in_city = in_city_geom.area if in_city_geom is not None else 0.0
    if city and in_city < 0.5 * inr.area:   # the unincorporated remainder competes too
        city = None
    res.city = city or ""
    if not city:
        res.jurisdiction = getattr(ctx, "county_key", "pottawattamie_county")
    else:
        res.jurisdiction = cities.get(city.strip().lower(), f"other:{city}")
    res.cites.append(ctx.ev_municipal.id)
    if touching:
        _straddle(ctx, res, inr, city, touching, in_city_geom)

    # ---- zoning district (spatial layer first, parcel attribute as a cross-check)
    # a client zoning map / a zoning column in the client's parcel file replace the public sources
    cz = _max_overlap(inr, ctx.client_zoning, "district") if getattr(ctx, "client_zoning", None) else None
    cattr = pr.get("CLIENT_ZONING")
    if res.jurisdiction == "pottawattamie_county":
        sp = cz or _max_overlap(inr, ctx.county_zoning, "zoningcode")
        at = cattr or (pr.get("PRIMARYRURALZONING") or "").strip() or None
        res.cites.append(ctx.ev_county_zoning.id)
    elif res.jurisdiction == "council_bluffs":
        sp = cz or _max_overlap(inr, ctx.cb_zoning, "Zoning")
        at = cattr or (pr.get("PRIMARYCBZONING") or "").strip() or None
        res.cites.append(ctx.ev_cb_zoning.id)
    else:
        sp, at = cz, cattr
        if sp and at and sp != at:
            res.conditions.append(f"Client zoning map says {sp}, the client parcel file says {at}; the map is used - "
                                  f"confirm with planning staff.")
    res.district_sources = {"spatial": sp, "parcel_attr": at}
    res.district = sp or at or ""
    ov = (getattr(ctx, "overrides", None) or {}).get("parcels", {}).get(res.pin) or {}
    if ov.get("district"):     # a reviewer supplied the district (e.g. from Oakland's paper map), with its source
        res.district = str(ov["district"]).strip()
        res.district_sources["override"] = res.district
        if ov.get("ev") is not None:
            res.cites.append(ov["ev"].id)
    elif res.jurisdiction == "pottawattamie_county" and sp and at and sp != at:
        p_sp, p_at = _county_perm(county.districts.get(sp), H), _county_perm(county.districts.get(at), H)
        allowed = {"by_right", "conditional"}
        if p_sp != p_at and {p_sp, p_at} <= allowed:
            # both allow a tower, only the path differs: keep the parcel, take the harder path (conditional use)
            res.conditions.append(f"Zoning sources disagree: the county zoning layer says {sp} ({p_sp.replace('_', ' ')}), "
                                  f"the assessor record says {at} ({p_at.replace('_', ' ')}); the harder path "
                                  f"(conditional use, Level 4) is assumed until County Planning confirms the district.")
            res.district_sources["conservative"] = sp if p_sp == "conditional" else at
        elif p_sp != p_at:
            res.district_conflict = True
            res.unresolved.append({
                "missing": "Zoning district (the two county sources disagree)",
                "why": f"The county zoning layer puts the parcel in {sp} ({p_sp.replace('_', ' ')}), the assessor record "
                       f"in {at} ({p_at.replace('_', ' ')}); at {H:.0f} ft the two give different permissions. The "
                       f"layer value was applied provisionally.",
                "next": "Confirm the district with County Planning and Development or the official zoning map, then "
                        "enter it in the site's fill-in workbook (sheet 'Parcel questions') and re-run."})
    if res.district_sources.get("conservative"):
        res.district = res.district_sources["conservative"]

    # ---- rule application
    jk = ctx.kb.get(res.jurisdiction)
    if jk is not None and jk.kind.startswith("generic"):
        _generic_rules(ctx, res, jk, H)
    elif jk is not None and res.jurisdiction not in ("pottawattamie_county", "council_bluffs"):
        _city_without_layer(ctx, res, jk, H)
    elif res.jurisdiction.startswith("other_county:"):
        name = res.jurisdiction.split(":", 1)[1]
        res.permission = "unknown"
        res.unresolved.append({
            "missing": f"Zoning rules for {name} (unincorporated)",
            "why": f"The parcel is outside every city, in {name}, whose zoning ordinance is not in the knowledge base.",
            "next": f"Fill the zoning-rules workbook for {name} from its ordinance "
                    f"(client_data/_shared/zoning_rules/) and re-run."})
    elif res.jurisdiction.startswith("other:"):
        res.permission = "unknown"
        res.unresolved.append({
            "missing": f"Zoning rules for the City of {city}",
            "why": "The parcel lies inside another municipality whose ordinance is not in the knowledge base, "
                   "so neither the use permission nor the height limit is known.",
            "next": f"Fill the zoning-rules workbook for the City of {city} from its ordinance "
                    f"(client_data/_shared/zoning_rules/) and re-run; or call the city clerk."})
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
    if res.district_conflict and (res.disposition == "Pursue" or
                                  (res.disposition == "Do not pursue" and res.permission == "not_listed")):
        res.disposition = "Unresolved"
    _apply_field_visit(ctx, res)
    st = res.straddle
    if st and res.disposition == "Do not pursue" and st["other_acres"] >= 0.25:
        res.unresolved.append({
            "missing": f"The part of the parcel in {st['other']}",
            "why": f"{st['other_acres']:.2f} ac of the parcel's in-ring area lies in {st['other']}, which this audit did "
                   f"not test for the tower base (the parcel is listed under {st['assigned']}, which fails).",
            "next": f"Assess that part under {st['other']}'s ordinance before excluding the landlord."})
        res.disposition = "Unresolved"
    return res


def _answer(ctx, pin, kind):
    a = getattr(ctx, "answers", None)
    return (a.parcels.get(pin, {}).get(kind) if a else None) or None


def _site_answer(ctx, key):
    return (getattr(ctx, "client_values", None) or {}).get(key)


def _apply_field_visit(ctx, res):
    """Field-visit results from the client's workbook: exclude, no road access, notes. They come last, so they
    override every desk finding for that parcel."""
    a = getattr(ctx, "answers", None)
    fv = a.field_visit.get(res.pin) if a else None
    if not fv:
        return
    src = f"field visit, {fv['source']}"
    if fv.get("ev") is None and getattr(ctx, "ev_answers", None) is not None:
        res.cites.append(ctx.ev_answers.id)
    if fv["note"]:
        res.conditions.append(f"Field note ({src}): {fv['note']}")
    if fv["exclude"] or fv["access"] is False:
        why = "excluded after the field visit" if fv["exclude"] else "no workable road access found on the field visit"
        res.disposition = "Do not pursue"
        res.reasons.append(f"Client: {why} ({src})" + (f" - {fv['note']}" if fv["note"] else "") + ".")
        res.unresolved = []
    elif fv["access"] is True:
        res.conditions.append(f"Road access confirmed ({src}).")


def _generic_rules(ctx, res, j, H):
    """Rules from a client-filled zoning-rules workbook (client_data/_shared/zoning_rules/). Same tests as the
    built-in jurisdictions: use permission by district, height cap, then setback / separation in _fit."""
    res.cites += [ctx.cite_prov(p) for p in j.general.values()]
    if not res.district:
        res.permission = "unknown"
        res.unresolved.append({
            "missing": f"{j.name} zoning district of the parcel",
            "why": "Neither a zoning map nor a district answer gives the parcel's district.",
            "next": f"Put {j.name}'s zoning map (GIS file) in the site's zoning_map folder, or enter the district in "
                    f"the fill-in workbook (sheet 'Parcel questions')."})
        return
    d = j.districts.get(res.district)
    if d is None:
        res.permission = "unknown"
        res.unresolved.append({
            "missing": f"Rules for district {res.district} in {j.name}",
            "why": "The district is not in the client's zoning-rules workbook.",
            "next": f"Add a row for {res.district} to the {j.name} zoning-rules workbook and re-run."})
        return
    res.cites.append(ctx.cite_prov(d["by_right_prov"]))
    cap = j.raw.get("max_height_ft")
    if cap and H > cap:
        res.permission, res.level = "exceeds_max", 4
        res.reasons.append(f"Proposed {H:.0f} ft exceeds the {cap:.0f} ft maximum in {j.name} (client-supplied rules).")
    elif not d.get("listed"):
        res.permission, res.level = "not_listed", 4
        res.reasons.append(f"{res.district} ({d['name']}): {d.get('note', 'towers are not allowed')} (client-supplied rules).")
    elif H <= d.get("by_right_max_ft", 0):
        res.permission, res.level = "by_right", 2
        res.reasons.append(f"Towers are a by-right use in {res.district} in {j.name}"
                           + (f" up to {d['by_right_max_ft']:.0f} ft" if d["by_right_max_ft"] < 1e8 else "")
                           + f" (§{d['by_right_prov'].section}, client-supplied rules); proposed {H:.0f} ft.")
    else:
        res.permission, res.level = "conditional", 4
        res.reasons.append(f"Towers need {j.process['conditional']['label']} in {res.district} in {j.name} "
                           f"(§{d['conditional_prov'].section}); proposed {H:.0f} ft.")


def _county_perm(d, H) -> str:
    if d is None:
        return "unknown"
    if not d.get("listed"):
        return "not_listed"
    return "by_right" if H <= d.get("by_right_max_ft", 0) else "conditional"


def _straddle(ctx, res, inr, city, touching, in_city_geom):
    """Parcel split by a city limit: restrict the tower-base search to the assigned jurisdiction's part and say so.
    Slivers along the line (survey mismatch between the parcel and boundary layers) are ignored."""
    in_city_ac = ft(1) ** 2 * in_city_geom.area / 43560
    total_ac = ft(1) ** 2 * inr.area / 43560
    out_ac = total_ac - in_city_ac
    minor = min(in_city_ac, out_ac)
    if minor < MIN_INRING_ACRES or minor / total_ac < 0.02:
        return
    if city:
        own = unary_union([inr.intersection(m_["geom_utm"]) for m_ in touching if m_["props"].get("City") == city])
        assigned, other = f"the City of {city}", "unincorporated Pottawattamie County"
        others = {m_["props"].get("City") for m_ in touching} - {city}
        if others:
            other += " / City of " + ", ".join(sorted(o for o in others if o))
        other_ac = total_ac - ft(1) ** 2 * own.area / 43560
    else:
        own = inr.difference(in_city_geom)
        names = sorted({m_["props"].get("City") or "?" for m_ in touching})
        assigned, other = "unincorporated Pottawattamie County", "the City of " + " / ".join(names)
        other_ac = in_city_ac
    res.fit_area = own
    res.straddle = {"assigned": assigned, "other": other, "other_share": round(other_ac / total_ac, 3),
                    "other_acres": round(other_ac, 2)}
    res.conditions.append(f"The parcel straddles a city limit: {100 * other_ac / total_ac:.0f}% of its in-ring area "
                          f"({other_ac:.2f} ac) is in {other}. The tower base was only placed in the part governed by "
                          f"{assigned}; a compound, access road or guy anchor crossing the line also needs {other}'s "
                          f"approval.")


def _city_without_layer(ctx, res: ParcelResult, j, H):
    """A city in the KB whose zoning districts are not published as GIS (e.g. Oakland). The rules are known,
    the parcel's district is not, so the parcel is Unresolved with the best and worst paths stated."""
    g, c = j.general, ctx.cite_prov
    known = res.district_sources.get("override")
    d = j.districts.get(known) if known else None
    if known and d is not None and d.get("listed"):        # e.g. M-1: towers by right, height exempt
        res.permission, res.level = "by_right", 2
        for pid in ("oak_m1_towers", "oak_height_exempt"):
            if pid in g:
                res.cites.append(c(g[pid]))
        res.reasons.append(f"{j.name} {known} (reviewer-supplied district): towers are a by-right use "
                           f"({g['oak_m1_towers'].section}); height is not limited for towers (Sec. 6.A.1).")
        return
    radio = _site_answer(ctx, "oak_radio")
    if known and d is not None and radio:
        # district known (not M-1) and the client has the Zoning Official's answer on 'Radio tower'
        for pid in ("oak_su_council", "oak_su_radio"):
            if pid in g:
                res.cites.append(c(g[pid]))
        if radio["value"] == "Yes":
            res.permission, res.level = "conditional", j.process["special_use"]["level"]
            res.reasons.append(f"{j.name} {known}: a cellular tower is a 'Radio tower' special use (client answer: "
                               f"{radio['source']}); City Council special use permit -> Level 4.")
        else:
            res.permission, res.level = "not_listed", 4
            res.reasons.append(f"{j.name} {known}: towers are allowed only in M-1 and a cellular tower is not a "
                               f"'Radio tower' special use (client answer: {radio['source']}); a text amendment would "
                               f"be needed.")
        return
    res.permission, res.level = "unknown", j.process["special_use"]["level"]
    for pid in ("oak_m1_towers", "oak_c1_no_towers", "oak_su_council", "oak_su_radio", "oak_height_exempt"):
        if pid in g:
            res.cites.append(c(g[pid]))
    res.reasons.append(
        f"{j.name}: towers are a by-right use only in M-1 ({g['oak_m1_towers'].section}); C-1 expressly excludes "
        f"them ({g['oak_c1_no_towers'].section}); in any other district the City Council may grant a special use "
        f"permit for a 'Radio tower or broadcasting station' by ordinance, using the rezoning procedure (Sec. 5). "
        f"Height is not limited for towers (Sec. 6.A.1).")
    if known and d is None:
        res.unresolved.append({"missing": f"{j.name} district '{known}' (reviewer-supplied) is not in the knowledge base",
                               "why": "The district code does not match any district of the ordinance.",
                               "next": "Check the code against the city's zoning map legend."})
    if not known:
        res.unresolved.append({
            "missing": f"{j.name} zoning district of the parcel",
            "why": "The city publishes no zoning GIS layer, so it is unknown whether the parcel is M-1 (by right, "
                   "Level 2) or another district (special use / text amendment, Level 4).",
            "next": j.raw.get("permitting", {}).get("zoning_map", "Request the zoning map from the city.")})
    if radio:
        return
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
    from .client_data import dist_ft
    comp = getattr(ctx, "compound_ft", COMPOUND_FT)
    half = comp / 2
    gj = ctx.kb.get(res.jurisdiction)
    gj = gj if gj is not None and gj.kind.startswith("generic") else None
    county = ctx.kb["pottawattamie_county"]
    if res.in_ring_acres < MIN_INRING_ACRES:
        res.setback_basis = "sliver"
        _decide(res, None, "Only a sliver of this parcel is inside the ring "
                f"({res.in_ring_acres:.2f} ac); it cannot hold a {comp:.0f}x{comp:.0f} ft compound.")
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
    elif gj is not None:
        sbd = gj.raw.get("setback")
        s_cons = s_letter = dist_ft(sbd, H) if sbd else H
        basis = (f"{gj.name} (client-supplied rules): setback {s_cons:.0f} ft" if sbd else
                 f"{gj.name}: no setback given in the client rules - tower height used")
        if "setback" in gj.general:
            res.cites.append(ctx.cite_prov(gj.general["setback"]))
    elif res.jurisdiction in ctx.kb and ctx.kb[res.jurisdiction].raw.get("default_setback_ft"):
        s_cons = s_letter = ctx.kb[res.jurisdiction].raw["default_setback_ft"]
        basis = (f"{ctx.kb[res.jurisdiction].name}: district unknown - largest district yard setback "
                 f"({s_cons} ft) used; the ordinance has no tower-specific setback")
    else:
        s_cons = s_letter = H
        basis = "unknown jurisdiction - tower height used as a placeholder setback"
    res.setback_basis = basis

    area = res.fit_area if res.fit_area is not None else res.in_ring

    def base_area(setback):
        return area.intersection(res.geom.buffer(-m(max(setback, half))))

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
    elif gj is not None and (gj.raw.get("separation_buildings") or gj.raw.get("separation_dwellings")):
        # dwellings are not identified in client building files, so the dwelling distance is applied to every
        # building (conservative) unless a separate any-building distance is larger
        sep_d = max(dist_ft(gj.raw.get("separation_buildings"), H), dist_ft(gj.raw.get("separation_dwellings"), H))
        rel = bldgs
        sep_txt = f"{gj.name} client-supplied rules: {sep_d:.0f} ft from buildings (all mapped buildings treated as dwellings)"
    else:
        rel, sep_txt = [], ""
    res.cites.append(ctx.ev_buildings.id)
    sep_ft = H
    if gj is not None and rel:
        sep_ft = max(dist_ft(gj.raw.get("separation_buildings"), H), dist_ft(gj.raw.get("separation_dwellings"), H))
    near = [b["geom_utm"] for b in rel if b["geom_utm"].distance(t_letter) < m(sep_ft)]
    keep_out = unary_union(near).buffer(m(sep_ft)) if near else None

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
        relief = _answer(ctx, res.pin, "cb_relief") if res.jurisdiction == "council_bluffs" else None
        if relief and relief["value"] == "Yes":
            res.conditions.append(f"Dwelling setback within {H:.0f} ft: the Board of Adjustment is expected to reduce "
                                  f"it (client answer: {relief['source']}).")
            t_sep = t_letter
        else:
            if relief:
                _decide(res, None, f"Every candidate base point is within {H:.0f} ft of {n} dwelling(s), and the "
                                   f"Board of Adjustment will not reduce the setback (client answer: {relief['source']}).")
            elif res.jurisdiction == "council_bluffs":
                res.unresolved.append({
                    "missing": "Whether the Zoning Board of Adjustment would reduce the dwelling setback",
                    "why": f"Every candidate base point is within {H:.0f} ft of {n} dwelling footprint(s) ({sep_txt}).",
                    "next": "Pre-application meeting with Community Development; CBMC 15.31.050(D) allows the board to reduce setbacks."})
                _decide(res, "Unresolved", None)
            else:
                _decide(res, None, f"Every candidate base point is within {sep_ft:.0f} ft of {n} building footprint(s) "
                                   f"({sep_txt}).")
            return

    # Client rules of two more shapes: distance from listed districts, distance from other towers
    if gj is not None:
        t_sep = _extra_separations(ctx, res, gj, H, t_sep)
        if t_sep is None:
            return

    # Floodplain / wetlands - constraints, not prohibitions (client policy dependent)
    t_dry = t_sep
    flood_hit = flood is not None and not flood.is_empty and t_sep.intersects(flood)
    wet_hit = wet is not None and not wet.is_empty and t_sep.intersects(wet)
    if flood_hit:
        t_dry = t_dry.difference(flood)
    if wet_hit:
        t_dry = t_dry.difference(wet)
    fp = _site_answer(ctx, "flood_policy")
    if (t_dry.is_empty or t_dry.area < 1) and fp and fp["value"] == "Not allowed":
        _decide(res, None, f"The only base locations that meet zoning lie in a FEMA flood hazard area or NWI wetland, "
                           f"and the client does not build there (client policy: {fp['source']}).")
        return
    if (t_dry.is_empty or t_dry.area < 1) and fp and fp["value"] == "Allowed":
        res.conditions.append(f"The base would be in a mapped floodplain / wetland; allowed by client policy "
                              f"({fp['source']}) - budget for an elevated compound / USACE wetland review.")
        t_final = t_sep
    elif t_dry.is_empty or t_dry.area < 1:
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
        anc = _answer(ctx, res.pin, "anchors")
        if (t_guy.is_empty or t_guy.area < 1) and anc and anc["value"] == "Yes":
            res.conditions.append(f"Guy anchors need land beyond this owner's parcel; an anchor easement is available "
                                  f"(client answer: {anc['source']}).")
        elif (t_guy.is_empty or t_guy.area < 1) and anc:
            _decide(res, None, f"A guyed tower of {H:.0f} ft needs anchors about {GUY_RADIUS_FRAC * H:.0f} ft out; "
                               f"they do not fit on this owner's land and no easement is available "
                               f"(client answer: {anc['source']}).")
            return
        elif t_guy.is_empty or t_guy.area < 1:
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


RELO_FT = 300    # a registered tower this close to ring centre is the existing (relocation) site, as in the report


def _small(g) -> bool:
    return g.is_empty or g.area < 1


def _district_polys(ctx) -> list[tuple[str, object]]:
    """(district code, UTM polygon) from the client zoning map, else from the zoning column of the client parcels."""
    if getattr(ctx, "client_zoning", None):
        return [(str(f["props"].get("district") or "").strip(), f["geom_utm"]) for f in ctx.client_zoning]
    return [(str(f["props"]["CLIENT_ZONING"]).strip(), f["geom_utm"]) for f in ctx.parcels_all
            if f["props"].get("CLIENT_ZONING")]


def _extra_separations(ctx, res, j, H, area):
    """'X ft from any <listed> district' and 'X ft from other towers' (client rules workbook). Same method as the
    building separation: grow what must be kept away from by X and cut it out of the buildable area. Returns the
    area left, or None when the parcel is decided (Do not pursue) here."""
    from .client_data import dist_ft
    from .geo import to_utm
    d_ft, prot = dist_ft(j.raw.get("separation_districts"), H), set(j.raw.get("protected_districts") or ())
    if d_ft and prot:
        if "separation_districts" in j.general:
            res.cites.append(ctx.cite_prov(j.general["separation_districts"]))
        zones = _district_polys(ctx)
        names = ", ".join(sorted(prot))
        if not zones:
            res.unresolved.append({
                "missing": f"District map for the {d_ft:.0f} ft distance from {names} ({j.name})",
                "why": f"{j.name} requires {d_ft:.0f} ft from the {names} district(s), but no zoning map or district "
                       f"column was supplied, so the distance could not be measured.",
                "next": f"Upload {j.name}'s zoning map (GIS file), then generate again."})
            if not res.disposition:
                _decide(res, "Unresolved", None)
        else:
            near = [(c, g) for c, g in zones if c in prot and g.distance(area) < m(d_ft)]
            if near:
                left = area.difference(unary_union([g for _, g in near]).buffer(m(d_ft)))
                if _small(left):
                    hit = ", ".join(sorted({c for c, _ in near}))
                    own = f" The parcel itself is in {res.district}." if res.district in prot else ""
                    _decide(res, None, f"Every candidate base point is within {d_ft:.0f} ft of a {hit} district "
                                       f"({j.name} client-supplied rules: {d_ft:.0f} ft from {names}).{own}")
                    return None
                area = left
    t_ft = dist_ft(j.raw.get("separation_towers"), H)
    if t_ft:
        if "separation_towers" in j.general:
            res.cites.append(ctx.cite_prov(j.general["separation_towers"]))
        if (getattr(ctx, "sources", {}).get("asr") or {}).get("status") == "failed":
            res.unresolved.append({
                "missing": f"Distance from other towers ({t_ft:.0f} ft, {j.name})",
                "why": "The FCC tower registrations could not be read, so the distance to other towers is unknown.",
                "next": "Generate again later, or check the FCC ASR map by hand."})
            if not res.disposition:
                _decide(res, "Unresolved", None)
            return area
        res.cites.append(ctx.ev_asr.id)
        towers = sorted(ctx.towers, key=lambda t: t["dist_ft"])
        relo = towers[0] if towers and towers[0]["dist_ft"] <= RELO_FT else None
        pts = [(t, to_utm(Point(t["lon"], t["lat"]))) for t in towers]
        others = [(t, p) for t, p in pts if t is not relo and p.distance(area) < m(t_ft)]
        left = area.difference(unary_union([p for _, p in others]).buffer(m(t_ft))) if others else area
        if _small(left):
            regs = ", ".join(f"ASR {t['reg']}" for t, _ in others[:3])
            _decide(res, None, f"Every candidate base point is within {t_ft:.0f} ft of {len(others)} registered "
                               f"tower(s) ({regs}; {j.name} client-supplied rules).")
            return None
        if relo is not None:
            rp = next(p for t, p in pts if t is relo)
            if rp.distance(left) < m(t_ft):
                left2 = left.difference(rp.buffer(m(t_ft)))
                if _small(left2):
                    res.unresolved.append({
                        "missing": f"Whether the tower being replaced counts for the {t_ft:.0f} ft tower distance",
                        "why": f"The only tower within {t_ft:.0f} ft of every buildable point is the existing site "
                               f"(ASR {relo['reg']}, {relo['dist_ft']} ft from ring centre), which this new tower is "
                               f"meant to replace.",
                        "next": f"Ask {j.name} whether the distance applies to a tower that will be removed."})
                    if not res.disposition:
                        _decide(res, "Unresolved", None)
                    return left
                res.conditions.append(f"Kept {t_ft:.0f} ft from the existing tower (ASR {relo['reg']}) as well, "
                                      f"although it is the site being replaced ({j.name} client-supplied rules).")
                left = left2
        area = left
    return area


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
