"""Ground elevation samples from the USGS Elevation Point Query Service (3DEP)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from shapely.geometry import Point

from ..geo import to_wgs
import json
import threading

from . import http
from .http import get_json, SourceUnavailable

EPQS = "https://epqs.nationalmap.gov/v1/json"
# Same USGS 3DEP 1 m DEM as EPQS, but many points per request. EPQS answers one point per call and takes 1-30 s
# per call when busy (measured 2026-12-05: ~25 s, with 504s); the grid plus candidates is 60-450 points per site.
# Checked against 100 cached EPQS answers: identical to 0.01 ft.
BATCH = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/getSamples"
BATCH_SIZE = 200
FT_PER_M = 3.280839895
_known: dict = {}            # (lon, lat) rounded -> (ft | None, retrieved), learned this run
_lock = threading.Lock()


def reset():
    with _lock:
        _known.clear()


def _k(lon, lat):
    return round(lon, 6), round(lat, 6)


def _params(k):
    return {"x": k[0], "y": k[1], "units": "Feet", "wkid": 4326}
# EPQS answers "no data" with a sentinel (-1000000) instead of an error; Iowa ground is ~600-1,700 ft and no US
# point is below -300 ft or above 14,500 ft, so anything outside this band is treated as missing, not as ground.
VALID_FT = (-300.0, 15000.0)


def parse_value(d) -> float | None:
    """EPQS JSON -> elevation in feet, or None for no-data / malformed answers."""
    try:
        v = float((d or {}).get("value"))
    except (TypeError, ValueError, AttributeError):
        return None
    return v if VALID_FT[0] <= v <= VALID_FT[1] else None


def elev_at_wgs(lon: float, lat: float) -> tuple[float | None, str]:
    k = _k(lon, lat)
    with _lock:
        if k in _known:
            return _known[k]
    try:
        d, retrieved, _ = get_json(EPQS, _params(k), timeout=30)
    except SourceUnavailable:
        return None, ""
    return parse_value(d), retrieved


def _ft(v) -> float | None:
    try:
        f = float(v) * FT_PER_M
    except (TypeError, ValueError):
        return None                       # "NoData"
    return f if VALID_FT[0] <= f <= VALID_FT[1] else None


def elev_many(points_wgs, point_fn=None, workers: int = 16) -> dict:
    """Ground (ft) for many (lon, lat) points: {rounded point: (ft | None, retrieved)}. Points already cached
    (from EPQS or an earlier batch) cost nothing; the rest go to the 3DEP batch service, BATCH_SIZE per request.
    If a batch fails, its points fall back to EPQS one by one, `workers` at a time. Results are remembered for this
    run, so later single-point lookups (elev_at_wgs) are answered without a call."""
    point_fn = point_fn or elev_at_wgs
    keys = list(dict.fromkeys(_k(x, y) for x, y in points_wgs))
    out, missing = {}, []
    for k in keys:
        with _lock:
            hit = _known.get(k)
        if hit is not None:
            out[k] = hit
            continue
        c = http.cached(EPQS, _params(k))
        if c is not None:
            out[k] = (parse_value(c[0]), c[1])
        else:
            missing.append(k)
    for i in range(0, len(missing), BATCH_SIZE):
        chunk = missing[i:i + BATCH_SIZE]
        try:
            d, retrieved, _ = get_json(BATCH, {
                "geometry": json.dumps({"points": [list(k) for k in chunk], "spatialReference": {"wkid": 4326}}),
                "geometryType": "esriGeometryMultipoint", "returnFirstValueOnly": "true", "f": "json"},
                method="POST", timeout=90, retries=1)
            vals = {s_["locationId"]: s_.get("value") for s_ in d["samples"]}
            for j, k in enumerate(chunk):
                out[k] = (_ft(vals.get(j)), retrieved)
        except (SourceUnavailable, KeyError, TypeError, ValueError):
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for k, r in zip(chunk, ex.map(lambda k: point_fn(*k), chunk)):
                    out[k] = r
    with _lock:
        _known.update(out)
    return out


def sample_ring(center_utm, ring_utm, n: int = 9):
    """Sample an n x n grid inside the ring plus the centre. Returns (list of (lon, lat, elev_ft), retrieved,
    number of points asked) - the caller compares the last two to see how much of the grid came back."""
    minx, miny, maxx, maxy = ring_utm.bounds
    pts = []
    for i in range(n):
        for j in range(n):
            p = Point(minx + (maxx - minx) * (i + 0.5) / n, miny + (maxy - miny) * (j + 0.5) / n)
            if ring_utm.contains(p):
                pts.append(p)
    pts.append(center_utm)

    ws = [to_wgs(p) for p in pts]
    got = elev_many([(w.x, w.y) for w in ws])
    res = []
    for w in ws:
        v, retrieved = got.get(_k(w.x, w.y), (None, ""))
        if v is not None:
            res.append((w.x, w.y, v, retrieved))
    retrieved = res[0][3] if res else ""
    return [(a, b, c) for a, b, c, _ in res], retrieved, len(pts)
