"""Unit tests for pure functions: tower-height formula, tower type, letters, geometry, evidence log, ranking,
report helpers."""
import math

import pytest
from shapely.geometry import Point

from da import analysis
from da.evidence import EvidenceLog
from da.geo import ft, m, ring, haversine_ft, bearing_label


# ---------------------------------------------------------------- SCIP tower-height formula
@pytest.mark.parametrize("rad,expected", [(215, 220), (216, 225), (220, 225), (120, 125), (0.000001, 10)])
def test_tower_height_is_rad_rounded_up_to_5_plus_5(rad, expected):
    assert analysis.tower_height(rad) == expected


def test_round5_is_robust_to_float_noise():
    # 1483 - 1268 = 215 exactly; float noise like 215.00000000001 must not round up to 220
    assert analysis.round5(215.00000000001) == 215
    assert analysis.round5(215.0001) == 220


@pytest.mark.parametrize("target,ground,rad", [(1483, 1268, 215), (1483, 1244, 240), (1483, 1250, 235),
                                               (1483, 1300, 185), (1483, 1483, 0)])
def test_candidate_rad_holds_target_amsl(target, ground, rad):
    # values from the client's 43986 SCIP (calibration/scip_formula_check.md)
    assert analysis.candidate_rad(target, ground) == rad


@pytest.mark.parametrize("h,t", [(150, "monopole"), (151, "self-support"), (274, "self-support"),
                                 (275, "self-support or guyed"), (300, "self-support or guyed"), (301, "guyed")])
def test_tower_type_boundaries(h, t):
    assert analysis.tower_type(h) == t


# ---------------------------------------------------------------- parcel letters
@pytest.mark.parametrize("i,s", [(0, "A"), (25, "Z"), (26, "AA"), (51, "AZ"), (52, "BA"), (701, "ZZ"), (702, "AAA")])
def test_letters(i, s):
    assert analysis._letters(i) == s


def test_letters_are_unique_for_many_owners():
    seen = {analysis._letters(i) for i in range(2000)}
    assert len(seen) == 2000


# ---------------------------------------------------------------- geometry
def test_unit_conversion_roundtrip():
    assert ft(m(1234.5)) == pytest.approx(1234.5)


def test_ring_area_matches_radius():
    c, r, _ = ring(41.3, -95.8, 1000)
    assert ft(math.sqrt(r.area / math.pi)) == pytest.approx(1000, rel=0.002)
    assert r.contains(c)


def test_haversine_one_degree_latitude():
    assert haversine_ft(41, -95, 42, -95) == pytest.approx(364_000, rel=0.01)


@pytest.mark.parametrize("dx,dy,label", [(0, 10, "N"), (10, 0, "E"), (0, -10, "S"), (-10, 0, "W"), (10, 10, "NE")])
def test_bearing(dx, dy, label):
    assert bearing_label(Point(0, 0), Point(dx, dy)) == label


# ---------------------------------------------------------------- evidence log
def test_evidence_ids_are_sequential_and_keys_deduplicate():
    log = EvidenceLog()
    a = log.add("dataset", "A", key="a")
    b = log.add("dataset", "B")
    a2 = log.add("dataset", "A again", key="a")
    assert (a.id, b.id) == ("E1", "E2") and a2 is a and len(log.items) == 2


# ---------------------------------------------------------------- report helpers
def test_cites_txt_compresses_ranges():
    from da.report import _cites_txt
    assert _cites_txt(["E5", "E6", "E7", "E9", "E5", "E12", "E11"]) == "E5-E7, E9, E11-E12"
    assert _cites_txt([]) == ""


def test_resolve_links_unwraps_links_without_target():
    from docx import Document
    from docx.oxml.ns import qn
    from da import report
    doc = Document()
    p = doc.add_paragraph()
    report._runs(p, "see [E1] and [E2] and N3", 9)
    q = doc.add_paragraph()
    report._bookmark(q, "E1")
    kept, dropped = report._resolve_links(doc)
    assert kept == 1 and sorted(dropped) == ["ev_E2", "note_N3"]
    assert [h.get(qn("w:anchor")) for h in doc.element.body.iter(qn("w:hyperlink"))] == ["ev_E1"]
    assert "see [E1] and [E2] and N3" in p.text     # the text itself is never lost


def test_ref_pattern_does_not_link_inside_words():
    from da.report import _REF
    assert [m_.group(1) for m_ in _REF.finditer("[E5] PINE12 N3, NE4 E10-E12")] == ["E5", "N3", "E10", "E12"]


def test_map_layer_source_is_client_upload_or_web():
    """B29: a layer the client uploaded is cited as a client upload (with its file), a public one as a web source."""
    from types import SimpleNamespace
    from da import maps
    from da.evidence import EvidenceLog
    log = EvidenceLog()
    web = log.add("dataset", "County parcels", source="https://gis.example/FeatureServer/0", retrieved="2026-12-06")
    mine = log.add("input", "Client-supplied parcel boundaries (replaces the public layer)",
                   source="client_data/TI-OPP-1/parcels/p.geojson", retrieved="2026-12-06")
    ctx = SimpleNamespace(ev_parcels=web, sources={"parcels": {"status": "cache"}})
    e = maps._layer(ctx, "Parcels", "ev_parcels", "parcels", 3)
    assert e["kind"] == maps.WEB and e["url"].startswith("https://") and e["status"] == "cache"
    ctx.ev_parcels = mine
    e = maps._layer(ctx, "Parcels", "ev_parcels", "parcels", 3)
    assert e["kind"] == maps.CLIENT and e["url"] == "" and e["ev"] is mine
