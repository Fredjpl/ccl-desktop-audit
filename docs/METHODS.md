# Methods: the rules, algorithms and logic behind each check

This document explains how each check in the Desktop Audit works: what it measures, how, and against which rule.
It is written for a reviewer who wants to know why a parcel got its result. Constants are given with the file and
name where they live, so each claim can be checked in the code.

Contents
1. The core idea in one paragraph
2. Geometry: the coordinate system and how distances are measured
3. Where the rules come from, and how the tool knows a quote is real
4. The checks for one parcel, in order
5. Tower height per candidate
6. Site-wide checks (data coverage, missing sources, airports, towers) and the result status
7. Ranking the Pursue landlords
8. How accuracy is checked
9. What the tool does not do (known limits)

---

## 1. The core idea in one paragraph

The tool does **not** read ordinances with keywords or AI at run time. Each ordinance is turned **once** into
structured rules (district → towers allowed or not, maximum height, setback, separations). A person writes them,
helped by an AI coding agent. Every rule carries a **word-for-word quote** from the ordinance. At every run, the code
re-opens the ordinance file and checks that each quote is really there. The rules are then applied to the parcels
with plain geometry: polygons, distances and areas in metres. Every step is deterministic: the same inputs always
give the same report. When a rule or a piece of data is missing, the parcel becomes **Unresolved** and is never
counted as passed.

---

## 2. Geometry: the coordinate system and how distances are measured

**Coordinate system.** All inputs (WGS84 longitude and latitude) are projected to **UTM zone 15N (EPSG:26915,
metres)** before any measurement (`da/geo.py`). Results are reported in feet (1 ft = 0.3048 m). UTM preserves
distances closely: at the Iowa sites the scale error is below about 0.06%, which is under 1 ft over 1,000 ft. Sioux City lies just west of
zone 15's normal range (it is at 96.4° W, zone 14 starts at 96° W), so its error is the largest of the rings, about 0.05%.

**Distance = planar Euclidean, edge to edge.** Every distance test uses shapely's planar (Euclidean) distance in
UTM metres between two **geometries**. It is the shortest straight line between them, not centre to centre:

| Test | From | To | Meaning |
|---|---|---|---|
| Setback from parcel lines | the tower point | the nearest point of the host parcel's boundary | edge distance |
| Separation from buildings | the tower point | the nearest edge of each building footprint polygon | 0 if the point is inside the building |
| Wetland nearby (150 ft) | the buildable area | the nearest wetland polygon | edge to edge |
| Airport screening | the ring centre | the airport reference point | point to point |
| Towers within 2 miles | the ring centre | each FCC-registered tower | great-circle (haversine, Earth radius 20,902,231 ft), because these come as lat / lon from the FCC file |

**How "the tower must be at least X ft from Y" is computed.** The tool does not test one guessed tower spot. It
builds the whole **area where the tower may stand**, and removes from it every place that breaks a rule:

- *Setback* (stay X ft inside the parcel lines): shrink the parcel polygon inward by X (`parcel.buffer(-X)`). Every
  point left is at least X ft from every parcel line.
- *Separation* (stay Y ft from buildings): grow each nearby building by Y (`building.buffer(Y)`) and cut that out
  of the area.
- *Floodplain / wetland*: cut the mapped polygons out of the area.

What is left is the buildable area. If it is empty (smaller than 1 m²), the parcel fails that test. Growing or
shrinking a shape by a distance gives exactly the set of points at that Euclidean distance, so this is the same as
measuring every possible spot. Curves are drawn with shapely's default 16 segments per quarter circle (the ring
itself with 128), so the error is a few centimetres.

**The tower spot.** From the largest piece of the buildable area, the tool takes the point **nearest the ring
centre** (`shapely.ops.nearest_points`). It uses that point for the ground elevation, the per-candidate tower height
and the ranking.

**The compound.** The lease area is a 100 × 100 ft square with the tower at its centre (`analysis.COMPOUND_FT`;
the client can change it). The tower point is kept at least half of that (50 ft) inside the parcel lines. This is a
simplification: a square turned 45° to the parcel line needs about 71 ft.

**Area.** Acres = area in m² / 0.3048² / 43,560. A parcel whose part inside the ring is under 0.05 acre is a
"sliver" (`MIN_INRING_ACRES`) and cannot hold the compound.

**Which jurisdiction governs a parcel.** The tool intersects the parcel's in-ring part with the city-limit polygons. The city that covers the
largest area governs, but only if cities cover at least half of the in-ring part; otherwise the county does. If a
city limit splits the parcel (the smaller part at least 0.05 acre and at least 2% of it), the tower may only stand in
the governing part, and the report says the other part needs the other jurisdiction's approval.

**Which zoning district.** The tool intersects the parcel's in-ring part with the zoning polygons. The district with the
largest overlap wins. It is checked against the district in the assessor record. If the two disagree:
- if both allow a tower and only the approval path differs, the harder path (conditional use) is assumed;
- if they give different answers on whether a tower is allowed, the parcel is Unresolved.

---

## 3. Where the rules come from, and how the tool knows a quote is real

### 3.1 How an ordinance becomes rules (one time per jurisdiction)

There are two places rules live:

| | Built-in knowledge base | Client rules workbook |
|---|---|---|
| File | `kb/<jurisdiction>.yaml` | `client_data/_shared/zoning_rules/<name>.xlsx` |
| Written by | the developer with an AI coding agent | the client (or anyone), in Excel |
| Covers | Pottawattamie County, Council Bluffs, Oakland | any other city or county |

The person filling it does what a human desk auditor does. They are not doing keyword extraction:

1. **Find the tower provisions.** Search the ordinance for the terms the codes use for this use ("tower",
   "telecommunication", "wireless", "antenna", "radio"). Then read the sections around each hit: the district use
   lists or use table, the tower chapter, the definitions, and the height and setback rules.
2. **Read the district lists in full**, not only the hits. A district that never mentions towers is recorded as
   "not allowed" with the reason "no tower use found in the district text (full-text scan)". An example is
   Pottawattamie A-1 in `kb/pottawattamie_county.yaml`.
3. **Record each rule with its section, page and a verbatim quote** (the "anchor"). For a use table, the quote is
   the legend or the sentence that gives the letters their meaning, and the table row is copied into the text file.
   The Sioux City and Carter Lake tests in `_demo_prep/` (not in git) show this.
4. **Leave out what is ambiguous, and say so.** Two passages that conflict, or a rule the tool cannot represent,
   are written down as open items. Examples: Carter Lake P-1, where the use matrix says "C" but §167.09.1.B says
   "M-1 and M-2 only"; Council Bluffs `not_reviewed` (airport hazard chapter). The tool reports them; it does not guess.

So the "extraction" is done by reading, and the code's job is to make that reading **checkable**.

### 3.2 How the code checks the quotes (every run)

`da/zoning_kb.py` (built-in) and `da/client_data.py` (`load_rules_file`) do the same thing:

1. Read the ordinance file: PDF pages with `pdfplumber`; TXT / HTML as text with the tags removed.
2. **Normalise** both the quote and the ordinance text: lower case, curly apostrophes made straight, then
   **every character that is not a letter or a digit is removed** (`_norm`). Spaces, line breaks, punctuation and
   hyphenation from the PDF's text layer can then not break a match. The words and their order must still be identical.
3. Look for the normalised quote as an **exact substring**: on the cited page first, then on all pages, then across
   each page break. There is no fuzzy matching and no similarity score. A quote is either found or it is not.
4. Found → the rule is marked verified, with the page where it was found. Not found → the rule is marked **not
   verified**: the report's evidence table says "NO", the run log lists it, and the site's completeness drops to
   PROVISIONAL.
5. For the county, the same quotes are also checked in a second published copy of the ordinance (`also_verified`).
   This catches a quote that exists only in an outdated copy.

The upload check in the app runs the same test the moment a rules workbook is uploaded. It shows, for example,
"25 of 25 quotes found word for word".

### 3.3 What the quote check proves, and what it does not

| It proves | It does not prove |
|---|---|
| The quoted text really is in that ordinance file, on that page | That the person read it correctly (e.g. that "L" was mapped to the right approval path) |
| The ordinance file has not changed since the rules were written (a changed sentence fails) | That no other provision changes the answer (completeness) |
| Every rule in the report can be traced to a sentence a reviewer can open | That the ordinance file is the current version |

The gaps in the right column are covered elsewhere, not by the code. A reviewer approves the rules (`filled_by` is
required, or the workbook is not used). The calibration compares the results against human audits (section 8). Items
that were not reviewed are listed in the report.

---

## 4. The checks for one parcel, in order

`da/analysis.py`, `analyse_one` and `_fit`. A parcel is every parcel polygon that touches the ring. Only its part
inside the ring may hold the tower.

| # | Check | Rule source | Algorithm | Fails → |
|---|---|---|---|---|
| 1 | Jurisdiction | city-limit layer (+ Census cross-check, §6) | largest overlap (section 2) | no rules for it → Unresolved |
| 2 | Zoning district | zoning layer / client map, cross-checked with the assessor record | largest overlap; the two sources compared (section 2) | none → Unresolved; conflict → Unresolved or the harder path |
| 3 | Use permission | district row: not allowed / by right (up to X ft) / conditional | lookup by district code | not allowed → Do not pursue |
| 4 | Height cap | jurisdiction maximum (e.g. Council Bluffs 200 ft) | tower height H > cap | Do not pursue (variance needed) |
| 5 | Sliver | – | in-ring area < 0.05 ac | Do not pursue |
| 6 | Setback from parcel lines | per jurisdiction (below) | parcel shrunk inward by max(setback, 50 ft) | empty → Do not pursue |
| 7 | Separation from buildings | per jurisdiction (below) | buildings within reach grown by the distance and cut out | empty → Do not pursue (Council Bluffs: Unresolved, the board may reduce it) |
| 7b | Distance from listed districts / other towers | client rules workbook only (section 4.2a) | district polygons or tower points grown by the distance and cut out | empty → Do not pursue; only the tower being replaced in the way → Unresolved |
| 8 | Floodplain / wetland | FEMA zones A, AE, AH, AO, AR, A99, V, VE; NWI wetlands | polygons cut out | only wet land left → Unresolved (client policy), or by the client's answer |
| 9 | Wetland nearby | client SCIP training | buildable area within 150 ft of a wetland | condition (environmental review) |
| 10 | Guy anchors (towers over 300 ft only) | training: anchors at 80% of H | owner's land shrunk by 0.8 × H | Unresolved (easement question) |
| 11 | Field visit answers | client workbook | override the desk result | exclude / no access → Do not pursue |

The result rules (`_decide`) are:
- a zoning prohibition always wins (Do not pursue);
- unknown zoning turns a geometric pass into Unresolved;
- otherwise a parcel that passes every test is Pursue.

**Levels** come from the approval path: by right = Level 2, conditional / special use = Level 4. The site's level is
the best level among its Pursue parcels.

### 4.1 The setback, per jurisdiction

| Jurisdiction | Rule (quote verified) | What the tool uses |
|---|---|---|
| Pottawattamie County | §8.004.220.12: towers over 50 ft are set back "the manufacturer's designed fall distance" | **Conservative:** H (full height). If only the reduced value fits: the district yard setback (e.g. 50 ft), with the condition "needs an engineered fall-zone letter". For towers of 50 ft or less: the district yard setback |
| Council Bluffs | CBMC 15.31.050(D)(2) | 20 ft to adjoining non-residential lots |
| Client workbook | `setback` cell | feet, H, or n%H (e.g. "25%H" = 0.25 × H) |
| Rules unknown | – | H, as a placeholder (and the parcel is Unresolved anyway) |

### 4.2 The separation, per jurisdiction

| Jurisdiction | Rule | Which buildings count |
|---|---|---|
| Pottawattamie County | §8.004.220.13: tower height from adjacent "dwellings or structures" | **all** mapped building footprints, distance H |
| Council Bluffs | CBMC 15.31.050(D)(1): 100% of tower height from residential dwellings | only buildings on parcels where the assessor records a dwelling value (`DWELLVALUE > 0`) |
| Client workbook | `separation_dwellings`, `separation_buildings` | **all** buildings, at the larger of the two distances, because a client building file usually cannot tell houses from other buildings. This is stricter than the rule; see section 9 |

Buildings on the host parcel itself count as well, because the rules do not exempt them.

### 4.2a Distance from listed districts and from other towers (client workbook only)

`analysis._extra_separations`, run after the building separation and before flood. Same pattern as every other
distance test: buffer what must be avoided by the distance, subtract it from the buildable area, see what is left.

| Rule (General rules sheet) | What is avoided | If nothing is left | If the data is missing |
|---|---|---|---|
| `separation_districts` (feet, H or n%H) | every zoning polygon whose district is marked "Yes" in the 8th Districts column. Polygons come from the client zoning map, otherwise from the client parcels' ZONING | Do not pursue: "Every candidate base point is within X ft of a … district", plus "The parcel itself is in …" when its own district is listed | Unresolved: no district map to measure from |
| `separation_towers` (feet, H or n%H) | every FCC ASR tower within 2 mi (dismantled ones excluded), as a point | Do not pursue, naming the ASR numbers | Unresolved if the ASR lookup failed |

The tower being replaced (the nearest ASR tower within 300 ft of the ring centre) is treated apart: the code says
"other towers", and it is a question for the city whether the tower being replaced counts. If only that tower blocks
the parcel, the parcel is Unresolved ("Whether the tower being replaced counts…"). Otherwise the tool keeps the
distance from it as well and adds a condition saying so. A workbook that sets `separation_districts` but marks no
district is reported as a problem.

### 4.3 Buildings the footprint layer misses

`pipeline._check_buildings`. A footprint layer that answers does not prove there is no house. For every parcel the
assessor records a dwelling on, the tool checks whether any footprint touches that parcel. If none does, it is a
"ghost" dwelling:
- if the layer returned **no** buildings at all while ghosts exist, the layer is "suspect" and treated as unavailable;
- a Pursue parcel whose tower spot is within H of a ghost parcel becomes Unresolved ("find the house on the aerial").

---

## 5. Tower height per candidate

This follows the client's SCIP form (checked against 12 client SCIPs), in `analysis.py` and
`pipeline._per_candidate_height`:

```
Target antenna AMSL = existing-site ground (AMSL) + requested RAD
Proposed RAD        = Target AMSL - candidate ground, rounded UP to the next 5 ft
Tower height        = Proposed RAD + 5 ft
```

- **Existing-site ground** comes from the input sheet if given. Otherwise it is USGS 3DEP (1 m elevation) at the ring
  centre, in whole feet. If both exist and differ by more than 20 ft, the report flags a data conflict.
- **Candidate ground** is USGS 3DEP at the tower spot (section 2).
- If a parcel needs a different height, all its tests are re-run at that height. A new height can move the spot, so
  this repeats up to 3 times. If it does not settle, the tallest height tried is used, and the report says so.
- A parcel that passes at the existing-site height but fails at the height its lower ground needs becomes
  **Unresolved** with the question for RF ("is a lower antenna acceptable here?"), not Do not pursue.
- Ground more than 30 ft below the existing site gets an "elevation concern" condition (DA training rule).
- **Tower type** by height: monopole ≤ 150 ft, self-support < 275 ft, "self-support or guyed" 275–300 ft, guyed > 300 ft.

Worked example (TI-OPP-43986, parcel P): the ring centre ground is 1,268 ft and the requested RAD 215 ft, so the target
is 1,483 ft. P's tower spot is at 1,241 ft (27 ft lower): 1,483 − 1,241 = 242 ft, rounded up to RAD 245, so the tower is
250 ft instead of the 220 ft at the ring centre.

---

## 6. Site-wide checks and the result status

| Check | Algorithm | Threshold | Effect |
|---|---|---|---|
| Parcel coverage | union of parcels, then grown and shrunk by 60 m to close gaps for streets and rail; share of the ring covered | < 80% warn, < 30% fail | the part with no parcels is not analysed; < 30% → INCOMPLETE, no recommendation |
| City limits cross-check | US Census places vs the county city-limit layer | a Census city covering ≥ 10% of the ring but missing from the layer | layer "suspect" → every parcel Unresolved |
| Missing rules | share of the ring in jurisdictions with no rules | ≥ 50% | INCOMPLETE |
| Failed source | each source has a role (critical / degrading) | a test that could not run | the parcel is never Pursue for that test: Unresolved, or a condition for flood / wetland |
| Airports (FAA Part 77 screen) | distance from the ring centre to the airport reference point | public airport within 20,000 ft: notice if H > distance / 100; public heliport within 5,000 ft: H > distance / 25; any site: H > 200 ft | flag for FAA Form 7460-1 notice |
| Towers within 2 miles | FCC ASR weekly bulk file, same state, haversine distance ≤ 10,560 ft | counted as constructed / granted; pending listed apart; dismantled, terminated, dismissed, cancelled and withdrawn left out | count and list; relocation candidate |

The airport check is a screen, not the FAA's determination. It measures to the airport reference point, not the
nearest runway end. It uses the 100:1 slope for every public airport, which is stricter than the 50:1 that applies
to short-runway airports.

### 6.1 How the result status (COMPLETE / PROVISIONAL / INCOMPLETE) is decided

Code: `pipeline._degrade` and the end of `pipeline._site_level`. The status describes **how much of the data the
conclusion rests on**. Whether a parcel is Pursue, Do not pursue or Unresolved is decided separately (section 4).

**Step 1: the state of each source.** Each source ends the run with one status: `live`, `cache` (a copy less than
30 days old), `stale cache` (older than 30 days, used only because the source is down), `client file`, or one of
three that mean **the source cannot be used**:
- `failed`: no answer after the retries;
- `not covered`: the tool's public layer does not cover this place (e.g. the county building layer outside
  Pottawattamie County);
- `suspect`: it answered, but an independent record shows it left something out. Two cases: no building footprints
  while the assessor records dwellings; or a Census city covering 10% or more of the ring is missing from the
  city-limit layer.

Each source has a role (`pipeline.SOURCE_ROLE`):
- **critical**: parcels, city limits;
- **degrading**: county zoning, Council Bluffs zoning, buildings, flood, wetlands, airports, FCC towers, elevation.

**Step 2: INCOMPLETE** (no recommendation; neither box ticked) if **any** of these holds:

| # | Condition | Boundary |
|---|---|---|
| I-1 | a **critical** source cannot be used (failed / not covered / suspect) | any |
| I-2 | parcel coverage of the ring is below 30% (`COVERAGE_FAIL`) | 29.9% → INCOMPLETE; 30% → not by this rule |
| I-3 | jurisdictions with **no zoning rules at all** (none built in, no client rules workbook) cover 50% or more of the ring (`NO_RULES_FAIL`) | 50% → INCOMPLETE; 49% → not by this rule (those parcels are Unresolved) |

**Step 3: PROVISIONAL** (recommendation given, with the reasons in the status banner) if it is not INCOMPLETE and
**any** of these holds:

| # | Condition | Boundary |
|---|---|---|
| P-1 | a **degrading** source cannot be used (failed / not covered / suspect) | any |
| P-2 | a source was served from a `stale cache` | older than 30 days (`CACHE_MAX_AGE_DAYS`) |
| P-3 | parcel coverage is below 80% (`COVERAGE_WARN`) | 79.9% → PROVISIONAL; 80% → not by this rule |
| P-4 | a rule's quote was not re-found in its ordinance file, in the built-in KB **or** a client rules workbook (also a client rule given with no quote) | one unverified rule is enough |

**Step 4: COMPLETE** if none of the above holds.

Notes on the boundaries:
- Coverage is measured after closing gaps of up to about 400 ft (streets, rail) by growing and shrinking the parcel
  union by 60 m, so a dense street grid does not read as missing parcels.
- A ring with a client parcel file is measured on that file; outside the county without one, coverage is near 0
  and I-2 applies.
- A partial elevation answer (fewer than half the samples) is a warning, not a status change; a fully failed
  elevation service is P-1.
- Rules in a client workbook count for I-3 only once the workbook is used (it needs `filled_by`).

**What each status does to the parcels.** The status is a label for the whole audit. In addition, each missing
check caps the parcels it affects, so a check that did not run is never counted as passed:
- buildings unusable → Pursue becomes Unresolved ("separation not tested");
- city limits unusable → every parcel carries an Unresolved item;
- flood / wetlands unusable → Pursue keeps a "not checked" condition;
- zoning layer unusable → district from the parcel record only, with a "not cross-checked" condition;
- airports / FCC towers unusable → a site-level open item.

**Examples.**
- 43986: every source live or fresh, 54 of 54 quotes verified, coverage 100% → COMPLETE.
- 36565 with no client files: Woodbury County, no parcels → coverage 0% → INCOMPLETE (I-2). The banner gives only
  that reason: I-3 is checked only when the audit is not already INCOMPLETE, so the missing Sioux City rules appear
  as an open item, not in the banner.
- The same ring with parcels, buildings and a filled rules workbook supplied → COMPLETE.
- Any ring while the FEMA service is down → PROVISIONAL (P-1); its Pursue parcels carry "floodplain not checked".

---

## 7. Ranking the Pursue landlords

`da/ranking.py`. Ranking only orders outreach; it never changes a result. One score per landlord (their best
Pursue parcel), 0–100:

| Factor | Weight | Formula |
|---|---|---|
| Proximity | 0.30 | 1 − (distance from tower spot to ring centre / ring radius) |
| Zoning | 0.20 | Level 2 = 1.0, Level 3 = 0.6, Level 4 = 0.4 |
| Elevation | 0.15 | 1.0 if the ground is at or above the existing site; falls linearly to 0 at 60 ft below |
| Room | 0.15 | buildable area in acres, capped at 1 |
| Access | 0.10 | 1.0 with an assessor site address, else 0.4 (a stand-in: road access is not tested) |
| Clean | 0.10 | 1 − 0.34 × number of conditions |

A parcel that borders the parcel under the existing tower (the one containing the ring centre) gets +5 points
(SCIP training: a top candidate "borders the relo tower parcel"). It is a small bonus that breaks near-ties: such a
parcel is close to the centre and already scores well on proximity. Then the total is multiplied by 0.6 when a
registered tower already stands on the parcel (SCIP training: "We stay away
from towers being already on the property"). Ties go to the shorter distance. The report prints each factor's value,
so a reviewer can re-weigh by hand.

---

## 8. How accuracy is checked

| What | How | Where |
|---|---|---|
| Quotes | re-found word for word in the ordinance at every run; 54 of 54 for the built-in rules (the 30 county quotes also in the second published copy) | `python -m da.cli kb-check` |
| Results vs human audits | each of the client's human DAs is compared field by field: district, jurisdiction, tower counts, height, candidates, Pursue / Do not pursue. Every difference is explained as ours, theirs or a data date | `calibration/compare.py`, `calibration/comparison.md` |
| SCIP height formula | the formula reproduces the SCIP's own tower heights from the SCIP's ground values | same comparison, SCIP section |
| Edge cases | 261 automated tests, including failed sources, empty answers, conflicts, slivers, straddling parcels | `docs/TEST_REPORT.md` |
| New city with real rules | Carter Lake: the ordinance, rules workbook and zoning map supplied through the app; 19 of 19 quotes verified; report COMPLETE | `_demo_prep/carter_lake/RESULTS.md` (not in git) |

---

## 9. What the tool does not do (known limits)

- **Rules are written by a person, not extracted by the code.** The quote check proves a quote exists, not that it
  was read correctly or that nothing else applies. A reviewer's sign-off (`filled_by`) is required.
- **Rule types are fixed:** use permission by district, height cap, setback (feet or % of H), separation from
  dwellings or buildings, distance from listed districts, distance from other towers (the last two added in v0.8,
  section 4.2a). Rules of other shapes are written down as open items, not applied. Example: "the setback of the
  underlying district" (as a third alternative).
- **Dwellings vs other buildings:** only Council Bluffs uses the assessor's dwelling value. In the county and in
  client-supplied rules, every footprint counts, which is stricter than a "dwellings only" rule. In an industrial
  area this can exclude parcels a person would keep (Carter Lake test).
- **Road access is not tested.** The site address only stands in for it in the ranking, and access stays an open
  item until the field visit.
- **The compound is not turned.** The tower is kept 50 ft (half the compound) inside the lines in every direction,
  without rotating the square to fit the parcel.
- **Airport screening is approximate** (section 6). The FAA Notice Criteria Tool decides.
- **Public data has gaps and dates.** Footprint layers miss new houses (partly caught by section 4.3). Zoning
  layers and assessor records can disagree (section 2). Every source carries its retrieval date in the report.
