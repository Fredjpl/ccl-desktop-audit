# Architecture & trade-offs (MVP)

## a. Data sources and why
Authoritative-first: every layer comes from the body that owns the fact. Parcels, owners, city limits, county
zoning and 2024 building footprints come from **Pottawattamie County's public ArcGIS server**; Council Bluffs
zoning from the **city's GIS**; floodplain from **FEMA NFHL**; wetlands from **USFWS NWI**; ground elevation
from **USGS 3DEP (EPQS)**; towers from the **FCC ASR weekly bulk file** (complete, versioned, no rate limits,
unlike the ASR search page); airports from **FAA ADDS** (the county's airport layer returned HTTP 500).
Ordinances are the county PDF that the county's own zoning layer links to (every quote also re-found in the newer
copy the 2026 DA cites), CBMC 15.31, the City of Oakland ordinance, and Iowa Code 8C. All free;
no keys. Parcel records also carry zoning fields, which are used as a cross-check on the spatial zoning join.

## b. What is code, what is model/agent, what is human
| Step | How | Verified by | What can fail / how it shows |
|---|---|---|---|
| Input load + validation | code | bad rows rejected with the reason; blanks filled only from a named client document | fill shown in header + evidence |
| Spatial queries + caching | code | feature counts + retrieval date in evidence log | source down -> dated cache or an Unresolved "data source" row |
| Jurisdiction / district per parcel | code (max-overlap join) | spatial layer vs parcel attribute | disagreement printed in the parcel table |
| Rule application, setbacks, separation, fit | code (shapely, UTM 15N) | hand-checked on 35820 against the human DA | assumptions table; edge cases -> Unresolved, not Pursue |
| Tower height per candidate | code (the client's SCIP formula) | reproduces 13 of 14 SCIP candidates | lower ground fails the test -> Unresolved (a question for RF) |
| Primary pursuit ranking | code (weighted factors, shown with their values) | 43986 SCIP candidates vs generated rank | orders outreach only; never changes a disposition |
| Zoning knowledge base (kb/*.yaml) | **written by a human with an AI coding agent** | `kb-check` re-finds every quote in the source (54/54) | quote not found -> marked "NO" in the evidence table |
| Council Bluffs ordinance capture | **human** (copy from rendered page) | same anchor check | capture is dated; re-capture when stale |
| Narrative text | code templates | - | no model at run time, so no invented facts |
| Final review, outreach, ring drive | human | - | Unresolved table is the hand-off list |

No LLM runs inside the pipeline. That is deliberate: rules for the few jurisdictions involved are stable and checkable,
and a deterministic run is reproducible in the demo. Models were used where they help most and are checked:
drafting the KB from the ordinance text, with every quote machine-verified against the source.

## c. Where public sources hit a wall, and the fallback
* **Council Bluffs code host** rejects scripted requests. Not bypassed: a person captured the chapter, stored with
  URL and date and checked by the anchor check; chapters not captured (15.30, 15.02) are Unresolved in every CB DA.
* **Oakland has no public zoning map**: rules are in the KB; each parcel is Unresolved with both paths (M-1 by right
  = Level 2; elsewhere a special use / text amendment = Level 4) and "request the map from the Clerk".
* **Schemas change without notice** (the county dropped three parcel fields on 2026-12-04): queries ask only for
  published fields and name the dropped ones. County airport layer down -> FAA ADDS; CartoDB tiles -> Esri.
* **Unknown municipality** in a ring -> its parcels are Unresolved, "obtain ordinance". Network loss ->
  `--mode offline` serves the dated cache.

## d. Zoning interpretation
Rules are stored per district as structured fields (`by_right_max_ft`, conditional section, yard setbacks) plus
the verbatim passage they come from. The engine maps tower height to a path: by-right -> **Level 2**; conditional
use / Board of Adjustment -> **Level 4**; not a listed use or over the city's 200 ft cap -> **prohibition**
(Do not pursue). The DA separates the quoted requirement (Relevant requirements table), the conclusion
(Application to the proposal, each line tagged CONSTRAINT or PROHIBITION) and the open questions (Unresolved).
Ambiguities are resolved conservatively and stated: the county's "designed fall distance" setback is tested
both at full tower height and at the district yard setback, and parcels that only work in the second case
carry the condition "needs an engineered fall-zone letter".

## d2. Failure handling and traceability
Failed, stale or conflicting sources never turn into a finding: each conclusion is capped at the data that arrived;
the report carries a status (COMPLETE / PROVISIONAL / INCOMPLETE), a source table and the facts a person must
supply. A source that answers but leaves something out is checked against an independent record: assessor dwelling
values vs building footprints, Census places vs city limits; a gap marks the source "suspect" and the parcel
Unresolved, never Pursue. Details: [docs/METHODS.md](docs/METHODS.md), [docs/FAULT_TOLERANCE.md](docs/FAULT_TOLERANCE.md), [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

## e. Left unfinished / next
* Road frontage is assumed (a situs address stands in); next, a frontage test against a county road layer.
* Other Pottawattamie cities (Carter Lake, Crescent ...) need KB files, or a client rules workbook (no code).
* CBMC 15.30 airport zoning and runway-end geometry (screening uses airport reference points).
* County dwellings vs accessory buildings are not told apart (all treated as structures: conservative).
* Contacts are placeholders flagged "unverified". Calibration baselines are a reference, not ground truth.
* Optional LLM draft of the summary paragraph, allowed to cite evidence ids only; a reviewer override with a note.

## f. The local app
A browser page on the user's own computer (`127.0.0.1`, standard library only) for people who do not code: open a
tranche sheet, generate, see what data is missing and where to get it, upload or answer, generate again. It is a
layer over the CLI (same `client_data/` folders, same workbook, same `da.cli generate`), so all three routes give
the same report. The MVP takes client data as correct and cites it as the client's. Next: verify uploads against
public sources, an agent that finds missing data (marked "confirm" until a person approves it), a shared
deployment. Decisions and trade-offs: [docs/APP.md](docs/APP.md).
