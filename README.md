# Desktop Audit generator (MVP)

Takes rows from a Tinlam tranche spreadsheet and writes a Desktop Audit (`.docx`) per search ring, with maps,
a zoning analysis, a disposition for every parcel that intersects the ring, and an evidence appendix that ties
every material claim to an input field, a dataset record, or a verified ordinance passage.

Coverage: City of Council Bluffs, City of Oakland and unincorporated Pottawattamie County, Iowa (plus Iowa Code 8C).
Rings that touch another municipality still run; parcels there come out **Unresolved** with the missing ordinance
named. The report layout follows the client's most recent DA template (TI-OPP-43986, May 2026).

## Setup

Python 3.11+. No API keys, accounts or paid services.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Commands

```powershell
# generate the calibration sites
.venv\Scripts\python -m da.cli generate --xlsx "inputs/Tinlam Tranche Release.xlsx" --ids 35820 34659 35482 37954 43986

# generate every valid row of a new sheet
.venv\Scripts\python -m da.cli generate --xlsx path\to\new.xlsx --all

# check a sheet without generating (reports rows it rejects, e.g. a missing latitude)
.venv\Scripts\python -m da.cli validate --xlsx path\to\new.xlsx

# re-verify every ordinance quote in kb/ against the source documents
.venv\Scripts\python -m da.cli kb-check

# compare generated audits with the human baselines -> calibration/comparison.md
.venv\Scripts\python -m calibration.compare
```

`--supplements inputs/supplements.yaml` (default) fills cells that are **blank** in the sheet from a named client
document (e.g. 43986's ring radius from its DA/SCIP); it never overrides a value in the sheet, and every fill is
shown in the report header and the evidence appendix. `validate` prints each fill.

`--mode auto|refresh|offline` (before the sub-command) controls the cache: `auto` reuses cached API responses,
`refresh` re-queries everything, `offline` never touches the network (for a demo with bad Wi-Fi).

Output: `output/<TI-OPP-id>/<id>_Desktop_Audit.docx`, `maps/*.png`, and `summary.json`.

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
da/pipeline.py     orchestration, evidence log, site-level conclusions
da/maps.py         map rendering
da/report.py       .docx writer
kb/                zoning knowledge base (one YAML per jurisdiction)
calibration/       human baselines + comparison script
```

## Adding a jurisdiction

1. Save the ordinance (PDF or captured text) in `data/ordinances/`.
2. Write `kb/<name>.yaml` with the district rules; every rule needs an `anchor` copied verbatim from the source.
3. Run `kb-check` - any anchor not found in the source is reported and flagged as unverified in reports.
4. Set `municipal_name` to the city's name in the county municipal-boundary layer; `load_all()` picks up every
   `kb/*.yaml`, and parcels in that city use it. A city without a district GIS layer (like Oakland) is handled by
   `analysis._city_without_layer`: rules are applied, the district stays Unresolved with the next step named.
