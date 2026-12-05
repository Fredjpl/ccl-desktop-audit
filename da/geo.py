"""Geometry helpers. All distance math is done in UTM 15N (EPSG:26915, metres) and reported in feet."""
from __future__ import annotations

import math

from pyproj import Transformer
from shapely.geometry import Point, shape, mapping
from shapely.ops import transform

FT = 0.3048
TO_UTM = Transformer.from_crs("EPSG:4326", "EPSG:26915", always_xy=True)
TO_WGS = Transformer.from_crs("EPSG:26915", "EPSG:4326", always_xy=True)
TO_WEBM = Transformer.from_crs("EPSG:26915", "EPSG:3857", always_xy=True)


def to_utm(geom):
    return transform(TO_UTM.transform, geom)


def to_wgs(geom):
    return transform(TO_WGS.transform, geom)


def to_webm(geom_utm):
    return transform(TO_WEBM.transform, geom_utm)


def ft(m: float) -> float:
    return m / FT


def m(ft_: float) -> float:
    return ft_ * FT


def ring(lat: float, lon: float, radius_ft: float):
    """Return (center_utm, ring_utm, ring_wgs)."""
    c = to_utm(Point(lon, lat))
    r = c.buffer(m(radius_ft), 128)
    return c, r, to_wgs(r)


def geojson_to_utm(geom_json):
    return to_utm(shape(geom_json))


def haversine_ft(lat1, lon1, lat2, lon2) -> float:
    R = 20902231.0  # earth radius in feet
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def bearing_label(c, p) -> str:
    ang = (math.degrees(math.atan2(p.x - c.x, p.y - c.y)) + 360) % 360
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((ang + 22.5) // 45) % 8]


__all__ = ["ring", "to_utm", "to_wgs", "to_webm", "ft", "m", "mapping", "haversine_ft", "bearing_label"]
