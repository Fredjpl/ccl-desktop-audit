"""Check a file the client uploads before it is put in client_data/ (used by the local app, da/app.py).

A file is accepted only if the report generator will be able to read it, so a client learns at upload time - not
after the next report - that a shapefile lacks its .dbf, that a map holds points instead of polygons, or that it
covers a different county. Accepted files are moved into the folder the generator reads; a file they replace is
moved to client_data/_removed/ (never deleted).

What is NOT checked (docs/TRADEOFFS.md): whether the content is true. A parcel file is taken as the county's
parcels, an ordinance as the jurisdiction's ordinance. The MVP trusts the client's data and cites it as theirs.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import Point
from shapely.ops import transform as sh_transform

from . import client_data as cd
from .sources import geofiles

MAP_KINDS = ("parcels", "city_limits", "zoning_map", "buildings")
KINDS = MAP_KINDS + ("ordinances", "zoning_rules")
SIDECARS = (".dbf", ".prj", ".shx", ".cpg", ".sbn", ".sbx", ".qix", ".xml")
ORD_EXT = (".pdf", ".txt", ".html", ".htm")
MAX_BYTES = 400 * 1024 * 1024
NEAR_FT = 1000              # a shape counts as covering the site if it is within ring radius + this
ROLES = {"parcels": ["PIN", "OWNER", "ADDRESS", "ZONING", "ACRES"], "city_limits": ["CITY"],
         "zoning_map": ["ZONING"], "buildings": []}
LABEL = {"parcels": "parcel", "city_limits": "city-limit", "zoning_map": "zoning-district", "buildings": "building"}


class Rejected(ValueError):
    """The upload cannot be used; the message says why and what to do instead."""


def folder(opp: str, kind: str, scope: str) -> Path:
    if kind not in KINDS:
        raise Rejected(f"unknown kind of data '{kind}'")
    if kind == "zoning_rules":
        return cd.CLIENT_DIR / cd.SHARED / "zoning_rules"
    if kind == "ordinances":            # the rules workbooks look for ordinances in _shared only
        return cd.CLIENT_DIR / cd.SHARED / "ordinances"
    return (cd.CLIENT_DIR / cd.SHARED / kind) if scope == "shared" else (cd.site_dir(opp) / kind)


def safe_name(name: str) -> str:
    n = Path(str(name).replace("\\", "/")).name.strip()
    if not n or n.startswith((".", "_", "~$")) or re.search(r'[<>:"|?*\x00-\x1f]', n):
        raise Rejected(f"'{name}' is not a usable file name; rename the file and upload it again")
    return n


def _ring_test(lat: float, lon: float, radius_ft: float):
    """A function: WGS84 geometry -> True if it is within radius + NEAR_FT of the ring centre."""
    t = Transformer.from_crs(4326, f"+proj=aeqd +lat_0={lat} +lon_0={lon} +units=us-ft", always_xy=True)
    zone = Point(0, 0).buffer(radius_ft + NEAR_FT)
    return lambda g: sh_transform(t.transform, g).intersects(zone)


def check(opp: str, kind: str, files: list[tuple[str, bytes]], site: dict | None) -> dict:
    """Check uploaded files without storing them. `site`: {"lat", "lon", "radius_ft"} of the ring, or None.
    Returns {"ok", "main", "details": [...], "warnings": [...]} or raises Rejected."""
    if not files:
        raise Rejected("no file received")
    if sum(len(b) for _, b in files) > MAX_BYTES:
        raise Rejected(f"the upload is larger than {MAX_BYTES // 2**20} MB; send only the area around the site")
    names = [safe_name(n) for n, _ in files]
    with tempfile.TemporaryDirectory(prefix="da_upload_") as tmp:
        tmp = Path(tmp)
        for n, (_, b) in zip(names, files):
            (tmp / n).write_bytes(b)
        if kind in MAP_KINDS:
            return _check_map(kind, tmp, names, site)
        if kind == "ordinances":
            return _check_ordinance(tmp, names)
        if kind == "zoning_rules":
            return _check_rules(tmp, names)
    raise Rejected(f"unknown kind of data '{kind}'")


def _check_map(kind, tmp: Path, names, site):
    mains = [n for n in names if Path(n).suffix.lower() in geofiles.SUPPORTED]
    other = [n for n in names if n not in mains and Path(n).suffix.lower() not in SIDECARS]
    if other:
        raise Rejected(f"{', '.join(other)}: not a map file. Accepted: {cd.FILE_TYPES}. A PDF or picture of a map "
                       f"cannot be read - answer the district per parcel under 'Your answers', tab 'Parcel questions', instead.")
    if len(mains) != 1:
        raise Rejected("upload one map at a time (one .geojson / .zip / .kml / .kmz, or one shapefile with its "
                       ".dbf, .shx and .prj files)" if mains else
                       f"no map file among the files: a shapefile needs its .shp file too. Accepted: {cd.FILE_TYPES}.")
    main = mains[0]
    warnings = []
    if main.lower().endswith(".shp"):
        stems = {Path(n).stem.lower() for n in names}
        exts = {Path(n).suffix.lower() for n in names if Path(n).stem.lower() == Path(main).stem.lower()}
        if ".dbf" not in exts:
            raise Rejected(f"{main}: its .dbf file (the attribute table) is missing. Select all files of the "
                           f"shapefile together (.shp, .dbf, .shx, .prj), or zip them and upload the .zip.")
        if ".prj" not in exts:
            warnings.append("No .prj file: the coordinates are taken as longitude/latitude. If the map lands in the "
                            "wrong place, upload the .prj too.")
        if len(stems) > 1:
            raise Rejected("the files belong to different shapefiles; upload one shapefile at a time")
    try:
        feats, info = geofiles.read(tmp / main)
    except geofiles.GeoFileError as e:
        raise Rejected(str(e)) from e
    except Exception as e:  # noqa: BLE001 - any unreadable file is the client's to fix, not a crash
        raise Rejected(f"{main}: the file could not be read ({type(e).__name__}). Export it again from the GIS "
                       f"program as GeoJSON or a zipped shapefile.") from e
    if not feats:
        raise Rejected(f"{main}: no polygons found ({info.get('skipped', 0)} points or lines skipped). "
                       f"{LABEL[kind].capitalize()} data must be areas (polygons).")
    details = [f"{info['format']}, coordinate system {info['crs']}", f"{len(feats):,} {LABEL[kind]} polygon(s)"]
    if info.get("skipped"):
        warnings.append(f"{info['skipped']} point / line feature(s) skipped (only polygons are used)")
    fields = sorted({k for f in feats for k in f["props"]})
    used = {r: cd._pick(fields, r) for r in ROLES[kind]}
    if kind == "zoning_map" and not used["ZONING"]:
        raise Rejected(f"{main}: no column with the district code was found (columns: {', '.join(fields[:15]) or 'none'}). "
                       f"Rename the district column to ZONING and upload again.")
    if used:
        details.append("columns used: " + ", ".join(f"{r} = {c}" for r, c in used.items() if c))
    if kind == "parcels":
        if not used["PIN"]:
            warnings.append("No parcel-number column (PIN, PARCELID, APN ...): parcels will be numbered by the tool.")
        if not used["OWNER"]:
            warnings.append("No owner column (OWNER, OwnerName ...): owners will show as UNKNOWN in the report.")
    if site:
        near = _ring_test(site["lat"], site["lon"], site["radius_ft"])
        n = sum(1 for f in feats if near(f["geom"]))
        if n == 0:
            raise Rejected(f"{main}: none of its {len(feats):,} polygons is at this site (search ring around "
                           f"{site['lat']:.5f}, {site['lon']:.5f}). It may cover a different area or county.")
        details.append(f"{n:,} of them at this site's search ring")
    return {"ok": True, "main": main, "details": details, "warnings": warnings}


def _check_ordinance(tmp: Path, names):
    if len(names) != 1:
        raise Rejected("upload one ordinance file at a time")
    n = names[0]
    ext = Path(n).suffix.lower()
    if ext not in ORD_EXT:
        raise Rejected(f"{n}: ordinances are accepted as PDF, TXT or HTML (save the code web page as HTML)")
    warnings = []
    if ext == ".pdf":
        try:
            import pdfplumber
            with pdfplumber.open(tmp / n) as pdf:
                pages = len(pdf.pages)
                chars = sum(len(p.extract_text() or "") for p in pdf.pages)
        except Exception as e:  # noqa: BLE001
            raise Rejected(f"{n}: not a readable PDF ({type(e).__name__})") from e
        details = [f"PDF, {pages} page(s), {chars:,} characters of text"]
        if chars < 200:
            warnings.append("Almost no text in this PDF (a scan?): quotes in a zoning-rules workbook cannot be "
                            "checked against it and will show as 'not verified'. A text PDF or the web page is better.")
    else:
        t = (tmp / n).read_text(encoding="utf-8", errors="replace")
        text = re.sub(r"<[^>]+>", " ", t)
        if len(text.strip()) < 200:
            raise Rejected(f"{n}: the file has almost no text")
        details = [f"{ext[1:].upper()}, {len(text.split()):,} words"]
    return {"ok": True, "main": n, "details": details, "warnings": warnings}


def _check_rules(tmp: Path, names):
    if len(names) != 1 or not names[0].lower().endswith(".xlsx"):
        raise Rejected("upload the filled zoning-rules workbook (.xlsx) - one at a time")
    n = names[0]
    out, problems = {}, []
    import openpyxl
    try:
        wb = openpyxl.load_workbook(tmp / n, read_only=True)
        sheets = wb.sheetnames
        wb.close()
    except Exception as e:  # noqa: BLE001
        raise Rejected(f"{n}: not a readable Excel workbook") from e
    missing = [s for s in ("Jurisdiction", "General rules", "Districts") if s not in sheets]
    if missing:
        raise Rejected(f"{n}: sheet(s) {', '.join(missing)} missing - start from the template (Download template)")
    cd.load_rules_file(tmp / n, out, problems)
    problems = [p.split(": ", 1)[-1] for p in problems]
    if not out:
        if problems:
            raise Rejected(f"{n}: " + "; ".join(problems))
        raise Rejected(f"{n}: no district row is filled (sheet Districts: district code and 'Towers allowed?')")
    j = next(iter(out.values()))
    nq = len(j.districts) + len(j.general)
    unver = [p.split(": ", 1)[-1] for p in j.problems]
    details = [f"{j.name}: {len(j.districts)} district(s), {len(j.general)} general rule(s)",
               f"{nq - len(unver)} of {nq} quote(s) found word for word in the ordinance file(s)"]
    warnings = problems + ([f"Not verified: {', '.join(unver[:6])}{' ...' if len(unver) > 6 else ''}. The report marks "
                            f"them 'not verified'. Upload the ordinance, or copy the quotes exactly."] if unver else [])
    return {"ok": True, "main": n, "details": details, "warnings": warnings}


def store(opp: str, kind: str, scope: str, files: list[tuple[str, bytes]], site: dict | None) -> dict:
    """check() then move the files into place. A file with the same name is moved to client_data/_removed/."""
    res = check(opp, kind, files, site)       # a county-wide file uploaded for a site must still cover that site
    dest = folder(opp, kind, scope)
    dest.mkdir(parents=True, exist_ok=True)
    for name, b in files:
        n = safe_name(name)
        if (dest / n).exists():
            _to_removed(dest / n)
        (dest / n).write_bytes(b)
    res["folder"] = cd._rel(dest)
    _save_check(dest, res["main"], res)
    return res


def _to_removed(p: Path):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = cd.CLIENT_DIR / "_removed" / stamp / p.parent.relative_to(cd.CLIENT_DIR)
    d.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(d / p.name))


def remove(opp: str, kind: str, scope: str, name: str) -> list[str]:
    """Move a file (and a shapefile's companion files) to client_data/_removed/. Returns what was moved."""
    dest = folder(opp, kind, scope)
    n = safe_name(name)
    main = dest / n
    if not main.exists():
        raise Rejected(f"{n} is not in {cd._rel(dest)}")
    group = [main]
    if main.suffix.lower() == ".shp":
        group += [p for p in dest.iterdir() if p.stem.lower() == main.stem.lower() and p != main]
    for p in group:
        _to_removed(p)
    checks = _checks(dest)
    checks.pop(n, None)
    _write_checks(dest, checks)
    return [p.name for p in group]


def stored_file(opp: str, kind: str, scope: str, name: str) -> tuple[bytes, str]:
    """The bytes of a listed file, for the app's Download button. Only a plain file name inside the folder for that
    kind is accepted, so nothing outside client_data/ can be read. A shapefile comes back as a .zip with its
    companion files."""
    dest = folder(opp, kind, scope)
    n = safe_name(name)
    main = dest / n
    if not main.is_file() or main.resolve().parent != dest.resolve():
        raise Rejected(f"{n} is not in {cd._rel(dest)}")
    if main.suffix.lower() != ".shp":
        return main.read_bytes(), n
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for q in [main] + [q for q in dest.iterdir() if q.stem.lower() == main.stem.lower() and q != main]:
            z.write(q, q.name)
    return buf.getvalue(), main.stem + ".zip"


# ---------------------------------------------------------------------------------------------- what is there now
def _checks(d: Path) -> dict:
    try:
        return json.loads((d / "_checks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_checks(d: Path, checks: dict):
    if d.is_dir():
        (d / "_checks.json").write_text(json.dumps(checks, indent=1), encoding="utf-8")


def _save_check(d: Path, name: str, res: dict):
    st = (d / name).stat()
    checks = _checks(d)
    checks[name] = {"size": st.st_size, "mtime": st.st_mtime, "details": res["details"], "warnings": res["warnings"]}
    _write_checks(d, checks)


def list_files(opp: str) -> list[dict]:
    """Every file the generator will read for this site, with the check result (files copied in by hand are
    checked here, once; the result is kept until the file changes)."""
    out = []
    places = [(k, "site", cd.site_dir(opp) / k) for k in MAP_KINDS] + \
             [(k, "shared", cd.CLIENT_DIR / cd.SHARED / k) for k in MAP_KINDS] + \
             [("ordinances", "shared", cd.CLIENT_DIR / cd.SHARED / "ordinances"),
              ("zoning_rules", "shared", cd.CLIENT_DIR / cd.SHARED / "zoning_rules")]
    for kind, scope, d in places:
        if not d.is_dir():
            continue
        ok_ext = geofiles.SUPPORTED if kind in MAP_KINDS else ORD_EXT if kind == "ordinances" else (".xlsx",)
        checks, dirty = _checks(d), False
        for p in sorted(d.iterdir()):
            if p.suffix.lower() not in ok_ext or p.name.startswith(("_", "~$", ".")):
                continue
            st = p.stat()
            c = checks.get(p.name)
            if not c or c.get("size") != st.st_size or c.get("mtime") != st.st_mtime:
                try:
                    r = check(opp, kind, _bundle(p), None)
                    c = {"details": r["details"], "warnings": r["warnings"]}
                except Rejected as e:
                    c = {"error": str(e)}
                    if kind == "zoning_rules" and "no district row is filled" in str(e):
                        c = {"template": True, "details": ["Template - not filled in yet"]}
                c.update(size=st.st_size, mtime=st.st_mtime)
                checks[p.name], dirty = c, True
            out.append({"kind": kind, "scope": scope, "name": p.name, "folder": cd._rel(d), "size": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                        "details": c.get("details", []), "warnings": c.get("warnings", []), "error": c.get("error"),
                        "template": bool(c.get("template"))})
        if dirty:
            _write_checks(d, checks)
    return out


def _bundle(p: Path) -> list[tuple[str, bytes]]:
    files = [(p.name, p.read_bytes())]
    if p.suffix.lower() == ".shp":
        files += [(q.name, q.read_bytes()) for q in p.parent.iterdir()
                  if q.stem.lower() == p.stem.lower() and q.suffix.lower() in SIDECARS]
    return files


def latest_change(opp: str) -> float:
    """mtime of the newest client file or answer that the next report would read (0 if none)."""
    paths = [cd.workbook_path(opp)]
    for base in (cd.site_dir(opp), cd.CLIENT_DIR / cd.SHARED):
        for k in KINDS:
            d = base / k
            if d.is_dir():
                paths += [p for p in d.iterdir() if not p.name.startswith(("_", "~$"))]
    return max((p.stat().st_mtime for p in paths if p.exists()), default=0.0)
