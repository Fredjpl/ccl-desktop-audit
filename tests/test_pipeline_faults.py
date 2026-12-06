"""Fault injection through the whole pipeline (pipeline.run): every public source is replaced by a synthetic
world, and each source is made to fail in turn. The question each test answers: does the audit still finish, is
the conclusion capped at what the remaining data supports, and does the report say what is missing?"""
import pytest

from da import pipeline, analysis
from da.geo import to_wgs, to_utm, m
from da.inputs import SiteRow
from da.sources import arcgis, http
from shapely.geometry import box, Point

LAT, LON = 41.30, -95.80


def row(rad=95, radius=1000, ground=None, state="IA"):
    return SiteRow(opp_id="TI-OPP-T", fa_number="1", customer_market="", state=state, customer_region="",
                   tinlam_region="", lat=LAT, lon=LON, rad_ft=rad, radius_ft=radius, sheet="S", row_number=2,
                   source_file="t.xlsx", filled={}, ground_ft=ground)


class World:
    """Synthetic public data around the ring centre (feet offsets). Layers are served through a fake
    arcgis.query; `fail` lists source keys that raise SourceUnavailable."""

    def __init__(self):
        self.c = to_utm(Point(LON, LAT))
        self.layers = {k: [] for k in arcgis.LAYERS}
        self.fail = set()
        self.ground = 1200.0             # USGS ground everywhere unless ground_fn is set
        self.ground_fn = None
        self.towers = []

    def g(self, x0, y0, x1, y1):
        c = self.c
        return box(c.x + m(x0), c.y + m(y0), c.x + m(x1), c.y + m(y1))

    def add(self, key, geom, **props):
        self.layers[key].append({"props": props, "geom": to_wgs(geom)})

    def query(self, layer, geom_wgs, **kw):
        if layer.key in self.fail:
            raise http.SourceUnavailable(f"{layer.url}: simulated outage")
        feats = [f for f in self.layers[layer.key] if f["geom"].intersects(geom_wgs)]
        return arcgis.QueryResult(layer, feats, "2026-12-04", False, "test", cache_files=("x.json",))

    def elev(self, lon, lat):
        if "elevation" in self.fail:
            return None, ""
        return (self.ground_fn(lon, lat) if self.ground_fn else self.ground), "2026-12-04"


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(arcgis, "query", w.query)
    monkeypatch.setattr(pipeline, "elev_at_wgs", w.elev)

    def sample(center, ring_u, n=9):
        if "elevation" in w.fail:
            return [], "", 10
        return [(LON, LAT, w.ground)] * 10, "2026-12-04", 10
    monkeypatch.setattr(pipeline, "sample_ring", sample)
    monkeypatch.setattr(pipeline, "elev_many", lambda pts, point_fn=None: {(round(x, 6), round(y, 6)): (point_fn or w.elev)(x, y)
                                                                         for x, y in pts})

    def towers(lat, lon, r, state="IA", include_gone=False):
        if "asr" in w.fail:
            raise http.SourceUnavailable("simulated ASR outage")
        return list(w.towers), "2026-12-01"
    monkeypatch.setattr(pipeline.fcc_asr, "towers_near", towers)
    # default world: one big A-2 county farm covering the ring, a house far from its centre
    w.add("parcels", w.g(-1500, -1500, 1500, 1500), PIN="1", OWNER="FARM LLC", ADDRESS="1 RD",
          PRIMARYRURALZONING="A-2", PROPCLASS="A")
    w.add("county_zoning", w.g(-3000, -3000, 3000, 3000), zoningcode="A-2")
    w.add("buildings", w.g(1300, 1300, 1350, 1350), taxpin="1")
    return w


def run(r=None, overrides=None):
    return pipeline.run(r or row(), overrides)


def test_all_sources_ok_is_complete(world):
    ctx = run()
    assert ctx.completeness == "COMPLETE" and ctx.recommendation["proceed"] is True
    assert {v["status"] for v in ctx.sources.values()} == {"live"}
    assert ctx.results[0].disposition == "Pursue"


@pytest.mark.parametrize("src", ["parcels", "municipal"])
def test_critical_source_failure_gives_no_recommendation(world, src):
    world.fail.add(src)
    ctx = run()
    assert ctx.completeness == "INCOMPLETE" and ctx.recommendation["proceed"] is None
    assert not any(r.disposition == "Pursue" for r in ctx.results)
    assert any(src in n for n in ctx.completeness_notes)


def test_buildings_failure_never_counts_separation_as_passed(world):
    world.fail.add("buildings")
    ctx = run()
    assert ctx.completeness == "PROVISIONAL"
    r = ctx.results[0]
    assert r.disposition == "Unresolved" and "Separation" in r.unresolved[-1]["missing"]


@pytest.mark.parametrize("src,needle", [("flood", "floodplain not checked"), ("wetlands", "wetlands not checked")])
def test_flood_wetland_failure_adds_not_checked_condition(world, src, needle):
    world.fail.add(src)
    ctx = run()
    r = ctx.results[0]
    assert ctx.completeness == "PROVISIONAL" and r.disposition == "Pursue"
    assert any(needle in c for c in r.conditions)


def test_zoning_layer_failure_falls_back_to_parcel_record(world):
    world.fail.add("county_zoning")
    ctx = run()
    r = ctx.results[0]
    assert r.district == "A-2" and r.disposition == "Pursue"
    assert any("parcel record only" in c for c in r.conditions)


@pytest.mark.parametrize("src,needle", [("airports", "Airport screening"), ("asr", "Existing registered towers")])
def test_site_level_sources_become_open_items(world, src, needle):
    world.fail.add(src)
    ctx = run()
    assert ctx.completeness == "PROVISIONAL" and any(needle in u["missing"] for u in ctx.site_unresolved)


def test_elevation_failure_keeps_base_height_and_says_so(world):
    world.fail.add("elevation")
    ctx = run()
    r = ctx.results[0]
    assert ctx.base_ground_ft is None and r.tower_h == ctx.tower_h
    assert ctx.completeness == "PROVISIONAL" and any("elevation" in n.lower() for n in ctx.completeness_notes)


def test_every_source_down_still_produces_a_result(world):
    world.fail |= {"parcels", "municipal", "county_zoning", "cb_zoning", "buildings", "flood", "wetlands",
                   "airports", "asr", "elevation"}
    ctx = run()
    assert ctx.completeness == "INCOMPLETE" and ctx.recommendation["proceed"] is None and ctx.results == []


def test_ring_outside_county_data_is_incomplete_not_do_not_proceed(world):
    """Real case: TI-OPP-34620 is in Jesup, IA, outside Pottawattamie County. Before v0.5 the empty parcel
    answer read as 'no parcel fits' -> Do not proceed. Missing coverage is not evidence of no candidates."""
    world.layers["parcels"].clear()
    ctx = run()
    assert ctx.coverage == 0 and ctx.completeness == "INCOMPLETE" and ctx.recommendation["proceed"] is None


def test_partial_coverage_is_flagged(world):
    """Ring half over the Missouri River / Nebraska: only the Iowa half has parcels."""
    world.layers["parcels"].clear()
    world.add("parcels", world.g(-1500, -1500, 0, 1500), PIN="1", OWNER="FARM", ADDRESS="1", PRIMARYRURALZONING="A-2")
    ctx = run()
    assert 0.4 < ctx.coverage < 0.6 and ctx.completeness == "PROVISIONAL"
    assert any(u["missing"] == "Parcels for part of the ring" for u in ctx.site_unresolved)


def test_ground_input_conflicting_with_usgs_is_reported(world):
    ctx = run(row(ground=1300))           # USGS says 1,200
    assert ctx.base_ground_ft == 1300 and any("Data conflict" in w for w in ctx.warnings)


def test_lower_candidate_ground_raises_tower_past_by_right_cap(world):
    """Per-candidate height: R-2 caps by-right at 100 ft. Ground 20 ft lower than the existing site needs a
    120 ft tower -> conditional use (Level 4), still Pursue."""
    world.layers["county_zoning"] = []
    world.add("county_zoning", world.g(-3000, -3000, 3000, 3000), zoningcode="R-2")
    world.ground = 1180                  # USGS everywhere; the client's existing-site ground (input) is 1,200
    ctx = run(row(rad=95, ground=1200))
    r = ctx.results[0]
    assert ctx.tower_h == 100 and r.tower_h == 120 and r.permission == "conditional" and r.disposition == "Pursue"


def test_rf_tolerance_when_lower_ground_breaks_a_hard_cap(world):
    """Council Bluffs caps towers at 200 ft. At existing ground the tower is 200 ft (passes); the candidate's
    ground is 30 ft lower -> 230 ft, which fails. The parcel is a question for RF, not an exclusion."""
    world.add("municipal", world.g(-3000, -3000, 3000, 3000), City="Council Bluffs")
    world.add("cb_zoning", world.g(-3000, -3000, 3000, 3000), Zoning="A-2")
    world.ground = 1170
    ctx = run(row(rad=195, ground=1200))
    r = ctx.results[0]
    assert ctx.tower_h == 200 and r.disposition == "Unresolved"
    assert r.unresolved[-1]["missing"] == "RF tolerance for lower ground at this parcel"


def test_unused_override_is_warned(world):
    ctx = run(overrides={"parcels": {"NOPE": {"district": "A-2", "source": "x"}}})
    assert any("Override for parcel NOPE not used" in w for w in ctx.warnings)


def test_unverified_ordinance_quote_makes_result_provisional(world, kb, monkeypatch):
    import copy
    bad = copy.copy(kb)
    bad["iowa_8c"] = copy.copy(kb["iowa_8c"])
    bad["iowa_8c"].problems = ["iowa_8c: anchor for x not found in source"]
    monkeypatch.setattr(pipeline, "load_all", lambda: bad)
    ctx = run()
    assert ctx.completeness == "PROVISIONAL"


def test_non_iowa_state_is_warned(world):
    ctx = run(row(state="NE"))
    assert any("Iowa" in w for w in ctx.warnings)


def test_every_cited_evidence_exists(world):
    world.add("flood", world.g(-200, -200, 200, 200), FLD_ZONE="AE")
    ctx = run()
    ids = {e.id for e in ctx.ev.items}
    for r in ctx.results:
        assert set(r.cites) <= ids
        assert ctx.ev_parcels.id in r.cites and ctx.ev_buildings.id in r.cites


def test_usgs_no_data_sentinel_never_becomes_ground(world, monkeypatch):
    """EPQS answers 'no data' with -1000000. v0.4 used it as the existing-site ground (target AMSL -999,905 ft).
    The real elevation path is used here, with the USGS answer replaced by the sentinel."""
    from da.sources import elevation
    monkeypatch.setattr(pipeline, "elev_at_wgs", elevation.elev_at_wgs)
    monkeypatch.setattr(pipeline, "sample_ring", elevation.sample_ring)
    monkeypatch.setattr(elevation, "get_json", lambda *a, **k: ({"value": -1000000}, "2026-12-04", False))
    ctx = run()
    assert ctx.base_ground_ft is None and ctx.target_amsl is None and ctx.elev == []
    assert ctx.results[0].tower_h == ctx.tower_h and ctx.completeness == "PROVISIONAL"
