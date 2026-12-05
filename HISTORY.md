# Version history

Each version lists **what changed** and **why**. The "why" names the evidence behind the change: a client
document, an e-mail, a training recording, or a bug found while checking results. Newest version first.

---

## v0.4 - Layout and readability (2026-12-04)

Layout only: no rule, number or disposition changed (all five sites give the same Pursue / Unresolved / Do not pursue
counts as v0.3). Reason for the whole version: a review of the v0.3 reports found crowded text and maps. The
worst case was 43986: 123 pages, and the map letters overlapped.

| # | Change | Why |
|---|---|---|
| 1 | **Map labels never overlap.** Each label is measured before it is drawn. If it would overlap another label, the legend, the info box or the scale bar, it is left out, and a caption under the map gives the count. One label per landlord, on its largest piece in the ring; Pursue parcels go first, then larger parcels. | On the 43986 parcel and zoning maps, two- and three-letter codes for the Oakland town lots sat on top of each other and could not be read. |
| 2 | **Parcel detail map.** When 8 or more letters do not fit, a second map zooms to those lots with a smaller font. | 43986's Oakland blocks are too small to label at ring scale. The detail map labels most of them; every parcel is still in the parcel table. |
| 3 | **Zoning map** shows district codes, letters of Pursue parcels only, and a "no public zoning map" label on Oakland. | Lettering all 305 parcels hid the districts, which are the point of this map. The other parcels' letters are on the parcel map. |
| 4 | Primary candidates' stars carry a "#rank letter - landlord" label, placed at the first of 8 positions that is free. | In v0.3 the label always clashed with its own star, so no label was drawn. |
| 5 | **All tables use fixed column widths**, and the header row repeats on each page. | Word fitted columns to their longest word, so text columns (Why, Quote, Statement) shrank to a few characters per line. |
| 6 | **Tighter spacing**: 3 pt after a paragraph (was about 8 pt), smaller gaps above headings, headings kept with the next line, compact checkbox list. | The default template left large gaps between short lines. |
| 7 | **Common notes.** A statement that appears word-for-word on 4 or more parcels is printed once in a numbered table (N1, N2, ...). Each parcel cites the note number. | Oakland's three rules were repeated on all 270 Oakland parcels, about 800 identical bullets. |
| 8 | Pursue parcels keep a full block. **Unresolved and Do-not-pursue parcels go in compact tables**: letter, owner, PIN, district, parcel-specific basis, sources. | 280 parcels each had a 4-6 bullet block, most of it repeated text. |
| 9 | "Applies to" in Unresolved Issues gives a count plus examples when more than 10 owners are affected. Citation lists are compressed (E5-E7, E9). | The cell listed more than 200 letters. |
| 10 | The primary-candidate table's last column ("Also note") holds only what the other columns do not already show. | The v0.3 "Why" text repeated distance, level, ground and tower height. |
| 11 | Airport line: "All airports:" in place of a bare "-:". | Formatting bug. |
| 12 | **Clickable references.** Every evidence ID (E#) and common-note code (N#) in the report links to its row in the Evidence appendix or the Common notes table. In Word: Ctrl+Click to jump, Alt+Left to return. Links still work in the exported PDF. A check script confirms that every link reaches a target and that no E#/N# is left unlinked: 43986 has 2,756 links. The first build missed the ordinance-passage citations (E13-E26 and so on), because they are registered while the report is written; now every code is linked, and any code without a target is turned back into plain text when the file is saved. | Looking up a citation meant scrolling 20-30 pages to the appendix and back. |

Page counts after v0.4: 43986 39 (was 123), 37954 27, 35820 20, 34659 20, 35482 18.

---

## v0.3 - P1: candidate ranking, per-candidate tower height, tower counts (2026-12-04)

New evidence used in this version:
- two client training recordings: the 2022 Desktop Audit training and the 2026-06-03 SCIP / Exhaust Memo training;
- the 12 client SCIP workbooks in the Drive `SCIP` folder.

| # | Change | Why |
|---|---|---|
| 1 | **Tower height = RAD rounded up to 5 ft, + 5 ft** (was RAD + 10). For example, 43986 at its own ground: 220 ft, not 225. | The SCIP form computes "Max Allowed Tower Height" as Proposed RAD + 5 and rounds up to 5 ft. The formula reproduces 13 of 14 SCIP candidates; the 14th SCIP is internally inconsistent (`calibration/scip_formula_check.md`). The +10 had no source. |
| 2 | **Tower height per candidate.** Target AMSL = existing ground + RAD; at each buildable point, RAD = target - local ground. Each parcel's use permission, setback, separation and tower type are re-tested at its own height. The re-test repeats until the height matches the ground of the final point (at most 3 rounds). | SCIP training: "we do recalculate requested rad based on ground elevation". Lower ground needs a taller tower, which can break a height cap or a fall-zone setback. On 43986 the generated Loess Trails tower is 240 ft, the same as the client's SCIP. |
| 3 | A parcel that passes at the existing-site height but fails only at the height its lower ground needs is **Unresolved** ("RF tolerance"), not Do not pursue. | DA training: lower ground is a concern, but "we're going to give them the option". Whether a lower antenna is acceptable is RF's decision, not zoning's. |
| 4 | Elevation concern when the candidate's ground is **more than 30 ft below** the existing site (was 15 ft below ring centre). | DA training: Tinlam looks for ground "within like 30 feet". |
| 5 | Existing-site ground comes from an optional sheet column / supplement `ground_ft`, else USGS at ring centre. 43986 uses 1,268 ft from its SCIP. Ground values are whole feet. | The SCIP's "Existing Ground Elevation (AMSL)" is the client's own number. The tranche sheet has no such column, so USGS is the documented fallback. |
| 6 | **Tower type**: monopole up to 150 ft, self-support up to 274 ft, "self-support or guyed" for 275-300 ft, guyed above 300 ft (was 200 / 300). The guy-anchor test now runs only above 300 ft. | SCIP training gives the Tinlam standard (150 / 275). Client SCIPs show self-support at 295-300 ft and guyed from 310 ft, so 275-300 ft is reported as either. |
| 7 | **Primary pursuit ranking** (`da/ranking.py`): Pursue landlords are scored on proximity 30%, zoning path 20%, ground vs existing 15%, buildable room 15%, situs address as an access proxy 10%, and fewer conditions 10%. The top 3 go in a new "Primary Pursuit Candidates" table after the Recommendation, are named in the Overall Recommendation, and are starred on the parcel map. Public landowners are flagged. | With 25 Pursue parcels (43986) the reader could not tell whom to call first. The factors follow the reasons the client's SCIPs give for a top candidate ("proximity to the center ... borders the relo tower parcel ... shortest access, utilities are closest"). Validation: on 43986, the two candidates the client's SCIP later picked (Lisa White, Loess Trails) rank **#1 and #2 of 14**. The ranking only orders outreach; it never changes a disposition. |
| 7b | The ranking scales a landlord's score by 0.6 when its best parcel already carries a registered tower. A neighbouring parcel of the same owner counts as "borders the relo-tower parcel" (a plus). | SCIP training: "We stay away from towers being already on the property", and a top candidate "borders the relo tower parcel". In 34659 and 35820 the top landlord's best parcel is the one next to the relo tower, not the one under it. |
| 8 | **Three-candidate check**: the recommendation counts distinct landlords with a Pursue parcel. Below 3, it adds an exhaust-risk note; with none, it says "recommend exhaust". | DA training: Tinlam needs three candidates per ring, or the SCIP must say why. |
| 9 | **Tower counts split** into constructed / granted / pending, within 2 mi and 0.5 mi. Pending is listed but not counted. | DA training: count "constructed/granted"; "if it says terminated or canceled, do not count it". |
| 10 | **Count differences explained.** Calibration now lists registrations inside 2 mi that are no longer active, and live ones 2.0-2.2 mi out. | Accounts for 35482 (20 vs 21) and 37954 (15 vs 18): retired registrations and towers on the 3.2 km line. 34659 (2 vs 1) is a granted tower the human did not list. 43986 (2 vs 3) is a registration since dismissed. |
| 11 | Possible-wetland note when an NWI polygon lies within 150 ft of the buildable area. | SCIP training: NWI misses wetlands that the later environmental report finds, so flag water nearby. |
| 12 | The zoning section names the primary candidates and the height range, so it reads on its own. | SCIP training: the Exhaust Memo's "Tower Ordinance Summary" is the DA's zoning section pasted in as-is. |
| 13 | **Fix: county parcel schema change.** Queries now request only fields the layer still publishes, and the dropped ones are named in the evidence. Acreage falls back to the GIS area. | On 2026-12-04 the county removed `NETACRES`, `CityCode` and `PARCELAREA`; every uncached parcel query failed with "Unable to complete operation". |
| 14 | Calibration adds: tower range per site, landlords with a Pursue parcel, the generated rank of each human-named parcel, and a SCIP formula check for 43986. | So the new logic is checked against client documents, not only described. |

Results after v0.3 (Pursue / Unresolved / Do not pursue; tower at the existing site's ground; top candidates):

| Site | v0.2 | v0.3 | Tower (existing ground / Pursue range) | Top 3 |
|---|---|---|---|---|
| 34659 | 30 / 0 / 7 | 27 / 3 / 7 | 275 / 275-380 ft | Schmidt (the human's parcel A, owner of the relo tower), Dawson, Morgan |
| 35482 | 7 / 9 / 4 | 6 / 10 / 4 | 130 / 135-200 ft | Anderson, Stubblefield, Nash |
| 37954 | 13 / 11 / 69 | 12 / 12 / 69 | 125 / 125-245 ft | McKee, City of Council Bluffs (public owner, flagged), Weikert |
| 43986 | 25 / 92 / 188 | 25 / 92 / 188 | 220 / 235-325 ft | **White, Loess Trails** (= the client SCIP's picks), J P Pierce |
| 35820 | 16 / 12 / 11 | 26 / 2 / 11 | 455 / 430-550 ft | M & K Fox Ridge (a parcel next to the relo tower, not the one carrying it), Blue Spruce Feedlots (the human's parcel A), Applegate |

35820 moved 10 parcels from Unresolved to Pursue. Under v0.2's 15 ft rule, a parcel whose taller tower crossed the
A-2 by-right cap was marked Unresolved. Now the parcel is tested at its real height, and a height over the cap simply
means a conditional use (Level 4, still Pursue). Unresolved is kept for parcels that fail outright at that height.

Parcels that moved from Pursue to Unresolved pass at the existing-site height, but their lower ground needs a taller
tower that fails a cap or setback. They now ask RF whether a lower antenna is acceptable.

---

## v0.2 - P0: client template, Oakland, supplements, calibration reframed (2026-12-03)

Commit `9306573`.

| # | Change | Why |
|---|---|---|
| 1 | The report layout follows the client's TI-OPP-43986 DA. Each jurisdiction runs: Ordinance Link -> Requirements -> Application to the proposal -> Overlay -> Evaluation (height / setbacks) -> Building permit -> Ancillary permits -> Entitlement timeframe -> Contacts -> Zoning map -> Zoning level. | Client e-mail (2026-12-02): "Most recent template is 43986". |
| 2 | Each level shows two wordings: the brief's (2 = admin, 4 = CUP/SUP/variance) and the client template's (3 = typical CUP, 4 = variance / rezoning / difficult CUP). | The two scales disagree, so showing both means a reader of either one is not misled. |
| 3 | Added `inputs/supplements.yaml`. It fills blank tranche cells from a cited client document: the 43986 radius 3,281 ft comes from its DA and SCIP, and the 34620 latitude comes from its DA. A value already in the sheet always wins; a conflict is reported. | The new tranche sheet has a blank radius for 43986. Client e-mail: "34620 - the report has the full data". The rule against guessing inputs still holds. |
| 4 | New knowledge base `kb/oakland.yaml`: 11 verbatim anchors, all verified. Oakland parcels are Unresolved, because the city has no public zoning GIS and no ruling on whether a cellular tower is a "radio tower". | 43986 is 41% in Oakland. The human DA missed Sec. 5.A.7, which allows a Council special use for a radio tower in any district. |
| 5 | The county anchors are re-checked against the newer ordinance copy `_86947.pdf` (30/30 found). | The 2026 DA links that copy, not the one the KB was built from. |
| 6 | **Bug fix:** a parcel now belongs to a city only if at least 50% of its in-ring area is inside the city. | In 37954, every county parcel that merely touched the Council Bluffs line was assigned to Council Bluffs. |
| 7 | Calibration was reframed. Human DAs are a reference, not ground truth; each difference states which side the evidence supports, and errors found inside the human documents are listed. | Client e-mail: "35820 - yes, human errors - should not use as a golden set". |
| 8 | 37954 split: the generated audit says 79% Council Bluffs / 21% county; the human audit says 60/40. | Measured from the municipal layer, checked against the parcel CB-zoning field (77%) and against the human's expanded 1,076 ft radius (77%). The human figure looks like an eyeballed estimate. |

---

## v0.1 - MVP (2026-12-02)

- CLI `python -m da.cli generate --xlsx ... --ids ...` reads a tranche row and writes a .docx plus `summary.json`.
- Live public sources:
  - Pottawattamie County GIS: parcels, zoning, municipal boundaries, buildings;
  - Council Bluffs zoning;
  - FEMA NFHL; NWI wetlands; FAA airports;
  - FCC ASR bulk file;
  - USGS 3DEP elevation.
  - All responses are cached (`auto` / `refresh` / `offline`).
- Zoning rules live in `kb/*.yaml` as verbatim anchors. `kb-check` re-verifies them against the source documents. No LLM runs at report time.
- Each parcel gets **Pursue / Do not pursue / Unresolved** from:
  - use permission;
  - a geometric fit test (setback or fall zone, separation from buildings, flood and wetland, guy anchors).
  Every statement is cited to an `[E#]` evidence item.
- Maps: site, street, topo, parcels (lettered: same owner = same letter), zoning, ASR ring / 2-mile, flood, wetlands.
- Calibration against the five client human audits (`calibration/compare.py`).
