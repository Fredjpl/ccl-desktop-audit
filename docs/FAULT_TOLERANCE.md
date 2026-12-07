# Fault tolerance, error handling and traceability

Principle: **a check that could not run is never counted as passed.** When data is missing, late, stale or
contradictory, the audit still finishes. Each conclusion is capped at what the data that did arrive supports. The
report names what is missing, who can supply it and what it would decide. Every conclusion can be followed back to
the raw data it rests on.

Flow and function names: [FLOW.md](FLOW.md). Tests behind every statement below: [TEST_REPORT.md](TEST_REPORT.md).

## 1. The five questions

| Question | Answer in short | Details |
|---|---|---|
| 1. What if a data source cannot be trusted? | Each source is cross-checked where a second source exists. Disagreement is reported, and it blocks a conclusion only when it would change one. Ordinance quotes are re-verified against the source text on every run. | section 4 |
| 2. One of three sources times out: is there a full result, and when is the result final? | Bounded retries, then a cached copy (flagged if stale), then the check is marked "not run". Every run ends with a result labelled **COMPLETE / PROVISIONAL / INCOMPLETE**. A circuit breaker caps the time one dead service can cost. | sections 2, 3 |
| 3. Missing data, conflicts, expired data | Missing: capped disposition plus an open item. Conflicts: rules in section 4. Expired: cache entries older than 30 days are re-fetched, and are used only when the source is down, with their date shown. | sections 3, 4 |
| 4. The run stops halfway | Each site records the stage it reached. `--resume` continues the batch. Fetched data is cached, so finished steps are not fetched again. Files are written atomically. | section 6 |
| 5. The tool gives a wrong answer: how is the cause found, and what is the user told? | `trace.json` links each statement to its evidence and to the raw response file. A fixed triage order sorts the cause into input, data, rule, code or interpretation. A regression test is added before the fix. | sections 7, 8 |

## 2. Risk register: what can fail, how it is caught, what happens

| Step | Failure | Detection | Handling | What the user sees |
|---|---|---|---|---|
| Sheet | missing column | header map | stop with the column names | CLI error, exit 2 |
| Sheet | blank / non-numeric / out-of-range cell, swapped lat/lon, positive longitude, radius in miles, RAD in inches, duplicate id | `load_rows` checks | row rejected, never guessed | `REJECTED: row N ...`; exit 1 if that id was requested |
| Sheet | blank cell that a client document fills | `supplements.yaml` | filled with its source; a value already in the sheet wins; conflict reported | header note + input evidence |
| HTTP | timeout, connection error, HTTP 429/5xx, HTML error page, ArcGIS `{"error":...}` | `http.fetch_json` | 3 attempts with back-off (1.5 s, 3 s); then cache; then `SourceUnavailable` | source status table |
| HTTP | HTTP 4xx (bad request) | status code | not retried | same |
| HTTP | one host keeps failing | consecutive-failure counter | circuit breaker: after 3 failed calls the host is skipped for the rest of the run (cache still served) | "skipped: 3 failed calls in a row" |
| HTTP | the server answers with an error about one query (ArcGIS "Unable to complete operation", HTTP 4xx) | error payload / status | retried (ArcGIS errors are often transient) but **not** counted towards the breaker: the host is up, so its other layers are still queried (bug found on 36565, v0.5.1) | that source failed, others normal |
| Cache | cache folder cannot be written (disk full, folder removed, OneDrive lock) | `OSError` on write | the answer is used anyway; a warning says it was not cached | log warning |
| Cache | corrupt file (run killed mid-write before v0.5) | JSON parse | treated as missing; atomic writes prevent new ones | - |
| Cache | data older than 30 days | retrieval date | re-fetched; if the source is down the stale copy is used and flagged | "stale cache" + date |
| ArcGIS | schema change (field dropped) | layer metadata | request only published fields; dropped fields named in the evidence | evidence record |
| ArcGIS | more features than the page limit | `exceededTransferLimit` | paging; stops at 20,000 and flags TRUNCATED | warning |
| ArcGIS | unexpected payload | shape check | `SourceUnavailable` | source failed |
| USGS | "no data" answered as -1,000,000 ft | value range check | treated as missing | heights not adjusted, condition |
| USGS | some grid points fail | answered / asked count | warning below 50% | warning |
| FCC ASR | download fails | exception | previous copy kept; else source failed | source status |
| KB | ordinance quote not found in the source text | anchor check each run | rule marked unverified; result PROVISIONAL | "NO" in the Verified column |
| Geometry | invalid parcel polygon (self-intersecting) | `buffer(0)` | repaired | - |
| Data | a source answers normally but leaves something out (footprints miss houses; city limits return nothing) | independent record: assessor dwelling value vs footprints; Census places vs city limits (>= 10% of the ring) | source marked **suspect** (treated like failed); affected parcels Unresolved with the missing fact named (v0.8, B25 / B26) | source status "suspect"; "What to supply next" |
| Geometry | ring outside the county's data | parcel coverage share (streets up to ~400 ft wide are not counted as missing, B27) | below 80%: open item; below 30%: INCOMPLETE | status banner |
| Geometry | parcel split by a city limit | overlap with city polygons | base search limited to the governing part; other part named | condition / open item |
| Analysis | unexpected exception for one site | `try` per site | site marked failed with stage and error; batch continues | `run_status.json`, exit 1 |
| Output | .docx open in Word | `PermissionError` | new version kept as `*.new.docx`; message says to close Word and `--resume` | clear error |
| Run | Ctrl+C / killed | `KeyboardInterrupt` | stage recorded; exit 130 | "re-run with --resume" |

## 3. Missing sources: how far the conclusion goes

| Source | Role | If it fails |
|---|---|---|
| County parcels | critical | **INCOMPLETE**: no parcel list, no recommendation |
| City limits | critical | **INCOMPLETE**: the governing ordinance per parcel is unknown; every parcel is Unresolved |
| Building footprints | degrading | Pursue becomes Unresolved ("separation not tested") |
| County / Council Bluffs zoning layer | degrading | district from the parcel record only; Pursue keeps a "not cross-checked" condition |
| FEMA flood / NWI wetlands | degrading | Pursue keeps a "floodplain / wetlands not checked" condition |
| FAA airports | degrading | open item "airport screening" |
| FCC ASR | degrading | open item; tower counts and "tower already on parcel" missing |
| USGS elevation | degrading | heights not adjusted per candidate; noted per parcel |

The result levels:

| Status | Meaning | Recommendation |
|---|---|---|
| **INCOMPLETE** | a critical source (parcels, city limits) cannot be used; or parcel coverage < 30%; or jurisdictions with no zoning rules cover >= 50% of the ring | **none**: neither box is ticked; the banner says why |
| **PROVISIONAL** | not INCOMPLETE, and a degrading source cannot be used, or a stale cache (> 30 days) was used, or parcel coverage < 80%, or a rule's quote was not found (built-in or client workbook); affected parcels are capped | given, with the reasons listed in the status banner |
| **COMPLETE** | none of the above | given |

"Cannot be used" means failed, not covered or suspect. The exact rules, boundaries and examples are in
[METHODS.md section 6.1](METHODS.md#61-how-the-result-status-complete--provisional--incomplete-is-decided).

Before v0.5, a failed parcel query or a ring outside the county produced "Do not proceed - Preclusive Zoning"
(TEST_REPORT.md, bug B1). That turned *no data* into *a negative finding*. INCOMPLETE now separates the two.

What a user can rely on in each case:
- **Do not pursue** is only ever based on a test that ran.
- **Pursue** means every test ran and passed, except those named in the parcel's conditions.
- **Unresolved** always names the missing fact and the next step.

## 4. Conflicting or untrustworthy data

| Conflict | Rule | Why |
|---|---|---|
| Sheet value vs supplement | sheet wins; the conflict is reported | the sheet is the client's current input |
| Zoning layer vs assessor record, **same outcome** (e.g. A-2 by right vs R-2 CUP) | parcel stays, the harder path (CUP, Level 4) is assumed, a condition asks County Planning to confirm | both allow a tower; the safe assumption only affects the level |
| Zoning layer vs assessor record, **different outcome** (one forbids) | Unresolved: "confirm district" | the data cannot decide; a person must |
| Reviewer override vs both | override wins, cited as input evidence with its source | a person checked the official map |
| Input ground vs USGS (> 20 ft) | input used; conflict reported | the client's SCIP value; the difference may mean a coordinate error |
| Parcel vs city limit (split) | each part governed by its own jurisdiction; base only in the assigned part | zoning applies to the land in each jurisdiction |
| Ordinance text vs knowledge base | quote re-verified every run; unverified -> PROVISIONAL | the KB is checked against the source text, not trusted |
| FCC status codes | dismantled / terminated / cancelled / dismissed / withdrawn not counted, but listed for reconciliation | DA training rule |

Found on real data: in 43986, parcels M, N and P (two of them the client's SCIP picks) are R-2 in the county zoning
layer and A-2 in the assessor record. Both allow a tower, so they stay Pursue under the CUP path, with a note to
confirm the district.

## 5. Human input: what a person must supply

The report's **Human input needed to finalise** table lists every fact no public source holds. For each fact it
gives who can supply it, how many Unresolved parcels the answer could decide, and how to obtain it. Typical items:

| Fact | Who | How it re-enters the audit |
|---|---|---|
| Oakland district of each parcel | City Clerk (paper map) | fill-in workbook, sheet "Parcel questions" (or the zoning map file in `client_data/<id>/zoning_map/`); re-run |
| Whether a cellular tower is a "radio tower" special use (Oakland) | Zoning Official | fill-in workbook, sheet "Site values" |
| District where layer and record disagree | County Planning | fill-in workbook, sheet "Parcel questions" |
| RF tolerance for lower ground | RF engineering | decides the RF-tolerance Unresolved parcels |
| Client policy on floodplain / wetlands | Tinlam | decides flood-only Unresolved parcels |
| Guy-anchor easements | landowner | decides anchor Unresolved parcels |
| Road access / frontage | ring drive | site-wide open item |
| Council Bluffs chapters the host blocks (15.30, 15.02) | person with a browser | `data/ordinances` + KB |
| Missing source after an outage | re-run later, or check by hand | automatic on re-run |

Since v0.6 every item above is answered without editing code or YAML: files go into `client_data/` folders and
answers into the generated fill-in workbook (`client_data/<id>/<id>_fill_in.xlsx`). The report's **What to supply
next** table says where each item comes from and where it goes. Client data wins over public data and tool
defaults, and is listed in **Client-supplied data used in this report**. An answer without a source is not used,
and the report says so. A client zoning-rules workbook is used only with `filled_by`, and each of its quotes is
checked against the ordinance file supplied. Guide: [CLIENT_DATA.md](CLIENT_DATA.md). Since v0.7 the same can be done in the local app
(`Start Desktop Audit app.bat`): it lists the missing items per site, and checks each upload before storing it, so a
file the generator could not read is refused at upload time, with the reason.

Every override must name its source (`load_overrides` refuses one without). (`inputs/overrides.yaml` still works; the workbook wins where both give a value.) An override that matches no parcel is
warned. Overrides show in the report as input evidence, so a reader can tell a reviewer's fact from public data.

## 6. Interrupted runs

- `output/<id>/run_status.json` holds the stage (`fetch+analyse`, `maps`, `report`, `complete`, `failed`,
  `interrupted`), the error, and a hash of the inputs.
- `--resume` skips sites whose last run completed with the **same** inputs. Changed inputs (sheet, supplement,
  override) are re-run.
- Every API answer is cached the moment it arrives, so a re-run does not fetch again. `--mode offline` replays a
  run exactly.
- The report, summary and trace are written to temporary files and moved into place only when complete. An
  interrupted run never leaves a half-written report that looks finished.

## 7. Traceability: from a sentence in the report to the raw data

```
Report sentence  "[E14]"  ->  Evidence appendix row E14 (clickable)
   -> kind / source URL / query or section / retrieval date / quote
   -> trace.json  evidence.E14.raw = data/cache/<sha1>.json   (the exact response this run read)
   -> trace.json  parcels[i].statements + evidence ids          (which statement used it)
   -> trace.json  manifest: code version (git), cache mode, input file/sheet/row, supplements, overrides
```

- **Input facts** cite the sheet row, or the client document for a supplement, or the reviewer's source for an
  override.
- **Dataset facts** cite the layer URL, the query, the feature count, the retrieval date and the raw response file.
- **Ordinance rules** cite the section, the PDF page and the verbatim quote, which is re-found in the source on
  every run.
- **Derived facts** state their formula in the Assumptions section and in the parcel note (ground -> RAD -> tower).
  The "Run record" evidence item gives the code version.

Re-running with `--mode offline` on the same commit gives the same report. That is how a reviewer reproduces a
result.

## 8. When a result is wrong: triage and response

1. **Locate the claim.** Find the parcel and statement in `trace.json` (or follow the E# links in the report).
2. **Check in this order:**

| Layer | Question | Where to look | Typical fix |
|---|---|---|---|
| Input | Is the row right (coordinates, RAD, radius, ground)? | manifest.input; header | correct the sheet / supplement |
| Data | Did the source say this? | evidence raw file; source status | re-fetch (`--mode refresh`); report to the publisher; override with a source |
| Rule (KB) | Is the ordinance rule right and current? | KB anchor and page; `kb-check` | correct `kb/*.yaml`; the anchor check proves the quote |
| Code | Was the rule applied correctly to the geometry? | re-run offline; reproduce in a synthetic test | fix the code |
| Interpretation | Is it a judgement call (e.g. "radio tower")? | statements marked Interpretation | make it an open item rather than a conclusion |

3. **Fix with a test.** Add a test that fails on the wrong behaviour (tests/test_analysis_edge.py has the
   synthetic-site builder), fix the cause, and run the whole suite, including the regression on the five
   calibration sites.
4. **Tell the user** which layer was wrong, which reports are affected (any site whose trace cites the same
   evidence or rule), and what changed. Record it in HISTORY.md.
