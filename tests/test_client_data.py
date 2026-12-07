"""v0.6 client intake: files and answers a client drops into client_data/ are read, win over the public data and
the tool's defaults, are cited, and the guide tells the client what is still missing and where to put it."""
import io
import json
import struct
import zipfile

import openpyxl
import pytest
from pyproj import CRS, Transformer
from shapely.geometry import box, mapping

from da import client_data as cd
from da.sources import geofiles
from tests.test_pipeline_faults import World, row, run, LAT, LON  # noqa: F401 - fixture helpers
from da import pipeline
from da.sources import arcgis, http
from da.geo import ft, to_utm, to_wgs
from shapely.geometry import Point


# ------------------------------------------------------------------ helpers
def write_geojson(path, feats, crs=None):
    d = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": p, "geometry": mapping(g)}
                                                  for g, p in feats]}
    if crs:
        d["crs"] = {"type": "name", "properties": {"name": crs}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d), encoding="utf-8")
    return path


def shapefile_bytes(polys, records, fields):
    """Minimal polygon shapefile (.shp, .dbf) written by hand. polys: shapely Polygons (shell only, clockwise)."""
    recs = b""
    for i, p in enumerate(polys, start=1):
        pts = list(p.exterior.coords)
        if p.exterior.is_ccw:
            pts = pts[::-1]
        x0, y0, x1, y1 = p.bounds
        body = struct.pack("<i4dii", 5, x0, y0, x1, y1, 1, len(pts)) + struct.pack("<i", 0)
        body += b"".join(struct.pack("<2d", x, y) for x, y in pts)
        recs += struct.pack(">ii", i, len(body) // 2) + body
    x0 = min(p.bounds[0] for p in polys); y0 = min(p.bounds[1] for p in polys)
    x1 = max(p.bounds[2] for p in polys); y1 = max(p.bounds[3] for p in polys)
    hdr = struct.pack(">i5ii", 9994, 0, 0, 0, 0, 0, (100 + len(recs)) // 2) + struct.pack("<ii4d4d", 1000, 5, x0, y0,
                                                                                          x1, y1, 0, 0, 0, 0)
    shp = hdr + recs
    # dbf: character fields only
    rlen = 1 + sum(n for _, n in fields)
    hlen = 32 + 32 * len(fields) + 1
    dbf = struct.pack("<B3BIHH20x", 3, 126, 12, 5, len(records), hlen, rlen)
    for name, n in fields:
        dbf += name.encode().ljust(11, b"\0") + b"C" + b"\0" * 4 + bytes([n, 0]) + b"\0" * 14
    dbf += b"\x0d"
    for r in records:
        dbf += b" " + b"".join(str(r.get(name, "")).encode().ljust(n)[:n] for name, n in fields)
    return shp, dbf + b"\x1a"


UTM15 = CRS.from_epsg(26915)
to15 = Transformer.from_crs(4326, UTM15, always_xy=True)


def utm_box(dx0, dy0, dx1, dy1):
    """Box in UTM 15N metres, offsets in feet from the test centre."""
    cx, cy = to15.transform(LON, LAT)
    f = 0.3048
    return box(cx + dx0 * f, cy + dy0 * f, cx + dx1 * f, cy + dy1 * f)


def fill(path, sheet, key_prefix, col, value, src_col, src, pin=None):
    """Type an answer into the generated workbook, as a client would."""
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    head_row = next(r for r in range(1, 20) if ws.cell(r, 1).value == "Key")
    head = {ws.cell(head_row, c).value: c for c in range(1, ws.max_column + 1)}
    for r in range(head_row + 1, ws.max_row + 1):
        k = str(ws.cell(r, 1).value or "")
        if k.startswith(key_prefix) and (pin is None or str(ws.cell(r, head["PIN"]).value) == pin):
            ws.cell(r, head[col]).value = value
            if src_col:
                ws.cell(r, head[src_col]).value = src
            wb.save(path)
            return r
    raise AssertionError(f"no row {key_prefix} {pin} in {sheet}")


# ------------------------------------------------------------------ world fixture with Census layers
@pytest.fixture
def world(monkeypatch):
    from tests.test_pipeline_faults import world as _w  # noqa: F401
    w = World()
    w.layers["us_county"] = []
    w.layers["us_places"] = []
    monkeypatch.setattr(arcgis, "query", w.query)
    monkeypatch.setattr(pipeline, "elev_at_wgs", w.elev)
    monkeypatch.setattr(pipeline, "sample_ring", lambda c, r, n=9: ([(LON, LAT, w.ground)] * 10, "2026-12-04", 10))
    monkeypatch.setattr(pipeline, "elev_many", lambda pts, point_fn=None: {(round(x, 6), round(y, 6)): w.elev(x, y)
                                                                         for x, y in pts})
    monkeypatch.setattr(pipeline.fcc_asr, "towers_near", lambda *a, **k: ([], "2026-12-01"))
    w.add("us_county", w.g(-30000, -30000, 30000, 30000), NAME="Pottawattamie County")
    w.add("parcels", w.g(-1500, -1500, 1500, 1500), PIN="1", OWNER="FARM LLC", ADDRESS="1 RD",
          PRIMARYRURALZONING="A-2", PROPCLASS="A")
    w.add("county_zoning", w.g(-3000, -3000, 3000, 3000), zoningcode="A-2")
    w.add("buildings", w.g(1300, 1300, 1350, 1350), taxpin="1")
    return w


def outside(w, city="Testville"):
    """Move the ring to a county the built-in GIS does not cover: no public parcels / zoning, Census places only."""
    w.layers["us_county"] = []
    w.add("us_county", w.g(-30000, -30000, 30000, 30000), NAME="Woodbury County")
    for k in ("parcels", "county_zoning", "buildings"):
        w.layers[k] = []
    w.add("us_places", w.g(-3000, 0, 3000, 3000), BASENAME=city, NAME=city + " city")


# ------------------------------------------------------------------ geofiles
def test_geojson_with_null_m_values_is_read(tmp_path):
    """ArcGIS exports may write each position as x, y, z, m with m = null (found on the Woodbury County export)."""
    ring = [[LON - 0.001, LAT - 0.001, 0, None], [LON + 0.001, LAT - 0.001, 0, None],
            [LON + 0.001, LAT + 0.001, 0, None], [LON - 0.001, LAT - 0.001, 0, None]]
    d = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"PIN": "1"}, "geometry": {"type": "Polygon", "coordinates": [ring]}},
        {"type": "Feature", "properties": {"PIN": "2"}, "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]}}]}
    f = tmp_path / "m.geojson"
    f.write_text(json.dumps(d), encoding="utf-8")
    feats, info = geofiles.read(f)
    assert [x["props"]["PIN"] for x in feats] == ["1", "2"] and info["skipped"] == 0


def test_geojson_wgs84_and_projected(tmp_path):
    g = box(LON - 0.001, LAT - 0.001, LON + 0.001, LAT + 0.001)
    feats, info = geofiles.read(write_geojson(tmp_path / "a.geojson", [(g, {"PIN": "9"})]))
    assert info["format"] == "GeoJSON" and feats[0]["props"]["PIN"] == "9"
    assert feats[0]["geom"].equals_exact(g, 1e-9)
    u = utm_box(-100, -100, 100, 100)
    feats, info = geofiles.read(write_geojson(tmp_path / "b.geojson", [(u, {})], crs="EPSG:26915"))
    c = feats[0]["geom"].centroid
    assert abs(c.x - LON) < 1e-5 and abs(c.y - LAT) < 1e-5 and "UTM" in info["crs"]


def test_shapefile_with_prj_and_zip(tmp_path):
    polys = [utm_box(-200, -200, 0, 0), utm_box(0, 0, 200, 200)]
    shp, dbf = shapefile_bytes(polys, [{"PARCELID": "A1", "OWNERNAME": "SMITH"}, {"PARCELID": "A2", "OWNERNAME": "JONES"}],
                               [("PARCELID", 10), ("OWNERNAME", 20)])
    prj = UTM15.to_wkt(version="WKT1_ESRI")
    (tmp_path / "p.shp").write_bytes(shp); (tmp_path / "p.dbf").write_bytes(dbf); (tmp_path / "p.prj").write_text(prj)
    feats, info = geofiles.read(tmp_path / "p.shp")
    assert info["format"] == "Shapefile" and [f["props"]["PARCELID"] for f in feats] == ["A1", "A2"]
    assert abs(feats[1]["geom"].bounds[0] - LON) < 1e-4      # NAD83 -> WGS84 datum shift is ~2 m
    z = tmp_path / "p.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("x/P.SHP", shp); zf.writestr("x/P.DBF", dbf); zf.writestr("x/P.PRJ", prj)
    feats2, _ = geofiles.read(z)
    assert len(feats2) == 2 and feats2[0]["geom"].equals_exact(feats[0]["geom"], 1e-9)


def test_shapefile_problems_are_explained(tmp_path):
    shp, dbf = shapefile_bytes([utm_box(0, 0, 100, 100)], [{"A": "1"}], [("A", 5)])
    (tmp_path / "q.shp").write_bytes(shp)
    with pytest.raises(geofiles.GeoFileError, match="dbf"):
        geofiles.read(tmp_path / "q.shp")
    (tmp_path / "q.dbf").write_bytes(dbf)                 # no .prj and the coordinates are metres
    with pytest.raises(geofiles.GeoFileError, match="prj"):
        geofiles.read(tmp_path / "q.shp")
    (tmp_path / "x.csv").write_text("a,b")
    with pytest.raises(geofiles.GeoFileError, match="unsupported"):
        geofiles.read(tmp_path / "x.csv")


def test_kml_and_kmz(tmp_path):
    ring = f"{LON},{LAT},0 {LON + 0.001},{LAT},0 {LON + 0.001},{LAT + 0.001},0 {LON},{LAT},0"
    kml = (f'<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>Lot 7</name>'
           f'<ExtendedData><Data name="ZONE"><value>I-1</value></Data></ExtendedData>'
           f'<Polygon><outerBoundaryIs><LinearRing><coordinates>{ring}</coordinates></LinearRing></outerBoundaryIs>'
           f'</Polygon></Placemark></Document></kml>')
    (tmp_path / "z.kml").write_text(kml)
    feats, info = geofiles.read(tmp_path / "z.kml")
    assert feats[0]["props"] == {"name": "Lot 7", "ZONE": "I-1"} and info["format"] == "KML"
    with zipfile.ZipFile(tmp_path / "z.kmz", "w") as zf:
        zf.writestr("doc.kml", kml)
    assert len(geofiles.read(tmp_path / "z.kmz")[0]) == 1


# ------------------------------------------------------------------ layers: field mapping and precedence
def test_parcel_fields_are_matched_by_name(tmp_path):
    g = box(LON - 0.001, LAT - 0.001, LON + 0.001, LAT + 0.001)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "county.geojson",
                  [(g, {"Parcel_Number": "77", "Owner_Name": "ACME", "SitusAddr": "5 OAK", "ZoneCode": "I-1"})])
    lay = cd.load_layer("TI-OPP-T", "parcels", box(LON - 0.01, LAT - 0.01, LON + 0.01, LAT + 0.01))
    p = lay.features[0]["props"]
    assert (p["PIN"], p["OWNER"], p["ADDRESS"], p["CLIENT_ZONING"]) == ("77", "ACME", "5 OAK", "I-1")
    assert lay.files[0]["n"] == 1 and lay.files[0]["sha"]


def test_bad_file_is_reported_not_fatal(world):
    d = cd.site_dir("TI-OPP-T") / "parcels"
    d.mkdir(parents=True)
    (d / "broken.geojson").write_text("{not json")
    ctx = run()
    assert ctx.results and any("broken.geojson" in p for p in ctx.client_problems)


def test_client_parcels_replace_public_parcels(world):
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "mine.geojson",
                  [(to_wgs(world.g(-1500, -1500, 0, 1500)), {"PIN": "C1", "OWNER": "WEST LLC"}),
                   (to_wgs(world.g(0, -1500, 1500, 1500)), {"PIN": "C2", "OWNER": "EAST LLC"})])
    ctx = run()
    assert sorted(r.pin for r in ctx.results) == ["C1", "C2"]
    assert ctx.sources["parcels"]["status"] == "client file"
    assert any("Client-supplied parcel" in e.title for e in ctx.ev.items)


def test_outside_county_without_data_names_county_and_city(world):
    outside(world)
    ctx = run()
    assert ctx.completeness == "INCOMPLETE" and ctx.county_key == "other_county:Woodbury County"
    assert ctx.sources["municipal"]["status"] == "Census fallback"
    keys = [n["key"] for n in ctx.needs]
    assert "parcels" in keys and "rules:City of Testville" in keys and "rules:Woodbury County (unincorporated)" in keys
    assert "Woodbury County" in next(n for n in ctx.needs if n["key"] == "parcels")["what"]


# ------------------------------------------------------------------ zoning rules supplied by the client
def fill_rules(name, applies, districts, quote_ok=True, filled_by="J. Planner, 2026-12-05"):
    p = cd.write_rules_template(name, applies)
    ordd = cd.CLIENT_DIR / "_shared" / "ordinances"
    ordd.mkdir(parents=True, exist_ok=True)
    (ordd / "code.txt").write_text("Sec. 25.10 Towers. Wireless communication towers are permitted in the I-1 district "
                                   "up to 150 feet. Sec. 25.11 Setback. Towers shall be set back a distance equal to "
                                   "their height from all property lines.", encoding="utf-8")
    wb = openpyxl.load_workbook(p)
    ws = wb["Jurisdiction"]
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, 1).value == "ordinance_files":
            ws.cell(r, 2).value = "code.txt"
        if ws.cell(r, 1).value == "filled_by":
            ws.cell(r, 2).value = filled_by
    ws = wb["General rules"]
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, 1).value == "setback":
            ws.cell(r, 4).value, ws.cell(r, 5).value = "H", "25.11"
            ws.cell(r, 7).value = "set back a distance equal to their height from all property lines"
    ws = wb["Districts"]
    hr = next(r for r in range(1, 20) if ws.cell(r, 1).value == "District code")
    for i, (code, allowed, upto) in enumerate(districts, start=1):
        q = ("Wireless communication towers are permitted in the I-1 district up to 150 feet" if quote_ok
             else "this sentence is not in the ordinance")
        for c, v in enumerate([code, code + " district", allowed, upto, "25.10", 1, q], start=1):
            ws.cell(hr + i, c).value = v
    wb.save(p)
    return p


def test_client_rules_make_a_generic_city(world):
    outside(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "OWNER": "NORTH", "ZONING": "I-1"})])
    fill_rules("City of Testville", "City: Testville", [("I-1", "By right up to (ft)", 150), ("R-1", "Not allowed", None)])
    ctx = run()
    r = next(x for x in ctx.results if x.pin == "N1")
    j = ctx.kb[r.jurisdiction]
    assert j.kind == "generic_city" and r.district == "I-1" and r.permission == "by_right"
    assert all(p.verified for p in [*j.general.values(), j.districts["I-1"]["by_right_prov"]])
    assert "rules:City of Testville" not in [n["key"] for n in ctx.needs]


def add_rules(p, general, protected=()):
    """Add general rules (key -> (value, quote)) to a filled rules workbook, put each quote in the ordinance file,
    and mark the protected districts 'Yes' in the Districts sheet's last column."""
    code = cd.CLIENT_DIR / "_shared" / "ordinances" / "code.txt"
    code.write_text(code.read_text(encoding="utf-8") + " " + " ".join(q for _, q in general.values()), encoding="utf-8")
    wb = openpyxl.load_workbook(p)
    ws = wb["General rules"]
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, 1).value in general:
            v, q = general[ws.cell(r, 1).value]
            ws.cell(r, 4).value, ws.cell(r, 5).value, ws.cell(r, 7).value = v, "25.12", q
    ws = wb["Districts"]
    for r in range(2, ws.max_row + 1):
        if ws.cell(r, 1).value in protected:
            ws.cell(r, 8).value = "Yes"
    wb.save(p)


def _far_building(world):
    write_geojson(cd.site_dir("TI-OPP-T") / "buildings" / "b.geojson",
                  [(to_wgs(world.g(1400, 1400, 1450, 1450)), {"ID": 1})])


def _district_site(world, sep_ft):
    outside(world)
    _far_building(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "OWNER": "NORTH", "ZONING": "I-1"})])
    write_geojson(cd.site_dir("TI-OPP-T") / "zoning_map" / "z.geojson",
                  [(to_wgs(world.g(-1500, -1500, 1500, 0)), {"ZONING": "R-1"}),
                   (to_wgs(world.g(-1500, 0, 1500, 1500)), {"ZONING": "I-1"})])
    p = fill_rules("City of Testville", "City: Testville", [("I-1", "By right up to (ft)", 150), ("R-1", "Not allowed", None)])
    add_rules(p, {"separation_districts": (sep_ft, f"Towers shall be at least {sep_ft} feet from any residential district.")},
              protected=("R-1",))
    return world.g(-1500, -1500, 1500, 0)


def test_distance_from_a_listed_district_moves_or_blocks_the_tower(world):
    r1 = _district_site(world, 200)
    ctx = run()
    r = next(x for x in ctx.results if x.pin == "N1")
    j = ctx.kb[r.jurisdiction]
    assert j.raw["protected_districts"] == {"R-1"} and j.general["separation_districts"].verified
    assert r.disposition == "Pursue", (r.unresolved, r.reasons)
    assert ft(r.candidate_pt.distance(r1)) >= 199     # 100 ft without the rule
    _district_site(world, 2000)
    r = next(x for x in run().results if x.pin == "N1")
    assert r.disposition == "Do not pursue" and any("2000 ft of a R-1 district" in x for x in r.reasons)


def test_template_has_the_district_and_tower_distance_rows(world):
    p = cd.write_rules_template("City of Testville", "City: Testville")
    wb = openpyxl.load_workbook(p)
    keys = [wb["General rules"].cell(r, 1).value for r in range(1, wb["General rules"].max_row + 1)]
    assert "separation_districts" in keys and "separation_towers" in keys
    assert "Keep towers away" in str(wb["Districts"].cell(1, 8).value)


def _tower(world, dx, dy, reg):
    p = to_wgs(world.g(dx, dy, dx + 1, dy + 1)).centroid
    return {"reg": reg, "lat": p.y, "lon": p.x, "dist_ft": round((dx * dx + dy * dy) ** 0.5), "status_code": "C",
            "status": "Constructed", "owner": "T", "type": "MTOWER", "overall_agl_ft": 150, "height_ft": 150,
            "ground_ft": 1200, "constructed": "", "dismantled": "", "address": "", "city": ""}


def _tower_site(world, monkeypatch, sep_ft, towers):
    outside(world)
    _far_building(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "OWNER": "NORTH", "ZONING": "I-1"})])
    p = fill_rules("City of Testville", "City: Testville", [("I-1", "By right up to (ft)", 150)])
    add_rules(p, {"separation_towers": (sep_ft, f"Towers shall be at least {sep_ft} feet from other towers.")})
    monkeypatch.setattr(pipeline.fcc_asr, "towers_near", lambda *a, **k: (towers, "2026-12-01"))
    return next(x for x in run().results if x.pin == "N1")


def test_distance_from_other_towers(world, monkeypatch):
    t = _tower(world, 0, 250, "111")
    r = _tower_site(world, monkeypatch, 300, [_tower(world, 0, 0, "999"), t])
    tp = to_utm(Point(t["lon"], t["lat"]))
    assert r.disposition == "Pursue" and ft(r.candidate_pt.distance(tp)) >= 299
    # only the existing site (the tower being replaced) is in the way -> a question for the city, not a no
    r = _tower_site(world, monkeypatch, 1600, [_tower(world, 0, 0, "999")])
    assert r.disposition == "Unresolved" and any("tower being replaced" in u["missing"] for u in r.unresolved)
    r = _tower_site(world, monkeypatch, 1600, [_tower(world, 0, 0, "999"), _tower(world, 0, 500, "111")])
    assert r.disposition == "Do not pursue" and any("ASR 111" in x for x in r.reasons)


def test_rules_without_filled_by_are_not_used(world):
    outside(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "ZONING": "I-1"})])
    fill_rules("City of Testville", "City: Testville", [("I-1", "By right", None)], filled_by=None)
    ctx = run()
    assert any("filled_by" in p for p in ctx.client_problems)
    assert not any(j.kind.startswith("generic") for j in ctx.kb.values())


def test_unverified_quote_is_flagged(world):
    outside(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "ZONING": "I-1"})])
    fill_rules("City of Testville", "City: Testville", [("I-1", "By right", None)], quote_ok=False)
    ctx = run()
    j = next(j for j in ctx.kb.values() if j.kind == "generic_city")
    assert j.districts["I-1"]["by_right_prov"].verified is not True and any("I-1" in p for p in j.problems)


@pytest.mark.parametrize("quote_ok,expected", [(True, "COMPLETE"), (False, "PROVISIONAL")])
def test_unverified_client_quote_makes_the_audit_provisional(world, quote_ok, expected):
    """As for the built-in KB: a rule the report cannot trace to the ordinance caps the audit at PROVISIONAL."""
    outside(world)
    world.layers["us_places"] = []
    world.add("us_places", world.g(-3000, -3000, 3000, 3000), BASENAME="Testville", NAME="Testville city")
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "ZONING": "I-1"}),
                   (to_wgs(world.g(-1500, -1500, 1500, 0)), {"PIN": "S1", "ZONING": "I-1"})])
    _far_building(world)
    fill_rules("City of Testville", "City: Testville", [("I-1", "By right", None)], quote_ok=quote_ok)
    ctx = run()
    assert ctx.completeness == expected
    assert any("quote for" in n for n in ctx.completeness_notes) == (not quote_ok)


# ------------------------------------------------------------------ the fill-in workbook
def test_workbook_round_trip_keeps_answers_and_needs_a_source(world):
    ctx = run()
    p = cd.write_workbook(ctx, ctx.needs)
    assert p.exists() and set(openpyxl.load_workbook(p).sheetnames) >= {"Start here", "Site values",
                                                                         "Parcel questions", "Field visit"}
    fill(p, "Site values", "tower_h_ft", "Your value", 150, "Source of your value (required)", "RF memo 2026-12-01")
    fill(p, "Site values", "compound_ft", "Your value", 80, None, None)         # no source -> ignored
    a = cd.read_answers("TI-OPP-T")
    assert a.site["tower_h_ft"]["value"] == 150 and "compound_ft" not in a.site
    assert any("no source" in x for x in a.problems)
    cd.write_workbook(run(), [])                                                # rewrite keeps both answers
    a2 = cd.read_answers("TI-OPP-T")
    assert a2.site["tower_h_ft"]["value"] == 150


def test_site_values_replace_sheet_and_defaults(world):
    ctx = run()
    p = cd.write_workbook(ctx, ctx.needs)
    fill(p, "Site values", "tower_h_ft", "Your value", 160, "Source of your value (required)", "RF memo")
    fill(p, "Site values", "radius_ft", "Your value", 800, "Source of your value (required)", "Tinlam email")
    fill(p, "Site values", "compound_ft", "Your value", 60, "Source of your value (required)", "construction")
    ctx2 = run()
    assert ctx2.row.radius_ft == 800 and ctx2.tower_h == 160 and ctx2.compound_ft == 60
    assert all(r.tower_h == 160 for r in ctx2.results)
    assert {"tower_h_ft", "radius_ft", "compound_ft"} <= set(ctx2.client_values)
    assert sum(1 for e in ctx2.ev.items if e.title.startswith("Client-supplied value")) == 3


def test_district_answer_resolves_parcel(world):
    world.layers["county_zoning"] = []
    world.layers["parcels"][0]["props"]["PRIMARYRURALZONING"] = None
    ctx = run()
    r = ctx.results[0]
    assert r.disposition == "Unresolved"
    p = cd.write_workbook(ctx, ctx.needs)
    fill(p, "Parcel questions", "district", "Your answer", "A-2", "Source of your answer (required)",
         "County zoning map PDF, 2026", pin="1")
    r2 = run().results[0]
    assert r2.district == "A-2" and r2.disposition == "Pursue"


def test_field_visit_exclude_and_access(world):
    ctx = run()
    p = cd.write_workbook(ctx, ctx.needs)
    fill(p, "Field visit", "", "Exclude this parcel? (Yes)", "Yes", "Who / date (required)", "A. Scout 2026-12-04",
         pin="1")
    r = run().results[0]
    assert r.disposition == "Do not pursue" and any("field visit" in x.lower() for x in r.reasons)


def test_field_visit_without_source_is_ignored(world):
    ctx = run()
    p = cd.write_workbook(ctx, ctx.needs)
    fill(p, "Field visit", "", "Road access OK? (Yes / No)", "No", None, None, pin="1")
    ctx2 = run()
    assert ctx2.results[0].disposition == "Pursue" and any("no source" in x.lower() for x in ctx2.client_problems)


def test_flood_policy_answer(world):
    world.add("flood", world.g(-1500, -1500, 1500, 1500), FLD_ZONE="AE")
    ctx = run()
    assert ctx.results[0].disposition == "Unresolved"
    p = cd.write_workbook(ctx, ctx.needs)
    fill(p, "Site values", "flood_policy", "Your value", "Not allowed", "Source of your value (required)",
         "Tinlam policy email")
    assert run().results[0].disposition == "Do not pursue"
    fill(p, "Site values", "flood_policy", "Your value", "Allowed", "Source of your value (required)",
         "Tinlam policy email")
    r = run().results[0]
    assert r.disposition == "Pursue" and any("flood" in c.lower() for c in r.conditions)


def test_report_shows_supply_and_client_sections(world, tmp_path):
    from docx import Document
    from da import report
    outside(world)
    ctx = run()
    out = report.build(ctx, {}, tmp_path / "r.docx")
    text = "\n".join(p.text for p in Document(out).paragraphs)
    assert "What to supply next" in text and "fill_in.xlsx" in text


# ------------------------------------------------------------------ the other answers (anchors, CB relief, Oakland radio, RF)
def _ans(kind, value, pin):
    return cd.Answers(parcels={pin: {kind: {"value": value, "source": "test source", "where": "wb"}}})


@pytest.mark.parametrize("value,disp", [("Yes", "Pursue"), ("No", "Do not pursue")])
def test_anchor_answer(site, value, disp):
    s = site(rad_ft=345)                          # guyed; anchors do not fit on the lot (see test_analysis_edge)
    pin = s.parcel(-250, -250, 250, 250)
    s.ctx.answers = _ans("anchors", value, pin)
    r = s.analyse()[pin]
    assert r.disposition == disp and not any(u["missing"] == "Room for guy anchors" for u in r.unresolved)


@pytest.mark.parametrize("value,disp", [("Yes", "Pursue"), ("No", "Do not pursue")])
def test_cb_relief_answer(site, value, disp):
    s = site()
    pin = s.parcel(-300, -300, 300, 300, cb_district="R-1", dwelling=150000, pin="H1")
    s.city(-2000, -2000, 2000, 2000)
    s.building(0, 0, size=500, pin="H1")
    s.ctx.answers = _ans("cb_relief", value, pin)
    r = s.analyse()["H1"]
    assert r.disposition == disp and not any("Board of Adjustment" in u["missing"] for u in r.unresolved)


@pytest.mark.parametrize("value,perm", [("Yes", "conditional"), ("No", "not_listed")])
def test_oakland_radio_answer(site, value, perm):
    s = site()
    s.parcel(-2000, -2000, 2000, 2000, pin="9")
    s.city(-2000, -2000, 2000, 2000, name="Oakland")
    s.ctx.overrides = {"parcels": {"9": {"district": "AG", "source": "City Clerk map"}}}
    s.ctx.client_values = {"oak_radio": {"value": value, "source": "Zoning Official letter", "where": "wb"}}
    r = s.analyse()["9"]
    assert r.permission == perm and not any("Radio tower" in u["missing"] for u in r.unresolved)


@pytest.mark.parametrize("value,disp,h", [("Yes", "Pursue", 200), ("No", "Do not pursue", 230)])
def test_rf_lower_answer(world, value, disp, h):
    world.add("municipal", world.g(-3000, -3000, 3000, 3000), City="Council Bluffs")
    world.add("cb_zoning", world.g(-3000, -3000, 3000, 3000), Zoning="A-2")
    world.ground = 1170
    ctx = run(row(rad=195, ground=1200))
    assert ctx.results[0].disposition == "Unresolved"
    p = cd.write_workbook(ctx, ctx.needs)
    fill(p, "Parcel questions", "rf_lower", "Your answer", value, "Source of your answer (required)", "RF email",
         pin="1")
    r = run(row(rad=195, ground=1200)).results[0]
    assert r.disposition == disp and r.tower_h == h


# ------------------------------------------------------------------ outside the covered county: no false passes
def test_outside_buildings_layer_is_not_covered_and_never_passes(world):
    outside(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "ZONING": "I-1"})])
    fill_rules("City of Testville", "City: Testville", [("I-1", "By right", None)])
    ctx = run()
    assert ctx.sources["buildings"]["status"] == "not covered"
    r = next(x for x in ctx.results if x.pin == "N1")
    assert r.permission == "by_right" and r.disposition == "Unresolved"
    assert "buildings" in [n["key"] for n in ctx.needs]
    # client building file -> separation is tested, the parcel can be Pursue
    write_geojson(cd.site_dir("TI-OPP-T") / "buildings" / "b.geojson",
                  [(to_wgs(world.g(1400, 1400, 1450, 1450)), {"ID": 1})])
    ctx2 = run()
    assert ctx2.sources["buildings"]["status"] == "client file"
    assert next(x for x in ctx2.results if x.pin == "N1").disposition == "Pursue"


def test_ring_mostly_without_zoning_rules_gives_no_recommendation(world):
    outside(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, -1500, 1500, 1500)), {"PIN": "N1", "ZONING": "I-1"})])
    ctx = run()
    assert ctx.coverage > 0.9                              # parcels are there now ...
    assert ctx.completeness == "INCOMPLETE" and ctx.recommendation["proceed"] is None   # ... but no rules
    assert any("No zoning rules" in n for n in ctx.completeness_notes)


def test_client_zoning_map_is_drawn_and_labelled(world, tmp_path, monkeypatch):
    """B30 (Carter Lake real test): with a client zoning map for a city, the zoning map shows its districts and
    labels them, does not say 'no public zoning map', and cites the client's file under the map."""
    from da import maps
    outside(world)
    write_geojson(cd.site_dir("TI-OPP-T") / "parcels" / "p.geojson",
                  [(to_wgs(world.g(-1500, 0, 1500, 1500)), {"PIN": "N1", "OWNER": "NORTH", "ZONING": "M-1"})])
    write_geojson(cd.site_dir("TI-OPP-T") / "zoning_map" / "z.geojson",
                  [(to_wgs(world.g(-3000, -3000, 3000, 3000)), {"zoneclass": "M-1"})])
    ctx = run()
    texts = []
    real_save = maps._save

    def save(fig, path):
        texts.extend(t.get_text() for ax in fig.axes for t in ax.texts)
        return real_save(fig, path)
    monkeypatch.setattr(maps, "_save", save)
    monkeypatch.setattr(maps, "_basemap", lambda *a, **k: None)
    maps.render_all(ctx, tmp_path / "maps")
    assert "M-1" in texts and not any("no public zoning map" in t for t in texts)
    kinds = {e["kind"] for e in ctx.map_sources["zoning"]}
    assert maps.CLIENT in kinds
