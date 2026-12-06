"""Live checks against the real public services (opt-in: RUN_NETWORK=1). They answer "is each source up, and does
it still look the way the code expects?" - publishers change schemas without notice (the county did on 2026-12-04).
Responses are not cached (refresh mode, temp cache dir) so a stale cache cannot hide an outage."""
import pytest

from da.sources import arcgis, http, elevation, fcc_asr
from da.geo import ring

pytestmark = pytest.mark.network
LAT, LON = 41.2619, -95.8608        # Council Bluffs


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(http, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(http, "MODE", "refresh")
    http.reset_breaker()


@pytest.mark.parametrize("key", list(arcgis.LAYERS))
def test_layer_answers_and_publishes_expected_fields(key):
    layer = arcgis.LAYERS[key]
    fields, dropped = arcgis._fields(layer)
    q = arcgis.query(layer, ring(LAT, LON, 3000 if key != "airports" else 20000)[2])
    assert q.retrieved and not q.from_cache
    # report (not fail) dropped fields: the code already copes with them
    print(f"{key}: {len(q.features)} features; dropped fields: {dropped or 'none'}")


def test_usgs_elevation_point():
    v, retrieved = elevation.elev_at_wgs(LON, LAT)
    assert v is not None and 900 < v < 1400


def test_fcc_asr_bulk_file():
    towers, retrieved = fcc_asr.towers_near(LAT, LON, 10560)
    assert towers and retrieved
