"""Write the Desktop Audit .docx. Layout follows the client's most recent DA template (TI-OPP-43986, 2026-05-02):
header -> recommendation -> summary -> site map -> zoning (list of jurisdictions with a level each, overall
recommendation, then per jurisdiction: ordinance link, requirements, evaluation, building/ancillary permits,
entitlement timeframe, contacts, zoning map) -> State of Iowa -> street/topo -> parcels -> towers -> flood ->
wetlands. Added for the assignment: Application to the proposal (CONSTRAINT/PROHIBITION), Unresolved Issues,
per-parcel dispositions and the Evidence appendix. Citations [E#] resolve to the Evidence appendix."""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Inches, RGBColor

from . import analysis
from .pipeline import LEVEL_LABEL

PROP_CLASS = {"A": "agricultural", "R": "residential", "C": "commercial", "I": "industrial", "E": "exempt/public",
              "M": "multi-residential", "X": "exempt"}
# The client's DA template words the levels differently from the assignment brief; both are shown.
TEMPLATE_LEVEL = {1: "no zoning", 2: "administrative / building permit only",
                  3: "site plan review with meeting or typical CUP",
                  4: "variance, rezoning, text amendment, or difficult CUP process"}


def _level_text(lvl):
    if not lvl:
        return "Unknown - see Unresolved Issues"
    return f"{LEVEL_LABEL[lvl]} (client template wording: {lvl} - {TEMPLATE_LEVEL[lvl]})"


DISP_FILL = {"Pursue": "D9F2E1", "Unresolved": "FFF3C4", "Do not pursue": "F8D7D2"}


# ------------------------------------------------------------------ docx helpers
def _shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), hexcolor)
    tcPr.append(shd)


def _table(doc, header, rows, widths=None, font=8, fills=None):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        run = c.paragraphs[0].add_run(h); run.bold = True; run.font.size = Pt(font)
        _shade(c, "D9E2F3")
    for ri, r in enumerate(rows):
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run("" if v is None else str(v)); run.font.size = Pt(font)
            if fills and fills[ri]:
                _shade(cells[i], fills[ri])
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Inches(w)
    return t


def _h(doc, text, level=1):
    p = doc.add_heading(text, level=level)
    return p


def _p(doc, text="", bold_prefix=None, size=10, italic=False):
    p = doc.add_paragraph()
    if bold_prefix:
        r = p.add_run(bold_prefix); r.bold = True; r.font.size = Pt(size)
    r = p.add_run(text); r.font.size = Pt(size); r.italic = italic
    return p


def _bullet(doc, text, size=9):
    p = doc.add_paragraph(style="List Bullet")
    r = p.add_run(text); r.font.size = Pt(size)
    return p


def _img(doc, path, width=6.3):
    if path and Path(path).exists():
        doc.add_picture(path, width=Inches(width))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER


# ------------------------------------------------------------------ narrative builders
def _summary_text(ctx):
    rs = ctx.results
    parts = []
    near = [t for t in ctx.towers if t["dist_ft"] <= 300]
    if near:
        t = near[0]
        parts.append(f"The relo tower appears to be a {t['overall_agl_ft']}' registered {t['type'].lower()} owned by "
                     f"{t['owner']}, ASR Number {t['reg']}, {t['dist_ft']} ft from ring centre [{ctx.ev_asr.id}].")
    else:
        parts.append(f"No FCC-registered structure lies within 300 ft of ring centre; the existing site may be "
                     f"unregistered (under 200 ft and not near an airport) [{ctx.ev_asr.id}].")
    acres = Counter()
    for r in rs:
        acres[PROP_CLASS.get(r.prop_class, r.prop_class or "unclassified")] += r.in_ring_acres
    tot = sum(acres.values()) or 1
    mix = ", ".join(f"{k} {100 * v / tot:.0f}%" for k, v in acres.most_common(4))
    parts.append(f"The ring touches {len(rs)} parcels; by assessor property class the in-ring land is {mix} "
                 f"[{ctx.ev_parcels.id}].")
    if ctx.elev:
        lo = min(e[2] for e in ctx.elev); hi = max(e[2] for e in ctx.elev)
        parts.append(f"Ground elevation varies {hi - lo:,.0f} ft across the ring ({lo:,.0f}-{hi:,.0f} ft) [{ctx.ev_elev.id}].")
    sfha = [f for f in ctx.flood if (f['props'].get('FLD_ZONE') or '') in analysis.SFHA_ZONES]
    if sfha:
        from shapely.ops import unary_union
        share = 100 * unary_union([f["geom_utm"] for f in sfha]).intersection(ctx.ring_utm).area / ctx.ring_utm.area
        parts.append(f"About {share:.0f}% of the ring is FEMA special flood hazard area [{ctx.ev_flood.id}].")
    else:
        parts.append(f"No FEMA special flood hazard area is mapped in the ring [{ctx.ev_flood.id}].")
    if ctx.wetlands:
        parts.append(f"NWI maps {len(ctx.wetlands)} wetland polygon(s) in/near the ring [{ctx.ev_wetlands.id}].")
    else:
        parts.append(f"NWI maps no wetlands in the ring [{ctx.ev_wetlands.id}].")
    d = Counter(r.disposition for r in rs)
    parts.append(f"Dispositions: {d.get('Pursue', 0)} Pursue, {d.get('Unresolved', 0)} Unresolved, "
                 f"{d.get('Do not pursue', 0)} Do not pursue.")
    return " ".join(parts)


def _group_by_letter(rs):
    g = defaultdict(list)
    for r in rs:
        g[r.letter].append(r)
    return sorted(g.items(), key=lambda kv: (len(kv[0]), kv[0]))


def build(ctx, maps: dict, out_path: Path) -> Path:
    row, H = ctx.row, ctx.tower_h
    doc = Document()
    st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10)
    for s in doc.sections:
        s.left_margin = s.right_margin = Inches(0.7); s.top_margin = s.bottom_margin = Inches(0.6)

    t = doc.add_paragraph(); t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run("TINLAM INFRASTRUCTURE\nDESKTOP AUDIT"); r.bold = True; r.font.size = Pt(16)
    _p(doc, "Generated by the desktop-audit prototype. Bracketed tags such as [E3] point to the Evidence appendix. "
            "Statements marked 'Interpretation' are conclusions drawn from the cited evidence, not facts in the sources.",
       size=8, italic=True)

    centre_parcel = next((x for x in ctx.results if x.geom.contains(ctx.center_utm)), None)
    addr = (centre_parcel.site_address if centre_parcel and centre_parcel.site_address else
            "No situs address on the ring-centre parcel")
    filled = getattr(ctx, "ev_filled", {}) or {}
    fill = lambda k: f" (blank in sheet; from client DA [{filled[k].id}])" if k in filled else ""  # noqa: E731
    hdr = [("To:", f"Tinlam Infrastructure {row.opp_id}", "Date:", ctx.run_date),
           ("FA Number:", row.fa_number, "Coordinates:", f"{row.lat:.6f}, {row.lon:.6f}{fill('lat')}{fill('lon')}"),
           ("Address:", addr, "Tinlam Region:", row.tinlam_region),
           ("Customer Market:", row.customer_market, "Customer Region:", row.customer_region.title()),
           ("Search Radius:", f"{row.radius_ft:,.0f}'{fill('radius_ft')}", "Requested Rad:", f"{row.rad_ft:,.0f}'{fill('rad_ft')}"),
           ("Assumed tower height:", f"{H:,.0f}' ({analysis.tower_type(H)}) [{ctx.ev_assumptions.id}]", "", "")]
    tb = doc.add_table(rows=0, cols=4); tb.style = "Table Grid"
    for a, b, c, d in hdr:
        cells = tb.add_row().cells
        for i, v in enumerate((a, b, c, d)):
            cells[i].text = ""; rr = cells[i].paragraphs[0].add_run(str(v)); rr.font.size = Pt(9); rr.bold = i in (0, 2)
    _p(doc, f"Header values come from the tranche input [{ctx.ev_input.id}]; address from the county parcel record "
            f"[{ctx.ev_parcels.id}].", size=7, italic=True)

    # ---------------------------------------------------------- recommendation
    _h(doc, "Recommendation", 1)
    rec = ctx.recommendation
    box = lambda on: "__X__" if on else "_____"  # noqa: E731
    _p(doc, f"{box(rec['proceed'])} Proceed to SCIP", size=10)
    _p(doc, f"{box(not rec['proceed'])} Do not proceed to SCIP because:", size=10)
    for reason in ("Preclusive Zoning", "No parcels that meet zoning requirements", "No parcels with space available for a tower",
                   "Terrain in the search area unsuitable for towers (e.g., mountainous areas or wetlands)", "Other"):
        on = (not rec["proceed"]) and rec["reason"] == reason
        _p(doc, f"      {box(on)} {reason}" + (f": {rec['summary']}" if on and reason == "Other" else ""), size=9)
    _p(doc, rec["summary"] + ".", bold_prefix="Basis: ", size=9)

    # ---------------------------------------------------------- summary
    _h(doc, "Summary Area Review", 1)
    _p(doc, _summary_text(ctx), size=9)
    if ctx.warnings:
        _p(doc, "Data warnings: " + "; ".join(ctx.warnings), size=8, italic=True)
    _h(doc, "Site Map", 2); _img(doc, maps.get("site"))

    # ---------------------------------------------------------- zoning
    _zoning_section(doc, ctx, maps)

    # ---------------------------------------------------------- street / topo
    _h(doc, "Street Map", 1); _img(doc, maps.get("street"))
    _h(doc, "Topo Map", 1); _img(doc, maps.get("topo"))
    if ctx.elev:
        lo = min(e[2] for e in ctx.elev); hi = max(e[2] for e in ctx.elev)
        _p(doc, f"USGS 3DEP point samples ({len(ctx.elev)} points) range from {lo:,.0f} to {hi:,.0f} ft "
                f"[{ctx.ev_elev.id}]. Where a Pursue parcel's closest buildable point sits well below ring centre, "
                f"the parcel notes give the taller tower needed to keep the antenna elevation (training guidance).",
           size=9)

    # ---------------------------------------------------------- parcels
    _parcel_section(doc, ctx, maps)

    # ---------------------------------------------------------- towers
    _h(doc, "Search Ring with existing ASR Towers", 1); _img(doc, maps.get("towers_ring"))
    _h(doc, "Search Ring and 2-Mile Radius Map with existing ASR Towers", 1); _img(doc, maps.get("towers_2mi"))
    _h(doc, "Existing Towers", 2)
    half = [t for t in ctx.towers if t["dist_ft"] <= 2640]
    _p(doc, f"There are currently {len(ctx.towers)} registered structure(s) within a 2-mile (3.2 km) radius and "
            f"{len(half)} within 0.5 mile, excluding dismantled/terminated registrations [{ctx.ev_asr.id}].", size=9)
    if ctx.towers:
        _table(doc, ["ASR #", "Owner", "Type", "Overall AGL (ft)", "Status", "Distance (ft)", "Address"],
               [[t["reg"], t["owner"], t["type"], t["overall_agl_ft"], t["status"], f"{t['dist_ft']:,}",
                 f"{t['address']}, {t['city']}"] for t in ctx.towers], font=7)
    _p(doc, "Collocation note: Iowa Code 8C.3(2)(c) and the local ordinances require a sworn explanation of why "
            "collocation on these structures was not chosen (see Zoning).", size=8, italic=True)

    # ---------------------------------------------------------- flood / wetlands
    _h(doc, "Flood Plain Map & Legend", 1); _img(doc, maps.get("flood"))
    zones = Counter((f["props"].get("FLD_ZONE"), f["props"].get("ZONE_SUBTY")) for f in ctx.flood)
    _p(doc, "FEMA NFHL zones intersecting the area: " + (", ".join(f"{z} ({s or '-'})" for (z, s) in zones) or "none mapped")
       + f" [{ctx.ev_flood.id}].", size=9)
    _h(doc, "Wetlands Map", 1); _img(doc, maps.get("wetlands"))
    wt = Counter(f["props"].get("WETLAND_TYPE") for f in ctx.wetlands)
    _p(doc, "NWI wetland types: " + (", ".join(f"{k} x{v}" for k, v in wt.items()) or "none mapped") +
       f" [{ctx.ev_wetlands.id}]. NWI is a planning-level inventory; a field delineation is needed before construction.",
       size=9)

    # ---------------------------------------------------------- assumptions + evidence
    _h(doc, "Assumptions", 1)
    for a in [
        f"Tower height = Requested RAD + {analysis.TOWER_ADD_FT} ft = {H:.0f} ft; lightning rod not included. Type assumed "
        f"{analysis.tower_type(H)} (monopole <200 ft, self-support 200-299 ft, guyed >=300 ft).",
        f"Compound: {analysis.COMPOUND_FT} x {analysis.COMPOUND_FT} ft lease area centred on the tower; the tower base must "
        f"lie inside the ring; the compound must lie inside the parcel.",
        "County setback (§8.004.220.12) is measured to the manufacturer's designed fall distance. Without a design, the "
        "conservative case uses the full tower height; the 'fall-zone letter' case uses the district yard setback "
        "(largest of front/side/rear/road-abutting, since yard orientation is unknown).",
        "Separation: 2024 county building footprints stand in for 'dwellings or structures' (county) and, on parcels "
        "with an assessed dwelling value, for 'residential dwellings' (Council Bluffs).",
        f"Guyed towers: anchors at {int(analysis.GUY_RADIUS_FRAC * 100)}% of tower height must fit on land of the same owner.",
        "Access: assumed available from the nearest public road; not tested.",
        "Closest buildable point = the point of the buildable area nearest ring centre (RF preference proxy).",
    ]:
        _bullet(doc, a)
    _h(doc, "Evidence", 1)
    _table(doc, ["ID", "Kind", "Title", "Source", "Locator", "Quote / values", "Retrieved", "Quote verified"],
           [[e.id, e.kind, e.title, e.source, e.locator, e.quote, e.retrieved,
             "" if e.verified is None else ("yes" if e.verified else "NO")] for e in ctx.ev.items], font=6)
    doc.save(out_path)
    return out_path


def _zoning_section(doc, ctx, maps):
    H = ctx.tower_h
    kb = ctx.kb
    _h(doc, "Zoning Requirements", 1)
    _h(doc, "List of Jurisdictions", 2)
    for j in ctx.jurisdictions:
        _p(doc, j["label"], size=10)
    for j in ctx.jurisdictions:
        _p(doc, _level_text(j["level"]), bold_prefix=f"{j['label']} Zoning Level: ", size=9)
    rows = []
    for j in ctx.jurisdictions:
        dist = ", ".join(f"{k} {v:.0f}%" for k, v in j["districts"].items()) or f"district map {j.get('district_source', 'n/a')}"
        rows.append([j["label"], f"{j['share']:.0f}%", dist, f"{j['n_parcels']} / {j['n_pursue']}",
                     f"Level {j['level']}" if j["level"] else "Unknown"])
    _table(doc, ["Jurisdiction", "Share of ring", "Districts (share of that jurisdiction's part)",
                 "Parcels / Pursue", "Zoning level"], rows, font=8)
    cites = f"[{ctx.ev_municipal.id}, {ctx.ev_county_zoning.id}, {ctx.ev_cb_zoning.id}]"
    _p(doc, f"Jurisdiction from the county municipal-boundary layer; districts from the county and Council Bluffs zoning "
            f"layers, cross-checked against the zoning fields on each parcel record {cites}. The zoning level per "
            f"jurisdiction is the easiest path available to a Pursue parcel there (or to any parcel, if none is Pursue).",
       size=8, italic=True)

    # overall recommendation
    pursue = [r for r in ctx.results if r.disposition == "Pursue"]
    _h(doc, "Overall Recommendation", 2)
    if pursue:
        by = defaultdict(list)
        for r in pursue:
            by[(r.jurisdiction, r.district, r.permission)].append(r.letter)
        lines = []
        for (jk, dcode, perm), letters in by.items():
            jname = kb[jk].name if jk in kb else jk
            path = "by right (building permit + application package)" if perm == "by_right" else "conditional use permit"
            lines.append(f"{jname}, {dcode}: {path} - parcels {', '.join(sorted(set(letters), key=lambda x: (len(x), x)))}")
        _p(doc, f"The search ring should be explored for a {H:.0f} ft tower. " + "; ".join(lines) + ".", size=9)
        focus = sorted({(r.level or 9, r.jurisdiction) for r in pursue})
        if len({jk for _, jk in focus}) < len(ctx.jurisdictions):
            others = [j["label"] for j in ctx.jurisdictions if j["key"] not in {jk for _, jk in focus}]
            _p(doc, f"Interpretation: focus on {', '.join(kb[jk].name for _, jk in focus if jk in kb)}; no parcel in "
                    f"{', '.join(others)} clears every test (see that jurisdiction's section and Unresolved Issues).",
               size=9, italic=True)
    else:
        _p(doc, f"No parcel clears every test for a {H:.0f} ft tower. {ctx.recommendation['summary']}.", size=9)
    if any(r.permission == "by_right" for r in pursue) and any(r.permission == "conditional" for r in ctx.results):
        _p(doc, "Interpretation: prefer by-right parcels - they avoid a public hearing.", size=9, italic=True)

    for j in ctx.jurisdictions:
        jk = j["key"]
        if jk == "pottawattamie_county":
            _county_block(doc, ctx, j)
        elif jk == "council_bluffs":
            _cb_block(doc, ctx, j)
        elif jk in ctx.kb:
            _city_block(doc, ctx, j)
        else:
            _h(doc, j["label"], 2)
            _p(doc, "This municipality is not in the knowledge base. Its zoning cannot be determined by this tool; "
                    "see Unresolved Issues.", size=9)
    _state_block(doc, ctx)
    _faa_block(doc, ctx)
    _unresolved_block(doc, ctx)
    _h(doc, "Zoning Map", 2); _img(doc, maps.get("zoning"))
    _p(doc, "Each parcel outline on the zoning map carries the same letter as the parcel table; the district per parcel "
            "is listed in the parcel table (spatial layer and parcel-record field shown when they differ).", size=8, italic=True)


def _req_table(doc, rows):
    _table(doc, ["Requirement", "What the source says", "Source"], rows, widths=[1.3, 4.0, 1.4], font=8)


def _jur_intro(doc, ctx, jrow, j, how):
    """Heading, ordinance link and the narrative paragraph that opens each jurisdiction in the client template."""
    _h(doc, j.name, 2)
    alt = "; ".join(f"same text also verified in {a['url']} ({a.get('result', '')})" for a in j.source.get("also_verified", []) or [])
    _p(doc, f"{j.source['title']} - {j.source['url']} (retrieved {j.source.get('retrieved', '?')})" + (f"; {alt}" if alt else "") + ".",
       bold_prefix="Ordinance Link: ", size=9)
    dist = ", ".join(f"{k} ({v:.0f}%)" for k, v in jrow["districts"].items())
    _p(doc, f"About {jrow['share']:.0f}% of the search ring is in {j.name}"
            + (f"; districts in that part: {dist}" if dist else "; the zoning districts are not published as GIS data")
            + f". {how}", bold_prefix=f"{j.name} Zoning Requirements: ", size=9)


def _template_tail(doc, ctx, j, level, other=""):
    """Evaluation / permits / timeframe / contacts / zoning map - the fixed fields of the client template."""
    pm = j.raw.get("permitting", {})
    _p(doc, pm.get("overlays", "None identified."), bold_prefix="Overlay Districts: ", size=9)
    _p(doc, other or "None beyond the requirements above.", bold_prefix="Other Relevant Requirements: ", size=9)
    _p(doc, "", bold_prefix="Evaluation:", size=9)
    _p(doc, pm.get("height_eval", "-"), bold_prefix="    Height Restrictions: ", size=9)
    _p(doc, pm.get("setbacks_eval", "-"), bold_prefix="    Setbacks: ", size=9)
    _p(doc, pm.get("building_permit", "-"), bold_prefix="Building Permit Requirements: ", size=9)
    _p(doc, pm.get("ancillary", "-"), bold_prefix="Ancillary Permits Requirements: ", size=9)
    _p(doc, pm.get("timeframe", "-") + f" [{ctx.cite_prov(ctx.kb['iowa_8c'].provision('ia_8c4_150'))}]",
       bold_prefix="Entitlement Timeframe: ", size=9)
    _p(doc, "", bold_prefix="Zoning and Building Permit Contacts:", size=9)
    for ct in j.contacts:
        _p(doc, f"{ct['text']} ({ct['status']})", bold_prefix=f"    {ct['role']}: ", size=9)
    _p(doc, pm.get("zoning_map", "-"), bold_prefix="Zoning Map: ", size=9)
    _p(doc, _level_text(level), bold_prefix="Zoning Level: ", size=9)
    _p(doc, "Permit, timeframe and contact lines are practitioner estimates carried over from the client's prior DAs "
            "for this jurisdiction (not ordinance text); confirm with staff before relying on them.", size=7, italic=True)


def _county_block(doc, ctx, jrow):
    H = ctx.tower_h
    j = ctx.kb["pottawattamie_county"]
    g = j.general
    c = ctx.cite_prov
    _jur_intro(doc, ctx, jrow, j, "Towers are addressed in Section 8.004.220 Placement of Towers and Antennas and in each "
                                  "district's list of principal and conditional uses.")
    dists = sorted({r.district for r in ctx.results if r.jurisdiction == "pottawattamie_county" and r.district})
    rows = []
    for dcode in dists:
        d = j.districts.get(dcode)
        if not d:
            rows.append([f"Use permission - {dcode}", "District not in knowledge base.", "-"])
            continue
        if not d.get("listed"):
            rows.append([f"Use permission - {dcode}", d.get("note", "Towers not listed."), "full-text scan"])
            continue
        if d.get("by_right_prov"):
            rows.append([f"Use permission - {dcode}", d["by_right_prov"].anchor, c(d["by_right_prov"])])
        if d.get("conditional_prov"):
            rows.append([f"Conditional - {dcode}", d["conditional_prov"].anchor, c(d["conditional_prov"])])
        sb = d.get("setbacks") or {}
        txt = f"Front {sb.get('front')} ft, side {sb.get('side')} ft, rear {sb.get('rear')} ft" + \
              (f", road-abutting {sb['road']} ft" if sb.get("road") else "")
        rows.append([f"Yard setbacks - {dcode}", txt + f" (§{sb.get('section')}).",
                     c(d["setbacks_prov"]) if d.get("setbacks_prov") else f"§{sb.get('section')} p.{sb.get('page')}"])
    rows += [
        ["Approval process", g["county_220_intro"].anchor, c(g["county_220_intro"])],
        ["Tower setback", g["county_220_12"].anchor, c(g["county_220_12"])],
        ["Separation", g["county_220_13"].anchor, c(g["county_220_13"])],
        ["Collocation", g["county_220_06"].anchor, c(g["county_220_06"])],
        ["Design", g["county_220_11"].anchor, c(g["county_220_11"])],
        ["Fencing", g["county_220_14"].anchor, c(g["county_220_14"])],
        ["Airport", g["county_220_10"].anchor, c(g["county_220_10"])],
        ["Emergency comms", g["county_220_15"].anchor, c(g["county_220_15"])],
    ]
    _h(doc, "Relevant requirements", 3); _req_table(doc, rows)

    _h(doc, "Application to the proposal", 3)
    res = [r for r in ctx.results if r.jurisdiction == "pottawattamie_county"]
    for dcode in dists:
        d = j.districts.get(dcode) or {}
        if not d.get("listed", False):
            rs = [r for r in res if r.district == dcode]
            _bullet(doc, f"{dcode}: PROHIBITION (not a listed use) - towers are not listed in this district; "
                         f"{len(rs)} parcel(s) excluded unless rezoned.")
        elif H <= d.get("by_right_max_ft", 0):
            _bullet(doc, f"{dcode}: CONSTRAINT, not a prohibition - a {H:.0f} ft tower is a principal use (cap "
                         f"{d['by_right_max_ft']} ft) -> Level 2 admin review via building permit with the §8.004.220 package.")
        else:
            _bullet(doc, f"{dcode}: CONSTRAINT - a {H:.0f} ft tower exceeds the {d.get('by_right_max_ft', 0)} ft by-right "
                         f"threshold, so it needs a conditional use permit from the Board of Adjustment -> Level 4.")
    if H > 50:
        _bullet(doc, f"Setback: the ordinance ties the setback to the designed fall distance. Interpretation: with no "
                     f"fall-zone letter the safe assumption is {H:.0f} ft from every lot line; with an engineered "
                     f"breakpoint design the setback drops toward the district yard setback. Parcels that only work with "
                     f"the letter carry that condition.")
    _bullet(doc, f"Separation: the base must be at least {H:.0f} ft from dwellings or structures other than the tower's "
                 f"own; tested against 2024 building footprints [{ctx.ev_buildings.id}].")
    _template_tail(doc, ctx, j, jrow["level"], other="The full 8.004.220 application package (site plan, structural "
                   "report, FCC licence, line-of-sight analysis, removal agreement, airport approval, sheriff letter).")


def _cb_block(doc, ctx, jrow):
    H = ctx.tower_h
    j = ctx.kb["council_bluffs"]
    g = j.general
    c = ctx.cite_prov
    _jur_intro(doc, ctx, jrow, j, "Towers are addressed in Chapter 15.31 Communication Towers; a tower needs a conditional "
                                  "use permit in every district.")
    rows = [
        ["Use permission", g["cb_020_applicability"].anchor, c(g["cb_020_applicability"])],
        ["Approval body", g["cb_050_boa"].anchor, c(g["cb_050_boa"])],
        ["Height limit", "200 ft maximum (same passage).", c(g["cb_020_applicability"])],
        ["Setback - dwellings", g["cb_050_res_setback"].anchor, c(g["cb_050_res_setback"])],
        ["Setback - other lots", g["cb_050_lot_setback"].anchor, c(g["cb_050_lot_setback"])],
        ["Setback relief", g["cb_050_reduce"].anchor, c(g["cb_050_reduce"])],
        ["Collocation", g["cb_050_colo"].anchor, c(g["cb_050_colo"])],
        ["Application package", g["cb_040_siteplan"].anchor, c(g["cb_040_siteplan"])],
        ["Emergency comms", g["cb_020_sheriff"].anchor, c(g["cb_020_sheriff"])],
        ["Permit expiry", g["cb_060_void"].anchor, c(g["cb_060_void"])],
    ]
    _h(doc, "Relevant requirements", 3); _req_table(doc, rows)
    _h(doc, "Application to the proposal", 3)
    if H <= 200:
        _bullet(doc, f"CONSTRAINT, not a prohibition: a {H:.0f} ft tower is allowed in any district, but only with a "
                     f"conditional use permit decided by the Zoning Board of Adjustment -> Level 4.")
    else:
        _bullet(doc, f"PROHIBITION at the requested height: {H:.0f} ft exceeds the 200 ft cap in CBMC 15.31.020. A height "
                     f"variance or a tower of 200 ft or less would be required; parcels in the city are marked Do not pursue.")
    _bullet(doc, f"Setback from dwellings = {H:.0f} ft (100% of height), tested against building footprints on parcels with "
                 f"an assessed dwelling value [{ctx.ev_buildings.id}, {ctx.ev_parcels.id}]; the board may reduce it.")
    dists = Counter(r.district for r in ctx.results if r.jurisdiction == "council_bluffs")
    _bullet(doc, "Districts in the ring: " + ", ".join(f"{k} ({v} parcels)" for k, v in dists.items()) +
                 ". Interpretation: residential districts are legally eligible but face the strongest neighbour opposition "
                 "at the CUP hearing; agricultural, industrial or commercial parcels are the practical first choice.")
    _bullet(doc, "Interpretation: the chapter sets no tower-separation or collocation test, which leaves the board wide "
                 "latitude; Iowa Code 8C limits what it may consider (see State of Iowa).")
    _template_tail(doc, ctx, j, jrow["level"] or 4)


def _city_block(doc, ctx, jrow):
    """A city whose rules are in the KB but whose district map is not public (e.g. Oakland)."""
    H = ctx.tower_h
    j = ctx.kb[jrow["key"]]
    g = j.general
    c = ctx.cite_prov
    _jur_intro(doc, ctx, jrow, j, "The ordinance has no wireless-facility chapter. Towers appear as a by-right use in M-1 "
                                  "only, and 'Radio tower or broadcasting station' is a City Council special use in any district.")
    rows = [[p.topic, p.anchor, c(p)] for p in g.values()]
    _h(doc, "Relevant requirements", 3); _req_table(doc, rows)
    _h(doc, "Application to the proposal", 3)
    n = sum(1 for r in ctx.results if r.jurisdiction == jrow["key"])
    _bullet(doc, "M-1: CONSTRAINT, not a prohibition - towers are a permitted use; Section 6 exempts towers from height "
                 "limits -> Level 2 (building permit).")
    _bullet(doc, "C-1: PROHIBITION as a permitted use (item 52 excludes towers) - only the special use or a text "
                 "amendment could allow it -> Level 4.")
    _bullet(doc, f"All other districts (AG, R-1, R-2, R-3, R-1M, CBD): CONSTRAINT if the Council treats a {H:.0f} ft "
                 "cellular tower as a 'Radio tower' special use (Planning & Zoning Commission recommendation + Council "
                 "public hearing + ordinance) -> Level 4; PROHIBITION without a text amendment if it does not.")
    _bullet(doc, "Residential districts: Section 5.B bars a commercial special use unless limited in duration or compatible "
                 "with the Land Use Plan - expect denial on residential land.")
    _bullet(doc, f"The city publishes no zoning GIS, so the district of each of the {n} parcel(s) here is unknown; they are "
                 "Unresolved until the map is obtained. Interpretation: unless the map shows M-1 land in the ring, the "
                 "unincorporated part of the ring is the better place to look.")
    _template_tail(doc, ctx, j, jrow["level"] or 4,
                   other="No tower-specific standards (no fall zone, separation, collocation or design rules); the "
                         "Council may attach conditions to a special use.")


def _state_block(doc, ctx):
    j = ctx.kb["iowa_8c"]
    c = ctx.cite_prov
    _h(doc, "State of Iowa - Iowa Code Chapter 8C (Cell Siting Act)", 2)
    _p(doc, j.source["url"], bold_prefix="Statute: ", size=9)
    _req_table(doc, [[p.topic, p.anchor, c(p)] for p in j.general.values()])
    _p(doc, "Interpretation: the county and city may not judge the application on alternative sites or force "
            "collocation options, but must receive a sworn explanation of why collocation was not chosen. The 150-day "
            "clock runs from a complete application.", size=9, italic=True)


def _faa_block(doc, ctx):
    _h(doc, "Airports / FAA", 2)
    if not ctx.airport_flags:
        _p(doc, f"No public-use airport within 20,000 ft of ring centre and tower under 200 ft [{ctx.ev_airports.id}].", size=9)
    for f in ctx.airport_flags:
        _bullet(doc, f"{f['airport']}: {f['text']} [{ctx.ev_airports.id}]")
    _p(doc, "Screening uses airport reference points, not runway ends; confirm with the FAA Notice Criteria Tool "
            "(https://oeaaa.faa.gov/oeaaa/external/gisTools/gisAction.jsp?action=showNoNoticeRequiredToolForm).",
       size=8, italic=True)


def _unresolved_block(doc, ctx):
    _h(doc, "Unresolved Issues", 2)
    rows = [[u["missing"], u["why"], u["next"], "site"] for u in ctx.site_unresolved]
    agg = defaultdict(list)
    for r in ctx.results:
        for u in r.unresolved:
            agg[(u["missing"], u["next"])].append((r.letter, u["why"]))
    for (missing, nxt), items in agg.items():
        letters = sorted({x[0] for x in items}, key=lambda s: (len(s), s))
        rows.append([missing, items[0][1], nxt, "parcels " + ", ".join(letters)])
    if rows:
        _table(doc, ["Missing fact", "Why it matters / effect on recommendation", "Next step", "Applies to"], rows, font=8)
    else:
        _p(doc, "None.", size=9)


def _parcel_section(doc, ctx, maps):
    _h(doc, "Parcel Map", 1)
    _img(doc, maps.get("parcels"))
    _p(doc, f"All {len(ctx.results)} parcels intersecting the ring are listed. Same owner = same letter; letters run "
            f"clockwise from north. Parcel data from the county assessor GIS [{ctx.ev_parcels.id}].", size=8, italic=True)
    rows, fills = [], []
    for letter, rs in _group_by_letter(ctx.results):
        for r in rs:
            dist = r.district
            ds = r.district_sources
            if ds.get("spatial") and ds.get("parcel_attr") and ds["spatial"] != ds["parcel_attr"]:
                dist += f" (parcel record says {ds['parcel_attr']})"
            juris = {"pottawattamie_county": "County", "council_bluffs": "Council Bluffs"}.get(r.jurisdiction, r.city)
            rows.append([letter, r.owner, r.pin, r.site_address or "N/A", r.owner_address,
                         f"{r.acres:,.2f} / {r.in_ring_acres:,.2f}", f"{juris} {dist}", r.disposition])
            fills.append(DISP_FILL.get(r.disposition))
    _table(doc, ["Ltr", "Owner", "PIN", "Property address", "Owner address", "Acres total / in ring",
                 "Jurisdiction / district", "Disposition"], rows, font=7, fills=fills)

    _h(doc, "Parcel dispositions and basis", 2)
    order = {"Pursue": 0, "Unresolved": 1, "Do not pursue": 2}
    for letter, rs in _group_by_letter(ctx.results):
        for r in sorted(rs, key=lambda x: order.get(x.disposition, 3)):
            p = doc.add_paragraph()
            run = p.add_run(f"{letter}. {r.owner} - PIN {r.pin} - {r.disposition.upper()}"); run.bold = True; run.font.size = Pt(9)
            if r.disposition == "Do not pursue":
                run.font.color.rgb = RGBColor(0xA0, 0x20, 0x10)
            elif r.disposition == "Pursue":
                run.font.color.rgb = RGBColor(0x1E, 0x6B, 0x34)
            cites = " ".join(f"[{x}]" for x in dict.fromkeys(r.cites))
            for reason in r.reasons:
                _bullet(doc, "Evidence: " + reason, size=8)
            if r.disposition != "Do not pursue" and r.candidate_area_sqft:
                cp = r.candidate_pt
                from .geo import to_wgs
                w = to_wgs(cp) if cp is not None else None
                loc = f" closest buildable point {w.y:.5f}, {w.x:.5f}" if w is not None else ""
                elev = f", ground {r.candidate_elev_ft:,.0f} ft" if r.candidate_elev_ft else ""
                _bullet(doc, f"Evidence: buildable area for the tower base after setbacks ({r.setback_ft:.0f} ft; "
                             f"{r.setback_basis}) and separation = {r.candidate_area_sqft / 43560:,.2f} ac;{loc}{elev}.", size=8)
            for cnd in r.conditions:
                _bullet(doc, "Condition: " + cnd, size=8)
            for u in r.unresolved:
                _bullet(doc, f"Unresolved: {u['missing']} - {u['why']} Next: {u['next']}", size=8)
            concl = {"Pursue": "Interpretation: evidence supports further investigation under the conditions above.",
                     "Do not pursue": "Interpretation: a material constraint supports exclusion.",
                     "Unresolved": "Interpretation: cannot be decided until the missing fact above is resolved."}[r.disposition]
            _bullet(doc, concl + f" Sources: {cites}", size=8)
