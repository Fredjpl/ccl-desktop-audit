"""Write the Desktop Audit .docx. Layout follows the client's most recent DA template (TI-OPP-43986, 2026-05-02):
header -> recommendation -> summary -> site map -> zoning (list of jurisdictions with a level each, overall
recommendation, then per jurisdiction: ordinance link, requirements, evaluation, building/ancillary permits,
entitlement timeframe, contacts, zoning map) -> State of Iowa -> street/topo -> parcels -> towers -> flood ->
wetlands. Added for the assignment: Application to the proposal (CONSTRAINT/PROHIBITION), Unresolved Issues,
per-parcel dispositions and the Evidence appendix. Citations [E#] resolve to the Evidence appendix."""
from __future__ import annotations

import re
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
from .ranking import BORDERS_RELO_BONUS as RANK_BORDERS, WEIGHTS as RANK_WEIGHTS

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


USABLE_IN = 7.1   # page width 8.5 in minus 0.7 in margins


def _fix_widths(t, widths):
    """Fixed table layout: Word otherwise auto-fits columns to their longest word and squeezes text columns."""
    t.autofit = False
    tblPr = t._tbl.tblPr
    lay = OxmlElement("w:tblLayout"); lay.set(qn("w:type"), "fixed"); tblPr.append(lay)
    grid = t._tbl.tblGrid
    for gc, w in zip(grid.findall(qn("w:gridCol")), widths):
        gc.set(qn("w:w"), str(int(w * 1440)))
    for row in t.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Inches(w)


# ------------------------------------------------------------------ internal links
# Every evidence ID (E#) and common-note code (N#) written anywhere in the report becomes a link to its row in the
# Evidence appendix / Common notes table (Word: Ctrl+Click, then Alt+Left to return; links survive PDF export).
_LINKS = {"next_id": 1}
_REF = re.compile(r"(?<![A-Za-z0-9])([EN]\d+)(?![0-9])")
LINK_RGB = RGBColor(0x1F, 0x4E, 0x9A)


def _anchor(code):
    return ("ev_" if code.startswith("E") else "note_") + code


def _runs(para, text, size, bold=False, italic=False, link=True):
    """Add text to a paragraph; known E#/N# references become internal hyperlinks."""
    text = "" if text is None else str(text)
    pos, last = 0, None
    for m_ in (_REF.finditer(text) if link else ()):
        code = m_.group(1)
        # ordinance-passage evidence is registered while the report is written (ctx.cite_prov), so the target list
        # is not complete yet here: link every code, and _resolve_links() unwraps any without a target at save time
        if m_.start() > pos:
            last = _plain(para, text[pos:m_.start()], size, bold, italic)
        last = _hyperlink(para, code, size, bold, italic)
        pos = m_.end()
    if pos < len(text) or last is None:
        last = _plain(para, text[pos:], size, bold, italic)
    return last


def _plain(para, text, size, bold, italic):
    r = para.add_run(text); r.font.size = Pt(size); r.bold = bold; r.italic = italic
    return r


def _hyperlink(para, code, size, bold, italic):
    r = _plain(para, code, size, bold, italic)
    r.font.color.rgb = LINK_RGB; r.font.underline = True
    h = OxmlElement("w:hyperlink"); h.set(qn("w:anchor"), _anchor(code)); h.set(qn("w:history"), "1")
    r._r.addprevious(h); h.append(r._r)
    return r


def _bookmark(para, code):
    i = str(_LINKS["next_id"]); _LINKS["next_id"] += 1
    start = OxmlElement("w:bookmarkStart"); start.set(qn("w:id"), i); start.set(qn("w:name"), _anchor(code))
    end = OxmlElement("w:bookmarkEnd"); end.set(qn("w:id"), i)
    para._p.insert(1 if para._p.pPr is not None else 0, start)
    para._p.append(end)


def _resolve_links(doc):
    """Keep links whose bookmark exists; unwrap the rest to plain text. Returns (links kept, unwrapped codes)."""
    body = doc.element.body
    marks = {e.get(qn("w:name")) for e in body.iter(qn("w:bookmarkStart"))}
    kept, dropped = 0, []
    for h in list(body.iter(qn("w:hyperlink"))):
        a = h.get(qn("w:anchor"))
        if a is None:
            continue
        if a in marks:
            kept += 1
            continue
        for r in list(h):
            rPr = r.find(qn("w:rPr"))
            if rPr is not None:
                for tag in ("w:color", "w:u"):
                    el = rPr.find(qn(tag))
                    if el is not None:
                        rPr.remove(el)
            h.addprevious(r)
        h.getparent().remove(h)
        dropped.append(a)
    return kept, dropped


def _cell_para(cell, text, font, bold=False, bookmark=False):
    para = cell.paragraphs[0]
    para.paragraph_format.space_after = Pt(0); para.paragraph_format.space_before = Pt(0)
    para.paragraph_format.line_spacing = 1.0
    if bookmark and _REF.fullmatch(str(text or "")):
        run = _plain(para, str(text), font, True, False)
        _bookmark(para, str(text))
        return run
    return _runs(para, text, font, bold=bold)


def _table(doc, header, rows, widths=None, font=8, fills=None, bookmark_col0=False):
    """widths: inches per column (scaled to the usable width); None = even split. bookmark_col0: the first column
    holds E#/N# codes that links elsewhere in the report jump to."""
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        _cell_para(c, h, font, bold=True)
        _shade(c, "D9E2F3")
    _repeat_header(t.rows[0])
    for ri, r in enumerate(rows):
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = ""
            _cell_para(cells[i], v, font, bookmark=bookmark_col0 and i == 0)
            if fills and fills[ri]:
                _shade(cells[i], fills[ri])
    widths = widths or [1] * len(header)
    k = USABLE_IN / sum(widths)
    _fix_widths(t, [w * k for w in widths])
    gap = doc.add_paragraph().paragraph_format   # breathing room after a table
    gap.space_after = Pt(0); gap.space_before = Pt(0); gap.line_spacing = Pt(6)
    return t


def _repeat_header(row):
    trPr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader"); el.set(qn("w:val"), "true"); trPr.append(el)


def _h(doc, text, level=1):
    p = doc.add_heading(text, level=level)
    return p


def _p(doc, text="", bold_prefix=None, size=10, italic=False):
    p = doc.add_paragraph()
    if bold_prefix:
        r = p.add_run(bold_prefix); r.bold = True; r.font.size = Pt(size)
    _runs(p, text, size, italic=italic)
    return p


def _bullet(doc, text, size=9):
    p = doc.add_paragraph(style="List Bullet")
    _runs(p, text, size)
    return p


def _img(doc, path, width=6.3, ctx=None, key=None):
    if path and Path(path).exists():
        doc.add_picture(path, width=Inches(width))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        if ctx is not None and key:
            _map_sources(doc, ctx, key)


def _url_link(para, url, size, text=None):
    """An external hyperlink (opens the source in a browser)."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    rid = para.part.relate_to(url, RT.HYPERLINK, is_external=True)
    r = _plain(para, text or url, size, False, False)
    r.font.color.rgb = LINK_RGB; r.font.underline = True
    h = OxmlElement("w:hyperlink"); h.set(qn("r:id"), rid); h.set(qn("w:history"), "1")
    r._r.addprevious(h); h.append(r._r)


MAP_KIND_ORDER = {"Web source": 0, "Client upload": 1, "Tranche sheet": 2, "Generated by this tool": 3}


def _map_sources(doc, ctx, key, size=7.5):
    """Under each map: every thing drawn on it and where it comes from - a web source (link, retrieval date, status,
    evidence id), a file the client uploaded, or what this tool generated and from which layers and rules (B29)."""
    entries = (getattr(ctx, "map_sources", None) or {}).get(key) or []
    if not entries:
        return
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(2); p.paragraph_format.space_after = Pt(0)
    _plain(p, "Map sources", size, True, False)
    for e in sorted(entries, key=lambda e: MAP_KIND_ORDER.get(e["kind"], 9)):
        q = doc.add_paragraph(style="List Bullet")
        q.paragraph_format.space_after = Pt(0); q.paragraph_format.space_before = Pt(0)
        _plain(q, e["kind"] + ": ", size, True, False)
        _plain(q, e["what"], size, False, False)
        if e["kind"] == "Generated by this tool":
            ids = ", ".join(dict.fromkeys(ev.id for ev in e.get("evs", [])))
            _runs(q, f". Basis: {e['basis']}" + (f". From: {ids}" if ids else "") + ".", size)
            continue
        ev = e.get("ev")
        bits = []
        if e.get("status"):
            bits.append({"cache": "from the local cache", "live": "fetched live", "stale cache": "STALE cache",
                         "failed": "FAILED", "client file": "the client's file", "Census fallback":
                         "US Census fallback", "suspect": "SUSPECT (incomplete)"}.get(e["status"], e["status"]))
        if e.get("date"):
            bits.append(f"retrieved {e['date']}")
        _plain(q, " - " + ", ".join(bits) if bits else "", size, False, False)
        if e["kind"] == "Client upload" and ev is not None:
            _plain(q, f" - file: {ev.source}", size, False, True)
        if ev is not None:
            _runs(q, f" [{ev.id}]", size)
        url = e.get("url") or ""
        for u in [x.strip() for x in url.split(" ; ") if x.strip()][:2]:
            if u.startswith("http"):
                _plain(q, " ", size, False, False)
                _url_link(q, u, size)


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


def _styles(doc):
    """Compact, even spacing: python-docx's default template leaves 8-10 pt after every paragraph and large gaps
    above headings, which made the text-heavy sections look crowded and the short ones look sparse."""
    st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10)
    pf = st.paragraph_format; pf.space_after = Pt(3); pf.space_before = Pt(0); pf.line_spacing = 1.08
    lb = doc.styles["List Bullet"].paragraph_format
    lb.space_after = Pt(2); lb.line_spacing = 1.05
    for name, before, after, size in (("Heading 1", 14, 4, 14), ("Heading 2", 10, 3, 12), ("Heading 3", 6, 2, 10.5)):
        h = doc.styles[name]
        h.paragraph_format.space_before = Pt(before); h.paragraph_format.space_after = Pt(after)
        h.paragraph_format.keep_with_next = True
        h.font.size = Pt(size)


def build(ctx, maps: dict, out_path: Path) -> Path:
    row, H = ctx.row, ctx.tower_h
    doc = Document()
    _styles(doc)
    _LINKS["next_id"] = 1
    for s in doc.sections:
        s.left_margin = s.right_margin = Inches(0.7); s.top_margin = s.bottom_margin = Inches(0.6)

    t = doc.add_paragraph(); t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run("TINLAM INFRASTRUCTURE\nDESKTOP AUDIT"); r.bold = True; r.font.size = Pt(16)
    _p(doc, "Generated by the desktop-audit prototype. Bracketed tags such as [E3] point to the Evidence appendix. "
            "Statements marked 'Interpretation' are conclusions drawn from the cited evidence, not facts in the sources. "
            "Blue E#/N# references are links to the Evidence appendix / Common notes table (in Word: Ctrl+Click to "
            "jump, Alt+Left arrow to come back; in the PDF: click).",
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
           ("Tower height at existing-site ground:", f"{H:,.0f}' ({analysis.tower_type(H)}) [{ctx.ev_assumptions.id}]",
            "Existing ground (AMSL):", _ground_txt(ctx))]
    tb = doc.add_table(rows=0, cols=4); tb.style = "Table Grid"
    for a, b, c, d in hdr:
        cells = tb.add_row().cells
        for i, v in enumerate((a, b, c, d)):
            cells[i].text = ""; _cell_para(cells[i], v, 9, bold=i in (0, 2))
    _fix_widths(tb, [1.35, 2.25, 1.25, 2.25])
    _p(doc, f"Header values come from the tranche input [{ctx.ev_input.id}]; address from the county parcel record "
            f"[{ctx.ev_parcels.id}].", size=7, italic=True)

    # ---------------------------------------------------------- recommendation
    _status_banner(doc, ctx)
    _h(doc, "Recommendation", 1)
    rec = ctx.recommendation
    box = lambda on: "__X__" if on else "_____"  # noqa: E731
    undecided = rec["proceed"] is None       # INCOMPLETE: neither box is ticked
    _p(doc, f"{box(rec['proceed'] is True)} Proceed to SCIP", size=10).paragraph_format.space_after = Pt(1)
    _p(doc, f"{box(rec['proceed'] is False)} Do not proceed to SCIP because:", size=10).paragraph_format.space_after = Pt(1)
    for reason in ("Preclusive Zoning", "No parcels that meet zoning requirements", "No parcels with space available for a tower",
                   "Terrain in the search area unsuitable for towers (e.g., mountainous areas or wetlands)", "Other"):
        on = rec["proceed"] is False and rec["reason"] == reason
        q = _p(doc, f"{box(on)} {reason}" + (f": {rec['summary']}" if on and reason == "Other" else ""), size=9)
        q.paragraph_format.left_indent = Inches(0.35); q.paragraph_format.space_after = Pt(0)
    _p(doc, rec["summary"] + ".", bold_prefix="No recommendation: " if undecided else "Basis: ", size=9)
    _primary_block(doc, ctx)
    _human_input_block(doc, ctx)
    _supply_block(doc, ctx)
    _client_used_block(doc, ctx)

    # ---------------------------------------------------------- summary
    _h(doc, "Summary Area Review", 1)
    _p(doc, _summary_text(ctx), size=9)
    if ctx.warnings:
        _p(doc, "Data warnings: " + "; ".join(ctx.warnings), size=8, italic=True)
    _h(doc, "Site Map", 2); _img(doc, maps.get("site"), ctx=ctx, key="site")

    # ---------------------------------------------------------- zoning
    _zoning_section(doc, ctx, maps)

    # ---------------------------------------------------------- street / topo
    _h(doc, "Street Map", 1); _img(doc, maps.get("street"), ctx=ctx, key="street")
    _h(doc, "Topo Map", 1); _img(doc, maps.get("topo"), ctx=ctx, key="topo")
    if ctx.elev:
        lo = min(e[2] for e in ctx.elev); hi = max(e[2] for e in ctx.elev)
        _p(doc, f"USGS 3DEP point samples ({len(ctx.elev)} points) range from {lo:,.0f} to {hi:,.0f} ft "
                f"[{ctx.ev_elev.id}]. Each candidate's tower height is set from its own ground so the antenna stays at the "
                f"target AMSL (existing ground + requested RAD); ground more than {analysis.ELEV_CONCERN_FT} ft below the "
                f"existing site is flagged as an elevation concern.",
           size=9)

    # ---------------------------------------------------------- parcels
    _parcel_section(doc, ctx, maps)

    # ---------------------------------------------------------- towers
    _h(doc, "Search Ring with existing ASR Towers", 1); _img(doc, maps.get("towers_ring"), ctx=ctx, key="towers_ring")
    _h(doc, "Search Ring and 2-Mile Radius Map with existing ASR Towers", 1); _img(doc, maps.get("towers_2mi"), ctx=ctx, key="towers_2mi")
    _h(doc, "Existing Towers", 2)
    half = [t for t in ctx.towers if t["dist_ft"] <= 2640]
    from .sources.fcc_asr import split_counts
    c2, ch = split_counts(ctx.towers), split_counts(half)
    pend = f" and {c2['pending']} pending" if c2["pending"] else ""
    _p(doc, f"There are currently {c2['constructed'] + c2['granted']} constructed/granted registered towers within a "
            f"2-mile (3.2 km) radius ({c2['constructed']} constructed, {c2['granted']} granted but not built{pend}) and "
            f"{ch['constructed'] + ch['granted']} within 0.5 mile [{ctx.ev_asr.id}]. Dismantled, terminated, cancelled "
            f"and withdrawn registrations are not counted"
            + (f" ({len(ctx.towers_gone)} such registration(s) lie within 2 miles)" if ctx.towers_gone else "") + ".", size=9)
    if ctx.towers:
        _table(doc, ["ASR #", "Owner", "Type", "Overall AGL (ft)", "Status", "Distance (ft)", "Address"],
               [[t["reg"], t["owner"], t["type"], t["overall_agl_ft"], t["status"], f"{t['dist_ft']:,}",
                 f"{t['address']}, {t['city']}"] for t in ctx.towers],
               widths=[0.7, 1.6, 0.8, 0.6, 0.9, 0.7, 1.8], font=7)
    _p(doc, "Collocation note: Iowa Code 8C.3(2)(c) and the local ordinances require a sworn explanation of why "
            "collocation on these structures was not chosen (see Zoning).", size=8, italic=True)

    # ---------------------------------------------------------- flood / wetlands
    _h(doc, "Flood Plain Map & Legend", 1); _img(doc, maps.get("flood"), ctx=ctx, key="flood")
    zones = Counter((f["props"].get("FLD_ZONE"), f["props"].get("ZONE_SUBTY")) for f in ctx.flood)
    _p(doc, "FEMA NFHL zones intersecting the area: " + (", ".join(f"{z} ({s or '-'})" for (z, s) in zones) or "none mapped")
       + f" [{ctx.ev_flood.id}].", size=9)
    _h(doc, "Wetlands Map", 1); _img(doc, maps.get("wetlands"), ctx=ctx, key="wetlands")
    wt = Counter(f["props"].get("WETLAND_TYPE") for f in ctx.wetlands)
    _p(doc, "NWI wetland types: " + (", ".join(f"{k} x{v}" for k, v in wt.items()) or "none mapped") +
       f" [{ctx.ev_wetlands.id}]. NWI is a planning-level inventory; a field delineation is needed before construction.",
       size=9)

    # ---------------------------------------------------------- assumptions + evidence
    _h(doc, "Assumptions", 1)
    for a in [
        f"Tower height follows the client's SCIP form: Target AMSL = existing ground + requested RAD; for each "
        f"candidate, Proposed RAD = Target AMSL - candidate ground, rounded up to 5 ft; tower = RAD + "
        f"{analysis.TOWER_ADD_FT} ft. At the existing site's own ground that is {H:.0f} ft. Lightning rod not included.",
        "Tower type by height (Tinlam standard per the 2026 SCIP training): monopole up to 150 ft, self-support up to "
        "274 ft, guyed from 275 ft; client SCIPs also show self-support at 295-300 ft, so 275-300 ft is 'either'. "
        "Guy-anchor room is tested only above 300 ft.",
        "Primary pursuit ranking orders outreach only; it does not change any disposition. Weights: "
        + ", ".join(f"{k} {int(v * 100)}%" for k, v in RANK_WEIGHTS.items())
        + f"; +{round(RANK_BORDERS * 100)} points when the parcel borders the relo-tower parcel (SCIP training: a top "
          "candidate 'borders the relo tower parcel')"
        + "; the score is multiplied by 0.6 when a registered tower already stands on the parcel (SCIP training: "
          "Tinlam stays away from parcels that already carry a tower).",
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
    _sources_block(doc, ctx)
    _h(doc, "Evidence", 1)
    _table(doc, ["ID", "Kind", "Title", "Source", "Locator", "Quote / values", "Retrieved", "Verified"],
           [[e.id, e.kind, e.title, e.source, e.locator, e.quote, e.retrieved,
             "" if e.verified is None else ("yes" if e.verified else "NO")] for e in ctx.ev.items],
           widths=[0.32, 0.7, 1.05, 1.5, 0.85, 1.95, 0.6, 0.48], font=6.5, bookmark_col0=True)
    kept, dropped = _resolve_links(doc)
    if dropped:
        import logging
        logging.getLogger("da").warning("%d reference(s) with no target left as plain text: %s", len(dropped),
                                        sorted(set(dropped))[:10])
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
                 "Parcels / Pursue", "Zoning level"], rows, widths=[1.6, 0.7, 2.8, 0.9, 1.0], font=8)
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
        _p(doc, f"The search ring should be explored for a tower of {_hr(pursue)} (each candidate's height holds the "
                f"existing antenna AMSL from its own ground). " + "; ".join(lines) + ".", size=9)
        if ctx.ranking:
            top = ctx.ranking[:3]
            _p(doc, "; ".join(f"{x['letter']} - {x['owner']} ({_jname(ctx, x['jurisdiction'])} {x['district']}, "
                              f"Level {x['level']}, {x['tower_h']:.0f} ft)" for x in top) + ".",
               bold_prefix="Primary pursuit candidates: ", size=9)
        focus = sorted({(r.level or 9, r.jurisdiction) for r in pursue})
        if len({jk for _, jk in focus}) < len(ctx.jurisdictions):
            others = [j["label"] for j in ctx.jurisdictions if j["key"] not in {jk for _, jk in focus}]
            _p(doc, f"Interpretation: focus on {', '.join(kb[jk].name for _, jk in focus if jk in kb)}; no parcel in "
                    f"{', '.join(others)} clears every test (see that jurisdiction's section and Unresolved Issues).",
               size=9, italic=True)
    else:
        _p(doc, f"No parcel clears every test for a tower of about {H:.0f} ft. {ctx.recommendation['summary']}.", size=9)
    if any(r.permission == "by_right" for r in pursue) and any(r.permission == "conditional" for r in ctx.results):
        _p(doc, "Interpretation: prefer by-right parcels - they avoid a public hearing.", size=9, italic=True)

    for j in ctx.jurisdictions:
        jk = j["key"]
        if jk == "pottawattamie_county":
            _county_block(doc, ctx, j)
        elif jk == "council_bluffs":
            _cb_block(doc, ctx, j)
        elif jk in ctx.kb and ctx.kb[jk].kind.startswith("generic"):
            _generic_block(doc, ctx, j)
        elif jk in ctx.kb:
            _city_block(doc, ctx, j)
        else:
            _h(doc, j["label"], 2)
            _p(doc, "This jurisdiction's zoning rules are not in the tool and none were supplied, so its zoning cannot "
                    "be determined; see 'What to supply next' (a zoning-rules workbook to fill is in "
                    "client_data/_shared/zoning_rules/).", size=9)
    _state_block(doc, ctx)
    _faa_block(doc, ctx)
    _unresolved_block(doc, ctx)
    _h(doc, "Zoning Map", 2); _img(doc, maps.get("zoning"), ctx=ctx, key="zoning")
    _p(doc, "District codes are printed on the map; letters mark Pursue parcels only (every parcel's letter is on the "
            "Parcel Map, and its district is in the parcel table, with the parcel-record field shown when it differs).",
       size=8, italic=True)


def _req_table(doc, rows):
    _table(doc, ["Requirement", "What the source says", "Source"], rows, widths=[1.25, 4.6, 1.25], font=8)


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
    if j.kind.startswith("generic"):
        _p(doc, "Rules, contacts and the approval body above are as the client entered them in the zoning-rules "
                "workbook; permit lines not given there are left blank. Confirm with staff before relying on them.",
           size=7, italic=True)
    else:
        _p(doc, "Permit, timeframe and contact lines are practitioner estimates carried over from the client's prior "
                "DAs for this jurisdiction (not ordinance text); confirm with staff before relying on them.", size=7,
           italic=True)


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
    _height_note(doc, ctx, "pottawattamie_county")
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
    _height_note(doc, ctx, "council_bluffs")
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
        name = f["airport"] if f["airport"] not in ("-", "", None) else "All airports"
        _bullet(doc, f"{name}: {f['text']} [{ctx.ev_airports.id}]")
    _p(doc, "Screening uses airport reference points, not runway ends; confirm with the FAA Notice Criteria Tool "
            "(https://oeaaa.faa.gov/oeaaa/external/gisTools/gisAction.jsp?action=showNoNoticeRequiredToolForm).",
       size=8, italic=True)


def _letters_txt(ctx, letters, missing_key=None):
    """'parcels A, B, C' for short lists; a count plus the jurisdiction (or a few examples) for long ones."""
    letters = sorted(set(letters), key=lambda x: (len(x), x))
    if len(letters) <= 10:
        return "parcels " + ", ".join(letters)
    hit = [r for r in ctx.results if r.letter in set(letters)]
    js = Counter(r.jurisdiction for r in hit)
    for jk, n in js.items():
        total = sum(1 for r in ctx.results if r.jurisdiction == jk)
        if len(js) == 1 and n == total:
            return f"all {n} parcels in {_jname(ctx, jk)} ({len(letters)} owners)"
    return f"{len(hit)} parcels ({len(letters)} owners), e.g. {', '.join(letters[:6])} ... - see the parcel table"


STATUS_TEXT = {
    "COMPLETE": ("Result status: COMPLETE", "D9F2E1",
                 "Every data source answered and every ordinance quote was verified. Open questions that remain are "
                 "facts no public source holds (see Human input needed)."),
    "PROVISIONAL": ("Result status: PROVISIONAL", "FFF3C4",
                    "Some checks could not run. Affected parcels are capped at Unresolved or carry a 'not checked' "
                    "condition; nothing that could not be tested is counted as passed."),
    "INCOMPLETE": ("Result status: INCOMPLETE - no recommendation", "F8D7D2",
                   "A source the audit cannot do without failed, or the ring lies mostly outside the covered area. "
                   "No recommendation is given; the items below say what is missing."),
}


def _status_banner(doc, ctx):
    title, fill, text = STATUS_TEXT[ctx.completeness]
    t = doc.add_table(rows=1, cols=1); t.style = "Table Grid"
    c = t.rows[0].cells[0]; c.text = ""
    _cell_para(c, title, 10, bold=True)
    q = c.add_paragraph(); q.paragraph_format.space_after = Pt(0)
    _runs(q, text, 8.5)
    for n in ctx.completeness_notes:
        q = c.add_paragraph(style="List Bullet"); q.paragraph_format.space_after = Pt(0)
        _runs(q, n, 8)
    if ctx.completeness != "COMPLETE" and getattr(ctx, "needs", None):
        q = c.add_paragraph(); q.paragraph_format.space_after = Pt(0)
        _runs(q, f"To complete it: open client_data/{ctx.row.opp_id}/{ctx.row.opp_id}_fill_in.xlsx (sheet 'Start "
                 f"here' lists the {len(ctx.needs)} missing item(s), where to get each and which folder it goes in), "
                 f"then re-run the report.", 8, bold=True)
    _shade(c, fill)
    _fix_widths(t, [USABLE_IN])
    gap = doc.add_paragraph().paragraph_format
    gap.space_after = Pt(0); gap.line_spacing = Pt(6)


# who can supply each kind of missing fact (keyword in the 'missing' text -> role)
WHO = [("RF", "RF engineering"), ("Oakland", "City of Oakland (Clerk / Zoning Official)"),
       ("Council Bluffs", "Council Bluffs Community Development"), ("Zoning Board", "Council Bluffs Community Development"),
       ("County", "Pottawattamie County Planning & Development"), ("district", "the jurisdiction's planning staff"),
       ("floodplain", "Tinlam (client policy)"), ("guy anchors", "landowner / Tinlam construction"),
       ("Road access", "field visit (ring drive)"), ("unavailable", "re-run later (source outage) or check by hand"),
       ("Parcels for part", "GIS of the neighbouring county / state"), ("Airport", "FAA Notice Criteria Tool"),
       ("towers", "FCC ASR search"), ("part of the parcel in", "the other jurisdiction's ordinance")]


def _who(missing: str) -> str:
    for k, v in WHO:
        if k.lower() in missing.lower():
            return v
    return "reviewer"


def _human_input_block(doc, ctx):
    """What a person must supply before the result is final, and what each answer would unlock."""
    items = defaultdict(lambda: {"letters": set(), "pursue_if": 0})
    for u in ctx.site_unresolved:
        if u["missing"] == "Data source problem":
            continue
        items[u["missing"]]["next"] = u["next"]
        items[u["missing"]]["site"] = True
    for r in ctx.results:
        for u in r.unresolved:
            it = items[u["missing"]]
            it["next"] = u["next"]
            it["letters"].add(r.letter)
            if r.disposition == "Unresolved":
                it["pursue_if"] += 1
    if not items:
        return
    _h(doc, "Human input needed to finalise", 2)
    _p(doc, "Facts no public source could supply. Each row says who can answer and how many Unresolved parcels the "
            "answer could decide. Answers go into the site's fill-in workbook "
            f"(client_data/{ctx.row.opp_id}/{ctx.row.opp_id}_fill_in.xlsx) - see 'What to supply next' below; after a "
            "re-run each answer appears in the Evidence appendix as an input.", size=8, italic=True)
    rows = []
    for missing, it in sorted(items.items(), key=lambda kv: -kv[1]["pursue_if"]):
        scope = "whole ring" if it.get("site") else _letters_txt(ctx, it["letters"])
        rows.append([missing, _who(missing), scope, it["pursue_if"] or "-", it.get("next", "")])
    _table(doc, ["Missing fact", "Who can supply it", "Applies to", "Unresolved parcels it could decide",
                 "How to obtain"], rows, widths=[2.0, 1.3, 1.2, 0.7, 1.9], font=7.5)


def _sources_block(doc, ctx):
    if not ctx.sources:
        return
    _h(doc, "Data source status", 1)
    _p(doc, "How each source answered on this run. 'cache' = an earlier answer of the same query (its date is the "
            "retrieval date); 'stale cache' = older than 30 days, used because the source was unreachable; 'client file' = "
            "replaced by a file in client_data/; 'Census fallback' = US Census city limits, used outside the county "
            "the built-in GIS covers; 'not covered' = the public layer does not cover this ring; 'suspect' = the source "
            "answered, but its answer contradicts another record (e.g. no buildings where the assessor records "
            "dwellings), so it is treated as unavailable.", size=8,
       italic=True)
    names = {"parcels": "County parcels", "municipal": "City limits", "county_zoning": "County zoning",
             "cb_zoning": "Council Bluffs zoning", "buildings": "Building footprints", "flood": "FEMA flood zones",
             "wetlands": "NWI wetlands", "airports": "FAA airports", "asr": "FCC ASR towers",
             "elevation": "USGS elevation"}
    fills, rows = [], []
    for k, v in ctx.sources.items():
        rows.append([names.get(k, k), v["status"], v["role"], "" if v["n"] is None else v["n"], v["retrieved"],
                     v["effect"] or (v["error"][:160] if v["error"] else "")])
        fills.append({"failed": "F8D7D2", "stale cache": "FFF3C4", "client file": "DCE8F7",
                      "Census fallback": "FFF3C4", "not covered": "F8D7D2", "suspect": "F8D7D2"}.get(v["status"]))
    _table(doc, ["Source", "Status", "If missing", "Records", "Retrieved", "Effect on this audit / error"], rows,
           widths=[1.2, 0.8, 0.8, 0.6, 0.8, 2.9], font=7.5, fills=fills)


def _unresolved_block(doc, ctx):
    _h(doc, "Unresolved Issues", 2)
    rows = [[u["missing"], u["why"], u["next"], "site"] for u in ctx.site_unresolved]
    agg = defaultdict(list)
    for r in ctx.results:
        for u in r.unresolved:
            agg[(u["missing"], u["next"])].append((r.letter, u["why"]))
    for (missing, nxt), items in agg.items():
        rows.append([missing, items[0][1], nxt, _letters_txt(ctx, [x[0] for x in items])])
    if rows:
        _table(doc, ["Missing fact", "Why it matters / effect on recommendation", "Next step", "Applies to"], rows,
               widths=[1.4, 2.6, 1.8, 1.3], font=8)
    else:
        _p(doc, "None.", size=9)


def _cites_txt(cites):
    """[E5] [E6] [E7] [E9] -> 'E5-E7, E9' (keeps narrow table columns from wrapping into tall rows)."""
    nums = sorted({int(c[1:]) for c in cites if c[:1] == "E" and c[1:].isdigit()})
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(f"E{nums[i]}" if i == j else f"E{nums[i]}-E{nums[j]}")
        i = j + 1
    return ", ".join(out)


def _juris_txt(r):
    dist = r.district
    ds = r.district_sources
    if ds.get("override"):
        dist += " (reviewer-supplied)"
    elif ds.get("spatial") and ds.get("parcel_attr") and ds["spatial"] != ds["parcel_attr"]:
        dist = f"{ds['spatial']} (layer) / {ds['parcel_attr']} (record)" + ("" if not ds.get("conservative") else
                                                                          f", {r.district} assumed")
    juris = {"pottawattamie_county": "County", "council_bluffs": "Council Bluffs"}.get(r.jurisdiction, r.city)
    return f"{juris} {dist}"


def _parcel_lines(r):
    """Every statement behind a disposition, as (kind, text)."""
    out = [("Evidence", x) for x in r.reasons]
    out += [("Condition", x) for x in r.conditions]
    out += [("Unresolved", f"{u['missing']} - {u['why']} Next: {u['next']}") for u in r.unresolved]
    return out


def _common_notes(ctx):
    """Statements repeated word-for-word on many parcels (e.g. Oakland's rules on all 270 Oakland parcels) are
    printed once as numbered common notes N1, N2 ...; parcels then cite the note instead of repeating it."""
    cnt = Counter()
    for r in ctx.results:
        for line in dict.fromkeys(_parcel_lines(r)):
            cnt[line] += 1
    common = [line for line, n in cnt.most_common() if n >= 4]
    return {line: f"N{i}" for i, line in enumerate(common, 1)}, cnt


def _parcel_section(doc, ctx, maps):
    _h(doc, "Parcel Map", 1)
    _img(doc, maps.get("parcels"), ctx=ctx, key="parcels")
    _p(doc, f"All {len(ctx.results)} parcels intersecting the ring are listed. Same owner = same letter; letters run "
            f"clockwise from north. Parcel data from the county assessor GIS [{ctx.ev_parcels.id}]."
            + (" Letters that do not fit at this scale are shown on the detail map below." if maps.get("parcels_detail") else ""),
       size=8, italic=True)
    if maps.get("parcels_detail"):
        _h(doc, "Parcel Map - detail", 2)
        _img(doc, maps.get("parcels_detail"), ctx=ctx, key="parcels_detail")
    rows, fills = [], []
    for letter, rs in _group_by_letter(ctx.results):
        for r in rs:
            rows.append([letter, r.owner, r.pin, r.site_address or "N/A", r.owner_address,
                         f"{r.acres:,.2f} / {r.in_ring_acres:,.2f}", _juris_txt(r), r.disposition])
            fills.append(DISP_FILL.get(r.disposition))
    _table(doc, ["Ltr", "Owner", "PIN", "Property address", "Owner address", "Acres total / in ring",
                 "Jurisdiction / district", "Disposition"], rows,
           widths=[0.35, 1.45, 0.85, 1.05, 1.35, 0.6, 0.85, 0.7], font=7, fills=fills)

    _h(doc, "Parcel dispositions and basis", 2)
    codes, _ = _common_notes(ctx)
    if codes:
        _p(doc, "Common notes - statements that apply word-for-word to many parcels are listed once here and cited "
                "by number below.", size=8, italic=True)
        _table(doc, ["Note", "Kind", "Statement", "Parcels"],
               [[c, kind, text, sum(1 for r in ctx.results if (kind, text) in _parcel_lines(r))]
                for (kind, text), c in codes.items()], widths=[0.4, 0.75, 5.4, 0.55], font=7, bookmark_col0=True)

    def split(r):
        lines = list(dict.fromkeys(_parcel_lines(r)))
        own = [ln for ln in lines if ln not in codes]
        refs = [codes[ln] for ln in lines if ln in codes]
        return own, refs

    order = {"Pursue": 0, "Unresolved": 1, "Do not pursue": 2}
    pursue = [r for _, rs in _group_by_letter(ctx.results) for r in sorted(rs, key=lambda x: order.get(x.disposition, 3))
              if r.disposition == "Pursue"]
    if pursue:
        _h(doc, "Pursue parcels", 3)
    for r in pursue:
        p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(4); p.paragraph_format.keep_with_next = True
        run = p.add_run(f"{r.letter}. {r.owner} - PIN {r.pin} - {_juris_txt(r)} - PURSUE")
        run.bold = True; run.font.size = Pt(9); run.font.color.rgb = RGBColor(0x1E, 0x6B, 0x34)
        own, refs = split(r)
        for kind, text in own:
            _bullet(doc, f"{kind}: {text}", size=8)
        if r.candidate_area_sqft:
            from .geo import to_wgs
            w = to_wgs(r.candidate_pt) if r.candidate_pt is not None else None
            loc = f"; closest buildable point {w.y:.5f}, {w.x:.5f}" if w is not None else ""
            elev = (f"; ground {r.candidate_elev_ft:,.0f} ft -> RAD {r.rad_ft:.0f} ft -> tower {r.tower_h:.0f} ft "
                    f"({analysis.tower_type(r.tower_h)})" if r.candidate_elev_ft else f"; tower {r.tower_h:.0f} ft")
            _bullet(doc, f"Buildable area after setbacks ({r.setback_ft:.0f} ft; {r.setback_basis}) and separation: "
                         f"{r.candidate_area_sqft / 43560:,.2f} ac{loc}{elev}.", size=8)
        tail = (f"Common notes {', '.join(refs)}. " if refs else "")
        _bullet(doc, tail + "Interpretation: evidence supports further investigation under the conditions above. "
                     f"Sources: [{_cites_txt(r.cites)}]", size=8)

    for disp, title, lead in (("Unresolved", "Unresolved parcels", "Cannot be decided until the missing fact is "
                               "resolved (Next step in the note or the Unresolved Issues table)."),
                              ("Do not pursue", "Do-not-pursue parcels", "A material constraint supports exclusion.")):
        rs = [r for _, g in _group_by_letter(ctx.results) for r in g if r.disposition == disp]
        if not rs:
            continue
        _h(doc, f"{title} ({len(rs)})", 3)
        _p(doc, f"Interpretation: {lead}", size=8, italic=True)
        rows = []
        for r in rs:
            own, refs = split(r)
            basis = " ".join(f"{k}: {t}" for k, t in own)
            if refs:
                basis = (basis + " " if basis else "") + f"[{', '.join(refs)}]"
            rows.append([r.letter, r.owner, r.pin, _juris_txt(r), basis,
                         _cites_txt(r.cites)])
        _table(doc, ["Ltr", "Owner", "PIN", "Jurisdiction / district", "Basis (parcel-specific; [N#] = common note)",
                     "Sources"], rows, widths=[0.35, 1.35, 0.85, 0.85, 3.0, 0.7], font=7,
               fills=[DISP_FILL[disp]] * len(rows))


def _ground_txt(ctx):
    if ctx.base_ground_ft is None:
        return "unknown"
    src = "input" if ctx.base_ground_src == "input" else "USGS at ring centre"
    return f"{ctx.base_ground_ft:,.0f}' ({src}) [{ctx.ev_ground.id}]; target antenna AMSL {ctx.target_amsl:,.0f}'"


def _hr(rs):
    hs = sorted({r.tower_h for r in rs})
    return f"{hs[0]:.0f} ft" if len(hs) == 1 else f"{hs[0]:.0f}-{hs[-1]:.0f} ft"


def _jname(ctx, jk):
    return {"pottawattamie_county": "County", "council_bluffs": "Council Bluffs"}.get(
        jk, ctx.kb[jk].name if jk in ctx.kb else jk)


def _primary_block(doc, ctx):
    from .ranking import TOP_N
    _h(doc, "Primary Pursuit Candidates", 2)
    rk = ctx.ranking
    n = ctx.recommendation.get("n_landlords", len(rk))
    if not rk:
        _p(doc, "No parcel is Pursue, so there is no candidate to rank.", size=9)
        return
    _p(doc, f"{n} landlord(s) have at least one Pursue parcel; the top {min(TOP_N, len(rk))} below are the suggested "
            f"first approaches" + (" (below Tinlam's target of three candidates - expect an exhaust memo if outreach "
                                   "fails)." if n < 3 else "."), size=9)
    rows, fills = [], []
    for x in rk[:max(TOP_N, 5)]:
        rows.append([x["rank"], x["letter"], x["owner"], f"{_jname(ctx, x['jurisdiction'])} {x['district']}",
                     f"L{x['level']}" if x["level"] else "?", f"{x['tower_h']:.0f}' {analysis.tower_type(x['tower_h'])}",
                     f"{x['dist_ft']:,}", "-" if x["ground_diff_ft"] is None else f"{x['ground_diff_ft']:+d}",
                     x["score"], x["why"]])
        fills.append("D9F2E1" if x["rank"] <= TOP_N else None)
    _table(doc, ["#", "Ltr", "Landlord", "Jurisdiction / district", "Level", "Tower", "Dist. to centre (ft)",
                 "Ground vs existing (ft)", "Score", "Also note"], rows,
           widths=[0.25, 0.35, 1.35, 0.85, 0.4, 0.8, 0.6, 0.6, 0.45, 1.45], font=7, fills=fills)
    _p(doc, "Interpretation: the score orders outreach only (it never changes a disposition). Factors mirror the reasons "
            "the client's SCIPs give for a top candidate - proximity to ring centre, easier zoning path, ground no lower "
            "than the existing site, room for the compound, likely road access and fewer conditions. Access is a proxy "
            "(assessor situs address) until the ring drive confirms it.", size=7, italic=True)


def _height_note(doc, ctx, jk):
    rs = [r for r in ctx.results if r.jurisdiction == jk and r.candidate_elev_ft is not None]
    hs = sorted({r.tower_h for r in rs})
    if len(hs) > 1 or (hs and hs[0] != ctx.tower_h):
        _bullet(doc, f"Heights above use the existing-site value ({ctx.tower_h:.0f} ft). Candidates here need "
                     f"{hs[0]:.0f}-{hs[-1]:.0f} ft to hold the antenna AMSL from their own ground; each parcel's use "
                     f"permission, setback and separation were tested at its own height (parcel notes).")


def _supply_block(doc, ctx):
    """Missing data in the client's terms: what, where to get it, what to provide, where to put it."""
    needs = getattr(ctx, "needs", None) or []
    if not needs:
        return
    opp = ctx.row.opp_id
    _h(doc, "What to supply next", 2)
    _p(doc, f"Put each item in the place named, then re-run the report (double-click 'Generate report.bat', or "
            f"'python -m da.cli generate ... --ids {opp.replace('TI-OPP-', '')}'). Files and answers you supply replace "
            f"the public data and the tool's defaults, and are cited in the Evidence appendix. The same list, with "
            f"cells to type answers into, is in client_data/{opp}/{opp}_fill_in.xlsx.", size=8, italic=True)
    rows = [[i + 1, n["what"], n["why"], n["get"], n["provide"], n["put"]] for i, n in enumerate(needs)]
    _table(doc, ["#", "What is missing", "Why it matters", "Where to get it", "What to provide", "Where to put it"],
           rows, widths=[0.25, 1.2, 1.45, 1.45, 1.4, 1.35], font=7)


def _client_used_block(doc, ctx):
    """Everything the client supplied that this run used (or could not use), so a reader sees what replaced what."""
    rows = []
    for kind, lay in (getattr(ctx, "client_layers", None) or {}).items():
        for f in lay.files:
            rows.append(["file", f"{kind.replace('_', ' ')}: {f['path']}",
                         f"{f['n']} of {f['n_file']} features near the ring ({f['format']}, {f['crs']})",
                         "replaces the public layer"])
    for k, v in (getattr(ctx, "client_values", None) or {}).items():
        rows.append(["value", k.replace("_", " "), f"{v['value']} - source: {v['source']}", f"replaces {v['replaced']}"])
    ans = getattr(ctx, "answers", None)
    if ans:
        for pin, kinds in ans.parcels.items():
            for kind, a in kinds.items():
                rows.append(["answer", f"parcel {pin}: {kind.replace('_', ' ')}", f"{a['value']} - source: {a['source']}",
                             "used in the parcel test"])
        for pin, a in ans.field_visit.items():
            what = ", ".join(x for x in (("exclude" if a.get("exclude") else ""),
                                         (f"access {a['access']}" if a.get("access") else ""),
                                         (a.get("note") or "")) if x)
            rows.append(["field visit", f"parcel {pin}", f"{what} - {a.get('source', '')}", "used in the parcel test"])
    for jk, j in ctx.kb.items():
        if j.kind.startswith("generic") and any(x["key"] == jk for x in ctx.jurisdictions):
            nv = sum(1 for p in [*j.general.values(), *(d["by_right_prov"] for d in j.districts.values())] if p.verified)
            nt = len(j.general) + len(j.districts)
            rows.append(["zoning rules", j.name, f"{j.raw.get('client_file')} - filled by {j.raw.get('filled_by')}; "
                         f"{nv} of {nt} quotes found in the ordinance files", "rules for this jurisdiction"])
    probs = getattr(ctx, "client_problems", None) or []
    if not rows and not probs:
        return
    _h(doc, "Client-supplied data used in this report", 2)
    if rows:
        _table(doc, ["Kind", "Item", "Content / source", "Effect"], rows, widths=[0.7, 2.2, 3.0, 1.2], font=7.5)
    if probs:
        _p(doc, "Not used (fix and re-run): " + "; ".join(probs), size=8, italic=True)


def _generic_block(doc, ctx, jrow):
    """A jurisdiction whose rules come from a client-filled zoning-rules workbook."""
    j = ctx.kb[jrow["key"]]
    c = ctx.cite_prov
    _jur_intro(doc, ctx, jrow, j, f"Rules from the client-supplied zoning-rules workbook ({j.raw.get('client_file')}, "
                                  f"filled by {j.raw.get('filled_by')}); quotes are checked word for word against the "
                                  f"ordinance files supplied.")
    rows = [[p.topic, p.anchor or "(no quote given)", c(p)] for p in j.general.values()]
    for code, d in j.districts.items():
        p = d["by_right_prov"]
        allow = ("not allowed" if not d.get("listed") else "by right" if d.get("by_right_max_ft", 0) >= 1e8 else
                 f"by right up to {d['by_right_max_ft']:.0f} ft, else conditional" if d.get("by_right_max_ft") else
                 "conditional")
        rows.append([f"{d['name']}: towers {allow}", p.anchor or "(no quote given)", c(p)])
    _h(doc, "Relevant requirements", 3); _req_table(doc, rows)
    if j.problems:
        _p(doc, "Not verified against the ordinance files: " + "; ".join(j.problems) + ". Treat those rows as "
                "unconfirmed until the quote is fixed.", size=8, italic=True)
    _template_tail(doc, ctx, j, jrow["level"] or 4)
