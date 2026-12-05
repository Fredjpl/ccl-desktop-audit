"""Spatial queries against public ArcGIS REST feature layers."""
from __future__ import annotations

import json
from dataclasses import dataclass

from shapely.geometry import shape

from .http import get_json


@dataclass(frozen=True)
class Layer:
    key: str
    name: str
    url: str          # .../FeatureServer/0 or .../MapServer/28
    publisher: str
    out_fields: str = "*"


LAYERS = {
    "parcels": Layer("parcels", "Pottawattamie County Parcels",
                     "https://gis.pottcounty-ia.gov/arcgis/rest/services/PublicDataEnterprise/PublicData_Parcels/FeatureServer/0",
                     "Pottawattamie County GIS",
                     "PIN,OWNER,ADDRESS,TaxAddress,CityCode,NETACRES,PARCELAREA,PROPCLASS,DWELLVALUE,BLDGVALUE,"
                     "PRIMARYRURALZONING,PRIMARYCBZONING,PRIMARYCBZONINGDESCRIPTION,PINLINK,LEGAL"),
    "county_zoning": Layer("county_zoning", "Pottawattamie County Zoning",
                           "https://gis.pottcounty-ia.gov/arcgis/rest/services/Hosted/Zoning_Pottawattamie/FeatureServer/0",
                           "Pottawattamie County GIS", "objectid,zoningcode,zoningdescriptionlink"),
    "cb_zoning": Layer("cb_zoning", "Council Bluffs Zoning Districts",
                       "https://gispublic.councilbluffs-ia.gov/publicserver/rest/services/CommDev_Public/cbZoningDistricts_Public/FeatureServer/0",
                       "City of Council Bluffs GIS", "OBJECTID,Zoning,Description,OrdinanceNumber,MunicodeLink"),
    "municipal": Layer("municipal", "Municipal Boundaries",
                       "https://gis.pottcounty-ia.gov/arcgis/rest/services/PublicDataEnterprise/PublicData_Municipal_Boundaries/FeatureServer/0",
                       "Pottawattamie County GIS", "OBJECTID,City"),
    "buildings": Layer("buildings", "Pottawattamie County Building Footprints 2024",
                       "https://gis.pottcounty-ia.gov/arcgis/rest/services/Hosted/Building_Footprints_2024/FeatureServer/0",
                       "Pottawattamie County GIS", "objectid,taxpin,status"),
    # The county's own airport polygon layer returned HTTP 500 for every query (2026-12-02),
    # so airports come from the FAA's Aeronautical Data Delivery Service instead.
    "airports": Layer("airports", "FAA ADDS US Airports",
                      "https://services6.arcgis.com/ssFJjBXIUyZDrSYZ/arcgis/rest/services/US_Airport/FeatureServer/0",
                      "Federal Aviation Administration", "IDENT,NAME,TYPE_CODE,PRIVATEUSE,MIL_CODE"),
    "flood": Layer("flood", "FEMA National Flood Hazard Layer - Flood Hazard Zones",
                   "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28",
                   "FEMA", "FLD_AR_ID,FLD_ZONE,ZONE_SUBTY,SFHA_TF,DFIRM_ID"),
    "wetlands": Layer("wetlands", "USFWS National Wetlands Inventory",
                      "https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0",
                      "U.S. Fish & Wildlife Service", "OBJECTID,ATTRIBUTE,WETLAND_TYPE,ACRES"),
}


@dataclass
class QueryResult:
    layer: Layer
    features: list[dict]       # each: {"props": {...}, "geom": shapely geometry (WGS84)}
    retrieved: str
    from_cache: bool
    query_desc: str
    dropped: tuple = ()        # requested fields the layer no longer publishes


def _fields(layer: Layer) -> tuple[str, tuple]:
    """Request only fields the layer still publishes. Publishers change schemas without notice: on 2026-12-04 the
    county dropped CityCode, NETACRES and PARCELAREA from the parcel layer, and asking for a missing field makes
    ArcGIS fail the whole query ("Unable to complete operation")."""
    if layer.out_fields == "*":
        return "*", ()
    try:
        meta, _, _ = get_json(layer.url, {"f": "json"})
        have = {f["name"].lower() for f in meta.get("fields", [])}
    except Exception:  # noqa: BLE001 - fall back to the configured list
        return layer.out_fields, ()
    want = [f for f in layer.out_fields.split(",") if f]
    if not have:
        return layer.out_fields, ()
    keep = [f for f in want if f.lower() in have]
    return ",".join(keep), tuple(f for f in want if f.lower() not in have)


def query(layer: Layer, geom_wgs, page: int = 1000, max_records: int = 20000) -> QueryResult:
    """Return all features intersecting geom_wgs (a shapely polygon in WGS84)."""
    out_fields, dropped = _fields(layer)
    simple = geom_wgs.simplify(0.00002)
    if simple.geom_type == "Polygon":
        rings = [list(map(list, simple.exterior.coords))]
    else:  # envelope fallback
        minx, miny, maxx, maxy = simple.bounds
        rings = [[[minx, miny], [minx, maxy], [maxx, maxy], [maxx, miny], [minx, miny]]]
    esri_geom = json.dumps({"rings": rings, "spatialReference": {"wkid": 4326}})
    feats, offset, retrieved, cached_all = [], 0, "", True
    while True:
        params = {
            "geometry": esri_geom, "geometryType": "esriGeometryPolygon", "inSR": 4326, "outSR": 4326,
            "spatialRel": "esriSpatialRelIntersects", "outFields": out_fields, "returnGeometry": "true",
            "f": "geojson", "resultOffset": offset, "resultRecordCount": page,
        }
        data, retrieved, cached = get_json(layer.url + "/query", params, method="POST")
        cached_all = cached_all and cached
        batch = data.get("features", []) or []
        for f in batch:
            if f.get("geometry"):
                feats.append({"props": f.get("properties") or {}, "geom": shape(f["geometry"])})
        exceeded = data.get("exceededTransferLimit") or (data.get("properties") or {}).get("exceededTransferLimit")
        if (not exceeded and len(batch) < page) or not batch or len(feats) >= max_records:
            break
        offset += page
    desc = f"spatial intersect with search ring; outFields={out_fields}"
    if dropped:
        desc += f"; fields no longer published by the layer and skipped: {', '.join(dropped)}"
    return QueryResult(layer, feats, retrieved, cached_all, desc, dropped)
