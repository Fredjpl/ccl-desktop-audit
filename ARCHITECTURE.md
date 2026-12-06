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
| Input load + validation | code | rejects bad rows; a blank cell may be filled only from `inputs/supplements.yaml`, which names the client document | fill shown in header + evidence; sheet value always wins |
| Spatial queries + caching | code | feature counts + retrieval date in evidence log | source down -> cached copy (dated) or a "Data source problem" Unresolved row in the DA |
| Jurisdiction / district per parcel | code (max-overlap join) | spatial layer vs parcel attribute | disagreement printed in the parcel table |
| Rule application, setbacks, separation, fit | code (shapely, UTM 15N) | hand-checked on 35820 against the human DA | assumptions table; edge cases -> Unresolved, not Pursue |
| Tower height per candidate | code (the client's SCIP formula) | the formula reproduces 13 of 14 SCIP candidates (`calibration/scip_formula_check.md`) | ground unavailable -> base height kept, with a note; fails only because the ground is lower -> Unresolved (a question for RF) |
| Primary pursuit ranking | code (weighted factors, shown with their values) | 43986: every candidate in the client's SCIP is checked against the generated rank | the ranking orders outreach only; it never changes a disposition |
| Zoning knowledge base (kb/*.yaml) | **written by a human with an AI coding agent** | `kb-check` re-finds every quoted anchor in the source text (43/43 pass) | anchor not found -> quote marked "NO" in the evidence table + CLI warning |
| Council Bluffs ordinance capture | **human** (copy from rendered page) | same anchor check against the saved text | stale capture -> re-capture; date stamped in the file |
| Narrative text | code templates | - | no model at run time, so no invented facts |
| Final review, outreach, ring drive | human | - | Unresolved table is the hand-off list |

No LLM runs inside the pipeline. That is deliberate: rules for two jurisdictions are few, stable and checkable,
and a deterministic run is reproducible in the demo. Models were used where they help most and are checked:
drafting the KB from the ordinance text, with every quote machine-verified against the source.

## c. Where public sources hit a wall, and the fallback
* **Council Bluffs code host** rejects scripted requests (`SameSiteAjaxFilter`). Not bypassed; the chapter is
  captured by a person, stored with its URL and date, and verified by the anchor check. Chapters not captured
  (15.30 Airport Hazard Zone, 15.02 procedure) are listed as Unresolved in every Council Bluffs DA.
* **County airport layer** returns 500 -> FAA ADDS used instead (noted in code and evidence).
* **CartoDB tiles** now need a key -> Esri tiles.
* **Oakland has no public zoning map** (the client's DA got it by e-mail from the City Clerk). The rules are in the
  KB; each Oakland parcel is Unresolved with both paths stated (M-1 by right = Level 2; elsewhere a Council special
  use or text amendment = Level 4) and "request the map" as the next step.
* **Publishers change schemas without notice.** On 2026-12-04 the county dropped `NETACRES`, `CityCode` and
  `PARCELAREA` from the parcel layer, and every query that asked for them failed. Queries now request only the
  fields the layer still publishes and name the dropped ones in the evidence. Acreage falls back to the GIS area.
* **Unknown municipality** inside a ring -> parcels go Unresolved with "obtain ordinance" as the next step.
* Network loss -> `--mode offline` serves cached responses; each evidence row says when it was retrieved.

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

Failed, stale or conflicting sources never turn into a finding: each conclusion is capped at the data that arrived,
and the report carries a result status (COMPLETE / PROVISIONAL / INCOMPLETE), a source status table and a list of
facts a person must supply. Details: [docs/FAULT_TOLERANCE.md](docs/FAULT_TOLERANCE.md); tests:
[docs/TEST_REPORT.md](docs/TEST_REPORT.md).

## e. Left unfinished / next
* Road access/frontage is assumed, not tested. The ranking uses a situs address as a stand-in for frontage; the next
  step is a frontage check against a county road layer.
* Council Bluffs, Oakland and county rules only; other Pottawattamie cities (Carter Lake, Crescent, ...) need KB files.
* Calibration: the human audits are a reference, not ground truth (the client confirmed 35820 has errors);
  `calibration/comparison.md` states for each difference which side the evidence supports.
* CBMC 15.30 airport zoning and FAA runway-end geometry (screening uses airport reference points).
* Dwelling vs. accessory-building distinction in the county (all mapped buildings are treated as structures,
  which is conservative).
* Contacts are placeholders flagged "unverified".
* An optional LLM pass to draft the summary paragraph, constrained to cite only evidence IDs.
* A reviewer control in the app to override a disposition with a note (today: a field-visit exclusion, or an answer
  to the open question, with its source).

## f. The local app (v0.7): what the MVP optimises, and what it leaves for later

The app exists so that a professional who does not code can do the whole loop: generate, see what is missing,
supply it, generate again. The MVP is held to six things, in this order: the basic requirement (a correct report
per ring), accuracy, efficiency and low latency, fault tolerance, a readable report, and ease of use.

**Decisions and their trade-offs**

| Decision | Chosen because | Given up |
|---|---|---|
| Runs on the user's computer (`127.0.0.1`), started by a .bat | client data stays on the machine; nothing to host, log in to, or secure on the internet; the tool already runs there | no shared team view, no access from a phone in the field; each user installs the tool |
| Python standard library server + one HTML page, no framework, no build step | no new packages (none downloaded without permission); nothing to compile; one file to read | hand-written UI code; no component library; no automated browser tests yet |
| The app is a layer over v0.6, not a second system: uploads go to the same `client_data/` folders, answers to the same Excel workbook, generating calls the same `da.cli generate` | one code path for the report: the app, Excel and the command line give the same result and can be mixed | the workbook is the answer store, so an answer cannot be saved while the workbook is open in Excel (the app says so) |
| Generate in a separate process, progress read from `run_status.json` | a crash or a long run cannot take the app down; the CLI's resume and lock handling are reused | ~1 s process start; progress is per stage, not a percentage |
| Upload checks are about **usability**: readable, polygons, a district column, covers this ring, ordinance has text, rules workbook filled and quotes found in the ordinance | catches the mistakes that would silently do nothing (a shapefile without its .dbf, a file for another county, a PDF map) at upload time, in milliseconds | the content is not checked against the world (below) |
| **Client data is taken as correct** and wins over public data and defaults; every item needs a source and is cited as the client's in the report | the client holds facts no public source has (field visits, the clerk's paper map, RF answers); citing it keeps the responsibility visible | a wrong upload gives a wrong report; the only guard is that the report says which facts came from the client |
| Only questions that can change the result are shown first | 43986 has 308 parcel questions, 179 on parcels already decided | a reviewer who wants every question clicks "show all" |
| No AI in the app or the pipeline | deterministic, reproducible, no invented facts in a document used for real-estate decisions | missing data is never fetched on the client's behalf |

**Next steps (not in the MVP)**

1. **Verify uploads online.** Compare a parcel file with the county's public parcel service or the Iowa statewide
   layer where one exists (same PINs, owners, shapes within a tolerance); check that a zoning-rules workbook's
   ordinance file matches the current version on the city's code site (title, date, hash); check a city-limit file
   against Census places. Report a mismatch as a conflict (same rules as in FAULT_TOLERANCE.md section 4), never a
   silent replacement.
2. **An agent to find missing data** the client has not supplied: search the county GIS / open-data portals for a
   parcel or zoning download, the city's code site for the ordinance, and draft the zoning-rules workbook from it.
   Everything it finds goes through the same checks as a client upload (every quote verified word for word against
   the fetched ordinance) and is marked "found by the agent, confirm", so a person approves it before it counts as
   the client's data. Hosts that refuse automated access (the Council Bluffs code host) stay manual.
3. **Shared deployment** for a team (a server with sign-in and per-client folders) once the single-user flow is
   settled; until then the data stays on each user's machine.
4. Upload a new tranche sheet from the app (today: replace the file in `inputs/` and reload).
5. An automated browser test of the page (Playwright), once installing it is approved.
6. A map preview of an uploaded file over the ring, so the client sees it landed in the right place.
