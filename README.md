# Desktop Audit generator (MVP)

Takes rows from a Tinlam tranche spreadsheet and writes a Desktop Audit (`.docx`) per search ring, with maps,
a zoning analysis, a disposition for every parcel that intersects the ring, and an evidence appendix that ties
every material claim to an input field, a dataset record, or a verified ordinance passage.

Coverage: City of Council Bluffs, City of Oakland and unincorporated Pottawattamie County, Iowa (plus Iowa Code 8C).
Rings that touch another municipality, or lie outside the county, still run; parcels there come out **Unresolved**
with the missing ordinance or data named, until the client supplies it (a rules workbook filled from the ordinance,
parcel / zoning / building files; [docs/CLIENT_DATA.md](docs/CLIENT_DATA.md)). The report layout follows the client's most recent DA template (TI-OPP-43986, May 2026).

Each audit also gives:
- **Primary pursuit candidates**: Pursue landlords ranked by proximity, zoning path, ground elevation, room,
  likely access and number of conditions. The ranking orders outreach only.
- **A tower height per candidate**, computed with the client's SCIP formula. Target AMSL = existing ground + RAD.
  At each candidate, RAD = target - candidate ground, rounded up to 5 ft, and the tower is RAD + 5 ft.
  Each candidate is tested at its own height.
- **Tower counts within 2 mi and 0.5 mi**, split into constructed / granted / pending.

**A local app for people who do not code.** Double-click `Start Desktop Audit app.bat`: the browser opens on a
list of the sheet's sites. Per site the page generates the report, shows which data the tool already has (nothing to
upload) and which is missing, with what type of data, where to get it, and a drop zone or question for each item.
Each upload is checked before it is stored (readable, polygons, covers this ring ...); a file the generator could
not use is refused with the reason. Client data wins over public data and tool defaults, and the report lists every
item it used. **Open a new sheet…** (top of the page) loads another tranche sheet, e.g. the evaluation rings; it is
checked first and rows it cannot read are listed with the reason. The app runs on this computer only. Guide: [docs/CLIENT_DATA.md](docs/CLIENT_DATA.md).
Without the app the same works through `client_data/` folders, the generated Excel workbook and
`Generate report.bat`.

Changes per version, and the reason for each, are in [HISTORY.md](HISTORY.md).

Further documents:
- [docs/CLIENT_DATA.md](docs/CLIENT_DATA.md): for users: how to add parcels, zoning, rules and field-visit answers, and re-run.
- [docs/FLOW.md](docs/FLOW.md): processing flow charts, the function behind each step, and the path each kind of input takes.
- [docs/METHODS.md](docs/METHODS.md): how each check works - the coordinate system and distance measure, how ordinance quotes are verified, every rule, threshold and formula, and the known limits.
- [docs/FAULT_TOLERANCE.md](docs/FAULT_TOLERANCE.md): what can fail, how the audit degrades (COMPLETE / PROVISIONAL / INCOMPLETE), the rules for conflicting data, what a person must supply, and how every conclusion traces back to raw data.
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md): what is tested, how, bugs found and fixed.
- [docs/APP.md](docs/APP.md): the local app's design decisions, trade-offs and next steps.
- [docs/PERFORMANCE.md](docs/PERFORMANCE.md): time per stage, before / after, what runs in parallel and why.

## Setup

Python 3.11+. No API keys, accounts or paid services.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Commands

```powershell
# generate the calibration sites into calibration/<id>/ (next to the human DA), then rebuild the comparison
.venv\Scripts\python -m da.cli generate --xlsx "inputs/Tinlam Tranche Release.xlsx" --ids 35820 34659 35482 37954 43986 --out calibration
.venv\Scripts\python -m calibration.compare

# generate every valid row of a new sheet
.venv\Scripts\python -m da.cli generate --xlsx path\to\new.xlsx --all

# check a sheet without generating (reports rows it rejects, e.g. a missing latitude)
.venv\Scripts\python -m da.cli validate --xlsx path\to\new.xlsx

# the local app (http://127.0.0.1:8765/); same as double-clicking "Start Desktop Audit app.bat"
.venv\Scripts\python -m da.app

# re-verify every ordinance quote in kb/ against the source documents
.venv\Scripts\python -m da.cli kb-check
```

`--supplements inputs/supplements.yaml` (default) fills cells that are **blank** in the sheet from a named client
document (e.g. 43986's ring radius from its DA/SCIP); it never overrides a value in the sheet, and every fill is
shown in the report header and the evidence appendix. `validate` prints each fill. A supplement or sheet column
`Existing Ground Elevation (AMSL)` sets the existing-site ground used for the target antenna AMSL. When neither
is given, the USGS elevation at ring centre is used.

`--mode auto|refresh|offline` (before the sub-command) controls the cache: `auto` reuses cached API responses,
`refresh` re-queries everything, `offline` never touches the network (for a demo with bad Wi-Fi).

`--jobs N` runs N sites at the same time in separate processes; the gain is largest on first (cold) runs, which
mostly wait on the network.

`--resume` skips sites whose last run completed with the same inputs (after a crash, Ctrl+C or a locked file).
`--overrides inputs/overrides.yaml` (default) holds facts a reviewer obtained after a first run, such as an Oakland
parcel's district from the City Clerk. Each entry must name its source, and it is cited in the report.

Output in `output/<TI-OPP-id>/` (the five calibration sites: `calibration/<TI-OPP-id>/`, each with the client's
human DA beside it as `HUMAN DA - <original name>.docx`; those copies are not in git):
- `<id>_Desktop_Audit.docx`
- `maps/*.png`
- `summary.json`: counts, result status, source status
- `trace.json`: each parcel's statements and evidence ids, each evidence item's raw cached response, and the run
  manifest (code version, cache mode, input row, overrides)
- `run_status.json`: last stage reached, error, input hash
- `profile.json`: seconds per stage and per-host HTTP counts (cache / network / retries); every `generate` also
  writes `output/profile_report.md` for the sites it ran, with each stage checked against its expected budget.
  `python -m da.cli profile` rebuilds that report from every site's last `profile.json`. See
  [docs/PERFORMANCE.md](docs/PERFORMANCE.md).

## Tests

```powershell
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest                    # offline: unit, fault-injection, end-to-end, real-data regression
.venv\Scripts\python -m pytest -m "not slow"      # without the real-data regression
$env:RUN_NETWORK=1; .venv\Scripts\python -m pytest tests/test_live.py -s   # live checks of every public source
```

## Data sources (all free, public)

| Need | Source |
|---|---|
| Parcels, owners, acreage, property class | Pottawattamie County GIS `PublicData_Parcels` |
| County zoning districts | Pottawattamie County GIS `Zoning_Pottawattamie` |
| Council Bluffs zoning districts | City of Council Bluffs GIS `cbZoningDistricts_Public` |
| City limits | Pottawattamie County GIS `PublicData_Municipal_Boundaries` |
| Buildings (dwelling / structure separation) | Pottawattamie County GIS `Building_Footprints_2024` |
| Floodplain | FEMA NFHL layer 28 |
| Wetlands | USFWS National Wetlands Inventory |
| Elevation | USGS 3DEP Elevation Point Query Service |
| Existing towers | FCC ASR weekly bulk file `r_tower.zip` |
| Airports | FAA ADDS US_Airport |
| County zoning ordinance | `pottcounty-ia.gov/files/county_code/_53666.pdf` (also verified against `_86947.pdf`, the copy the 2026 DA cites) |
| Oakland zoning ordinance | `cityofoaklandiowa.com/.../ordinances/135310758.pdf` (no public zoning map layer exists) |
| Council Bluffs CBMC 15.31 | municipalcodeonline.com (captured manually - the host blocks scripted requests) |
| Iowa Code 8C | legis.iowa.gov |
| Basemap tiles | Esri World Imagery / Street / Topo / Gray |

## Layout

```
da/cli.py          command line
da/inputs.py       spreadsheet loading + validation
da/sources/        cached HTTP, ArcGIS queries, FCC ASR parser, USGS elevation
da/zoning_kb.py    loads kb/*.yaml and verifies each quoted anchor against the source text
da/analysis.py     jurisdiction/district per parcel, rule application, buildable-area geometry, dispositions
da/pipeline.py     orchestration, evidence log, per-candidate tower height, site-level conclusions
da/ranking.py      primary pursuit ranking of Pursue landlords
da/maps.py         map rendering
da/report.py       .docx writer
da/client_data.py  client intake: client_data/ folders, fill-in workbook, zoning-rules workbooks, "what to supply next"
da/sources/geofiles.py  reads client GeoJSON / Shapefile / KML / KMZ (no GIS library)
da/app.py          local app: HTTP server (standard library), site data, generate jobs
da/app_static/     the app's page (one HTML file, no build step)
da/intake.py       checks an uploaded file before it is stored in client_data/
da/profile.py      per-stage timing (profile.json, profile_report.md)
da/trace.py        trace.json (statement -> evidence -> raw response) and run manifest
tests/             pytest suite (see docs/TEST_REPORT.md)
docs/              methods, flow, fault tolerance, client data, app, performance, test report
kb/                zoning knowledge base (one YAML per jurisdiction)
client_data/       files and answers supplied by the client (not in git; see docs/CLIENT_DATA.md)
Start Desktop Audit app.bat  double-click: opens the local app in the browser
Generate report.bat  double-click: generate from a console window (no browser)
calibration/       per site: the generated audit next to the human DA; baselines, comparison, SCIP formula check
```

## Adding a jurisdiction

Without code: in the app, the missing jurisdiction's task offers the rules template; fill it and upload it with the
ordinance (or put both in `client_data/_shared/`; docs/CLIENT_DATA.md section 5). Built in (for a jurisdiction used often):

1. Save the ordinance (PDF or captured text) in `data/ordinances/`.
2. Write `kb/<name>.yaml` with the district rules; every rule needs an `anchor` copied verbatim from the source.
3. Run `kb-check` - any anchor not found in the source is reported and flagged as unverified in reports.
4. Set `municipal_name` to the city's name in the county municipal-boundary layer; `load_all()` picks up every
   `kb/*.yaml`, and parcels in that city use it. A city without a district GIS layer (like Oakland) is handled by
   `analysis._city_without_layer`: rules are applied, the district stays Unresolved with the next step named.
