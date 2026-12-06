"""Shared fixtures.

* Network is blocked for every test unless it is marked `network` (and RUN_NETWORK=1): a unit test must never
  depend on a public server being up.
* `site` builds a synthetic SiteContext on simple geometry (feet offsets from a ring centre near Council Bluffs),
  with the real zoning knowledge base, so each rule and edge case can be exercised exactly.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
LAT, LON = 41.30, -95.80


def pytest_collection_modifyitems(config, items):
    if os.environ.get("RUN_NETWORK") == "1":
        return
    skip = pytest.mark.skip(reason="live network test - set RUN_NETWORK=1 to run")
    for it in items:
        if "network" in it.keywords:
            it.add_marker(skip)


@pytest.fixture(autouse=True)
def _no_network(request, monkeypatch):
    from da.sources import elevation
    from da import client_data
    elevation.reset()                  # elevations remembered by an earlier test's run must not leak
    # the real client_data/ folder must not leak into tests (or be written by them)
    monkeypatch.setattr(client_data, "CLIENT_DIR", request.getfixturevalue("tmp_path") / "client_data")
    if "network" in request.keywords:
        return
    import requests

    def blocked(*a, **k):
        raise AssertionError("unit tests must not use the network")
    monkeypatch.setattr(requests, "get", blocked)
    monkeypatch.setattr(requests, "post", blocked)


@pytest.fixture
def tmp_cache(tmp_path, monkeypatch):
    """Point the HTTP cache at an empty temp dir and make retries instant."""
    from da.sources import http
    monkeypatch.setattr(http, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(http, "SLEEP", lambda s: None)
    monkeypatch.setattr(http, "MODE", "auto")
    http.reset_breaker()
    yield tmp_path
    http.reset_breaker()


@pytest.fixture(scope="session")
def kb():
    from da.zoning_kb import load_all
    return load_all()


class Site:
    """Builder for a synthetic site. Coordinates are feet east/north of the ring centre."""

    def __init__(self, kb, radius_ft=1000, rad_ft=95, ground=None):
        from da import analysis
        from da.evidence import EvidenceLog
        from da.geo import ring
        from da.inputs import SiteRow
        from da.pipeline import SiteContext
        row = SiteRow(opp_id="TI-OPP-TEST", fa_number="1", customer_market="", state="IA", customer_region="",
                      tinlam_region="", lat=LAT, lon=LON, rad_ft=rad_ft, radius_ft=radius_ft, sheet="S",
                      row_number=2, source_file="test.xlsx", filled={}, ground_ft=ground)
        c, ru, rw = ring(LAT, LON, radius_ft)
        self.ctx = SiteContext(row=row, tower_h=analysis.tower_height(rad_ft), center_utm=c, ring_utm=ru,
                               ring_wgs=rw, kb=kb, ev=EvidenceLog())
        ctx = self.ctx
        for k in ("input", "parcels", "municipal", "county_zoning", "cb_zoning", "buildings", "flood", "wetlands",
                  "airports", "asr", "elev", "assumptions", "ground"):
            setattr(ctx, f"ev_{k}", ctx.ev.add("dataset", k, key=k))
        self._n = 0

    def geom(self, x0, y0, x1, y1):
        from da.geo import m
        c = self.ctx.center_utm
        return box(c.x + m(x0), c.y + m(y0), c.x + m(x1), c.y + m(y1))

    def pt(self, x, y):
        from da.geo import m
        c = self.ctx.center_utm
        return Point(c.x + m(x), c.y + m(y))

    def parcel(self, x0, y0, x1, y1, owner=None, district="A-2", cb_district=None, dwelling=0, pin=None, addr="1 MAIN"):
        self._n += 1
        pin = pin or f"P{self._n:03d}"
        props = {"PIN": pin, "OWNER": owner or f"OWNER {self._n}", "ADDRESS": addr, "TaxAddress": "X",
                 "PROPCLASS": "A", "DWELLVALUE": dwelling, "PRIMARYRURALZONING": district,
                 "PRIMARYCBZONING": cb_district}
        f = {"props": props, "geom_utm": self.geom(x0, y0, x1, y1)}
        self.ctx.parcels_all.append(f)
        if f["geom_utm"].intersects(self.ctx.ring_utm):
            self.ctx.parcels.append(f)
        return pin

    def city(self, x0, y0, x1, y1, name="Council Bluffs"):
        self.ctx.municipal.append({"props": {"City": name}, "geom_utm": self.geom(x0, y0, x1, y1)})

    def zone(self, x0, y0, x1, y1, code, layer="county"):
        if layer == "county":
            self.ctx.county_zoning.append({"props": {"zoningcode": code}, "geom_utm": self.geom(x0, y0, x1, y1)})
        else:
            self.ctx.cb_zoning.append({"props": {"Zoning": code}, "geom_utm": self.geom(x0, y0, x1, y1)})

    def building(self, x, y, size=40, pin=None):
        g = self.geom(x - size / 2, y - size / 2, x + size / 2, y + size / 2)
        self.ctx.buildings.append({"props": {"taxpin": pin}, "geom_utm": g})

    def flood(self, x0, y0, x1, y1, zone="AE"):
        self.ctx.flood.append({"props": {"FLD_ZONE": zone}, "geom_utm": self.geom(x0, y0, x1, y1)})

    def wetland(self, x0, y0, x1, y1):
        self.ctx.wetlands.append({"props": {"WETLAND_TYPE": "Freshwater Pond"}, "geom_utm": self.geom(x0, y0, x1, y1)})

    def analyse(self):
        from da import analysis
        self.ctx.results = analysis.analyse_parcels(self.ctx)
        return {r.pin: r for r in self.ctx.results}


@pytest.fixture
def site(kb):
    return lambda **kw: Site(kb, **kw)
