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
* An optional LLM pass to draft the summary paragraph, constrained to cite only evidence IDs, and a reviewer
  UI that lets a person override a disposition with a note.
