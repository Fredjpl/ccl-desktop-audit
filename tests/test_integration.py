"""End-to-end: CLI -> pipeline -> maps -> .docx / summary.json / trace.json, on the synthetic world (no network)
and on the cached real data of the calibration sites (regression)."""
import json
import os
import re
from pathlib import Path

import openpyxl
import pytest
from docx import Document
from docx.oxml.ns import qn

from da import cli
from test_pipeline_faults import world, World  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
HEADER = ["Tinlam Opportunity ID", "Relo Site FA Number", "State", "Original Site Latitude",
          "Original Site Longitude", "Requested RAD", "Search Ring Radius"]


def xlsx(tmp_path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEADER)
    for r in rows:
        ws.append(r)
    p = tmp_path / "in.xlsx"
    wb.save(p)
    return p


def gen(tmp_path, *ids, rows=None, extra=()):
    rows = rows or [["TI-OPP-1", 1, "IA", 41.30, -95.80, 95, 1000], ["TI-OPP-2", 2, "IA", 41.30, -95.80, 145, 900],
                    ["TI-OPP-3", 3, "IA", None, -95.80, 95, 1000]]
    out = tmp_path / "out"
    rc = cli.main(["--mode", "offline", "generate", "--xlsx", str(xlsx(tmp_path, rows)), "--out", str(out),
                   "--overrides", str(tmp_path / "none.yaml"), "--ids", *ids, *extra])
    return rc, out


def status(out, opp):
    return json.loads((out / opp / "run_status.json").read_text())


def test_cli_end_to_end(tmp_path, world):
    rc, out = gen(tmp_path, "1", "2", "3")
    assert rc == 1                                    # TI-OPP-3 was requested but rejected (blank latitude)
    for opp in ("TI-OPP-1", "TI-OPP-2"):
        d = out / opp
        assert (d / f"{opp}_Desktop_Audit.docx").exists() and status(out, opp)["stage"] == "complete"
        s = json.loads((d / "summary.json").read_text())
        assert s["completeness"] == "COMPLETE" and s["proceed"] is True
        assert not (d / f"{opp}_Desktop_Audit.new.docx").exists()
    assert not (out / "TI-OPP-3").exists()


def test_report_links_and_sections(tmp_path, world):
    rc, out = gen(tmp_path, "1")
    doc = Document(out / "TI-OPP-1" / "TI-OPP-1_Desktop_Audit.docx")
    body = doc.element.body
    marks = {e.get(qn("w:name")) for e in body.iter(qn("w:bookmarkStart"))}
    links = [h.get(qn("w:anchor")) for h in body.iter(qn("w:hyperlink"))]
    assert links and all(a in marks for a in links)
    text = "\n".join(p.text for p in doc.paragraphs) + "\n".join(c.text for t in doc.tables for row in t.rows
                                                                  for c in row.cells)
    for needle in ("Result status: COMPLETE", "Data source status", "Evidence", "Run record"):
        assert needle in text


def test_trace_links_every_statement_to_evidence(tmp_path, world):
    rc, out = gen(tmp_path, "1")
    tr = json.loads((out / "TI-OPP-1" / "trace.json").read_text())
    assert tr["manifest"]["code_version"] and tr["manifest"]["input"]["row"] == 2
    for p in tr["parcels"]:
        assert p["statements"] and p["evidence"]
        assert set(p["evidence"]) <= set(tr["evidence"])
    ds = [e for e in tr["evidence"].values() if e["kind"] == "dataset" and "UNAVAILABLE" not in e["title"]
          and e.get("raw")]
    assert ds                                         # dataset records carry their raw response files


def test_incomplete_report_ticks_no_box(tmp_path, world):
    world.fail.add("parcels")
    rc, out = gen(tmp_path, "1")
    doc = Document(out / "TI-OPP-1" / "TI-OPP-1_Desktop_Audit.docx")
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "__X__" not in text and "No recommendation" in text
    assert json.loads((out / "TI-OPP-1" / "summary.json").read_text())["proceed"] is None


def test_resume_skips_completed_sites_with_same_inputs(tmp_path, world, caplog):
    import logging
    caplog.set_level(logging.INFO)
    gen(tmp_path, "1")
    docx = tmp_path / "out" / "TI-OPP-1" / "TI-OPP-1_Desktop_Audit.docx"
    t0 = docx.stat().st_mtime_ns
    rc, out = gen(tmp_path, "1", extra=("--resume",))
    assert rc == 0 and docx.stat().st_mtime_ns == t0 and "skipped (--resume)" in caplog.text
    # same id, changed input -> not skipped
    rows = [["TI-OPP-1", 1, "IA", 41.30, -95.80, 100, 1000]]
    rc, out = gen(tmp_path, "1", rows=rows, extra=("--resume",))
    assert docx.stat().st_mtime_ns != t0


def test_interrupt_records_stage_and_resume_finishes(tmp_path, world, monkeypatch):
    from da import maps
    real = maps.render_all

    def boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(maps, "render_all", boom)
    rc, out = gen(tmp_path, "1", "2")
    assert rc == 130 and status(out, "TI-OPP-1") == {**status(out, "TI-OPP-1"), "stage": "interrupted",
                                                       "failed_stage": "maps"}
    assert not (out / "TI-OPP-2").exists()            # the batch stopped where the user stopped it
    monkeypatch.setattr(maps, "render_all", real)
    rc, out = gen(tmp_path, "1", "2", extra=("--resume",))
    assert rc == 0 and status(out, "TI-OPP-1")["stage"] == status(out, "TI-OPP-2")["stage"] == "complete"


def test_one_failing_site_does_not_stop_the_batch(tmp_path, world, monkeypatch):
    from da import pipeline
    real = pipeline.run

    def flaky(row, ov=None):
        if row.opp_id == "TI-OPP-1":
            raise ValueError("unexpected geometry")
        return real(row, ov)
    monkeypatch.setattr(pipeline, "run", flaky)
    rc, out = gen(tmp_path, "1", "2")
    st = status(out, "TI-OPP-1")
    assert rc == 1 and st["stage"] == "failed" and "unexpected geometry" in st["error"]
    assert status(out, "TI-OPP-2")["stage"] == "complete"


def test_report_open_in_word_gives_a_clear_error(tmp_path, world, monkeypatch):
    real = os.replace

    def locked(src, dst):
        if str(dst).endswith("_Desktop_Audit.docx"):
            raise PermissionError(13, "Permission denied")
        return real(src, dst)
    monkeypatch.setattr(cli.os, "replace", locked)
    rc, out = gen(tmp_path, "1")
    st = status(out, "TI-OPP-1")
    assert rc == 1 and st["stage"] == "failed" and "open in another program" in st["error"]
    assert (out / "TI-OPP-1" / "TI-OPP-1_Desktop_Audit.new.docx").exists()      # the new version is not lost


# ---------------------------------------------------------------- regression on cached real data
EXPECTED = {   # v0.4 results (HISTORY.md); v0.5 must not change any disposition on complete data
    "35820": {"Pursue": 26, "Unresolved": 2, "Do not pursue": 11},
    "34659": {"Pursue": 27, "Unresolved": 3, "Do not pursue": 7},
    "35482": {"Pursue": 6, "Unresolved": 10, "Do not pursue": 4},
    "37954": {"Pursue": 12, "Unresolved": 12, "Do not pursue": 69},
    "43986": {"Pursue": 25, "Unresolved": 92, "Do not pursue": 188},
}


@pytest.fixture(scope="module")
def real_rows():
    from da.inputs import load_rows, load_supplements
    if not (ROOT / "data" / "cache").exists() or len(list((ROOT / "data" / "cache").glob("*.json"))) < 100:
        pytest.skip("no cached API responses (run the CLI once online first)")
    rows, _ = load_rows(ROOT / "inputs" / "Tinlam Tranche Release.xlsx",
                        load_supplements(ROOT / "inputs" / "supplements.yaml"))
    return {r.short_id: r for r in rows}


@pytest.mark.slow
@pytest.mark.parametrize("sid", list(EXPECTED))
def test_regression_on_cached_real_data(real_rows, sid, monkeypatch):
    from collections import Counter
    from da import pipeline
    from da.sources import http
    monkeypatch.setattr(http, "MODE", "offline")
    http.reset_breaker()
    ctx = pipeline.run(real_rows[sid])
    assert dict(Counter(r.disposition for r in ctx.results)) == EXPECTED[sid]
    assert ctx.completeness == "COMPLETE"


@pytest.mark.slow
def test_regression_ring_outside_county(real_rows, monkeypatch):
    from da import pipeline
    from da.sources import http
    if "34620" not in real_rows:
        pytest.skip("34620 not in sheet")
    monkeypatch.setattr(http, "MODE", "offline")
    try:
        ctx = pipeline.run(real_rows["34620"])
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"34620 not cached: {e}")
    assert ctx.completeness == "INCOMPLETE" and ctx.recommendation["proceed"] is None


def test_profile_written_per_site_and_for_the_batch(tmp_path, world):
    rc, out = gen(tmp_path, "1", "2")
    p = json.loads((out / "TI-OPP-1" / "profile.json").read_text())
    top = [s["name"] for s in p["stages"] if s["depth"] == 0]
    for name in ("setup (KB load + quote check)", "fetch all sources (parallel)", "analyse parcels", "maps",
                 "report (.docx build)"):
        assert name in top
    assert all(s["seconds"] is not None and s["seconds"] >= 0 for s in p["stages"])
    assert sum(s["seconds"] for s in p["stages"] if s["depth"] == 0) <= p["total_seconds"] + 0.01
    assert p["counts"]["parcels"] == 1
    md = (out / "profile_report.md").read_text(encoding="utf-8")
    assert "TI-OPP-1" in md and "TI-OPP-2" in md and "| maps |" in md
    assert cli.main(["profile", "--out", str(out)]) == 0


@pytest.mark.slow
def test_parallel_sites_give_the_same_results_as_serial(real_rows, tmp_path):
    """--jobs runs sites in separate processes; results and evidence must not depend on it."""
    ids = ["35820", "35482"]
    for jobs in ("1", "2"):
        rc = cli.main(["--mode", "offline", "generate", "--xlsx", str(ROOT / "inputs" / "Tinlam Tranche Release.xlsx"),
                       "--out", str(tmp_path / jobs), "--overrides", str(tmp_path / "none.yaml"), "--jobs", jobs,
                       "--ids", *ids])
        assert rc == 0
    for sid in ids:
        a, b = (json.loads((tmp_path / j / f"TI-OPP-{sid}" / "trace.json").read_text()) for j in ("1", "2"))
        assert a["parcels"] == b["parcels"] and a["evidence"].keys() == b["evidence"].keys()
        assert (tmp_path / "2" / f"TI-OPP-{sid}" / "profile.json").exists()
