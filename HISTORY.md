# Version history

Each version lists **what changed** and **why**. The "why" names the evidence behind the change: a client
document, an e-mail, a training recording, or a bug found while checking results. Newest version first.

---

## v0.7 - Local app: generate, see what is missing, upload and answer in a browser (2026-12-05)

Reason: v0.6 let a client supply data without code, but through folders, an Excel workbook and a .bat file. The user
found that still too complicated for professionals who do not code, and asked for a simple front end. In it a client
generates reports, sees which data the tool already has (nothing to upload) and which is missing (what type, from
where), uploads it or answers in place, and is told at once whether an upload can be read. The MVP takes the
client's data as correct; checking it online and an agent that searches for missing data are next steps
(ARCHITECTURE.md section f).

| # | Change | Why |
|---|---|---|
| 1 | **Local app** (`da/app.py`, one page `da/app_static/index.html`): site list with status, per-site page with three steps (generate / supply what is missing / generate again), recommendation, download of the .docx. `Start Desktop Audit app.bat` opens it. | One place to work, no folders or command line. |
| 2 | **"Data for this site" checklist**: each kind of data (parcels, city limits, zoning rules per jurisdiction, districts, buildings, FEMA, USFWS, FAA, FCC, USGS, road access) shown as Built in / Yours / Needed / Waiting / Retry. | The client sees what not to supply: the tool already has it. |
| 3 | **Task list = the report's "What to supply next"**, each with its action in place: a drop zone with the accepted formats and a choice "this site / every site it covers" for map files; three steps for a missing jurisdiction's rules (upload the ordinance, download the template, upload it filled); "Answer it below" for questions. | The list tells the client what to get, from where, and where it goes; the page does the "where". |
| 4 | **Uploads checked before they are stored** (`da/intake.py`): readable by the generator; polygons, not points or lines; a shapefile's .dbf present (.prj missing is a warning); a district column in a zoning map; at least one shape at this site's ring (catches a file for another county); ordinance has text (a scanned PDF is a warning); a rules workbook has the template's sheets, a filled district row and `filled_by`, with how many quotes were found word for word. Refused files are not stored; the reason is shown. A replaced or removed file goes to `client_data/_removed/`, never deleted. Files copied into the folders by hand are checked too. | A client learns at upload time, not after the next report, that a file cannot be used. |
| 5 | **Answers in the browser**, written to the same fill-in workbook, checked the same way the generator reads them (source required, numbers, allowed values). Questions that can change the result are shown first (Unresolved parcels; Pursue parcels for the field visit); the rest behind "show all". | 43986 has 308 parcel questions, 179 of them on parcels already decided. Excel and the app stay interchangeable. |
| 6 | **"You added files or answers since this report"** banner when a client file or answer is newer than the last run. | The client knows when to generate again. |
| 7 | **Generate runs `da.cli generate` in a separate process**, its log in `output/_app_jobs/`; progress from `run_status.json`; Word / Excel locks reported in plain words. | Same report as the command line; a crash cannot take the app down. |
| 8 | **Local only, standard library only**: `http.server` on 127.0.0.1; requests to any other host name are refused (DNS rebinding); every write needs a custom header a page on another site cannot send without a pre-flight the app never approves; site ids and file names validated; uploads capped at 400 MB. | Client data is sensitive; no new packages without permission. |
| 9 | **The road-access item closes** once the field visit confirmed access on every Pursue parcel (B23). | It stayed on the list after the client had answered it. |
| 10 | `summary.json` records the to-do list, place, built-in jurisdictions and client files; `--client-dir` / `DA_CLIENT_DIR` point the app and the generator at another client folder (demo, training). | The app reads these; a demo must not touch real client data. |

Results:
- 36565 walked through the app with synthetic data marked DEMO (scratch folders, not `client_data/`): INCOMPLETE (4
  items) -> parcels and the rules workbook uploaded -> PROVISIONAL (2 items) -> buildings uploaded, field visit
  answered -> COMPLETE, 2 Pursue, "Nothing is missing". A file for another county, a points file and a PDF map were
  refused with their reasons; a rules quote copied wrong was flagged "not verified".
- Dispositions on the five calibration sites are unchanged.
- 237 tests pass (23 new in `test_app.py`). Bugs found: B21-B24 in docs/TEST_REPORT.md.

---

## v0.6 - Client data intake: what is missing, where to get it, where to put it (2026-12-05)

Reason: the tool serves professionals who may not read code. They take a report into the field or to a planning
office, come back with new data, and need to put it in and re-run without editing `supplements.yaml`,
`overrides.yaml` or the code. What they supply may change the tool's assumptions; it must win. 36565 (Woodbury
County, outside the covered area) was the case: the report said "INCOMPLETE" but not what to fetch or where to put
it.

| # | Change | Why |
|---|---|---|
| 1 | **`client_data/` folders**: one per site and `_shared/`, each with `parcels/`, `city_limits/`, `zoning_map/`, `buildings/`, `ordinances/` and a `_WHAT_GOES_HERE.txt`; `client_data/README.txt`. Created on a site's first run. | A place to drop files that needs no explanation. |
| 2 | **GeoJSON / Shapefile (.shp+.dbf+.prj or .zip) / KML / KMZ reader** (`da/sources/geofiles.py`), written without new packages; any coordinate system with a `.prj` or GeoJSON CRS; column names matched by synonyms (PIN / PARCELID / APN ...). | These are what county GIS offices and Google Earth export. No downloads without permission, so no pyshp / fiona. |
| 3 | **Fill-in workbook** per site (`client_data/<id>/<id>_fill_in.xlsx`): "Start here" (the to-do list), "Site values", "Parcel questions", "Field visit". Answers need a source; answers are carried over when the workbook is rewritten. | Replaces hand-editing YAML. A source per answer keeps the evidence chain intact. |
| 4 | **Zoning-rules workbook** for a jurisdiction without rules (`client_data/_shared/zoning_rules/`): general rules (height, setback, separations as ft / H / n%H), one row per district, quotes word for word. Used only with `filled_by`; every quote is checked against the ordinance file supplied. The jurisdiction is then analysed like a built-in one. | Sioux City and Woodbury County have no rules in the tool; a client can now add them without code, and wrong quotes are caught. |
| 5 | **Client data wins.** Client files replace the public layer of the same kind. Site values replace sheet values and defaults (ground, radius, RAD, a fixed tower height, compound size). Answers decide open questions (district, guy anchors, RF tolerance, Board of Adjustment relief, flood policy, Oakland "radio tower"). Field-visit exclusions override desk findings. Each one is an input evidence item. | User requirement. |
| 6 | **Report**: "What to supply next" (what / why / where to get it / what to provide / where to put it); "Client-supplied data used in this report" (each file, value, answer and rules workbook, and anything not used with the reason); a section per client-ruled jurisdiction; new source statuses "client file", "Census fallback", "not covered"; the status box points to the workbook. | The client reads the report, not the code. |
| 7 | **Outside Pottawattamie County**: the US Census names the county and city. Census places stand in for city limits. The county's unincorporated land is its own jurisdiction. The public building layer is "not covered" (B17). The site stays INCOMPLETE while half the ring has no zoning rules (B18). | 36565: the report can now name Woodbury County and Sioux City, and no test counts as passed on data that does not exist. |
| 8 | **`Generate report.bat`**: double-click, type site numbers (or ALL), opens the output and client_data folders. | No command line needed. |

The legacy `supplements.yaml` / `overrides.yaml` still work; where both give a value, the workbook wins.

Results:
- Dispositions on the five calibration sites are unchanged (real-data regression).
- 36565 now lists 4 items: Woodbury County parcels, City of Sioux City rules, buildings, and road access.
- The 36565 path was run end to end with synthetic files, clearly marked DEMO. Parcels alone: INCOMPLETE (no rules).
  Adding rules, buildings and one field-visit exclusion: COMPLETE, 1 Pursue, 3 Do not pursue, as supplied.
- 214 tests pass (28 new in `test_client_data.py`).
- Four defects found and fixed while building it (B17-B20 in docs/TEST_REPORT.md).

---

## v0.5.1 - 36565 run problems, timing profile, parallel execution (2026-12-05)

Reason: the user ran TI-OPP-36565 (Sioux City, Woodbury County) and reported an error and a long run (304 s), and
asked for a per-stage timing report and for parallelism to cut latency. Re-running 36565 cold found four defects
(B12-B16 in docs/TEST_REPORT.md). The timing profile showed that USGS elevation took 85-97% of a cold run.

| # | Change | Why |
|---|---|---|
| 1 | **Timing profile.** Each site gets `profile.json`: stage and sub-stage seconds, HTTP calls per host (cache / network / failed / retries / back-off / MB). Each run writes `output/profile_report.md`, which checks every stage against a warm / cold budget. `da.cli profile` rebuilds the report. | User request: where does the time go, and is it reasonable? |
| 2 | **USGS elevation by batch.** 3DEP ImageServer `getSamples` takes up to 200 points per request; cached points are reused; on failure, EPQS point queries run 16 at a time. | 68-440 one-point calls at 1-30 s each (20-30 s with 504s on 2026-12-05). Same DEM: identical to 0.01 ft on 100 cached points. |
| 3 | **Per-candidate heights round by round**, with one batch per round. | Re-tests had been queried one point at a time: 257 s on 35482. |
| 4 | **All 10 sources fetched in parallel**; evidence registered in a fixed order. | A cold run waited for the sum of all sources. Evidence ids unchanged (checked). |
| 5 | **`--jobs N`**: sites run in N processes; the FCC file is fetched once first. | Batches of cold sites are network-bound. Warm: 6 sites in 44 s serial, 29 s with 4 jobs. |
| 6 | **Circuit breaker counts only host-level failures.** | On 36565 the county server rejected one query, and the breaker then skipped three other county layers (B12). |
| 7 | A cache-write failure keeps the answer; refresh mode reads each query and download once per run; the basemap zoom is capped at the provider's maximum. | B13, B15, B16. The zoom warning printed in red on 36565. |

Results:
- Cold runs: 36565 152 s → 20 s; 35482 689 s → 63 s; 43986 66 s (not run to the end on v0.5; estimated 20-40 min).
- Warm runs: 5-11 s per site. Maps are now the largest share of a warm run (4-6.5 s).
- Dispositions on all five calibration sites are unchanged.
- 186 tests pass.

36565 itself is INCOMPLETE by design: the ring is in Woodbury County, outside the parcel data this tool covers.

---

## v0.5 - Flow documentation, tests, fault tolerance (2026-12-04)

Reason for the whole version: the client asked five questions about reliability. What if a source cannot be
trusted? What if one of three API calls times out? What about missing, conflicting or expired data? What if a run
stops halfway? How is a wrong answer traced and explained? v0.4 had no answer to most of them. Checking v0.4
against injected failures found that several failures produced a wrong conclusion and did not just stop the run
(table below). No disposition changed on the five calibration sites, which have complete data.

| # | Change | Why |
|---|---|---|
| 1 | **docs/FLOW.md**: overall and per-parcel flow charts (Mermaid, plus PNG copies), the function and checks behind each of 20 steps, and the path taken by 15 kinds of input (county, Council Bluffs, split ring, Oakland, unknown city, blank cell, tall tower, ring outside the county, split parcel, zoning conflict, reviewer facts, source failure, interrupted run). | Client request 1: what checks and functions an input passes through, by kind of input. |
| 2 | **Result status** COMPLETE / PROVISIONAL / INCOMPLETE, shown as a banner above the recommendation. INCOMPLETE ticks neither box. | v0.4 turned "no data" into a negative finding: with the parcel service down, or a ring outside the county (34620), it said "Do not proceed - Preclusive Zoning". |
| 3 | **A check that could not run is never counted as passed** (`pipeline._degrade`). Buildings missing -> Pursue becomes Unresolved. Flood/wetland/zoning layer missing -> "not checked" condition. Airports/ASR missing -> open item. City limits or parcels missing -> INCOMPLETE. | v0.4 read a missing layer as "nothing there": no buildings meant separation passed; no city layer meant county rules applied. |
| 4 | **Parcel coverage of the ring**: below 80% -> open item; below 30% -> INCOMPLETE. | 34620 lies outside Pottawattamie County; an empty answer is not evidence that no parcel fits. |
| 5 | **HTTP layer**: retries only for timeouts, 429 and 5xx (a 404 is no longer retried); cache entries older than 30 days are re-fetched, and are used only with a "stale" flag when the source is down; circuit breaker after 3 failures per host; atomic cache writes; a corrupt cache file is treated as missing. | A corrupt cache file crashed a whole site; a dead host cost 3 retries on every call; old data was used with no date warning. |
| 6 | **USGS no-data value (-1,000,000 ft) rejected.** | v0.4 used it as ground: target AMSL -999,905 ft. |
| 7 | **Parcel split by a city limit**: the tower base is searched only in the part under the assigned jurisdiction; the other part is named; the parcel is Unresolved if its own part fails and the other part is 0.25 ac or more. | Client's edge case. v0.4 could place the base on the city side while applying county rules. |
| 8 | **Zoning layer vs parcel record conflict**: same permission outcome -> the harder path (CUP) plus a condition; different outcome -> Unresolved. | v0.4 used the layer silently. A first v0.5 rule made every conflict Unresolved; that removed the client's own SCIP picks in 43986 (M, N, P: R-2 vs A-2, both allow a tower), so the rule only blocks when the conflict changes the outcome. |
| 9 | **Reviewer overrides** (`inputs/overrides.yaml`): per-parcel facts such as an Oakland district, each with a required source, cited in the report as input evidence. Oakland M-1 -> by right, Level 2. | Several Unresolved items can only be closed by a person (the Oakland zoning map is on paper). There was no way to feed the answer back in. |
| 10 | **Report**: "Human input needed to finalise" (fact, who supplies it, how many Unresolved parcels it could decide, how), "Data source status" (live / cache / stale / failed, records, date, effect), "Run record" evidence item (code version, cache mode). | The user must see how far the conclusion goes and what is needed to finish it. |
| 11 | **trace.json** per site: each parcel's statements and evidence ids, each evidence item's raw cached response file, and a manifest (git version, mode, input row, overrides, KB problems). | Client question 5: a wrong answer must be traceable to input, data, rule or code. |
| 12 | **Interrupted runs**: `run_status.json` records the stage; `--resume` skips sites completed with the same inputs; Ctrl+C exits 130; report/summary/trace written to temp files and moved into place; a .docx open in Word keeps the new version as `.new.docx` with a clear message; one failing site no longer stops the batch. | A crash could leave a half-written report that looked finished; a locked file stopped the batch. |
| 13 | **Input checks**: swapped lat/lon (the check was unreachable before), positive longitude, outside the US, radius 100-26,400 ft, RAD <= 2,000 ft, duplicate id; exit code 1 when a requested id is rejected. | Unit errors (miles, inches) and swapped columns would have produced a plausible-looking wrong audit. |
| 14 | **Ranking**: the public-owner pattern contained backspace characters in place of `\b` (an escaping error when the v0.3 file was written), so only ", CITY OF" matched. Fixed; all files scanned for control characters. | Found by a new test. Affected only the "Also note" text. |
| 15 | **Tests** (`tests/`, 186: 176 offline + 10 live) and **docs/TEST_REPORT.md**, **docs/FAULT_TOLERANCE.md**. | Client requests 2 and 3. |

Results: 176 passed, 10 live skipped offline; with `RUN_NETWORK=1` the 10 live checks pass. The five calibration
sites give the v0.4 counts and are COMPLETE (parcel coverage 91-98%). 34620 is now INCOMPLETE with no
recommendation.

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
