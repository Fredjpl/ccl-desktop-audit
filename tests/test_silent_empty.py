"""A source that answers is not proof that nothing is there (B25, B26).

The v0.4 rule "a failed source never counts as passed" (B3) and the v0.6 rule for rings outside the county (B17)
cover sources that fail or do not cover the ring. These tests cover a source that answers successfully but leaves
something out: an independent record (the assessor's dwelling value, the US Census places) shows it."""
from shapely.geometry import Point

from da import client_data as cd, pipeline
from tests.test_client_data import world, run  # noqa: F401 - fixtures


def test_no_footprints_where_the_assessor_records_a_dwelling_is_suspect(world):
    world.layers["buildings"] = []
    world.layers["parcels"][0]["props"]["DWELLVALUE"] = 150000
    ctx = run()
    assert ctx.sources["buildings"]["status"] == "suspect"
    r = ctx.results[0]
    assert r.disposition == "Unresolved" and any("Separation" in u["missing"] for u in r.unresolved)
    assert any(n["key"] == "buildings" for n in ctx.needs)


def test_no_footprints_and_no_dwellings_is_a_plain_empty_field(world):
    world.layers["buildings"] = []                       # farmland with no house: nothing to contradict
    ctx = run()
    assert ctx.sources["buildings"]["status"] == "live" and ctx.results[0].disposition == "Pursue"


def _ghost_next_to_tower(ctx, answers=None):
    r = ctx.results[0]
    assert r.disposition == "Pursue"
    from shapely.affinity import translate
    ctx.buildings.append({"props": {}, "geom_utm": translate(r.candidate_pt.buffer(10), 5000, 0)})  # layer not empty
    ctx.parcels.append({"props": {"PIN": "9", "DWELLVALUE": 90000}, "geom_utm": r.candidate_pt.buffer(15)})
    ctx.answers = answers
    pipeline._check_buildings(ctx)
    return r


def test_unmapped_dwelling_near_the_tower_spot_makes_the_parcel_unresolved(world):
    r = _ghost_next_to_tower(run())
    assert r.disposition == "Unresolved"
    u = r.unresolved[-1]
    assert "footprint layer does not show" in u["missing"] and "9" in u["why"] and "aerial" in u["next"]
    assert cd.classify(u["missing"]) == "dwelling_sep"


def test_unmapped_dwelling_answered_by_the_client(world):
    yes = cd.Answers(parcels={"1": {"dwelling_sep": {"value": "Yes", "source": "aerial, A. Lee 2026-12-06"}}})
    r = _ghost_next_to_tower(run(), yes)
    assert r.disposition == "Pursue" and any("at least" in c for c in r.conditions)
    no = cd.Answers(parcels={"1": {"dwelling_sep": {"value": "No", "source": "ring drive"}}})
    r = _ghost_next_to_tower(run(), no)
    assert r.disposition == "Do not pursue"


def test_far_unmapped_dwelling_changes_nothing(world):
    ctx = run()
    r = ctx.results[0]
    far = r.candidate_pt.buffer(15)
    from shapely.affinity import translate
    ctx.parcels.append({"props": {"PIN": "9", "DWELLVALUE": 90000}, "geom_utm": translate(far, 3000, 0)})
    pipeline._check_buildings(ctx)
    assert r.disposition == "Pursue"


def test_census_city_missing_from_the_county_layer_makes_city_limits_suspect(world):
    world.add("us_places", world.g(-3000, -3000, 3000, 3000), BASENAME="Council Bluffs", NAME="Council Bluffs city")
    ctx = run()                                          # county city-limit layer returns nothing
    assert ctx.sources["municipal"]["status"] == "suspect"
    assert "Council Bluffs" in ctx.sources["municipal"]["error"]
    assert all(r.disposition != "Pursue" for r in ctx.results)


def test_census_city_also_in_the_county_layer_is_fine(world):
    world.add("us_places", world.g(-3000, -3000, 3000, 3000), BASENAME="Council Bluffs", NAME="Council Bluffs city")
    world.add("municipal", world.g(-3000, -3000, 3000, 3000), City="Council Bluffs")
    ctx = run()
    assert ctx.sources["municipal"]["status"] == "live"


def test_census_city_touching_the_ring_edge_is_ignored(world):
    world.add("us_places", world.g(950, -3000, 3000, 3000), BASENAME="Council Bluffs", NAME="Council Bluffs city")
    ctx = run()                                          # a sliver (< 10% of the ring): boundary differences only
    assert ctx.sources["municipal"]["status"] == "live"


# ------------------------------------------------------------------ parcel coverage (B27)
def _grid(world, street_ft, x_max=1500):
    """Blocks of 300 ft separated by streets of `street_ft`, covering x < x_max."""
    world.layers["parcels"] = []
    n, x = 0, -1500.0
    while x < x_max:
        y = -1500.0
        while y < 1500:
            n += 1
            world.add("parcels", world.g(x, y, min(x + 300, x_max), y + 300), PIN=str(n), OWNER="O", ADDRESS="A",
                      PRIMARYRURALZONING="A-2", PROPCLASS="A")
            y += 300 + street_ft
        x += 300 + street_ft


def test_city_streets_are_not_missing_parcel_data(world):
    _grid(world, street_ft=80)                 # ~40% of the ring is street: still fully covered
    ctx = run()
    assert ctx.coverage > 0.98 and not any("Parcels for part" in u["missing"] for u in ctx.site_unresolved)


def test_half_a_ring_without_parcels_is_still_reported(world):
    _grid(world, street_ft=80, x_max=0)        # nothing east of the centre (a river, another county)
    ctx = run()
    assert ctx.coverage < 0.6 and any("Parcels for part" in u["missing"] for u in ctx.site_unresolved)
