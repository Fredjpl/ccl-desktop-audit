"""Input loading and validation: a bad row is rejected with its reason, never guessed."""
import openpyxl
import pytest

from da.inputs import load_rows, load_supplements, load_overrides, find_rows, InputError

HEADER = ["Tinlam Opportunity ID", "Relo Site FA Number", "State", "Original Site Latitude",
          "Original Site Longitude", "Requested RAD", "Search Ring Radius"]


def sheet(tmp_path, rows, header=HEADER):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    p = tmp_path / "t.xlsx"
    wb.save(p)
    return p


def test_valid_row(tmp_path):
    rows, errs = load_rows(sheet(tmp_path, [["TI-OPP-1", 123.0, "IA", 41.3, -95.8, 150, 1000]]))
    assert not errs and rows[0].fa_number == "123" and rows[0].radius_ft == 1000


def test_header_matching_ignores_case_and_spacing(tmp_path):
    h = [x.upper().replace(" ", "  ") for x in HEADER]
    rows, errs = load_rows(sheet(tmp_path, [["TI-OPP-1", 1, "IA", 41.3, -95.8, 150, 1000]], header=h))
    assert len(rows) == 1


def test_missing_required_column_is_an_error(tmp_path):
    with pytest.raises(InputError, match="radius_ft"):
        load_rows(sheet(tmp_path, [["TI-OPP-1", 1, "IA", 41.3, -95.8, 150]], header=HEADER[:-1]))


@pytest.mark.parametrize("row,msg", [
    (["TI-OPP-1", 1, "IA", None, -95.8, 150, 1000], "lat is missing"),
    (["TI-OPP-1", 1, "IA", "abc", -95.8, 150, 1000], "lat is missing or not numeric"),
    (["TI-OPP-1", 1, "IA", 41.3, -95.8, -5, 1000], "must be positive"),
    (["TI-OPP-1", 1, "IA", 95.8, 41.3, 150, 1000], "out of range"),
    (["TI-OPP-1", 1, "IA", -95.8, 41.3, 150, 1000], "swapped"),
    (["TI-OPP-1", 1, "IA", 41.3, 95.8, 150, 1000], "positive"),
    (["TI-OPP-1", 1, "IA", 48.8, 2.3, 150, 1000], "outside the United States"),
    (["TI-OPP-1", 1, "IA", 41.3, -95.8, 150, 3.0], "plausible range"),      # radius typed in miles?
    (["TI-OPP-1", 1, "IA", 41.3, -95.8, 15000, 1000], "unit error"),       # RAD in inches?
    ([None, 1, "IA", 41.3, -95.8, 150, 1000], "opportunity id is blank"),
])
def test_bad_rows_are_rejected_with_reason(tmp_path, row, msg):
    rows, errs = load_rows(sheet(tmp_path, [row]))
    assert not rows and len(errs) == 1 and msg in errs[0]


def test_duplicate_id_rejected(tmp_path):
    rows, errs = load_rows(sheet(tmp_path, [["TI-OPP-1", 1, "IA", 41.3, -95.8, 150, 1000],
                                            ["TI-OPP-1", 2, "IA", 41.4, -95.8, 150, 1000]]))
    assert len(rows) == 1 and "duplicate" in errs[0]


def test_blank_rows_are_skipped(tmp_path):
    rows, errs = load_rows(sheet(tmp_path, [[None] * 7, ["TI-OPP-1", 1, "IA", 41.3, -95.8, 150, 1000]]))
    assert len(rows) == 1 and not errs


def test_supplement_fills_only_blank_cells(tmp_path):
    sup = {"TI-OPP-1": {"radius_ft": {"value": 3281, "source": "client DA"}},
           "TI-OPP-2": {"radius_ft": {"value": 999, "source": "client DA"}}}
    rows, errs = load_rows(sheet(tmp_path, [["TI-OPP-1", 1, "IA", 41.3, -95.8, 215, None],
                                            ["TI-OPP-2", 1, "IA", 41.3, -95.8, 215, 1000]]), sup)
    r1, r2 = rows
    assert r1.radius_ft == 3281 and r1.filled["radius_ft"]["source"] == "client DA"
    assert r2.radius_ft == 1000 and "radius_ft" not in r2.filled          # the sheet wins ...
    assert any("ignored - sheet has 1000" in e for e in errs)              # ... and the conflict is reported


def test_ground_supplement_and_bad_ground(tmp_path):
    h = HEADER + ["Existing Ground Elevation (AMSL)"]
    rows, errs = load_rows(sheet(tmp_path, [["TI-OPP-1", 1, "IA", 41.3, -95.8, 215, 1000, 1268],
                                            ["TI-OPP-2", 1, "IA", 41.3, -95.8, 215, 1000, "n/a"]], header=h))
    assert rows[0].ground_ft == 1268 and "not numeric" in errs[0]


def test_supplements_file_keys_are_case_insensitive(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("ti-opp-9:\n  lat: {value: 41.0, source: x}\n", encoding="utf-8")
    assert "TI-OPP-9" in load_supplements(p)
    assert load_supplements(tmp_path / "missing.yaml") == {}


def test_overrides_need_a_source(tmp_path):
    p = tmp_path / "o.yaml"
    p.write_text('TI-OPP-1:\n  parcels:\n    "123": {district: M-1}\n', encoding="utf-8")
    with pytest.raises(InputError, match="source"):
        load_overrides(p)
    p.write_text('TI-OPP-1:\n  parcels:\n    "123": {district: M-1, source: "clerk map"}\n', encoding="utf-8")
    assert load_overrides(p)["TI-OPP-1"]["parcels"]["123"]["district"] == "M-1"


def test_find_rows_accepts_short_and_full_ids(tmp_path):
    rows, _ = load_rows(sheet(tmp_path, [["TI-OPP-35820", 1, "IA", 41.3, -95.8, 150, 1000]]))
    hit, missing = find_rows(rows, ["35820", "TI-OPP-35820", "99999"])
    assert len(hit) == 2 and missing == ["99999"]


def test_a_sheet_that_is_not_identical_still_loads(tmp_path):
    """The evaluation inputs are 'same format as (but not identical to)' the tranche sheet: a title row above the
    header, the data on the second sheet, other header spellings, units in the header, numbers typed as text."""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Notes"
    wb.active["A1"] = "read me"
    ws = wb.create_sheet("Evaluation")
    ws.append(["Evaluation rings - Dec 2026"])
    ws.append(["Opportunity ID", "Latitude", "Longitude", "Requested RAD (ft)", "Search Ring Radius (ft)", "Extra"])
    ws.append(["TI-OPP-90001", "41.2619", "-95.8608", "120 ft", "1,000", "x"])
    ws.append(["EVAL-2", 41.35, -95.70, 150, 2500, None])
    p = tmp_path / "eval.xlsx"
    wb.save(p)
    rows, errs = load_rows(p)
    assert not errs and [r.opp_id for r in rows] == ["TI-OPP-90001", "EVAL-2"]
    assert rows[0].radius_ft == 1000 and rows[0].rad_ft == 120 and rows[0].lat == 41.2619
    assert rows[0].sheet == "Evaluation" and rows[0].row_number == 3


def test_the_sheet_is_not_left_open(tmp_path):
    """Read-only openpyxl keeps the file open until closed; on Windows that blocked replacing or deleting it."""
    p = sheet(tmp_path, [["TI-OPP-1", 1, "IA", 41.3, -95.8, 150, 1000]])
    load_rows(p)
    p.rename(tmp_path / "moved.xlsx")          # fails on Windows while a handle is open
