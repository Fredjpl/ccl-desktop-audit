# Test report (v0.8)

What was tested, how, what failed, and what was changed. Flow: [FLOW.md](FLOW.md). Error handling:
[FAULT_TOLERANCE.md](FAULT_TOLERANCE.md).

## 1. How to run

```
.venv\Scripts\python -m pytest                 # all offline tests (network calls are blocked by conftest.py)
.venv\Scripts\python -m pytest -m "not slow"   # skip the regression on cached real data
$env:RUN_NETWORK=1; .venv\Scripts\python -m pytest tests/test_live.py -s   # live checks of the public services
```

Result on 2026-12-06 (v0.8): **261 passed, 10 skipped** (the 10 live tests, skipped unless `RUN_NETWORK=1`), about 70 s.
Live run with `RUN_NETWORK=1`: **10 passed**.

## 2. What is tested, and how

| File | Tests | Level | Method |
|---|---|---|---|
| `test_units.py` | 38 | unit | map sources (client upload vs web); SCIP formula against the client's own SCIP workbook values; 5-ft rounding; tower type by height; parcel letters; geometry helpers; evidence registry; citation compression; report link checker |
| `test_inputs.py` | 22 | unit | a generated xlsx per case: a sheet that is not identical to the tranche sheet (title rows, another sheet name, renamed headers, units in cells), the workbook is closed after reading, missing column, blank / non-numeric cells, swapped lat/lon, positive longitude, outside the US, radius in miles, RAD in inches, blank id, duplicate id, supplements, overrides without a source |
| `test_http.py` | 24 | unit | `requests` replaced by a scripted fake; time.sleep replaced: timeout then success, 429 / 5xx / HTML error page / ArcGIS error JSON exhaust retries, 404 not retried, cache fallback, stale cache, corrupt cache file, offline mode, circuit breaker, download keeps the old copy |
| `test_sources.py` | 25 | unit | ArcGIS client against fake layer metadata and pages: dropped fields, paging, truncation, unexpected payload, features without geometry; USGS sentinel and junk values; FCC ASR zip built in the test; KB quote anchors found across a page break; **every anchor in the real KB verified against the source PDFs** |
| `test_analysis_edge.py` | 44 | unit / component | a synthetic-site builder (`conftest.Site`) draws parcels, city limits, zoning, buildings, flood and wetland polygons in feet around a ring centre, then runs `analysis.analyse_one` on them |
| `test_pipeline_faults.py` | 21 | integration | `pipeline.run` against a fake "world" of all public sources; each source made to fail in turn |
| `test_integration.py` | 17 | end to end | CLI -> pipeline -> maps -> .docx / summary / trace on the fake world; every map has a "Map sources" list; plus a regression run on the cached real API responses of the 5 calibration sites and 34620 |
| `test_client_data.py` | 35 | unit / integration | client intake (v0.6): GeoJSON / Shapefile (written byte by byte in the test, with .prj, and zipped) / KML / KMZ reading and their error messages; column-name matching; the fill-in workbook round trip (answers kept, answers without a source ignored); every answer type's effect; client files replacing public layers; outside-county path; client zoning-rules workbooks (quote verification, `filled_by` required); a GeoJSON whose positions carry a null M value (ArcGIS export); an unverified client quote makes the audit PROVISIONAL; distance from listed districts (moved, or blocked when the parcel is in one) and from other towers (moved; only the tower being replaced in the way gives Unresolved; another tower gives Do not pursue) |
| `test_app.py` | 25 | unit / HTTP | local app (v0.7): every upload check (far-away file, points, PDF map, two maps at once, shapefile without .dbf / .prj, zoning map without a district column, unreadable file, path in the file name, short ordinance, unfilled and malformed rules workbooks); store / replace / remove keep a copy; a refused upload stores nothing; files copied by hand are checked; answers written by the app are read by the generator, clearing an answer, workbook open in Excel; road-access item closes; checklist and task actions; log messages in plain words; the HTTP server on a free port: pages, 404 / 400, upload and answer endpoints, file download (a listed file is served, a shapefile as a .zip; a path, a hidden file, an unknown kind or a missing file is refused), the cross-site header guard and the Host guard |
| `test_silent_empty.py` | 10 | unit / integration | a source that answers but leaves something out (v0.8): no footprints where the assessor records a dwelling (suspect); a dwelling missing from the footprint layer near the tower spot (Unresolved; the client's Yes / No answer); a far one changes nothing; a Census city missing from the county's city limits (suspect), a sliver ignored; city streets are not missing parcel data, half a ring without parcels is |
| `test_live.py` | 10 | live (opt-in) | every ArcGIS layer, USGS and FCC ASR called for real, with no cache, to catch outages and schema changes |

## 3. Edge cases (synthetic)

| Case | Expected | Test |
|---|---|---|
| Parcel straddles a city limit, most of it in the county | county rules; tower base only on the county part; condition names the city part | `test_parcel_straddling_city_limit_places_base_only_in_its_own_part` |
| Same, but the ring centre lies in the city strip | base still in the county part (v0.4 put it on city land) | `test_straddle_with_ring_centre_in_the_city_strip` |
| Straddling parcel fails in its own part, other part >= 0.25 ac | Unresolved (the other jurisdiction may allow it), not Do not pursue | `test_straddling_parcel_failing_in_its_part_is_unresolved_not_excluded` |
| Parcel touches the city by a sliver | stays county | `test_parcel_touching_city_by_a_sliver_stays_county` |
| Parcel mostly in a city | city rules | `test_parcel_mostly_in_city_uses_city_rules` |
| City with no KB file | Unresolved: obtain the ordinance | `test_parcel_in_city_without_kb_is_unresolved` |
| Oakland (no zoning GIS); reviewer supplies M-1 | Unresolved; then Pursue, Level 2 | `test_oakland_*` |
| Zoning layer and parcel record disagree, same outcome | harder path (CUP) + condition | `test_district_conflict_with_same_outcome_takes_harder_path` |
| ... different outcome | Unresolved | `test_district_conflict_that_changes_the_outcome_is_unresolved` |
| Reviewer override | wins, cited as evidence | `test_reviewer_override_wins_and_is_cited` |
| County district caps (A-2 / R-2 at 95 and 96 ft, A-1, R-5) | by right / conditional / not listed | `test_county_permission[...]` |
| Council Bluffs tower over 200 ft | Do not pursue | `test_council_bluffs_over_200_ft_is_excluded` |
| CB dwelling closer than tower height | Unresolved (board may reduce), county building -> Do not pursue | separation tests |
| All buildable area in a floodplain / zone X / partial wetland | Unresolved / not a floodplain / condition | flood and wetland tests |
| Guyed tower (> 300 ft) on a small lot; anchors on the same owner's neighbour | Unresolved; Pursue | guyed tests |
| Self-intersecting parcel polygon | repaired, no crash | `test_invalid_self_intersecting_parcel_geometry_does_not_crash` |
| Ring outside the county data (34620, Jesup) | INCOMPLETE, no recommendation | `test_ring_outside_county_data_is_incomplete_not_do_not_proceed` + real-data regression |
| Ring half over the river / state line | coverage ~50%, open item, PROVISIONAL | `test_partial_coverage_is_flagged` |
| Candidate ground 20 ft lower than existing site | tower 100 -> 120 ft, re-tested, conditional | `test_lower_candidate_ground_raises_tower_past_by_right_cap` |
| Lower ground pushes a CB tower past 200 ft | Unresolved (RF tolerance), not excluded | `test_rf_tolerance_when_lower_ground_breaks_a_hard_cap` |
| USGS returns -1,000,000 (no data) | ignored, never used as ground | `test_usgs_no_data_sentinel_never_becomes_ground` |
| Every source down | finishes, INCOMPLETE | `test_every_source_down_still_produces_a_result` |
| Ctrl+C during maps; re-run with `--resume` | stage "interrupted", exit 130; resume finishes both sites | `test_interrupt_records_stage_and_resume_finishes` |
| Report open in Word | clear error, new file kept as `.new.docx` | `test_report_open_in_word_gives_a_clear_error` |

## 4. Bugs found, and fixes

Each bug was first reproduced on the v0.4 code (a separate git worktree of commit e126981), then fixed, then
covered by the test named.

| # | v0.4 behaviour | Cause | Fix (v0.5) | Test |
|---|---|---|---|---|
| B1 | Parcel service down, or ring outside the county (34620): **"Do not proceed - Preclusive Zoning"** | an empty parcel list was read as "no parcel fits" | critical-source / coverage check -> INCOMPLETE, no box ticked | `test_critical_source_failure...`, `test_ring_outside...`, `test_regression_ring_outside_county` |
| B2 | City-limit service down -> parcels judged under county rules -> Pursue | missing city layer read as "no city" | city limits are critical -> INCOMPLETE | `test_critical_source_failure...[municipal]` |
| B3 | Building service down -> Pursue | no buildings read as "separation passed" | `_degrade`: Pursue -> Unresolved "separation not tested" | `test_buildings_failure_never_counts_separation_as_passed` |
| B4 | USGS "no data" (-1,000,000) used as ground: target AMSL -999,905 ft | value not range-checked | `elevation.parse_value` rejects values outside -300..15,000 ft | `test_elevation_no_data_sentinel_and_junk`, `test_usgs_no_data_sentinel_never_becomes_ground` |
| B5 | Straddling parcel with the ring centre in the city strip: base placed on city land, tested under county rules | base search used the whole parcel | base search limited to the governing jurisdiction's part (`fit_area`) | `test_straddle_with_ring_centre_in_the_city_strip` |
| B6 | Layer A-2 vs record A-1: silently Pursue on the layer's value | no cross-check of the two zoning sources | conflict rule (section 4 of FAULT_TOLERANCE.md) | district-conflict tests |
| B7 | A corrupt cache file (run killed mid-write) crashed the whole site with JSONDecodeError | cache read without a check; non-atomic writes | corrupt file = missing; writes via temp file + rename | `test_corrupt_cache_file_is_ignored` |
| B8 | HTTP 404 retried 3 times | every error retried | only 429 / 5xx / network errors retried | `test_client_error_is_not_retried` |
| B9 | Swapped latitude / longitude reported as "out of range" | range check ran before the swap check | swap check first, with its own message | `test_bad_rows_are_rejected_with_reason[row4-swapped]` |
| B10 | CLI exit code 0 when a requested id was rejected | rejected ids not counted | exit 1 | `test_cli_end_to_end` |
| B11 | Public-owner flag in the ranking matched only ", CITY OF" | the regex held backspace characters in place of `\b` (an escaping error when the v0.3 file was written) | regex rewritten; all source files scanned for control characters (none other) | `test_public_owner_pattern[...]` |

Found after v0.5, from a real run of TI-OPP-36565 (Sioux City) and the new timing profile (v0.5.1):

| # | v0.5 behaviour | Cause | Fix (v0.5.1) | Test |
|---|---|---|---|---|
| B12 | The county parcel server rejected one query ("Unable to complete operation"); the circuit breaker treated the whole host as down and skipped the county's municipal, zoning and building layers too | an error *answer* from a working server was counted like a timeout | only host-level failures (timeouts, connection errors, 5xx, 429) count towards the breaker | `test_query_errors_do_not_trip_the_breaker` |
| B13 | A successful answer was discarded when the cache file could not be written | the write was inside the same `try` as the request | write failure is logged; the answer is used | `test_cache_write_failure_keeps_the_answer` |
| B14 | USGS elevation took 85-97% of a cold run (689 s for 35482; 304 s for the reporter's 36565 run) | one EPQS call per point (68-440 points), 1-30 s each | batch requests to the same 3DEP DEM; round-by-round candidate heights | `test_batch_elevation_*`, `test_batch_failure_falls_back_to_point_queries`, regression |
| B15 | Refresh mode downloaded the 38 MB FCC file twice per site and re-queried the same point twice | refresh ignored answers fetched earlier in the same run | each query / download at most once per run | `test_refresh_mode_*` |
| B16 | Contextily printed "zoom level 17 is not valid" on small rings (740 ft) | auto zoom above the grey-canvas provider's maximum (16) | zoom capped at the provider's maximum | checked on 36565 (no warning) |

Parallel execution (all sources at once, `--jobs`) is checked for identical output: evidence ids and parcel
statements match the serial run (`test_parallel_sites_give_the_same_results_as_serial`; manual comparison on
43986, 37954 and 35482).

B11 changed only the "Also note" text in the primary-candidate table, not scores or dispositions.

One design decision was revised during testing: the first version of the district-conflict rule made every
conflicting parcel Unresolved. On real data this removed the client's own SCIP picks in 43986 (parcels M, N, P:
layer R-2, record A-2), although both districts allow a tower. The rule now asks only whether the conflict changes
the outcome (section 4 of FAULT_TOLERANCE.md).

Also removed: a warning about fields the county no longer publishes appeared as a "data source problem" on every
site. Those fields are not used, so the note stays in the evidence record only.

### Found while building v0.6 (client data intake)

Found by running 36565 (Woodbury County) with synthetic client files, before any client data existed.

| # | Symptom | Cause | Fix | Test |
|---|---|---|---|---|
| B17 | Outside Pottawattamie County, every separation test passed | the public building layer is the county's own; outside it, zero buildings meant "no data" but was read as "no buildings" | outside the county, without a client building file, the layer is "not covered" and separation is never counted as passed | `test_outside_buildings_layer_is_not_covered_and_never_passes` |
| B18 | With client parcels but no zoning rules for the city, the result was "Do not proceed - Other" | the recommendation did not ask whether the rules were known | half or more of the ring without zoning rules -> INCOMPLETE, no recommendation | `test_ring_mostly_without_zoning_rules_gives_no_recommendation` |
| B19 | The to-do list asked for Woodbury County's unincorporated rules although the ring lies wholly in Sioux City | the list used the county, not the jurisdictions in the ring | the list uses the jurisdictions found in the ring | checked on 36565 |
| B20 | The workbook said the default compound was 50 x 50 ft; the analysis uses 100 x 100 ft | wrong text in the workbook definition | text corrected | checked on the generated workbook |

## 5. Errors in the tests themselves

Four first-run failures were mistakes in the test setup, not in the code. They are listed so the passing count is
not overstated:
- the separation buffer is round, so a building at the lot corner did not block the base as the test assumed;
- the guyed test's setback (350 ft) exceeded the anchor radius (280 ft), so it tested the setback, not the anchors;
- per-candidate height tests put the candidate at the ring centre, so its ground equalled the input ground;
  they now use a lower constant ground;
- one log assertion needed the log level set to INFO.

## 6. Regression on real data

`test_regression_on_cached_real_data` re-runs the 5 calibration sites offline on the cached API responses and
requires the v0.4 counts:

| Site | Pursue | Unresolved | Do not pursue | Status | Parcel coverage of ring |
|---|---|---|---|---|---|
| 35820 | 26 | 2 | 11 | COMPLETE | 97.7% |
| 34659 | 27 | 3 | 7 | COMPLETE | 90.7% |
| 35482 | 6 | 10 | 4 | COMPLETE | 96.2% |
| 37954 | 12 | 12 | 69 | COMPLETE | 94.9% |
| 43986 | 25 | 92 | 188 | COMPLETE | 94.6% |

All unchanged from v0.4. 34620 (outside the county) now gives INCOMPLETE with no recommendation (was "Do not
proceed").

## 7. Live checks

All 10 passed on 2026-12-04: the 8 ArcGIS layers, USGS EPQS and the FCC ASR bulk file. The parcel layer no longer
publishes `CityCode`, `NETACRES` and `PARCELAREA`. The code already requests only published fields, so nothing broke;
the test prints the dropped fields so a schema change is seen early.

### Found while building v0.7 (local app)

Found by driving the app in a browser on 36565 (DEMO data in scratch folders) and 43986.

| # | Symptom | Cause | Fix | Test |
|---|---|---|---|---|
| B21 | Generating from the app failed with "Access is denied" on `run_status.json` | the page polls `run_status.json` for progress; on Windows `os.replace` fails while another process has the target open (OneDrive and antivirus do the same) | the generator retries the replace for up to ~1 s before giving up; the app reports a lock in plain words | `test_log_problems_are_put_in_plain_words`; re-run in the browser |
| B22 | Clearing an answer in the app did not clear it | openpyxl's `ws.cell(row, col, value=None)` ignores `None` | the value is assigned to the cell directly | `test_answers_saved_by_the_app_are_read_by_the_generator` |
| B23 | "Road access" stayed on the to-do list after the field visit confirmed access on every Pursue parcel | the item was added on every run, whatever the answers | added only while a Pursue parcel has no confirmed access | `test_road_access_item_closes_once_every_pursue_parcel_is_confirmed` |
| B24 | Page: the "this site / every site" choice showed neither option selected; the headline read "do not proceed - Other" for a ring with 3 Unresolved parcels | radio groups shared one name across drop zones; the template's "Other" reason shown without its note | one group per drop zone; the headline shows the reason's note ("Do not proceed yet - no parcel clears every test; 3 parcel(s) are unresolved"), the report's checkbox is unchanged | checked in the browser |

### Found while preparing the demo (v0.8)

Checked with a cold dry run of three new rings in a sheet laid out differently from the tranche sheet (Council
Bluffs downtown, unincorporated county, and the edge between them), plus a ring on the Missouri River.

| # | Symptom | Cause | Fix | Test |
|---|---|---|---|---|
| B25 | 37954: parcels with a house were Pursue although no building separation could be tested there | the 2024 footprint layer answers normally but does not show some houses the assessor records (`DWELLVALUE` > 0); zero footprints read as "nothing there" (same family as the v0.4 bug where an empty answer read as a pass) | a parcel with an assessor dwelling and no footprint is a "ghost dwelling". No footprints at all while the assessor records dwellings -> buildings source "suspect", Pursue -> Unresolved. A ghost within the tower's fall distance of the candidate spot -> Unresolved "Separation from a dwelling the footprint layer does not show", unless the client answers it (Yes -> condition, No -> Do not pursue). 37954: 12 -> 10 Pursue, 2 more Unresolved | `test_silent_empty.py` (5 tests) |
| B26 | a city-limit layer that answers with nothing would silently apply county rules inside a city | same: an empty answer taken as "unincorporated" | Census places cross-check: a Census place covering >= 10% of the ring that the county layer does not show -> municipal source "suspect", no parcel Pursue | `test_silent_empty.py` (3 tests); no change on the 5 calibration sites |
| B27 | downtown Council Bluffs read 62% parcel coverage -> PROVISIONAL and a false "parcels missing" request | streets are not parcels; in a dense grid they are a third of the ring | coverage measured on the parcel union closed by 60 m (gaps up to ~400 ft are streets); 99.7% -> COMPLETE. A ring half on the river still reads INCOMPLETE and asks for the other county's parcels | `test_silent_empty.py` (2 tests) |
| B28 | opening a new sheet from the app failed with HTTP 500 | `load_rows` left the workbook open; Windows could not delete the temporary copy | the workbook is closed in a `finally` | `test_the_sheet_is_not_left_open` |
| B29 | maps had no sources: the text cited evidence, the maps did not; a client zoning map was used in the analysis but not drawn | maps were drawn without recording what went on them | `maps.py` records every element drawn (web layer / client file / generated, with basis); the report prints "Map sources" under each map with links and evidence ids; client zoning is drawn | `test_every_map_says_where_its_content_comes_from`, `test_map_layer_source_is_client_upload_or_web` |
| B30 | Carter Lake real test: with a client zoning map, the zoning map still said "no public zoning map", printed no district labels, and its legend was hidden under the district polygons | labels and the "no map" note only looked at the public layers; the legend had a lower z-order than the polygons | labels read the client's districts; the note is skipped where the client's map covers the city; legend drawn on top; in-ring districts get distinct colours first | `test_client_zoning_map_is_drawn_and_labelled` |
| B31 | the Woodbury County parcel export (36565) was refused at upload: "no polygons found (853 points or lines skipped)" | ArcGIS wrote each position as x, y, z, m with m = null; shapely could not read it, and the reader counted the failure as a point or line | GeoJSON positions are cut to x, y before reading; the raw export now reads 853 parcels | `test_geojson_with_null_m_values_is_read` |
| B32 | a client rules workbook with a quote not found in the ordinance still gave COMPLETE | the PROVISIONAL rule matched only the built-in KB's message ("anchor ... not found"), not the workbook's ("quote for ... not found in the ordinance files") | both messages count; METHODS 6.1 lists the rule | `test_unverified_client_quote_makes_the_audit_provisional` |

### Real new-city test (Carter Lake, 2026-12-07)

A city with no built-in rules, completed with real data through the app only (details in the test folder, not in
git). Before: INCOMPLETE, 9 parcels "zoning rules unknown". The ordinance file, the rules workbook filled from it
(19 of 19 quotes verified) and the county's Carter Lake zoning layer were uploaded. After: COMPLETE, Level 4,
6 Pursue in M-1 / M-2. Open: the dwelling-distance rule is applied to every mapped building, which is too strict in
industrial areas.

## 8. Not covered

- **Map appearance** (label placement, readability): checked by eye on the 5 sites, no automated test.
- **Word rendering**: tests read the .docx structure (sections, links, bookmarks), not the page layout.
- **Ranking weights**: tests check order and that ranking never changes a disposition; whether the weights match
  the client's judgement needs more client SCIP decisions.
- **Legal correctness of the KB**: tests prove each quote exists in the ordinance text; whether the rule was read
  correctly is a human review.
- **Concurrency**: the app refuses a second run of a site that is already running; two command-line runs writing the
  same output folder at once are not tested.
- **Sites outside Pottawattamie County**: the path is tested with synthetic client files. It was also run on 36565
  with real public data gathered by hand (Woodbury County parcels, Sioux City zoning, FEMA building footprints, the
  Sioux City tower ordinance and a rules workbook filled from it; not in git), giving a COMPLETE report. That data
  was not supplied by the client, and the residential-district list in the workbook is our reading of the code.
- **The app's page itself** (layout, drag and drop, buttons): driven by hand in the built-in browser on 36565 and
  43986; there is no automated browser test. The HTTP layer and every check behind it are tested.
- **Truth of client data**: an upload is checked for being usable and for covering the site, not for being correct
  (see ARCHITECTURE.md section f).
- **Client files from real GIS exports**: the shapefile reader is tested on files written by the test (polygon types,
  .prj, zip). Real exports with unusual encodings (non-Latin DBF code pages) or multi-patch geometry are not covered.
