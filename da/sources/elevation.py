"""Ground elevation samples from the USGS Elevation Point Query Service (3DEP)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from shapely.geometry import Point

from ..geo import to_wgs
from .http import get_json, SourceUnavailable

EPQS = "https://epqs.nationalmap.gov/v1/json"


def sample_ring(center_utm, ring_utm, n: int = 9):
    """Sample an n x n grid inside the ring. Returns list of (lon, lat, elev_ft) and retrieval date."""
    minx, miny, maxx, maxy = ring_utm.bounds
    pts = []
    for i in range(n):
        for j in range(n):
            p = Point(minx + (maxx - minx) * (i + 0.5) / n, miny + (maxy - miny) * (j + 0.5) / n)
            if ring_utm.contains(p):
                pts.append(p)
    pts.append(center_utm)

    def one(p):
        w = to_wgs(p)
        try:
            d, retrieved, _ = get_json(EPQS, {"x": round(w.x, 6), "y": round(w.y, 6), "units": "Feet", "wkid": 4326},
                                       timeout=30)
            v = float(d.get("value"))
            return (w.x, w.y, v, retrieved)
        except (SourceUnavailable, TypeError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = [r for r in ex.map(one, pts) if r and r[2] > -1000]
    retrieved = res[0][3] if res else ""
    return [(a, b, c) for a, b, c, _ in res], retrieved
