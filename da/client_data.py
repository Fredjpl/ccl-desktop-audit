"""Client-supplied data: folders the client fills, a workbook the client answers, rules the client provides.

The client never edits code or YAML. After each run the tool:
  * creates client_data/<TI-OPP-id>/ with one sub-folder per kind of file (parcels, city_limits, zoning_map,
    buildings, ordinances), each with a short note on what belongs there;
  * writes client_data/<TI-OPP-id>/<id>_fill_in.xlsx: what is missing for this site, where to get it, where to put
    it, and the questions a person can answer (district of a parcel, RF answer, field-visit result, ...). Answers
    already given are kept when the workbook is re-written;
  * for a city or county with no rules in the knowledge base, writes a zoning-rules workbook template in
    client_data/_shared/zoning_rules/ to be filled from that jurisdiction's ordinance.

Precedence (docs/CLIENT_DATA.md): a client file or answer replaces the public dataset or the tool's default for that
item; the report lists every replacement and cites the client's source. A client answer without a stated source is
not used (the report says so).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .sources import geofiles

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
CLIENT_DIR = Path(os.environ.get("DA_CLIENT_DIR") or ROOT / "client_data")   # env: a demo / training copy
SHARED = "_shared"

# ---------------------------------------------------------------------------------------------- folders
FOLDERS = {
    "parcels": ("Parcel boundaries for the ring (and a little around it).",
                "Needed when the ring is outside the counties this tool reads, or to replace the public parcels. "
                "One polygon per parcel with parcel number, owner and address; a zoning column is used if present."),
    "city_limits": ("City / town limits.",
                    "Polygons of incorporated cities; a column with the city name (NAME, CITY, ...). Replaces the "
                    "public city-limit layer."),
    "zoning_map": ("Zoning district polygons.",
                   "Polygons with the district code (ZONING, ZONE, DISTRICT, ...). If you only have a PDF / paper map, "
                   "answer the district per parcel in the fill-in workbook instead."),
    "buildings": ("Building footprints.", "Polygons of buildings; used for the separation test."),
    "ordinances": ("Ordinance text (PDF, TXT or HTML saved from the code website).",
                   "Used to check the quotes typed into a zoning-rules workbook. Name the file after the jurisdiction."),
}
FILE_TYPES = "GeoJSON (.geojson), Shapefile (.shp with .dbf/.prj, or all zipped in one .zip), KML or KMZ (Google Earth)"


def site_dir(opp: str) -> Path:
    return CLIENT_DIR / opp


README = """HOW TO ADD DATA TO A DESKTOP AUDIT (no programming needed)

EASIEST: double-click "Start Desktop Audit app.bat" in the main folder. The app shows, per site, what is
missing, lets you upload files and answer questions, and checks each file before it is used. What follows is
the same done by hand.

1. Open the report's fill-in workbook:  client_data/TI-OPP-xxxxx/TI-OPP-xxxxx_fill_in.xlsx
   Sheet "Start here" lists what is missing for that site, where to get it, and where to put it.

2. Files (maps, ordinances) go into the folders named there:
     client_data/TI-OPP-xxxxx/<kind>/   for one site
     client_data/_shared/<kind>/        for data covering many sites (e.g. a whole county's parcels)
   <kind> is parcels, city_limits, zoning_map, buildings or ordinances. Each folder has a
   _WHAT_GOES_HERE.txt note. Map files: GeoJSON, Shapefile (all its files, or zipped), KML or KMZ.

3. Answers (district of a parcel, field-visit results, a different tower height ...) go into the
   yellow cells of the fill-in workbook. Every answer needs its source (who / what document / date);
   an answer without a source is not used.

4. Zoning rules for a city or county the tool does not know: fill the workbook the tool left in
   client_data/_shared/zoning_rules/ (one row per district, quotes copied word for word from the
   ordinance), and put the ordinance itself in client_data/_shared/ordinances/.

5. Re-run: double-click "Generate report.bat" in the main folder and type the site number(s).

What you supply wins over the public data and the tool's own assumptions. The report's section
"Client-supplied data used in this report" lists every file and answer it used, what each replaced,
and anything it could not use (and why). The workbook keeps your answers when it is refreshed.
"""


def ensure_folders(opp: str) -> Path:
    for base in (site_dir(opp), CLIENT_DIR / SHARED):
        for k, (what, more) in FOLDERS.items():
            d = base / k
            d.mkdir(parents=True, exist_ok=True)
            note = d / "_WHAT_GOES_HERE.txt"
            if not note.exists():
                scope = ("this site only" if base.name != SHARED else
                         "every site (e.g. a whole county's parcels); the tool uses only the part near each ring")
                types = "PDF, TXT or HTML" if k == "ordinances" else FILE_TYPES
                note.write_text(f"{what}\n\n{more}\n\nFiles here apply to {scope}.\nAccepted: {types}.\n"
                                f"Then re-run the report. The report lists each file used and what it replaced.\n",
                                encoding="utf-8")
    (CLIENT_DIR / SHARED / "zoning_rules").mkdir(parents=True, exist_ok=True)
    readme = CLIENT_DIR / "README.txt"
    if not readme.exists():
        readme.write_text(README, encoding="utf-8")
    return site_dir(opp)


def _rel(p: Path) -> str:
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


# ---------------------------------------------------------------------------------------------- GIS files
SYN = {   # normalised field name candidates, most specific first
    "PIN": ["pin", "parcelid", "parcelnumber", "parcelnum", "parcelno", "parcel", "gpin", "apn", "pid", "taxpin",
            "taxparcel", "parcelnumb", "parcel_id"],
    "OWNER": ["owner", "ownername", "owner1", "deedholder", "deedname", "ownernme", "taxpayer", "ownername1"],
    "ADDRESS": ["address", "situs", "situsaddr", "situsaddress", "siteaddr", "siteaddress", "propaddr",
                "propertyaddress", "location", "locaddr", "fulladdr"],
    "ZONING": ["zoning", "zone", "zonecode", "zoningcode", "zoningdist", "zoningdistrict", "zoneclass", "district",
               "zoningclass", "zonedist"],
    "ACRES": ["acres", "netacres", "gisacres", "acreage", "deedacres", "calcacres", "totalacres"],
    "CITY": ["city", "cityname", "name", "basename", "muni", "municipality", "municipal", "juris", "jurisdiction",
             "placename", "town"],
}


def _n(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _pick(fields: list[str], role: str) -> str | None:
    norm = {_n(f): f for f in fields}
    for cand in SYN[role]:
        if cand in norm:
            return norm[cand]
    return None


@dataclass
class ClientLayer:
    kind: str
    features: list = field(default_factory=list)       # [{"props", "geom"(WGS84)}], normalised props
    files: list = field(default_factory=list)          # [{"path", "sha", "n", "used", "fields", "crs", "note"}]
    problems: list = field(default_factory=list)       # files that could not be used, with the reason


def _files(opp: str, kind: str) -> list[Path]:
    out = []
    for base in (site_dir(opp), CLIENT_DIR / SHARED):
        d = base / kind
        if d.is_dir():
            out += sorted(p for p in d.iterdir() if p.suffix.lower() in geofiles.SUPPORTED
                          and not p.name.startswith(("_", "~$")))
    return out


def load_layer(opp: str, kind: str, area_wgs) -> ClientLayer:
    """Read every client file of one kind; keep features that touch `area_wgs`; normalise attribute names."""
    lay = ClientLayer(kind)
    for p in _files(opp, kind):
        rel = _rel(p)
        try:
            feats, info = geofiles.read(p)
        except (geofiles.GeoFileError, OSError, ValueError) as e:
            lay.problems.append({"path": rel, "error": str(e)})
            continue
        if not feats:
            lay.problems.append({"path": rel, "error": "no polygons in the file"})
            continue
        fields = sorted({k for f in feats for k in f["props"]})
        used, note = {}, []
        roles = {"parcels": ["PIN", "OWNER", "ADDRESS", "ZONING", "ACRES"], "city_limits": ["CITY"],
                 "zoning_map": ["ZONING"], "buildings": []}[kind]
        for role in roles:
            used[role] = _pick(fields, role)
        if kind == "zoning_map" and not used["ZONING"]:
            lay.problems.append({"path": rel, "error": f"no column with the district code found (columns: "
                                                        f"{', '.join(fields[:15])}); name it ZONING"})
            continue
        if kind == "parcels" and not used["PIN"]:
            note.append("no parcel-number column found; parcels numbered by the tool")
        if kind == "parcels" and not used["OWNER"]:
            note.append("no owner column found")
        near = [f for f in feats if f["geom"].intersects(area_wgs)]
        for i, f in enumerate(near):
            pr = f["props"]
            if kind == "parcels":
                f["props"] = {**pr, "PIN": str(pr.get(used["PIN"]) or f"{p.stem}-{i + 1}") if used["PIN"] else f"{p.stem}-{i + 1}",
                              "OWNER": (pr.get(used["OWNER"]) if used["OWNER"] else None) or "UNKNOWN (not in client file)",
                              "ADDRESS": pr.get(used["ADDRESS"]) if used["ADDRESS"] else "",
                              "CLIENT_ZONING": (str(pr.get(used["ZONING"])).strip() if used["ZONING"] and pr.get(used["ZONING"]) else None),
                              "NETACRES": pr.get(used["ACRES"]) if used["ACRES"] else None,
                              "_client_file": rel}
            elif kind == "city_limits":
                name = (pr.get(used["CITY"]) if used["CITY"] else None) or p.stem.replace("_", " ")
                f["props"] = {**pr, "City": re.sub(r"\s+(city|town)$", "", str(name).strip(), flags=re.I)}
            elif kind == "zoning_map":
                f["props"] = {**pr, "district": str(pr.get(used["ZONING"])).strip()}
            else:
                f["props"] = {**pr, "taxpin": None}
        lay.features += near
        lay.files.append({"path": rel, "sha": sha(p), "n": len(near), "n_file": len(feats), "fields": used,
                          "crs": info["crs"], "format": info["format"],
                          "note": "; ".join(note + ([f"{info['skipped']} non-polygon features skipped"] if info["skipped"] else []))})
    return lay


# ---------------------------------------------------------------------------------------------- the fill-in workbook
WB_SITE, WB_PARCEL, WB_FIELD, WB_START = "Site values", "Parcel questions", "Field visit", "Start here"
SITE_ITEMS = [   # key, label, unit/allowed, what it replaces
    ("ground_ft", "Existing-site ground elevation", "feet above sea level", "the sheet / SCIP value or USGS at ring centre"),
    ("radius_ft", "Search ring radius", "feet", "the tranche sheet"),
    ("rad_ft", "Requested RAD (antenna centreline)", "feet", "the tranche sheet"),
    ("tower_h_ft", "Tower height to assume (fixed for every parcel)", "feet", "the SCIP formula (RAD rounded up + 5 ft, per candidate ground)"),
    ("compound_ft", "Compound size (square, side length)", "feet", "the default compound size (100 x 100 ft)"),
    ("flood_policy", "May the compound be in a mapped floodplain / wetland?", "Allowed / Not allowed", "the default: such parcels are Unresolved"),
    ("oak_radio", "Oakland: does a cellular tower count as a 'Radio tower' special use?", "Yes / No", "the default: Unresolved until the Zoning Official answers"),
]
PARCEL_Q = {   # question kind -> (question text, allowed answers or None for free text)
    "district": ("Zoning district of this parcel (code as on the official map)", None),
    "anchors": ("Can the guy anchors be placed (easement from owner / neighbour)?", ["Yes", "No"]),
    "rf_lower": ("Does RF accept the lower antenna this parcel's ground would give?", ["Yes", "No"]),
    "cb_relief": ("Will the Board of Adjustment reduce the dwelling setback (pre-application meeting)?", ["Yes", "No"]),
    "dwelling_sep": ("A house the footprint map misses is near the tower spot: is it at least the tower height away "
                     "(measure on the aerial / ring drive)?", ["Yes", "No"]),
}


@dataclass
class Answers:
    site: dict = field(default_factory=dict)            # key -> {"value", "source", "where"}
    parcels: dict = field(default_factory=dict)         # pin -> {kind: {"value", "source", "where"}}
    field_visit: dict = field(default_factory=dict)     # pin -> {"exclude", "access", "note", "source", "where"}
    problems: list = field(default_factory=list)        # answers not used (no source, bad value)
    path: str = ""


def workbook_path(opp: str) -> Path:
    return site_dir(opp) / f"{opp}_fill_in.xlsx"


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def read_answers(opp: str) -> Answers:
    a = Answers()
    p = workbook_path(opp)
    if not p.exists():
        return a
    a.path = _rel(p)
    try:
        wb = openpyxl.load_workbook(p, data_only=True, read_only=True)
    except Exception as e:  # noqa: BLE001
        a.problems.append(f"{a.path} could not be read ({e}); answers in it were not used")
        return a

    def rows(sheet):
        if sheet not in wb.sheetnames:
            return []
        it = wb[sheet].iter_rows(values_only=True)
        head = None
        out = []
        for i, r in enumerate(it, start=1):
            if head is None:
                if r and r[0] == "Key":
                    head = [str(x or "") for x in r]
                continue
            if r and any(v not in (None, "") for v in r):
                out.append((i, dict(zip(head, r))))
        return out

    for i, r in rows(WB_SITE):
        val, src, key = r.get("Your value"), r.get("Source of your value (required)"), r.get("Key")
        if val in (None, ""):
            continue
        where = f"{a.path}, sheet '{WB_SITE}', row {i}"
        if not src:
            a.problems.append(f"{where}: '{r.get('Item')}' = {val} has no source, so it was not used")
            continue
        if key in ("ground_ft", "radius_ft", "rad_ft", "tower_h_ft", "compound_ft"):
            v = _num(val)
            if v is None or v <= 0:
                a.problems.append(f"{where}: '{val}' is not a number, so it was not used")
                continue
            val = v
        elif key == "flood_policy":
            val = "Allowed" if str(val).strip().lower().startswith("allow") else "Not allowed" \
                if str(val).strip().lower().startswith("not") else None
        elif key == "oak_radio":
            val = {"y": "Yes", "n": "No"}.get(str(val).strip().lower()[:1])
        if val is None:
            a.problems.append(f"{where}: answer not one of the allowed values, so it was not used")
            continue
        a.site[key] = {"value": val, "source": str(src), "where": where}

    for i, r in rows(WB_PARCEL):
        val, src, kind, pin = r.get("Your answer"), r.get("Source of your answer (required)"), r.get("Key"), r.get("PIN")
        kind = (kind or "").split(":")[0]
        if val in (None, "") or kind not in PARCEL_Q:
            continue
        where = f"{a.path}, sheet '{WB_PARCEL}', row {i}"
        if not src:
            a.problems.append(f"{where}: answer for parcel {pin} has no source, so it was not used")
            continue
        allowed = PARCEL_Q[kind][1]
        if allowed:
            val = {"y": "Yes", "n": "No"}.get(str(val).strip().lower()[:1])
            if val is None:
                a.problems.append(f"{where}: answer must be Yes or No, so it was not used")
                continue
        a.parcels.setdefault(str(pin), {})[kind] = {"value": str(val).strip(), "source": str(src), "where": where}

    for i, r in rows(WB_FIELD):
        pin = str(r.get("PIN") or "")
        exc, acc, note, src = (r.get("Exclude this parcel? (Yes)"), r.get("Road access OK? (Yes / No)"),
                               r.get("Field note"), r.get("Who / date (required)"))
        if not any(v not in (None, "") for v in (exc, acc, note)):
            continue
        where = f"{a.path}, sheet '{WB_FIELD}', row {i}"
        if not src:
            a.problems.append(f"{where}: field-visit entry for parcel {pin} has no source ('who / date'), so it was not used")
            continue
        a.field_visit[pin] = {"exclude": str(exc or "").strip().lower().startswith("y"),
                              "access": {"y": True, "n": False}.get(str(acc or "").strip().lower()[:1]),
                              "note": str(note or "").strip(), "source": str(src), "where": where}
    wb.close()
    return a


def _style(ws, widths, head_row):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    for c in ws[head_row]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E79")
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = ws.cell(row=head_row + 1, column=1)


def _answer_cols(ws, cols, first, last):
    fill = PatternFill("solid", fgColor="FFF2CC")
    for col in cols:
        for r in range(first, last + 1):
            ws.cell(row=r, column=col).fill = fill


def write_workbook(ctx, needs: list[dict]) -> Path | None:
    """(Re)write the fill-in workbook for ctx's site. Answers already in it are carried over, including answers to
    questions this run no longer asks (they may be what resolved the question)."""
    opp = ctx.row.opp_id
    ensure_folders(opp)
    p = workbook_path(opp)
    old = read_answers(opp) if p.exists() else Answers()
    wb = openpyxl.Workbook()

    # --- Start here
    ws = wb.active
    ws.title = WB_START
    ws["A1"] = f"{opp} - what is missing, where to get it, where to put it"
    ws["A1"].font = Font(bold=True, size=14)
    lines = [
        f"Last report: {date.today().isoformat()}. Result status: {ctx.completeness}.",
        "1. Find each missing item below. 2. Get it from the source named. 3. Put files in the folder named, or type "
        "answers in the yellow cells of the other sheets, always with the source. 4. Re-run the report "
        "(double-click 'Generate report.bat' and type the opportunity ID).",
        "Your files and answers replace the public data and the tool's default assumptions for that item; the report "
        "lists every replacement. Answers without a source are not used.",
        f"Folders for this site: client_data/{opp}/ ... ; for data covering many sites (e.g. a whole county): "
        f"client_data/_shared/ ... ; zoning rules for a new city or county: client_data/_shared/zoning_rules/.",
        f"Accepted map files: {FILE_TYPES}.",
    ]
    for i, t in enumerate(lines, start=3):
        ws.cell(row=i, column=1, value=t).alignment = Alignment(wrap_text=True)
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=6)
        ws.row_dimensions[i].height = 32
    hr = 3 + len(lines) + 1
    head = ["#", "What is missing", "Why it matters", "Where to get it", "What to provide", "Where to put it"]
    for j, h in enumerate(head, start=1):
        ws.cell(row=hr, column=j, value=h)
    for k, n in enumerate(needs, start=1):
        for j, v in enumerate([k, n["what"], n["why"], n["get"], n["provide"], n["put"]], start=1):
            ws.cell(row=hr + k, column=j, value=v).alignment = Alignment(wrap_text=True, vertical="top")
    if not needs:
        ws.cell(row=hr + 1, column=2, value="Nothing is missing for this site.")
    _style(ws, [4, 34, 40, 40, 36, 44], hr)

    # --- Site values
    ws = wb.create_sheet(WB_SITE)
    ws["A1"] = "Values that replace the tranche sheet or the tool's defaults. Fill 'Your value' and its source."
    head = ["Key", "Item", "Unit / allowed", "Value used in the last report", "Where that value came from",
            "Your value", "Source of your value (required)", "Replaces"]
    for j, h in enumerate(head, start=1):
        ws.cell(row=3, column=j, value=h)
    used = _site_used(ctx)
    items = [it for it in SITE_ITEMS if it[0] != "oak_radio" or any(r.jurisdiction == "oakland" for r in ctx.results)]
    for k, (key, label, unit, repl) in enumerate(items, start=4):
        prev = old.site.get(key, {})
        cur, src_now = used.get(key, ("", ""))
        for j, v in enumerate([key, label, unit, cur, src_now, prev.get("value"), prev.get("source"), repl], start=1):
            ws.cell(row=k, column=j, value=v).alignment = Alignment(wrap_text=True, vertical="top")
    last = 3 + len(items)
    _style(ws, [12, 40, 18, 18, 30, 16, 36, 40], 3)
    _answer_cols(ws, [6, 7], 4, last)
    dv = DataValidation(type="list", formula1='"Allowed,Not allowed"', allow_blank=True)
    dv2 = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(dv); ws.add_data_validation(dv2)
    for k, it in enumerate(items, start=4):
        if it[0] == "flood_policy":
            dv.add(ws.cell(row=k, column=6))
        if it[0] == "oak_radio":
            dv2.add(ws.cell(row=k, column=6))

    # --- Parcel questions
    ws = wb.create_sheet(WB_PARCEL)
    ws["A1"] = "One row per open question on a parcel. Answer in the yellow cells; the source is required."
    head = ["Key", "Letter", "Owner", "PIN", "Disposition now", "Question", "Allowed answers", "Your answer",
            "Source of your answer (required)"]
    for j, h in enumerate(head, start=1):
        ws.cell(row=3, column=j, value=h)
    qrows, seen = [], set()
    for r in ctx.results:
        for u in r.unresolved:
            kind = classify(u["missing"])
            if kind in PARCEL_Q and (r.pin, kind) not in seen:
                seen.add((r.pin, kind))
                qrows.append((kind, r.letter, r.owner, r.pin, r.disposition))
    for pin, kinds in old.parcels.items():          # keep answered rows even if the question is now resolved
        for kind in kinds:
            if (pin, kind) not in seen:
                r = next((x for x in ctx.results if x.pin == pin), None)
                qrows.append((kind, r.letter if r else "", r.owner if r else "", pin, r.disposition if r else ""))
                seen.add((pin, kind))
    yn = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(yn)
    for k, (kind, letter, owner, pin, disp) in enumerate(qrows, start=4):
        q, allowed = PARCEL_Q[kind]
        prev = old.parcels.get(pin, {}).get(kind, {})
        for j, v in enumerate([f"{kind}:{pin}", letter, owner, pin, disp, q, " / ".join(allowed) if allowed else "text",
                               prev.get("value"), prev.get("source")], start=1):
            ws.cell(row=k, column=j, value=v).alignment = Alignment(wrap_text=True, vertical="top")
        if allowed:
            yn.add(ws.cell(row=k, column=8))
    _style(ws, [18, 7, 30, 16, 14, 48, 14, 16, 36], 3)
    _answer_cols(ws, [8, 9], 4, 3 + max(1, len(qrows)))

    # --- Field visit
    ws = wb.create_sheet(WB_FIELD)
    ws["A1"] = ("Results of the ring drive / landowner contact, per parcel. 'Exclude' removes a parcel from the "
                "candidates; 'Road access OK? = No' excludes it too; notes are printed in the report.")
    head = ["Key", "Letter", "Owner", "PIN", "Disposition now", "Exclude this parcel? (Yes)",
            "Road access OK? (Yes / No)", "Field note", "Who / date (required)"]
    for j, h in enumerate(head, start=1):
        ws.cell(row=3, column=j, value=h)
    frows = [r for r in ctx.results if r.disposition in ("Pursue", "Unresolved") or r.pin in old.field_visit]
    frows.sort(key=lambda r: ({"Pursue": 0, "Unresolved": 1}.get(r.disposition, 2), len(r.letter), r.letter))
    for k, r in enumerate(frows, start=4):
        prev = old.field_visit.get(r.pin, {})
        acc = prev.get("access")
        for j, v in enumerate([f"field:{r.pin}", r.letter, r.owner, r.pin, r.disposition,
                               "Yes" if prev.get("exclude") else None,
                               None if acc is None else ("Yes" if acc else "No"), prev.get("note") or None,
                               prev.get("source")], start=1):
            ws.cell(row=k, column=j, value=v).alignment = Alignment(wrap_text=True, vertical="top")
    _style(ws, [18, 7, 30, 16, 14, 14, 14, 50, 26], 3)
    _answer_cols(ws, [6, 7, 8, 9], 4, 3 + max(1, len(frows)))

    try:
        tmp = p.with_suffix(".tmp.xlsx")
        wb.save(tmp)
        tmp.replace(p)
        return p
    except PermissionError:
        log.warning("%s is open in Excel - close it and re-run; the new questions were not written", p.name)
        return None


def _site_used(ctx) -> dict:
    row = ctx.row
    out = {"radius_ft": (row.radius_ft, "tranche sheet" if "radius_ft" not in (row.filled or {}) else "supplement"),
           "rad_ft": (row.rad_ft, "tranche sheet"),
           "tower_h_ft": (ctx.tower_h, "SCIP formula from RAD"),
           "compound_ft": (ctx.compound_ft, "default"),
           "flood_policy": ("Unresolved (not decided)", "default"),
           "oak_radio": ("Unresolved (not decided)", "default")}
    if ctx.base_ground_ft is not None:
        out["ground_ft"] = (ctx.base_ground_ft, {"input": "tranche sheet / SCIP", "usgs": "USGS at ring centre"}
                            .get(ctx.base_ground_src, ctx.base_ground_src))
    for k, v in (ctx.client_values or {}).items():
        out[k] = (v["value"], f"client: {v['source']}")
    return out


# ---------------------------------------------------------------------------------------------- what to get, where
def classify(missing: str) -> str:
    m = missing.lower()
    for key, words in (("rules", ("zoning rules for", "the part of the parcel in")),
                       ("parcels", ("parcels for part", "county parcel")),
                       ("district", ("zoning district", "district of the parcel", "district '")),
                       ("anchors", ("guy anchors",)), ("rf_lower", ("rf tolerance",)),
                       ("flood_policy", ("floodplain",)), ("oak_radio", ("radio tower",)),
                       ("cb_relief", ("board of adjustment would reduce",)),
                       ("dwelling_sep", ("footprint layer does not show",)),
                       ("access", ("road access",)), ("buildings", ("separation not tested", "building footprints")),
                       ("airports", ("airport",)), ("towers", ("registered towers",)),
                       ("outage", ("unavailable", "not checked", "data source problem")),
                       ("chapter", ("cbmc",))):
        if any(w in m for w in words):
            return key
    return "other"


def needs(ctx) -> list[dict]:
    """What is missing for this site, in the client's terms: where to get it, what to provide, where to put it."""
    opp = ctx.row.opp_id
    county = ctx.place.get("county") or "the county"
    city = ctx.place.get("city")
    wb = f"client_data/{opp}/{opp}_fill_in.xlsx"
    out, seen = [], set()

    def add(key, what, why, get, provide, put):
        if key not in seen:
            seen.add(key)
            out.append({"key": key, "what": what, "why": why, "get": get, "provide": provide, "put": put})

    if ctx.coverage is not None and ctx.coverage < 0.8 and not ctx.client_layers.get("parcels", ClientLayer("parcels")).features:
        add("parcels", f"Parcel boundaries for {county}",
            f"Only {100 * ctx.coverage:.0f}% of the ring has parcel data; parcels decide the candidate list. This tool "
            f"reads Pottawattamie County's public GIS only.",
            f"{county} Assessor / GIS office (ask for a parcel shapefile or GeoJSON of the ring area, or download from "
            f"the county GIS / Beacon site); the Iowa statewide parcel layer (2017) as a stop-gap",
            f"Parcel polygons with parcel number, owner, site address (and zoning, if they have it). {FILE_TYPES}.",
            f"client_data/{opp}/parcels/ (this site) or client_data/_shared/parcels/ (whole county)")
    for name, applies in rules_needed(ctx):
        add(f"rules:{name}", f"Zoning rules for {name}",
            "Without them neither the tower use nor height / setback limits are known; parcels there stay Unresolved.",
            f"{name} zoning ordinance (city / county code website, or the clerk): the district list and the wireless / "
            f"tower section",
            "1) the ordinance as PDF/TXT/HTML; 2) the zoning-rules workbook filled from it (one row per district, "
            "quotes copied word for word, 'filled_by' completed)",
            f"1) client_data/_shared/ordinances/  2) client_data/_shared/zoning_rules/{rules_file_name(name)}")
    for r in [*ctx.results]:
        for u in r.unresolved:
            k = classify(u["missing"])
            if k == "rules":
                name = re.sub(r"^(zoning rules for (the )?|the part of the parcel in )", "", u["missing"], flags=re.I)
                add(f"rules:{name}", f"Zoning rules for {name}",
                    "Without them neither the tower use nor height / setback limits are known; parcels stay Unresolved.",
                    f"{name} zoning ordinance (city / county code website, or the clerk) - the district list and the "
                    f"wireless / tower section",
                    f"1) the ordinance as PDF/TXT/HTML; 2) the zoning-rules workbook filled from it (one row per "
                    f"district, quotes copied word for word)",
                    f"1) client_data/_shared/ordinances/  2) client_data/_shared/zoning_rules/{rules_file_name(name)}")
            elif k == "district":
                add("district", "Zoning district of some parcels",
                    "The district decides whether a tower is allowed and how (by right / conditional).",
                    f"Official zoning map from {r.city or county} planning / clerk (GIS file if they have one, else PDF)",
                    "A zoning GIS file, or the district per parcel typed in the workbook",
                    f"client_data/{opp}/zoning_map/ (GIS file) or {wb}, sheet '{WB_PARCEL}'")
            elif k in ("anchors", "rf_lower", "cb_relief", "dwelling_sep"):
                who = {"anchors": "landowner / neighbour; Tinlam construction", "rf_lower": "Tinlam RF engineering",
                       "cb_relief": "Council Bluffs Community Development (pre-application meeting)",
                       "dwelling_sep": "aerial imagery (Google / county Beacon) or the ring drive"}[k]
                add(k, u["missing"], u["why"][:160], who, "Yes / No answer with who confirmed it",
                    f"{wb}, sheet '{WB_PARCEL}'")
            elif k == "flood_policy":
                add(k, "Client policy on floodplain / wetland compounds", u["why"][:160], "Tinlam (client policy)",
                    "Allowed / Not allowed", f"{wb}, sheet '{WB_SITE}'")
            elif k == "oak_radio":
                add(k, u["missing"], u["why"][:160], "City of Oakland Zoning Official (written interpretation)",
                    "Yes / No", f"{wb}, sheet '{WB_SITE}'")
    for u in ctx.site_unresolved:
        k = classify(u["missing"])
        if k == "access":
            add(k, "Road access / frontage of candidate parcels", u["why"][:160], "Ring drive (field visit)",
                "Per parcel: road access OK (Yes / No), exclude (Yes), notes", f"{wb}, sheet '{WB_FIELD}'")
        elif k == "buildings":
            add(k, "Building footprints", "The separation test could not run.",
                f"{county} GIS, or Microsoft US Building Footprints", f"Building polygons. {FILE_TYPES}.",
                f"client_data/{opp}/buildings/")
        elif k == "chapter":
            add(k, u["missing"], u["why"][:160], "the city code website (manual copy)", "Chapter text (PDF/TXT)",
                "client_data/_shared/ordinances/ - then ask the tool maintainer to add its limits")
    for s, v in (ctx.sources or {}).items():
        if v["status"] == "not covered" and s == "buildings":
            add("buildings", f"Building footprints for {county}",
                "No public building layer covers this ring, so the separation from homes / buildings was not tested; "
                "Pursue parcels stay Unresolved until it is.",
                f"{county} GIS office, or Microsoft US Building Footprints (free download, by state)",
                f"Building polygons. {FILE_TYPES}.", f"client_data/{opp}/buildings/ or client_data/_shared/buildings/")
        if v["status"] == "suspect" and s == "buildings":
            add("buildings", "Building footprints (the public layer looks incomplete here)", v.get("error", "")[:160],
                f"{county} GIS office, or Microsoft US Building Footprints; or re-run later",
                f"Building polygons. {FILE_TYPES}.", f"client_data/{opp}/buildings/")
        if v["status"] == "failed" and s in ("parcels", "municipal", "buildings", "county_zoning"):
            kind = {"parcels": "parcels", "municipal": "city_limits", "buildings": "buildings",
                    "county_zoning": "zoning_map"}[s]
            add(f"outage:{s}", f"{s.replace('_', ' ')} (public source failed on this run)",
                v.get("error", "")[:160], "re-run later; or the county / city GIS office",
                f"The same layer as a file. {FILE_TYPES}.", f"client_data/{opp}/{kind}/")
    for p_ in (ctx.client_problems or []):
        add(f"bad:{p_}", "A file or answer you supplied could not be used", p_, "-", "Fix as described and re-run",
            "same place")
    return out


# ---------------------------------------------------------------------------------------------- zoning-rules workbooks
def _rules_dir() -> Path:
    return CLIENT_DIR / SHARED / "zoning_rules"


def _ord_dirs() -> list[Path]:
    return [CLIENT_DIR / SHARED / "ordinances"]
GEN_ITEMS = [   # key, label, how to write the value
    ("max_height_ft", "Maximum tower height anywhere in this jurisdiction", "feet; blank = no limit"),
    ("setback", "Tower setback from the host parcel's lines", "feet (e.g. 50), or H = tower height, or 110%H"),
    ("separation_dwellings", "Minimum distance from dwellings (homes)", "feet, or H, or 300%H; blank = none"),
    ("separation_buildings", "Minimum distance from any building", "feet, or H; blank = none"),
    ("separation_districts", "Minimum distance from the districts marked 'Yes' in the last column of the Districts "
                             "sheet (e.g. 'from any residential district')", "feet, or H, or n%H; blank = none"),
    ("separation_towers", "Minimum distance from other towers (FCC-registered)", "feet, or H, or n%H; blank = none"),
    ("approval_conditional", "Who approves a conditional / special use", "text (e.g. Board of Adjustment)"),
]
DIST_HEAD = ["District code", "District name", "Towers allowed?", "By right up to (ft)", "Section", "Page",
             "Quote from the ordinance (word for word)", "Keep towers away from this district? (Yes)"]
DIST_LABEL = {"setback": "Tower setback from the host parcel's lines", "separation_dwellings": "Minimum distance from dwellings (homes)",
              "separation_buildings": "Minimum distance from any building",
              "separation_districts": "Minimum distance from the listed districts",
              "separation_towers": "Minimum distance from other towers"}
DIST_RULES = tuple(DIST_LABEL)
ALLOWED = ["By right", "Conditional", "By right up to height, conditional above", "Not allowed"]


def rules_needed(ctx) -> list[tuple[str, str]]:
    """(name, applies_to) of every jurisdiction in or near the ring that has no rules yet."""
    from .zoning_kb import city_index
    cities = city_index(ctx.kb)
    out = []
    if ctx.jurisdictions:                  # the jurisdictions actually in the ring, once they are known
        for j in ctx.jurisdictions:
            if j["key"].startswith("other_county:"):
                c = j["key"].split(":", 1)[1]
                out.append((f"{c} (unincorporated)", f"County: {c}"))
            elif j["key"].startswith("other:"):
                c = j["key"].split(":", 1)[1]
                out.append((f"City of {c}", f"City: {c}"))
        for r in ctx.results:              # a parcel reaching into a city outside the ring part
            if r.jurisdiction.startswith("other:") and (f"City of {r.city}", f"City: {r.city}") not in out:
                out.append((f"City of {r.city}", f"City: {r.city}"))
        return out
    if ctx.county_key.startswith("other_county:"):
        c = ctx.county_key.split(":", 1)[1]
        out.append((f"{c} (unincorporated)", f"County: {c}"))
    names = {m_["props"].get("City") for m_ in ctx.municipal if m_["geom_utm"].intersects(ctx.ring_utm)}
    names |= {r.city for r in ctx.results if r.jurisdiction.startswith("other:")}
    for city in sorted(n for n in names if n):
        if city.strip().lower() not in cities:
            out.append((f"City of {city}", f"City: {city}"))
    return out


def rules_file_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ()_-]", "", name).strip() + ".xlsx"


def write_rules_template(name: str, applies_to: str):
    _rules_dir().mkdir(parents=True, exist_ok=True)
    p = _rules_dir() / rules_file_name(name)
    if p.exists():
        return p
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Jurisdiction"
    info = [("Key", "Value", "Notes"),
            ("name", name, "As it should appear in the report"),
            ("applies_to", applies_to, "City: <name as on the city-limit map>  or  County: <county name> (unincorporated)"),
            ("ordinance_title", None, "e.g. Sioux City Municipal Code, Chapter 25 Zoning"),
            ("ordinance_url", None, "Web address of the ordinance"),
            ("ordinance_files", None, "File name(s) you put in client_data/_shared/ordinances/, comma-separated"),
            ("zoning_contact", None, "Office, phone"),
            ("filled_by", None, "Who filled this workbook and when (required)")]
    for r in info:
        ws.append(list(r))
    _style(ws, [18, 50, 70], 1)
    _answer_cols(ws, [2], 2, len(info))
    ws2 = wb.create_sheet("General rules")
    ws2.append(["Key", "Rule", "How to write the value", "Value", "Section", "Page", "Quote from the ordinance (word for word)"])
    for k, label, how in GEN_ITEMS:
        ws2.append([k, label, how, None, None, None, None])
    _style(ws2, [20, 44, 34, 16, 12, 7, 70], 1)
    _answer_cols(ws2, [4, 5, 6, 7], 2, 1 + len(GEN_ITEMS))
    ws3 = wb.create_sheet("Districts")
    ws3.append(DIST_HEAD)
    _style(ws3, [12, 30, 30, 14, 12, 7, 70, 22], 1)
    _answer_cols(ws3, list(range(1, 9)), 2, 40)
    dv = DataValidation(type="list", formula1='"' + ",".join(ALLOWED) + '"', allow_blank=True)
    ws3.add_data_validation(dv)
    dv.add("C2:C200")
    wb.save(p)
    return p


def _ord_pages(paths) -> list[str]:
    from .zoning_kb import _norm
    pages = []
    cache_dir = ROOT / "data" / "cache" / "ordinance_pages"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for p in paths:
        c = cache_dir / (sha(p) + ".json")
        if c.exists():
            pages += json.loads(c.read_text(encoding="utf-8"))
            continue
        if p.suffix.lower() == ".pdf":
            import pdfplumber
            with pdfplumber.open(p) as pdf:
                pp = [(x.extract_text() or "") for x in pdf.pages]
        else:
            t = p.read_text(encoding="utf-8", errors="replace")
            pp = [re.sub(r"<[^>]+>", " ", t)]
        c.write_text(json.dumps(pp), encoding="utf-8")
        pages += pp
    return [_norm(x) for x in pages]


def _dist(v):
    """'50' -> ('ft', 50); 'H' -> ('pctH', 100); '110%H' -> ('pctH', 110); blank -> None."""
    if v in (None, ""):
        return None
    s = str(v).replace(" ", "").upper()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)%H", s)
    if m:
        return ("pctH", float(m.group(1)))
    if s in ("H", "100%H"):
        return ("pctH", 100.0)
    n = _num(s.rstrip("FT"))
    return ("ft", n) if n is not None else ("bad", str(v))


def load_rules():
    """Filled zoning-rules workbooks -> {key: Jurisdiction} plus problems. A workbook counts as filled when it has at
    least one district row with 'Towers allowed?' and a 'filled_by'."""
    out, problems = {}, []
    if not _rules_dir().is_dir():
        return out, problems
    for p in sorted(_rules_dir().glob("*.xlsx")):
        if not p.name.startswith(("~$", "_")):
            load_rules_file(p, out, problems)
    return out, problems


def load_rules_file(p: Path, out: dict, problems: list):
    """Read one zoning-rules workbook into `out` (key -> Jurisdiction); reasons it cannot be used go to `problems`."""
    from .zoning_kb import Jurisdiction, Provision, _norm
    rel = _rel(p)
    try:
        wb = openpyxl.load_workbook(p, data_only=True, read_only=True)
        info = {r[0]: r[1] for r in wb["Jurisdiction"].iter_rows(min_row=2, values_only=True) if r and r[0]}
        gen = {r[0]: r for r in wb["General rules"].iter_rows(min_row=2, values_only=True) if r and r[0]}
        dist = [r for r in wb["Districts"].iter_rows(min_row=2, values_only=True) if r and r[0] and r[2]]
        wb.close()
    except Exception as e:  # noqa: BLE001
        problems.append(f"{rel}: could not be read ({e})")
        return
    if not dist:
        return                       # template not filled yet
    if not info.get("filled_by"):
        problems.append(f"{rel}: 'filled_by' (who filled it, when) is empty, so the rules were not used")
        return
    name = str(info.get("name") or p.stem)
    applies = str(info.get("applies_to") or "")
    key = "client:" + _n(name)
    files = [x.strip() for x in str(info.get("ordinance_files") or "").split(",") if x.strip()]
    paths = []
    for f in files:
        hit = [d / f for d in _ord_dirs() if (d / f).exists()]
        if hit:
            paths.append(hit[0])
        else:
            problems.append(f"{rel}: ordinance file '{f}' not found in client_data/_shared/ordinances/")
    norm_pages = _ord_pages(paths) if paths else []
    jprob = []

    def prov(pid, section, page, quote, topic=""):
        pr = Provision(id=f"{key}:{pid}", jurisdiction=key, section=str(section or "?"),
                       anchor=" ".join(str(quote or "").split()), topic=topic,
                       page=int(page) if _num(page) else None)
        a = _norm(pr.anchor)
        if a and any(a in t for t in norm_pages):
            pr.verified = True
            pr.found_page = next((i + 1 for i, t in enumerate(norm_pages) if a in t), None)
        else:
            jprob.append(f"{name}: quote for {pid} ({'none given' if not a else 'not found in the ordinance files'})")
        return pr

    general = {}
    raw = {"permitting": {}, "client_file": rel, "filled_by": info.get("filled_by")}
    for k, label, _ in GEN_ITEMS:
        r = gen.get(k)
        if not r or r[3] in (None, ""):
            continue
        if k == "max_height_ft":
            raw[k] = _num(r[3])
        elif k == "approval_conditional":
            raw[k] = str(r[3])
        else:
            d = _dist(r[3])
            if d and d[0] == "bad":
                problems.append(f"{rel}: '{label}' = '{r[3]}' is not feet, H or n%H; ignored")
                continue
            raw[k] = d
        general[k] = prov(k, r[4], r[5], r[6], topic=label)
    districts, protected = {}, set()
    for r in dist:
        code, dname, allowed, upto, sec, page, quote, away = (list(r) + [None] * 8)[:8]
        if str(away or "").strip().lower() in ("yes", "y", "x", "true"):
            protected.add(str(code).strip())
        a = str(allowed).strip().lower()
        d = {"name": f"{dname or code} ({code})" if dname else str(code)}
        if a.startswith("not"):
            d.update(listed=False, note=f"towers are not allowed ({sec or 'per client rules'})")
        elif a.startswith("by right up"):
            d.update(listed=True, by_right_max_ft=_num(upto) or 0)
        elif a.startswith("by right"):
            d.update(listed=True, by_right_max_ft=1e9)
        else:
            d.update(listed=True, by_right_max_ft=0)
        pv = prov(f"district {code}", sec, page, quote, topic=f"use permission {code}")
        d["by_right_prov"] = d["conditional_prov"] = pv
        districts[str(code).strip()] = d
    m_city = re.match(r"\s*city\s*:\s*(.+)", applies, re.I)
    m_cty = re.match(r"\s*county\s*:\s*(.+?)(\s*\(unincorporated\))?\s*$", applies, re.I)
    if m_city:
        raw["municipal_name"] = m_city.group(1).strip()
        kind = "city"
    elif m_cty:
        raw["county_name"] = m_cty.group(1).strip()
        kind = "county"
    else:
        problems.append(f"{rel}: 'applies_to' must be 'City: <name>' or 'County: <name>'; rules not used")
        return
    raw["max_height_ft"] = raw.get("max_height_ft")
    raw["protected_districts"] = protected
    if raw.get("separation_districts") and not protected:
        problems.append(f"{rel}: 'separation_districts' is set but no district is marked 'Yes' in the last column of "
                        f"the Districts sheet, so it applies to none")
    appr = raw.get("approval_conditional") or "conditional / special use approval"
    process = {"by_right": {"level": 2, "label": "Building permit (by-right use, per client-supplied rules)"},
               "conditional": {"level": 4, "label": f"{appr} (per client-supplied rules)"}}
    raw["permitting"] = {
        "height_eval": f"{'Maximum ' + format(raw['max_height_ft'], '.0f') + ' ft' if raw.get('max_height_ft') else 'No height limit given'} (client-supplied rules).",
        "setbacks_eval": "; ".join(f"{DIST_LABEL[k]}: {_fmt_dist(raw.get(k))}" for k, lab, _ in GEN_ITEMS if k in DIST_RULES
                                   and (k in ("setback", "separation_dwellings", "separation_buildings") or raw.get(k)))
                         + (f" (districts: {', '.join(sorted(protected))})" if raw.get("separation_districts") and protected else ""),
        "zoning_map": "Client-supplied zoning map / district answers (client_data/).",
        "timeframe": "Not given in the client-supplied rules - confirm with staff."}
    source = {"title": str(info.get("ordinance_title") or name + " ordinance"),
              "url": str(info.get("ordinance_url") or (", ".join(files) or rel)),
              "retrieved": str(info.get("filled_by") or "")}
    contacts = [{"role": "Zoning", "text": str(info["zoning_contact"]), "status": "client-supplied"}] \
        if info.get("zoning_contact") else []
    out[key] = Jurisdiction(key=key, name=name, kind="generic_" + kind, source=source, contacts=contacts,
                            general=general, districts=districts, process=process, raw=raw, problems=jprob)


def _fmt_dist(d):
    if not d:
        return "none given"
    return f"{d[1]:.0f} ft" if d[0] == "ft" else f"{d[1]:.0f}% of tower height"


def dist_ft(d, H) -> float:
    if not d:
        return 0.0
    return d[1] if d[0] == "ft" else d[1] / 100.0 * H


# ---------------------------------------------------------------------------------------------- the app's view of the workbook
# The local app (da/web.py) reads and writes the same fill-in workbook, so Excel and the browser stay interchangeable.
SHEET_COLS = {   # sheet -> {field: column number}; header row 3, answers from row 4
    WB_SITE: {"key": 1, "item": 2, "unit": 3, "used": 4, "used_from": 5, "value": 6, "source": 7, "replaces": 8},
    WB_PARCEL: {"key": 1, "letter": 2, "owner": 3, "pin": 4, "disposition": 5, "question": 6, "allowed": 7,
                "value": 8, "source": 9},
    WB_FIELD: {"key": 1, "letter": 2, "owner": 3, "pin": 4, "disposition": 5, "exclude": 6, "access": 7, "note": 8,
               "source": 9},
}
ANSWER_FIELDS = {WB_SITE: ("value", "source"), WB_PARCEL: ("value", "source"),
                 WB_FIELD: ("exclude", "access", "note", "source")}
NUMERIC_SITE = ("ground_ft", "radius_ft", "rad_ft", "tower_h_ft", "compound_ft")


def _blank(v) -> bool:
    return v is None or str(v).strip() == ""


def validate_answer(sheet: str, key: str, fields: dict) -> tuple[dict, str | None]:
    """Check one answer the way read_answers() will use it. Returns (cleaned fields, error or None). Clearing every
    answer field is always allowed (it withdraws the answer)."""
    f = {k: (None if _blank(fields.get(k)) else str(fields.get(k)).strip()) for k in ANSWER_FIELDS[sheet]}
    given = [k for k in ANSWER_FIELDS[sheet] if k != "source" and f[k] is not None]
    if not given:
        return {k: None for k in f}, None
    if f["source"] is None:
        what = "who / date" if sheet == WB_FIELD else "the source (document, person, date)"
        return f, f"Add {what}: an answer without a source is not used."
    if sheet == WB_SITE:
        if key in NUMERIC_SITE:
            v = _num(f["value"])
            if v is None or v <= 0:
                return f, "Type a number in feet (e.g. 1125)."
            f["value"] = v
        elif key == "flood_policy" and f["value"] not in ("Allowed", "Not allowed"):
            return f, "Choose Allowed or Not allowed."
        elif key == "oak_radio" and f["value"] not in ("Yes", "No"):
            return f, "Choose Yes or No."
    elif sheet == WB_PARCEL:
        kind = key.split(":")[0]
        if kind not in PARCEL_Q:
            return f, f"Unknown question '{key}'."
        if PARCEL_Q[kind][1] and f["value"] not in ("Yes", "No"):
            return f, "Choose Yes or No."
    else:
        if f["exclude"] not in (None, "Yes"):
            return f, "'Exclude' is either Yes or empty."
        if f["access"] not in (None, "Yes", "No"):
            return f, "Road access is Yes, No or empty."
    return f, None


def workbook_rows(opp: str) -> dict:
    """{sheet: [row dict]} of the answerable sheets, or {} when the workbook does not exist yet."""
    p = workbook_path(opp)
    if not p.exists():
        return {}
    wb = openpyxl.load_workbook(p, data_only=True, read_only=True)
    out = {}
    for sheet, cols in SHEET_COLS.items():
        rows = []
        if sheet in wb.sheetnames:
            for r in wb[sheet].iter_rows(min_row=4, values_only=True):
                if not r or not r[0]:
                    continue
                rows.append({k: (r[c - 1] if c - 1 < len(r) else None) for k, c in cols.items()})
        out[sheet] = rows
    wb.close()
    return out


class WorkbookLocked(RuntimeError):
    pass


def save_answer(opp: str, sheet: str, key: str, fields: dict) -> dict:
    """Validate and write one answer row into the fill-in workbook. Raises ValueError (bad answer, unknown row) or
    WorkbookLocked (open in Excel)."""
    if sheet not in SHEET_COLS:
        raise ValueError(f"unknown sheet '{sheet}'")
    clean, err = validate_answer(sheet, key, fields)
    if err:
        raise ValueError(err)
    p = workbook_path(opp)
    if not p.exists():
        raise ValueError("Generate the report once first: it creates the list of questions for this site.")
    wb = openpyxl.load_workbook(p)
    ws = wb[sheet]
    cols = SHEET_COLS[sheet]
    row = next((r for r in range(4, ws.max_row + 1) if ws.cell(row=r, column=1).value == key), None)
    if row is None:
        raise ValueError(f"'{key}' is not a question in this site's workbook; re-generate the report.")
    for k, v in clean.items():
        ws.cell(row=row, column=cols[k]).value = v          # (cell(..., value=None) would leave the old value)
    tmp = p.with_suffix(".tmp.xlsx")
    try:
        wb.save(tmp)
        tmp.replace(p)
    except PermissionError as e:
        tmp.unlink(missing_ok=True)
        raise WorkbookLocked(f"{p.name} is open in Excel - close it, then save again.") from e
    return clean
