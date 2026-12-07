"""Read GIS files a client drops into client_data/ - no GIS library needed.

Supported: GeoJSON (.geojson / .json), Esri Shapefile (.shp with .dbf and .prj next to it, or all of them in one
.zip), KML / KMZ (Google Earth). Every file is returned as polygons in WGS84 (lon/lat) with its attributes.

Coordinate systems: GeoJSON is WGS84 unless it names another CRS; a shapefile's .prj is read with pyproj (a
shapefile without .prj is accepted only when its coordinates look like lon/lat); KML is always WGS84.
"""
from __future__ import annotations

import io
import json
import re
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from pyproj import CRS, Transformer
from shapely.geometry import shape, Polygon, MultiPolygon
from shapely.ops import transform as sh_transform

SUPPORTED = (".geojson", ".json", ".shp", ".zip", ".kml", ".kmz")


class GeoFileError(ValueError):
    """The file cannot be used; the message says why in words a non-GIS user can act on."""


def read(path: Path) -> tuple[list[dict], dict]:
    """Return (features, info). features: [{"props": {...}, "geom": shapely polygon in WGS84}];
    info: {"crs": text, "format": text, "skipped": n non-polygon features}."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".geojson", ".json"):
        return _geojson(json.loads(path.read_text(encoding="utf-8-sig")), path.name)
    if ext == ".shp":
        return _shapefile(path.read_bytes(), _sibling(path, ".dbf"), _sibling_text(path, ".prj"), path.name)
    if ext == ".zip":
        return _zip(path)
    if ext == ".kml":
        return _kml(path.read_bytes(), path.name)
    if ext == ".kmz":
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.lower().endswith(".kml")), None)
            if not name:
                raise GeoFileError(f"{path.name}: the KMZ contains no .kml file")
            return _kml(z.read(name), path.name)
    raise GeoFileError(f"{path.name}: unsupported file type {ext}; use GeoJSON, Shapefile (.zip), KML or KMZ")


# ---------------------------------------------------------------- helpers
def _sibling(path: Path, ext: str) -> bytes | None:
    for p in path.parent.iterdir():
        if p.stem.lower() == path.stem.lower() and p.suffix.lower() == ext:
            return p.read_bytes()
    return None


def _sibling_text(path: Path, ext: str) -> str | None:
    b = _sibling(path, ext)
    return b.decode("utf-8", "replace") if b else None


def _polys(g):
    """Keep polygon parts; points and lines cannot be parcels or zones."""
    if g is None or g.is_empty:
        return None
    if isinstance(g, (Polygon, MultiPolygon)):
        return g if g.is_valid else g.buffer(0)
    parts = [p for p in getattr(g, "geoms", []) if isinstance(p, (Polygon, MultiPolygon))]
    if not parts:
        return None
    return MultiPolygon([q for p in parts for q in (p.geoms if isinstance(p, MultiPolygon) else [p])]).buffer(0)


def _to_wgs(feats, crs: CRS | None, name: str):
    if crs is None or crs.to_epsg() == 4326:
        _check_lonlat(feats, name)
        return feats, "WGS84 (lon/lat)"
    t = Transformer.from_crs(crs, 4326, always_xy=True)
    out = [{"props": f["props"], "geom": sh_transform(t.transform, f["geom"])} for f in feats]
    _check_lonlat(out, name)
    return out, crs.name


def _check_lonlat(feats, name):
    for f in feats[:20]:
        x0, y0, x1, y1 = f["geom"].bounds
        if not (-180 <= x0 <= 180 and -90 <= y0 <= 90 and -180 <= x1 <= 180 and -90 <= y1 <= 90):
            raise GeoFileError(f"{name}: coordinates are not longitude/latitude and the file does not say which "
                               f"coordinate system it uses (a shapefile needs its .prj file next to it)")


# ---------------------------------------------------------------- GeoJSON
def _xy(c):
    """Keep x, y of every position. ArcGIS exports may write x, y, z, m with m = null, which shapely cannot read."""
    if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
        return [c[0], c[1]]
    return [_xy(x) for x in c] if isinstance(c, (list, tuple)) else c


def _flat(geom: dict) -> dict:
    if geom.get("type") == "GeometryCollection":
        return {**geom, "geometries": [_flat(g) for g in geom.get("geometries") or []]}
    return {**geom, "coordinates": _xy(geom.get("coordinates"))}


def _geojson(d: dict, name: str):
    if d.get("type") == "Feature":
        d = {"type": "FeatureCollection", "features": [d]}
    if d.get("type") != "FeatureCollection":
        raise GeoFileError(f"{name}: not a GeoJSON FeatureCollection")
    crs = None
    c = ((d.get("crs") or {}).get("properties") or {}).get("name")
    if c:
        try:
            crs = CRS.from_user_input(c)
        except Exception as e:  # noqa: BLE001
            raise GeoFileError(f"{name}: unknown coordinate system '{c}'") from e
    feats, skipped = [], 0
    for f in d.get("features") or []:
        try:
            g = _polys(shape(_flat(f["geometry"]))) if f.get("geometry") else None
        except Exception:  # noqa: BLE001
            g = None
        if g is None:
            skipped += 1
            continue
        feats.append({"props": dict(f.get("properties") or {}), "geom": g})
    feats, crs_txt = _to_wgs(feats, crs, name)
    return feats, {"format": "GeoJSON", "crs": crs_txt, "skipped": skipped}


# ---------------------------------------------------------------- Shapefile (polygon types 5 / 15 / 25)
def _zip(path: Path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shp = [n for n in names if n.lower().endswith(".shp")]
        geo = [n for n in names if n.lower().endswith((".geojson", ".json"))]
        kml = [n for n in names if n.lower().endswith(".kml")]
        if shp:
            n = shp[0]
            stem = n[:-4]

            def get(ext):
                m_ = [x for x in names if x.lower() == (stem + ext).lower()]
                return z.read(m_[0]) if m_ else None
            prj = get(".prj")
            return _shapefile(z.read(n), get(".dbf"), prj.decode("utf-8", "replace") if prj else None,
                              f"{path.name}/{Path(n).name}")
        if geo:
            return _geojson(json.loads(z.read(geo[0]).decode("utf-8-sig")), f"{path.name}/{geo[0]}")
        if kml:
            return _kml(z.read(kml[0]), f"{path.name}/{kml[0]}")
    raise GeoFileError(f"{path.name}: the zip holds no .shp, .geojson or .kml file")


def _shapefile(shp: bytes, dbf: bytes | None, prj: str | None, name: str):
    if dbf is None:
        raise GeoFileError(f"{name}: the .dbf file (attribute table) is missing - copy all files of the shapefile, "
                           f"or zip them together")
    if len(shp) < 100 or struct.unpack(">i", shp[:4])[0] != 9994:
        raise GeoFileError(f"{name}: not a valid .shp file")
    stype = struct.unpack("<i", shp[32:36])[0]
    if stype not in (5, 15, 25):
        raise GeoFileError(f"{name}: the shapefile holds points or lines (type {stype}); polygons are needed")
    records = _dbf(dbf)
    geoms, pos = [], 100
    while pos + 8 <= len(shp):
        length = struct.unpack(">i", shp[pos + 4:pos + 8])[0] * 2
        body = shp[pos + 8:pos + 8 + length]
        pos += 8 + length
        if len(body) < 4 or struct.unpack("<i", body[:4])[0] == 0:
            geoms.append(None)
            continue
        nparts, npts = struct.unpack("<ii", body[36:44])
        parts = list(struct.unpack(f"<{nparts}i", body[44:44 + 4 * nparts]))
        off = 44 + 4 * nparts
        pts = [struct.unpack("<dd", body[off + 16 * i: off + 16 * i + 16]) for i in range(npts)]
        rings = [pts[a:b] for a, b in zip(parts, parts[1:] + [npts])]
        geoms.append(_rings_to_poly(rings))
    feats, skipped = [], 0
    for g, props in zip(geoms, records):
        g = _polys(g)
        if g is None:
            skipped += 1
            continue
        feats.append({"props": props, "geom": g})
    crs = None
    if prj:
        try:
            crs = CRS.from_wkt(prj)
        except Exception as e:  # noqa: BLE001
            raise GeoFileError(f"{name}: the .prj coordinate system could not be read") from e
    feats, crs_txt = _to_wgs(feats, crs, name)
    return feats, {"format": "Shapefile", "crs": crs_txt, "skipped": skipped}


def _ring_area(r):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(r, r[1:] + r[:1])) / 2


def _rings_to_poly(rings):
    """Shapefile rule: clockwise rings are outer shells, counter-clockwise rings are holes of the shell before."""
    polys = []
    for r in rings:
        if len(r) < 4:
            continue
        if _ring_area(r) <= 0:                 # clockwise -> shell
            polys.append([r, []])
        elif polys:
            polys[-1][1].append(r)
        else:
            polys.append([r, []])
    if not polys:
        return None
    ps = [Polygon(s, h) for s, h in polys]
    return ps[0] if len(ps) == 1 else MultiPolygon(ps)


def _dbf(b: bytes) -> list[dict]:
    n, hlen, rlen = struct.unpack("<IHH", b[4:12])
    fields, pos = [], 32
    while b[pos] != 0x0D:
        fname = b[pos:pos + 11].split(b"\0")[0].decode("latin-1").strip()
        ftype, flen, fdec = chr(b[pos + 11]), b[pos + 16], b[pos + 17]
        fields.append((fname, ftype, flen, fdec))
        pos += 32
    out, pos = [], hlen
    for _ in range(n):
        rec = b[pos:pos + rlen]
        pos += rlen
        if not rec or rec[:1] == b"*":       # deleted record: keep position so it lines up with the .shp
            out.append({})
            continue
        d, off = {}, 1
        for fname, ftype, flen, fdec in fields:
            raw = rec[off:off + flen].decode("latin-1").strip()
            off += flen
            if ftype in "NF" and raw:
                try:
                    v = float(raw)
                    raw = int(v) if fdec == 0 and v.is_integer() else v
                except ValueError:
                    pass
            d[fname] = raw if raw != "" else None
        out.append(d)
    return out


# ---------------------------------------------------------------- KML
_NS = re.compile(r"\{.*?\}")


def _kml(data: bytes, name: str):
    try:
        root = ET.parse(io.BytesIO(data)).getroot()
    except ET.ParseError as e:
        raise GeoFileError(f"{name}: not a readable KML file") from e
    for el in root.iter():
        el.tag = _NS.sub("", el.tag)
    feats, skipped = [], 0

    def coords(el):
        txt = (el.findtext(".//coordinates") or "").split()
        return [tuple(float(v) for v in t.split(",")[:2]) for t in txt]
    for pm in root.iter("Placemark"):
        props = {"name": pm.findtext("name")}
        for sd in pm.iter("SimpleData"):
            props[sd.get("name")] = sd.text
        for dt in pm.iter("Data"):
            props[dt.get("name")] = dt.findtext("value")
        polys = []
        for pg in pm.iter("Polygon"):
            outer = pg.find("outerBoundaryIs")
            if outer is None:
                continue
            holes = [coords(i) for i in pg.findall("innerBoundaryIs")]
            sh = coords(outer)
            if len(sh) >= 4:
                polys.append(Polygon(sh, [h for h in holes if len(h) >= 4]))
        if not polys:
            skipped += 1
            continue
        g = polys[0] if len(polys) == 1 else MultiPolygon(polys)
        feats.append({"props": props, "geom": g.buffer(0)})
    return feats, {"format": "KML", "crs": "WGS84 (lon/lat)", "skipped": skipped}
