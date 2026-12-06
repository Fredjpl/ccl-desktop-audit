"""Source adapters: ArcGIS query (schema change, paging, truncation, odd payloads), USGS elevation parsing,
FCC ASR bulk-file parsing, knowledge-base anchor verification."""
import io
import zipfile

import json

import pytest
from shapely.geometry import box

from da.sources import arcgis, elevation, fcc_asr, http
from da import zoning_kb

LAYER = arcgis.Layer("t", "Test layer", "https://gis.example.gov/x/FeatureServer/0", "test", "PIN,OWNER,NETACRES")
RING = box(-95.81, 41.29, -95.79, 41.31)


def feat(i):
    return {"type": "Feature", "properties": {"PIN": str(i)},
            "geometry": {"type": "Polygon", "coordinates": [[[-95.8, 41.3], [-95.8, 41.301], [-95.799, 41.301],
                                                             [-95.8, 41.3]]]}}


def fake_fetch(pages, meta_fields=("PIN", "OWNER", "NETACRES")):
    seen = []

    def f(url, params, method="GET", timeout=60, retries=2):
        if params.get("f") == "json":
            return http.Fetched({"fields": [{"name": n} for n in meta_fields]}, "2026-12-04", False)
        seen.append(params)
        i = params["resultOffset"] // params["resultRecordCount"]
        return http.Fetched(pages[min(i, len(pages) - 1)], "2026-12-04", False, cache_file=f"c{i}.json")
    return f, seen


def test_dropped_fields_are_not_requested(monkeypatch):
    f, seen = fake_fetch([{"features": [feat(1)]}], meta_fields=("PIN", "OWNER"))
    monkeypatch.setattr(arcgis, "fetch_json", f)
    monkeypatch.setattr(arcgis, "get_json", lambda *a, **k: (f(*a, **k).data, "2026-12-04", False))
    q = arcgis.query(LAYER, RING)
    assert seen[0]["outFields"] == "PIN,OWNER" and q.dropped == ("NETACRES",)


def test_paging_follows_exceeded_transfer_limit(monkeypatch):
    pages = [{"features": [feat(i) for i in range(1000)], "exceededTransferLimit": True},
             {"features": [feat(i) for i in range(5)]}]
    f, seen = fake_fetch(pages)
    monkeypatch.setattr(arcgis, "fetch_json", f)
    monkeypatch.setattr(arcgis, "get_json", lambda *a, **k: (f(*a, **k).data, "", False))
    q = arcgis.query(LAYER, RING)
    assert len(q.features) == 1005 and len(seen) == 2 and not q.truncated and q.cache_files == ("c0.json", "c1.json")


def test_truncation_is_flagged(monkeypatch):
    f, _ = fake_fetch([{"features": [feat(i) for i in range(1000)], "exceededTransferLimit": True}])
    monkeypatch.setattr(arcgis, "fetch_json", f)
    monkeypatch.setattr(arcgis, "get_json", lambda *a, **k: (f(*a, **k).data, "", False))
    q = arcgis.query(LAYER, RING, max_records=3000)
    assert q.truncated and "TRUNCATED" in q.query_desc


def test_unexpected_payload_raises(monkeypatch):
    f, _ = fake_fetch([{"html": "<h1>maintenance</h1>"}])
    monkeypatch.setattr(arcgis, "fetch_json", f)
    monkeypatch.setattr(arcgis, "get_json", lambda *a, **k: (f(*a, **k).data, "", False))
    with pytest.raises(http.SourceUnavailable, match="unexpected"):
        arcgis.query(LAYER, RING)


def test_features_without_geometry_are_skipped(monkeypatch):
    f, _ = fake_fetch([{"features": [feat(1), {"type": "Feature", "properties": {"PIN": "2"}, "geometry": None}]}])
    monkeypatch.setattr(arcgis, "fetch_json", f)
    monkeypatch.setattr(arcgis, "get_json", lambda *a, **k: (f(*a, **k).data, "", False))
    assert [x["props"]["PIN"] for x in arcgis.query(LAYER, RING).features] == ["1"]


def test_metadata_failure_falls_back_to_configured_fields(monkeypatch):
    def boom(*a, **k):
        raise http.SourceUnavailable("meta down")
    monkeypatch.setattr(arcgis, "get_json", boom)
    assert arcgis._fields(LAYER) == ("PIN,OWNER,NETACRES", ())


# ---------------------------------------------------------------- USGS elevation
@pytest.mark.parametrize("payload,expected", [({"value": 1268.4}, 1268.4), ({"value": "1180"}, 1180.0),
                                              ({"value": -1000000}, None), ({"value": None}, None),
                                              ({}, None), (None, None), ({"value": 99999}, None)])
def test_elevation_no_data_sentinel_and_junk(payload, expected):
    assert elevation.parse_value(payload) == expected


def test_elevation_outage_returns_none(monkeypatch):
    def boom(*a, **k):
        raise http.SourceUnavailable("down")
    monkeypatch.setattr(elevation, "get_json", boom)
    assert elevation.elev_at_wgs(-95.8, 41.3) == (None, "")


def test_sample_ring_reports_how_many_points_answered(monkeypatch):
    from da.geo import ring
    c, r, _ = ring(41.3, -95.8, 1000)
    n = {"i": 0}

    def half(*a, **k):
        n["i"] += 1
        return ({"value": 1200} if n["i"] % 2 else {"value": -1000000}), "2026-12-04", False
    monkeypatch.setattr(elevation, "get_json", half)
    samples, retrieved, asked = elevation.sample_ring(c, r, 5)
    assert 0 < len(samples) < asked and all(s[2] == 1200 for s in samples)


def test_batch_elevation_converts_metres_and_skips_cached_points(tmp_cache, monkeypatch):
    """3DEP getSamples answers in metres; 'NoData' and out-of-range values are missing, not ground. A point
    already in the EPQS cache is not asked again."""
    http._write_atomic(http._key(elevation.EPQS, elevation._params((-95.8, 41.3))),
                       json.dumps({"retrieved": "2026-12-05", "data": {"value": 1200.0}}))
    asked = []

    def batch(url, params, method="GET", **k):
        assert url == elevation.BATCH and method == "POST"
        pts = json.loads(params["geometry"])["points"]
        asked.extend(pts)
        vals = ["343.0", "NoData", "-304800"]
        return {"samples": [{"locationId": i, "value": vals[i]} for i in range(len(pts))]}, "2026-12-05", False
    monkeypatch.setattr(elevation, "get_json", batch)
    got = elevation.elev_many([(-95.8, 41.3), (-95.81, 41.3), (-95.82, 41.3), (-95.83, 41.3)])
    assert len(asked) == 3 and [-95.8, 41.3] not in asked
    assert got[(-95.8, 41.3)][0] == 1200.0 and round(got[(-95.81, 41.3)][0], 1) == 1125.3
    assert got[(-95.82, 41.3)][0] is None and got[(-95.83, 41.3)][0] is None
    # remembered for this run: a single-point lookup makes no call
    monkeypatch.setattr(elevation, "get_json", lambda *a, **k: pytest.fail("network call"))
    assert round(elevation.elev_at_wgs(-95.81, 41.3)[0], 1) == 1125.3


def test_batch_failure_falls_back_to_point_queries(tmp_cache, monkeypatch):
    def epqs_only(url, params, **k):
        if url == elevation.BATCH:
            raise http.SourceUnavailable("504")
        return {"value": 1000 + params["x"]}, "2026-12-05", False
    monkeypatch.setattr(elevation, "get_json", epqs_only)
    got = elevation.elev_many([(1.0, 41.3), (2.0, 41.3)])
    assert got == {(1.0, 41.3): (1001.0, "2026-12-05"), (2.0, 41.3): (1002.0, "2026-12-05")}


# ---------------------------------------------------------------- FCC ASR
def _zip(path):
    ra = [["RA", "", "", "1000001", "", "", "", "", "C", "", "", "", "2001-01-01", "", "", "", "", "", "", "", "", "",
           "", "1 TOWER RD", "OAKLAND", "IA", "", "", "60.96", "380", "91.44", "", "Guyed Tower"],
          ["RA", "", "", "1000002", "", "", "", "", "D", "", "", "", "", "2010-01-01", "", "", "", "", "", "", "", "",
           "", "2 TOWER RD", "OAKLAND", "IA", "", "", "30", "380", "30", "", "Monopole"],
          ["RA", "", "", "1000003", "", "", "", "", "C", "", "", "", "", "", "", "", "", "", "", "", "", "", "",
           "3 RD", "OMAHA", "NE", "", "", "30", "300", "30", "", "Monopole"],
          ["RA", "short line"]]
    co = [["CO", "", "", "1000001", "", "", "41", "18", "0", "N", "", "95", "48", "0", "W"],
          ["CO", "", "", "1000002", "", "", "41", "18", "0", "N", "", "95", "48", "30", "W"],
          ["CO", "", "", "1000003", "", "", "41", "15", "0", "N", "", "96", "0", "0", "W"]]
    en = [["EN", "", "", "1000001", "", "O", "", "", "", "ACME TOWERS"]]
    with zipfile.ZipFile(path, "w") as z:
        for name, rows in (("RA.dat", ra), ("CO.dat", co), ("EN.dat", en)):
            z.writestr(name, "\n".join("|".join(r) for r in rows) + "\n")


def test_asr_index_filters_state_and_parses_units(tmp_path, monkeypatch):
    zp = tmp_path / "r_tower.zip"
    _zip(zp)
    monkeypatch.setattr(fcc_asr, "CACHE_DIR", tmp_path)
    recs = {r["reg"]: r for r in fcc_asr._build_state_index(zp, "IA")}
    assert set(recs) == {"1000001", "1000002"}                     # NE record and malformed line dropped
    r = recs["1000001"]
    assert r["overall_agl_ft"] == 300 and r["owner"] == "ACME TOWERS" and r["lat"] == pytest.approx(41.3)
    assert r["lon"] == pytest.approx(-95.8)


def test_towers_near_excludes_gone_unless_asked(tmp_path, monkeypatch):
    zp = tmp_path / "r_tower.zip"
    _zip(zp)
    monkeypatch.setattr(fcc_asr, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(fcc_asr, "download", lambda url, dest: (zp, "2026-12-01"))
    live, _ = fcc_asr.towers_near(41.3, -95.8, 10560)
    allr, _ = fcc_asr.towers_near(41.3, -95.8, 10560, include_gone=True)
    assert [t["reg"] for t in live] == ["1000001"] and len(allr) == 2
    assert fcc_asr.split_counts(allr) == {"constructed": 1, "granted": 0, "pending": 0, "other": 1}


@pytest.mark.parametrize("args,val", [(("41", "18", "0", "N"), 41.3), (("95", "48", "0", "W"), -95.8),
                                      (("x", "0", "0", "N"), None)])
def test_dms(args, val):
    v = fcc_asr._dms(*args)
    assert (v is None and val is None) or v == pytest.approx(val)


# ---------------------------------------------------------------- knowledge base anchors
def test_anchor_found_on_page_and_across_page_break():
    pages = ["intro text", "the tower shall be set back a distance equal", "to its height from lot lines"]
    norm = [zoning_kb._norm(p) for p in pages]
    p1 = zoning_kb.Provision("a", "k", "1", "Tower shall be set back")
    zoning_kb._verify(p1, pages, norm)
    p2 = zoning_kb.Provision("b", "k", "1", "a distance equal to its height")
    zoning_kb._verify(p2, pages, norm)
    p3 = zoning_kb.Provision("c", "k", "1", "towers are prohibited")
    zoning_kb._verify(p3, pages, norm)
    assert (p1.verified, p1.found_page) == (True, 2) and p2.verified and not p3.verified


def test_norm_ignores_punctuation_case_and_curly_quotes():
    assert zoning_kb._norm("Tower’s  HEIGHT (200) feet.") == zoning_kb._norm("towers height 200 feet")


def test_real_kb_all_anchors_verified(kb):
    assert all(not j.problems for j in kb.values()), [j.problems for j in kb.values()]
    assert zoning_kb.city_index(kb) == {"council bluffs": "council_bluffs", "oakland": "oakland"}
