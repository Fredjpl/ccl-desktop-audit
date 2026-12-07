"""Rule application and edge cases on synthetic sites (coordinates in feet from the ring centre; ring radius
1,000 ft unless stated). Default tower: RAD 95 -> 100 ft, the R-2 by-right cap."""
import pytest

from da import analysis


def big_county_parcel(s, district="A-2", **kw):
    return s.parcel(-1200, -1200, 1200, 1200, district=district, **kw)


# ---------------------------------------------------------------- use permission
@pytest.mark.parametrize("district,rad,perm,level,disp", [
    ("A-2", 95, "by_right", 2, "Pursue"),        # A-2 by right up to 500 ft
    ("R-2", 95, "by_right", 2, "Pursue"),        # 100 ft tower = R-2 cap -> by right
    ("R-2", 96, "conditional", 4, "Pursue"),     # 105 ft > 100 ft cap -> CUP, still Pursue
    ("A-1", 95, "not_listed", 4, "Do not pursue"),
    ("R-5", 95, "not_listed", 4, "Do not pursue"),
])
def test_county_permission(site, district, rad, perm, level, disp):
    s = site(rad_ft=rad)
    pin = big_county_parcel(s, district)
    s.zone(-2000, -2000, 2000, 2000, district)
    r = s.analyse()[pin]
    assert (r.permission, r.level, r.disposition) == (perm, level, disp)


def test_district_not_in_kb_is_unresolved(site):
    s = site()
    pin = big_county_parcel(s, "Z-9")
    s.zone(-2000, -2000, 2000, 2000, "Z-9")
    r = s.analyse()[pin]
    assert r.disposition == "Unresolved" and "Z-9" in r.unresolved[0]["missing"]


def test_no_district_from_either_source_is_unresolved(site):
    s = site()
    pin = big_county_parcel(s, None)
    r = s.analyse()[pin]
    assert r.disposition == "Unresolved" and r.unresolved[0]["missing"] == "Zoning district"


def test_parcel_record_district_used_when_layer_has_none(site):
    s = site()
    pin = big_county_parcel(s, "A-2")           # no zoning-layer polygon at all
    r = s.analyse()[pin]
    assert r.district == "A-2" and r.district_sources == {"spatial": None, "parcel_attr": "A-2"}


# ---------------------------------------------------------------- conflicting sources
def test_district_conflict_that_changes_the_outcome_is_unresolved(site):
    s = site()
    pin = big_county_parcel(s, "A-1")           # record: A-1 (towers not listed)
    s.zone(-2000, -2000, 2000, 2000, "A-2")     # layer: A-2 (by right)
    r = s.analyse()[pin]
    assert r.district_conflict and r.disposition == "Unresolved"
    assert "disagree" in r.unresolved[0]["missing"]


def test_district_conflict_with_same_outcome_takes_harder_path(site):
    s = site(rad_ft=145)                         # 150 ft: A-2 by right, R-2 conditional
    pin = big_county_parcel(s, "A-2")
    s.zone(-2000, -2000, 2000, 2000, "R-2")
    r = s.analyse()[pin]
    assert r.disposition == "Pursue" and not r.district_conflict
    assert r.district == "R-2" and r.permission == "conditional" and any("disagree" in c for c in r.conditions)


def test_reviewer_override_wins_and_is_cited(site):
    s = site()
    pin = big_county_parcel(s, "A-1", pin="123")
    s.zone(-2000, -2000, 2000, 2000, "A-1")
    ev = s.ctx.ev.add("input", "override")
    s.ctx.overrides = {"parcels": {"123": {"district": "A-2", "source": "County Planning e-mail", "ev": ev}}}
    r = s.analyse()["123"]
    assert r.district == "A-2" and r.disposition == "Pursue" and ev.id in r.cites


# ---------------------------------------------------------------- jurisdiction boundaries
def test_parcel_mostly_in_city_uses_city_rules(site):
    s = site()
    pin = s.parcel(-1200, -1200, 1200, 1200, cb_district="A-2")
    s.city(-1200, -1200, 1200, 600)              # ~75% of the in-ring area in Council Bluffs
    s.zone(-2000, -2000, 2000, 2000, "A-2", layer="cb")
    r = s.analyse()[pin]
    assert r.jurisdiction == "council_bluffs" and r.permission == "conditional" and r.level == 4


def test_parcel_touching_city_by_a_sliver_stays_county(site):
    s = site()
    pin = big_county_parcel(s)
    s.city(1190, -1200, 1300, 1200)              # 10 ft overlap on the edge (survey mismatch)
    r = s.analyse()[pin]
    assert r.jurisdiction == "pottawattamie_county" and r.straddle is None


def test_parcel_straddling_city_limit_places_base_only_in_its_own_part(site):
    """Edge case: one parcel, two jurisdictions. Zoning applies to the land in each jurisdiction, so the tower base
    may only be placed in the part whose rules were applied; the other part is reported."""
    s = site()
    pin = s.parcel(-1200, -1200, 1200, 1200, district="A-2")
    s.city(-1200, 300, 1200, 1200)               # northern strip (~30% of the ring part) in Council Bluffs
    r = s.analyse()[pin]
    assert r.jurisdiction == "pottawattamie_county" and r.straddle is not None
    assert 0.2 < r.straddle["other_share"] < 0.4 and "Council Bluffs" in r.straddle["other"]
    assert r.disposition == "Pursue" and r.fit_area is not None
    assert not s.ctx.municipal[0]["geom_utm"].contains(r.candidate_pt)          # base in the county part
    assert any("straddles a city limit" in c for c in r.conditions)


def test_straddle_with_ring_centre_in_the_city_strip(site):
    """The v0.4 bug: the closest buildable point to the centre lay in the city strip, so a tower base was placed
    on Council Bluffs land while county rules were applied to it."""
    s = site()
    pin = s.parcel(-1200, -1200, 1200, 1200, district="A-2")
    s.city(-1200, -250, 1200, 250)               # strip through the centre, minority of the parcel's ring part
    r = s.analyse()[pin]
    assert r.jurisdiction == "pottawattamie_county"
    assert not s.ctx.municipal[0]["geom_utm"].buffer(-0.01).contains(r.candidate_pt)


def test_straddling_parcel_failing_in_its_part_is_unresolved_not_excluded(site):
    s = site()
    pin = s.parcel(-1200, -1200, 1200, 1200, district="A-1")    # county part: towers not listed
    s.city(-1200, 300, 1200, 1200)
    s.zone(-2000, -2000, 2000, 2000, "A-1")
    r = s.analyse()[pin]
    assert r.disposition == "Unresolved" and "part of the parcel in" in r.unresolved[-1]["missing"]


def test_parcel_in_city_without_kb_is_unresolved(site):
    s = site()
    pin = big_county_parcel(s)
    s.city(-2000, -2000, 2000, 2000, name="Carter Lake")
    r = s.analyse()[pin]
    assert r.jurisdiction == "other:Carter Lake" and r.disposition == "Unresolved"
    assert "Carter Lake" in r.unresolved[0]["missing"]


def test_oakland_parcel_unresolved_until_district_known(site):
    s = site()
    pin = big_county_parcel(s, pin="9")
    s.city(-2000, -2000, 2000, 2000, name="Oakland")
    r = s.analyse()["9"]
    assert r.jurisdiction == "oakland" and r.disposition == "Unresolved"
    missing = [u["missing"] for u in r.unresolved]
    assert any("zoning district" in m_ for m_ in missing) and any("Radio tower" in m_ for m_ in missing)


def test_oakland_m1_override_makes_parcel_pursue(site):
    s = site()
    big_county_parcel(s, pin="9")
    s.city(-2000, -2000, 2000, 2000, name="Oakland")
    s.ctx.overrides = {"parcels": {"9": {"district": "M-1", "source": "City Clerk map"}}}
    r = s.analyse()["9"]
    assert (r.permission, r.level, r.disposition) == ("by_right", 2, "Pursue")


def test_council_bluffs_over_200_ft_is_excluded(site):
    s = site(rad_ft=200)                          # 205 ft
    pin = s.parcel(-1200, -1200, 1200, 1200, cb_district="A-2")
    s.city(-2000, -2000, 2000, 2000)
    r = s.analyse()[pin]
    assert r.permission == "exceeds_max" and r.disposition == "Do not pursue"


# ---------------------------------------------------------------- geometry
def test_sliver_parcel(site):
    s = site()
    pin = s.parcel(995, -5, 1100, 5)              # tiny piece inside the ring edge
    r = s.analyse()[pin]
    assert r.disposition == "Do not pursue" and "sliver" in r.reasons[-1]


def test_small_lot_cannot_hold_setback(site):
    s = site()
    pin = s.parcel(-60, -60, 60, 60)              # 120 ft square; 100 ft tower needs 100 ft from lines
    r = s.analyse()[pin]
    assert r.disposition == "Do not pursue" and "cannot fit" in r.reasons[-1]


def test_fall_zone_letter_condition(site):
    s = site(rad_ft=145)                          # 150 ft tower
    pin = s.parcel(-140, -140, 140, 140)          # 280 ft lot: fits a 75 ft yard setback, not 150 ft
    r = s.analyse()[pin]
    assert r.disposition == "Pursue" and any("fall-zone" in c for c in r.conditions)


def test_county_building_separation_excludes(site):
    s = site()
    pin = s.parcel(-300, -300, 300, 300)
    # Base area: 400 ft square at the 100 ft fall setback, 450 ft square with a fall-zone letter (75 ft yard).
    # A 400 ft building + 100 ft separation covers both. (Smaller buildings do not: the separation buffer is
    # round, so the square's corners stay more than 100 ft away - the tool correctly finds those corners.)
    s.building(0, 0, size=400)
    r = s.analyse()[pin]
    assert r.disposition == "Do not pursue" and "building footprint" in r.reasons[-1]


def test_council_bluffs_dwelling_separation_is_unresolved_not_excluded(site):
    s = site()
    pin = s.parcel(-300, -300, 300, 300, cb_district="R-1", dwelling=150000, pin="H1")
    s.city(-2000, -2000, 2000, 2000)
    s.building(0, 0, size=500, pin="H1")         # CB lot-line setback is only 20 ft, so the base area is large
    r = s.analyse()["H1"]
    assert r.disposition == "Unresolved" and "Board of Adjustment" in r.unresolved[0]["missing"]


def test_all_buildable_area_in_floodplain_is_unresolved(site):
    s = site()
    pin = big_county_parcel(s)
    s.flood(-2000, -2000, 2000, 2000, "AE")
    r = s.analyse()[pin]
    assert r.disposition == "Unresolved" and "floodplain" in r.unresolved[0]["missing"]


def test_zone_x_is_not_floodplain(site):
    s = site()
    pin = big_county_parcel(s)
    s.flood(-2000, -2000, 2000, 2000, "X")
    assert s.analyse()[pin].disposition == "Pursue"


def test_partial_wetland_is_a_condition(site):
    s = site()
    pin = big_county_parcel(s)
    s.wetland(-200, -200, 200, 200)
    r = s.analyse()[pin]
    assert r.disposition == "Pursue" and any("wetland" in c for c in r.conditions)
    assert not r.candidate_pt.within(s.ctx.wetlands[0]["geom_utm"])


def test_guyed_tower_anchors_must_fit(site):
    s = site(rad_ft=345)                          # 350 ft -> guyed, anchors 280 ft out
    # 500 ft lot: the 350 ft fall setback fails, the 75 ft yard setback (fall-zone letter) fits, but anchors 280 ft
    # out in every direction do not fit inside 250 ft half-width.
    pin = s.parcel(-250, -250, 250, 250)
    r = s.analyse()[pin]
    assert r.disposition == "Unresolved" and r.unresolved[-1]["missing"] == "Room for guy anchors"


def test_guyed_anchors_may_use_same_owner_neighbour(site):
    s = site(rad_ft=345)
    a = s.parcel(-250, -250, 250, 250, owner="SMITH")
    s.parcel(250, -1500, 1500, 1500, owner="SMITH")
    s.parcel(-1500, -1500, -250, 1500, owner="SMITH")
    s.parcel(-250, 250, 250, 1500, owner="SMITH")
    s.parcel(-250, -1500, 250, -250, owner="SMITH")
    r = s.analyse()[a]
    assert r.disposition == "Pursue" and any("fall-zone" in c for c in r.conditions)


def test_same_owner_same_letter_and_clockwise_order(site):
    s = site()
    n = s.parcel(-100, 500, 100, 700, owner="NORTH")
    e = s.parcel(500, -100, 700, 100, owner="EAST")
    n2 = s.parcel(-100, 750, 100, 900, owner="NORTH")
    w = s.parcel(-700, -100, -500, 100, owner="WEST")
    res = s.analyse()
    assert res[n].letter == res[n2].letter == "A" and res[e].letter == "B" and res[w].letter == "C"


def test_parcel_outside_ring_is_ignored(site):
    s = site()
    s.parcel(2000, 2000, 2500, 2500)
    assert s.analyse() == {}


def test_invalid_self_intersecting_parcel_geometry_does_not_crash(site):
    from shapely.geometry import Polygon
    s = site()
    s.parcel(-500, -500, 500, 500)
    bow = Polygon([(0, 0), (1, 1), (1, 0), (0, 1)])           # bow-tie
    c = s.ctx.center_utm
    from shapely.affinity import scale, translate
    g = translate(scale(bow, 300, 300, origin=(0, 0)), c.x - 150, c.y - 150)
    s.ctx.parcels.append({"props": {"PIN": "BOW", "OWNER": "X"}, "geom_utm": g})
    s.ctx.parcels_all.append(s.ctx.parcels[-1])
    assert "BOW" in s.analyse()


# ---------------------------------------------------------------- airports
def test_airport_flags(site):
    s = site(rad_ft=210)                          # 215 ft > 200 ft -> FAA notice regardless
    s.ctx.airports = [{"props": {"NAME": "Muni", "IDENT": "XYZ", "TYPE_CODE": "AD", "PRIVATEUSE": 0},
                       "geom_utm": s.pt(5000, 0)}]
    flags = analysis.airport_flags(s.ctx)
    assert flags[0]["airport"] == "-" and "7460-1" in flags[0]["text"]
    assert "exceeds" in flags[1]["text"]          # 100:1 at 5,000 ft allows 50 ft


# ---------------------------------------------------------------- ranking
def _ranked(s):
    from da import ranking
    s.analyse()
    s.ctx.base_ground_ft = None
    return ranking.rank(s.ctx)


def test_ranking_prefers_closer_parcel_and_never_changes_dispositions(site):
    s = site()
    near = s.parcel(-300, -300, 300, 300, owner="NEAR")
    far = s.parcel(500, 500, 1100, 1100, owner="FAR")
    before = {p: r.disposition for p, r in s.analyse().items()}
    rk = _ranked(s)
    assert [x["owner"] for x in rk] == ["NEAR", "FAR"] and rk[0]["rank"] == 1
    assert {r.pin: r.disposition for r in s.ctx.results} == before


def test_ranking_penalises_parcel_that_already_has_a_tower(site):
    from da.geo import to_wgs
    s = site()
    s.parcel(-300, -300, 300, 300, owner="NEAR")
    s.parcel(-300, 400, 300, 1000, owner="NEXT")
    p = to_wgs(s.pt(0, 0))
    s.ctx.towers = [{"reg": "1000001", "lon": p.x, "lat": p.y}]
    rk = _ranked(s)
    top = next(x for x in rk if x["owner"] == "NEAR")
    assert "tower already on parcel" in top["why"] and rk[0]["owner"] == "NEXT"


def test_ranking_adds_a_bonus_for_bordering_the_relo_tower_parcel(site):
    from da.ranking import BORDERS_RELO_BONUS
    s = site()
    s.parcel(-300, -300, 300, 300, owner="CENTRE")
    s.parcel(300, -300, 900, 300, owner="EAST")        # touches the centre parcel
    s.parcel(-910, -300, -310, 300, owner="WEST")      # same size, 10 ft away: does not touch
    rk = {x["owner"]: x for x in _ranked(s)}
    assert "borders the relo-tower parcel" in rk["EAST"]["why"] and "borders" not in rk["WEST"]["why"]
    assert rk["EAST"]["rank"] < rk["WEST"]["rank"]
    assert rk["EAST"]["score"] - rk["WEST"]["score"] >= round(100 * BORDERS_RELO_BONUS) - 1


def test_ranking_flags_public_owner(site):
    s = site()
    s.parcel(-300, -300, 300, 300, owner="CITY OF COUNCIL BLUFFS")
    assert "public owner" in _ranked(s)[0]["why"]


@pytest.mark.parametrize("owner,public", [("POTTAWATTAMIE COUNTY", True), ("STATE OF IOWA", True),
                                          ("COUNCIL BLUFFS, CITY OF", True), ("LEWIS CENTRAL SCHOOL DISTRICT", True),
                                          ("COUNTYLINE FARMS LLC", False), ("SMITH, JOHN", False)])
def test_public_owner_pattern(owner, public):
    from da.ranking import PUBLIC
    assert bool(PUBLIC.search(owner)) == public
