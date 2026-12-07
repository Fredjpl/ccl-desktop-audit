"""v0.7 local app: upload checks, answers written from the browser, the HTTP layer and its guards.

The app is a thin layer over v0.6: uploads land in the same client_data/ folders, answers in the same workbook, and
generating runs the same command line. These tests check the layer itself; the effect of the data on a report is
covered by test_client_data.py."""
import base64
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import openpyxl
import pytest
from shapely.geometry import box, Point

from da import app, client_data as cd, intake
from tests.test_client_data import world, run, shapefile_bytes, fill, fill_rules  # noqa: F401 - fixtures
from tests.test_pipeline_faults import LAT, LON

ROOT = Path(__file__).resolve().parents[1]
SITE = {"lat": LAT, "lon": LON, "radius_ft": 1000}


def gj(*feats):
    return json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": p, "geometry": g.__geo_interface__} for g, p in feats]}).encode()


def sq(dx=0.0, dy=0.0, d=0.002):
    return box(LON + dx, LAT + dy, LON + dx + d, LAT + dy + d)


# ------------------------------------------------------------------ upload checks
def test_valid_parcels_are_accepted_with_columns_and_ring_count():
    r = intake.check("TI-OPP-T", "parcels", [("p.geojson", gj((sq(), {"PARCELID": "1", "OwnerName": "A"}),
                                                              (sq(1.0), {"PARCELID": "2", "OwnerName": "B"})))], SITE)
    assert r["ok"] and "PIN = PARCELID" in " ".join(r["details"]) and "OWNER = OwnerName" in " ".join(r["details"])
    assert any("1 of them at this site" in d for d in r["details"])          # the far one is not counted


@pytest.mark.parametrize("files, why", [
    ([("far.geojson", gj((sq(1.0), {"PIN": "1"})))], "none of its 1 polygons is at this site"),
    ([("pts.geojson", gj((Point(LON, LAT), {"PIN": "1"})))], "no polygons found"),
    ([("map.pdf", b"%PDF-1.4")], "not a map file"),
    ([("a.geojson", gj((sq(), {}))), ("b.geojson", gj((sq(), {})))], "one map at a time"),
    ([("x.dbf", b"")], "no map file among the files"),
    ([("broken.geojson", b"{not json")], "could not be read"),
    ([("../../evil.geojson", gj((sq(), {"PIN": "1"})))], None),               # path stripped, then accepted
])
def test_map_uploads_are_rejected_with_a_reason(files, why):
    if why is None:
        assert intake.check("TI-OPP-T", "parcels", files, SITE)["main"] == "evil.geojson"
        return
    with pytest.raises(intake.Rejected, match=why):
        intake.check("TI-OPP-T", "parcels", files, SITE)


def test_shapefile_needs_its_dbf_and_warns_without_prj():
    shp, dbf = shapefile_bytes([sq()], [{"PIN": "9"}], [("PIN", 10)])
    with pytest.raises(intake.Rejected, match=r"\.dbf file .* is missing"):
        intake.check("TI-OPP-T", "parcels", [("p.shp", shp)], SITE)
    r = intake.check("TI-OPP-T", "parcels", [("p.shp", shp), ("p.dbf", dbf)], SITE)
    assert r["ok"] and any(".prj" in w for w in r["warnings"]) and any("No owner column" in w for w in r["warnings"])


def test_zoning_map_needs_a_district_column():
    with pytest.raises(intake.Rejected, match="Rename the district column to ZONING"):
        intake.check("TI-OPP-T", "zoning_map", [("z.geojson", gj((sq(), {"FOO": "A-1"})))], SITE)
    assert intake.check("TI-OPP-T", "zoning_map", [("z.geojson", gj((sq(), {"ZoneCode": "A-1"})))], SITE)["ok"]


def test_ordinance_checks():
    with pytest.raises(intake.Rejected, match="PDF, TXT or HTML"):
        intake.check("TI-OPP-T", "ordinances", [("o.docx", b"x")], None)
    with pytest.raises(intake.Rejected, match="almost no text"):
        intake.check("TI-OPP-T", "ordinances", [("o.txt", b"short")], None)
    r = intake.check("TI-OPP-T", "ordinances", [("o.html", b"<p>" + b"word " * 100 + b"</p>")], None)
    assert r["ok"] and "100 words" in r["details"][0]


def test_rules_workbook_checks(tmp_path):
    cd.write_rules_template("City of Testville", "City: Testville")
    blank = (cd.CLIENT_DIR / "_shared" / "zoning_rules" / "City of Testville.xlsx").read_bytes()
    with pytest.raises(intake.Rejected, match="no district row is filled"):
        intake.check("TI-OPP-T", "zoning_rules", [("City of Testville.xlsx", blank)], None)
    p = fill_rules("City of Testville", "City: Testville", [("C-2", "By right", "")],
                   quote_ok=False)
    r = intake.check("TI-OPP-T", "zoning_rules", [(p.name, p.read_bytes())], None)
    assert r["ok"] and "1 district(s)" in r["details"][0] and any("Not verified" in w for w in r["warnings"])
    wb = openpyxl.Workbook()
    wb.active.title = "Other"
    bad = tmp_path / "bad.xlsx"
    wb.save(bad)
    with pytest.raises(intake.Rejected, match="sheet\\(s\\) Jurisdiction, General rules, Districts missing"):
        intake.check("TI-OPP-T", "zoning_rules", [("bad.xlsx", bad.read_bytes())], None)


def test_store_replaces_and_remove_keeps_a_copy():
    f1 = [("p.geojson", gj((sq(), {"PIN": "1"})))]
    r = intake.store("TI-OPP-T", "parcels", "site", f1, SITE)
    dest = cd.CLIENT_DIR / "TI-OPP-T" / "parcels"
    assert r["ok"] and (dest / "p.geojson").exists()
    intake.store("TI-OPP-T", "parcels", "site", [("p.geojson", gj((sq(), {"PIN": "2"})))], SITE)   # same name
    assert len(list((cd.CLIENT_DIR / "_removed").rglob("p.geojson"))) == 1                       # old one kept
    shp, dbf = shapefile_bytes([sq()], [{"PIN": "9"}], [("PIN", 10)])
    intake.store("TI-OPP-T", "buildings", "shared", [("b.shp", shp), ("b.dbf", dbf)], SITE)
    files = intake.list_files("TI-OPP-T")
    assert {(f["kind"], f["scope"], f["name"]) for f in files} == {("parcels", "site", "p.geojson"),
                                                                  ("buildings", "shared", "b.shp")}
    moved = intake.remove("TI-OPP-T", "buildings", "shared", "b.shp")
    assert set(moved) == {"b.shp", "b.dbf"} and not (cd.CLIENT_DIR / "_shared" / "buildings" / "b.shp").exists()
    with pytest.raises(intake.Rejected, match="rejected|not in"):
        intake.remove("TI-OPP-T", "buildings", "shared", "b.shp")


def test_a_rejected_upload_stores_nothing():
    with pytest.raises(intake.Rejected):
        intake.store("TI-OPP-T", "parcels", "site", [("far.geojson", gj((sq(1.0), {"PIN": "1"})))], SITE)
    assert not (cd.CLIENT_DIR / "TI-OPP-T" / "parcels" / "far.geojson").exists()


def test_files_copied_by_hand_are_checked_too():
    d = cd.CLIENT_DIR / "TI-OPP-T" / "parcels"
    d.mkdir(parents=True)
    (d / "hand.geojson").write_text("{oops", encoding="utf-8")
    f = intake.list_files("TI-OPP-T")[0]
    assert f["name"] == "hand.geojson" and "could not be read" in f["error"]


# ------------------------------------------------------------------ answers from the browser
def test_answers_saved_by_the_app_are_read_by_the_generator(world):
    ctx = run()
    cd.write_workbook(ctx, ctx.needs)
    with pytest.raises(ValueError, match="without a source"):
        cd.save_answer("TI-OPP-T", cd.WB_SITE, "tower_h_ft", {"value": "150"})
    with pytest.raises(ValueError, match="number"):
        cd.save_answer("TI-OPP-T", cd.WB_SITE, "tower_h_ft", {"value": "tall", "source": "RF"})
    with pytest.raises(ValueError, match="Allowed or Not allowed"):
        cd.save_answer("TI-OPP-T", cd.WB_SITE, "flood_policy", {"value": "maybe", "source": "Tinlam"})
    with pytest.raises(ValueError, match="not a question"):
        cd.save_answer("TI-OPP-T", cd.WB_FIELD, "field:NOPE", {"exclude": "Yes", "source": "x"})
    cd.save_answer("TI-OPP-T", cd.WB_SITE, "tower_h_ft", {"value": "150", "source": "RF memo 2026-12-01"})
    cd.save_answer("TI-OPP-T", cd.WB_FIELD, "field:1", {"exclude": "Yes", "note": "owner refuses", "source": "A. Lee"})
    a = cd.read_answers("TI-OPP-T")
    assert a.site["tower_h_ft"]["value"] == 150 and a.field_visit["1"]["exclude"] and not a.problems
    rows = cd.workbook_rows("TI-OPP-T")
    assert next(r for r in rows[cd.WB_SITE] if r["key"] == "tower_h_ft")["value"] == 150
    cd.save_answer("TI-OPP-T", cd.WB_FIELD, "field:1", {})            # clearing withdraws the answer
    assert "1" not in cd.read_answers("TI-OPP-T").field_visit


def test_workbook_open_in_excel_is_reported(world, monkeypatch):
    ctx = run()
    cd.write_workbook(ctx, ctx.needs)

    def locked(self, *a, **k):
        raise PermissionError("locked")
    monkeypatch.setattr(openpyxl.Workbook, "save", locked)
    with pytest.raises(cd.WorkbookLocked, match="open in Excel"):
        cd.save_answer("TI-OPP-T", cd.WB_SITE, "tower_h_ft", {"value": "150", "source": "RF"})


def test_road_access_item_closes_once_every_pursue_parcel_is_confirmed(world):
    ctx = run()
    assert ctx.results[0].disposition == "Pursue"
    assert any("Road access" in u["missing"] for u in ctx.site_unresolved)
    cd.write_workbook(ctx, ctx.needs)
    cd.save_answer("TI-OPP-T", cd.WB_FIELD, "field:1", {"access": "Yes", "source": "Ring drive A. Lee 2026-12-04"})
    ctx2 = run()
    assert ctx2.results[0].disposition == "Pursue"
    assert not any("Road access" in u["missing"] for u in ctx2.site_unresolved)
    assert "access" not in {n["key"] for n in ctx2.needs}


# ------------------------------------------------------------------ what the page shows
def test_checklist_separates_built_in_yours_and_missing():
    summ = {"sources": {"parcels": {"status": "cache"}, "municipal": {"status": "Census fallback"},
                        "buildings": {"status": "not covered"}, "flood": {"status": "failed"}},
            "coverage": 0.0, "place": {"county": "Woodbury County"}, "kb_jurisdictions": ["oakland"],
            "jurisdictions": [{"key": "other:Sioux City", "label": "City of Sioux City", "share": 100.0}],
            "needs": [{"key": "parcels"}, {"key": "rules:City of Sioux City", "what": "Zoning rules for City of Sioux City"},
                      {"key": "access"}],
            "dispositions": {}, "client": {"files": {}}}
    rows = {(r["key"], r["state"]) for r in app.checklist(summ)}
    assert ("parcels", "missing") in rows and ("municipal", "built_in") in rows and ("rules", "missing") in rows
    assert ("buildings", "missing") in rows and ("flood", "retry") in rows and ("elevation", "built_in") in rows
    tasks = app.task_list(summ)
    assert [t["action"]["type"] for t in tasks] == ["upload", "rules", "answer"]
    assert tasks[1]["action"]["template"] == "City of Sioux City.xlsx"


def test_log_problems_are_put_in_plain_words():
    log = ("ERROR failed on TI-OPP-1 during report\nPermissionError: TI-OPP-1_Desktop_Audit.docx is open in another "
           "program (Word?) - close it\nPermissionError: [WinError 5] Access is denied: 'x' -> 'y'\n")
    p = app._log_problems(log)
    assert any("open in Word" in x for x in p) and any("locked by another program" in x for x in p)


# ------------------------------------------------------------------ HTTP layer
@pytest.fixture
def server(tmp_path):
    cfg = app.Config(ROOT / "inputs" / "Tinlam Tranche Release.xlsx", tmp_path / "out")
    srv = app.make_server(cfg, 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def call(base, path, body=None, headers=None, host=None):
    h = {"Content-Type": "application/json", **({"X-Desktop-Audit": "1"} if body is not None else {}), **(headers or {})}
    if host:
        h["Host"] = host
    req = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), h)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_pages_and_site_data(server):
    code, html = call(server, "/")
    assert code == 200 and b"Desktop Audit" in html
    code, b = call(server, "/api/sites")
    d = json.loads(b)
    assert code == 200 and len(d["sites"]) == 40 and all(s["completeness"] is None for s in d["sites"])
    code, b = call(server, "/api/site/TI-OPP-43986")
    d = json.loads(b)
    assert code == 200 and d["summary"] is None and d["tasks"] == [] and d["row"]["radius_ft"] == 3281
    assert call(server, "/api/site/TI-OPP-99999")[0] == 404
    assert call(server, "/api/site/..%2F..%2Fetc")[0] == 400


def test_http_upload_and_answer(server):
    lat, lon = 41.303639, -95.385222                                      # TI-OPP-43986
    g = box(lon, lat, lon + 0.002, lat + 0.002)
    data = base64.b64encode(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"PIN": "1"}, "geometry": g.__geo_interface__}]}).encode()).decode()
    code, b = call(server, "/api/site/TI-OPP-43986/upload",
                   {"kind": "parcels", "scope": "site", "files": [{"name": "p.geojson", "data": data}]})
    r = json.loads(b)
    assert code == 200 and r["ok"] and (cd.CLIENT_DIR / "TI-OPP-43986" / "parcels" / "p.geojson").exists()
    code, b = call(server, "/api/site/TI-OPP-34613/upload",           # same file, another site: rejected
                   {"kind": "parcels", "scope": "site", "files": [{"name": "p.geojson", "data": data}]})
    assert json.loads(b)["ok"] is False
    code, b = call(server, "/api/site/TI-OPP-43986/answer", {"sheet": "Site values", "key": "tower_h_ft",
                                                             "fields": {"value": "150", "source": "RF"}})
    assert json.loads(b)["ok"] is False and "Generate the report once" in json.loads(b)["error"]
    code, b = call(server, "/api/generate", {"ids": ["TI-OPP-99999"]})
    assert code == 400


def test_http_guards(server):
    # a write without the app's header (what a page on another site could send) is refused
    req = urllib.request.Request(server + "/api/generate", b'{"ids": ["TI-OPP-43986"]}',
                                 {"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 403
    # a request addressed to another host name (DNS rebinding) is refused
    assert call(server, "/api/sites", host="evil.example.com")[0] == 403


def test_http_listed_files_can_be_downloaded_and_nothing_else(server):
    d = cd.CLIENT_DIR / cd.SHARED / "zoning_rules"
    d.mkdir(parents=True, exist_ok=True)
    cd.write_rules_template("City of Testville", "")
    code, b = call(server, "/api/site/TI-OPP-43986/file?kind=zoning_rules&scope=shared&name=City%20of%20Testville.xlsx")
    assert code == 200 and b[:2] == b"PK" and b == (d / "City of Testville.xlsx").read_bytes()
    # only a plain name inside the folder for that kind: no paths, no other folders, no hidden files
    for q in ("kind=zoning_rules&scope=shared&name=..%2F..%2F_checks.json",
              "kind=zoning_rules&scope=shared&name=..%5C..%5Csecret.txt",
              "kind=zoning_rules&scope=shared&name=_checks.json",
              "kind=other&scope=shared&name=City%20of%20Testville.xlsx",
              "kind=zoning_rules&scope=shared&name=missing.xlsx"):
        assert call(server, "/api/site/TI-OPP-43986/file?" + q)[0] in (400, 404), q


def test_a_shapefile_downloads_as_a_zip_with_its_companions():
    import io
    import zipfile
    d = intake.folder("TI-OPP-43986", "parcels", "site")
    d.mkdir(parents=True, exist_ok=True)
    for ext in (".shp", ".dbf", ".shx"):
        (d / f"pp{ext}").write_bytes(b"x")
    data, name = intake.stored_file("TI-OPP-43986", "parcels", "site", "pp.shp")
    assert name == "pp.zip" and sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == ["pp.dbf", "pp.shp", "pp.shx"]
