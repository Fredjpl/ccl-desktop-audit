# Processing flow

How one tranche row becomes a Desktop Audit: which checks it passes, which functions run, what each produces,
and which path each kind of input takes. Error handling for every step is in
[FAULT_TOLERANCE.md](FAULT_TOLERANCE.md); the tests that cover each step are in [TEST_REPORT.md](TEST_REPORT.md).

## 1. Overall flow

(Rendered copies for viewers without Mermaid: [img/flow_overall.png](img/flow_overall.png),
[img/flow_parcel.png](img/flow_parcel.png).)

```mermaid
flowchart TD
    A[Tranche sheet .xlsx] --> B{"load_rows: header check<br/>(required columns present?)"}
    B -- no --> B1[Stop: InputError names the missing columns]
    B -- yes --> C["Per row: blank required cell?<br/>fill only from supplements.yaml (sourced)"]
    C --> D{"Row validation<br/>numeric, ranges, US coords, swapped lat/lon,<br/>plausible radius / RAD, duplicate id"}
    D -- fails --> D1["Row rejected with reason, logged, exit code 1 if it was requested"]
    D -- ok --> E["--resume: same inputs already complete?"]
    E -- yes --> E1[Skip site]
    E -- no --> F["pipeline.run(row, overrides)"]

    subgraph FETCH ["Data collection: all 10 sources queried at the same time (each isolated; failure recorded, never fatal)"]
      F --> G1[County parcels]
      F --> G2[City limits]
      F --> G3[County zoning + Council Bluffs zoning]
      F --> G4[Building footprints]
      F --> G5[FEMA flood, NWI wetlands]
      F --> G6[FAA airports]
      F --> G7[FCC ASR towers]
      F --> G8[USGS ground samples]
    end
    G1 & G2 & G3 & G4 & G5 & G6 & G7 & G8 --> H["Source status per source:<br/>live / cache / stale cache / failed"]
    H --> I["Coverage check:<br/>share of ring with county parcels"]

    subgraph ANALYSE ["Per-parcel analysis (analysis.analyse_one) - see section 2"]
      J[Jurisdiction + straddle check]
      J --> K[District: layer vs record vs reviewer override]
      K --> L[Use permission from the knowledge base]
      L --> M["Fit: setback, separation, flood/wetland, guy anchors"]
      M --> N[Disposition: Pursue / Unresolved / Do not pursue]
    end
    I --> J
    N --> O["Existing-site ground (input, else USGS)<br/>target AMSL = ground + RAD"]
    O --> P["Per-candidate tower height (SCIP formula),<br/>re-test parcel at its own height (max 3 rounds)"]
    P --> Q["_degrade: cap conclusions at what the data supports<br/>(failed source => Unresolved / 'not checked')"]
    Q --> R{"Completeness"}
    R -- critical source failed or ring mostly outside data --> R1["INCOMPLETE: no recommendation"]
    R -- some check could not run --> R2["PROVISIONAL"]
    R -- all checks ran --> R3["COMPLETE"]
    R1 & R2 & R3 --> S["_site_level: jurisdictions, levels,<br/>open items, recommendation"]
    S --> T[ranking.rank: primary pursuit candidates]
    T --> U[3-landlord check / exhaust risk]
    U --> V[maps.render_all]
    V --> W["report.build -> .docx (status banner, human-input table,<br/>source status, evidence with links)"]
    W --> X["summary.json + trace.json + run_status.json"]
```

## 2. Per-parcel decision

```mermaid
flowchart TD
    P0[Parcel intersecting the ring] --> J0{"Where is most of its in-ring area?"}
    J0 -- city with KB file --> J1[City rules]
    J0 -- unincorporated --> J2[County rules]
    J0 -- city without KB file --> J3["Unresolved: obtain that city's ordinance"]
    J1 & J2 --> S0{"Split by a city limit?<br/>(minor part >= 0.05 ac and >= 2%)"}
    S0 -- yes --> S1["Base search limited to the assigned jurisdiction's part;<br/>condition names the other jurisdiction"]
    S0 -- no --> D0
    S1 --> D0{"District known?"}
    D0 -- reviewer override --> D1[Use override, cite its source]
    D0 -- layer and record agree / only one --> D2[Use it]
    D0 -- layer and record disagree --> D3{"Same permission outcome?"}
    D3 -- "both allow (by right vs CUP)" --> D4["Harder path (CUP) + condition"]
    D3 -- one forbids --> D5["Unresolved: confirm district"]
    D0 -- none --> D6["Unresolved: district unknown"]
    D0 -- "city with no zoning GIS (Oakland)" --> D7["Unresolved: district + 'radio tower' interpretation<br/>(M-1 override -> by right)"]
    D1 & D2 & D4 --> R0{"Use permission at this tower height"}
    R0 -- not listed / over city cap --> X1["Do not pursue (prohibition)"]
    R0 -- by right --> F0
    R0 -- conditional --> F0
    F0{"In-ring area >= 0.05 ac?"} -- no --> X2["Do not pursue (sliver)"]
    F0 -- yes --> F1{"Base fits setback?<br/>(fall distance, else yard + fall-zone letter)"}
    F1 -- no --> X3["Do not pursue (no room)"]
    F1 -- yes --> F2{"Separation from dwellings / structures"}
    F2 -- "fails, county" --> X4["Do not pursue"]
    F2 -- "fails, Council Bluffs" --> U1["Unresolved (board may reduce)"]
    F2 -- ok --> F2b{"Client rules: far enough from listed districts / other towers?"}
    F2b -- "no room left" --> X5["Do not pursue"]
    F2b -- "only the tower being replaced in the way" --> U4["Unresolved (ask the city)"]
    F2b -- "ok / no such rule" --> F3{"Buildable area outside flood / wetland?"}
    F3 -- none --> U2["Unresolved (client flood policy)"]
    F3 -- partly --> C1["Condition: keep compound out"]
    F3 -- yes --> F4
    C1 --> F4{"Guyed (> 300 ft)? anchors fit on owner's land?"}
    F4 -- no --> U3["Unresolved (anchor easement)"]
    F4 -- "yes / not guyed" --> OK["Pursue (with conditions)"]
    OK --> H0{"Height at own ground differs?"}
    H0 -- yes --> H1["Re-test at that height;<br/>fails only because ground is lower -> Unresolved (RF question)"]
```

## 3. Steps, functions and checks

| # | Step | Function | Input -> output | Checks / analysis |
|---|---|---|---|---|
| 1 | Load sheet | `inputs.load_rows` | xlsx -> `SiteRow`s + rejection list | required columns; numeric; lat/lon range; US bounds; swapped lat/lon; positive longitude; radius 100-26,400 ft; RAD <= 2,000 ft; duplicate id; blank id |
| 2 | Fill blanks | `inputs.load_rows` + `supplements.yaml` | blank cell -> sourced value | only blank cells; sheet value wins; conflict reported |
| 3 | Reviewer facts | `inputs.load_overrides` | `overrides.yaml` -> per-parcel facts | every fact must name its source |
| 3b | Client data | `client_data.read_answers`, `client_data.load_rules` | fill-in workbook + zoning-rules workbooks -> answers, site values, generic jurisdictions | answers need a source; rules need `filled_by`; quotes verified against the supplied ordinance files |
| 4 | Ring | `geo.ring` | lat, lon, radius -> UTM ring | - |
| 5 | Fetch layers | `pipeline._parallel` runs `arcgis.query` x8, FCC ASR and the USGS grid at the same time; `pipeline._fetch` then registers each answer in a fixed order | ring -> features + evidence + source status | schema (drops unpublished fields); paging; truncation; payload shape; retries; cache freshness; circuit breaker (host-level failures only) |
| 6 | Towers | `fcc_asr.towers_near` | point -> registrations within 2 mi | status split; gone registrations kept apart |
| 7 | Ground samples | `elevation.sample_ring` -> `elevation.elev_many` | ring -> grid elevations | cached points reused; the rest in one 3DEP batch request (falls back to 16 parallel EPQS point queries); no-data values rejected; share of answers |
| 7b | County, city, client layers | `pipeline._place_lookup`, `pipeline._apply_place_and_client_layers`, `client_data.load_layer` | Census county / places; files in `client_data/` -> replace the public layers | outside Pottawattamie: Census city limits, building layer "not covered", county rules from the client; file errors reported, never fatal |
| 8 | Coverage | `pipeline._coverage` | parcels vs ring -> share | < 80% open item; < 30% INCOMPLETE |
| 9 | Parcel analysis | `analysis.analyse_one` | parcel -> `ParcelResult` | section 2 |
| 10 | Letters | `analysis._assign_letters` | results -> letters | same owner = same letter; clockwise from north |
| 11 | Airports | `analysis.airport_flags` | airports -> flags | > 200 ft notice; 100:1 / 25:1 surfaces |
| 12 | Base ground | `pipeline._base_ground` | input or USGS -> target AMSL | input vs USGS conflict (> 20 ft) |
| 13 | Per-candidate height | `pipeline._per_candidate_height` | candidate ground -> RAD, tower, re-test | all candidates' ground in one batch first; SCIP formula; 3 rounds; RF-tolerance Unresolved; elevation concern (> 30 ft lower) |
| 14 | Degrade | `pipeline._degrade` | source status -> capped dispositions, completeness | see FAULT_TOLERANCE.md section 3 |
| 15 | Site level | `pipeline._site_level` | results -> jurisdictions, open items, recommendation | INCOMPLETE -> no recommendation |
| 16 | Ranking | `ranking.rank` | Pursue parcels -> ordered landlords | tower already on parcel x0.6; public owner flagged |
| 17 | Candidate count | `pipeline._candidate_count` | -> exhaust-risk note | fewer than 3 landlords |
| 18 | Maps | `maps.render_all` | ctx -> PNGs | label collision; tiles optional (map still drawn without basemap) |
| 19 | Report | `report.build` | ctx + maps -> .docx | link targets resolved; unlinked codes unwrapped |
| 19b | What to supply next | `client_data.needs`, `client_data.write_workbook`, `client_data.write_rules_template` | ctx -> to-do list in the report; fill-in workbook (answers carried over); zoning-rules templates | each item: what, why, where to get it, what to provide, where to put it |
| 20 | Outputs | `cli._run_site`, `trace.build`, `profile` | -> summary.json, trace.json, run_status.json, profile.json; batch profile_report.md | atomic writes; locked .docx message; `--jobs N` runs sites in N processes |

## 4. Paths by kind of input

Each row lists what is different for that input; everything else follows the overall flow.

| Input situation | Example | Extra checks / branches | What the user gets |
|---|---|---|---|
| A. Ring wholly in unincorporated county | 35820, 34659 | county districts (layer + record cross-check); fall-distance setback with fall-zone-letter fallback; county separation from all buildings | COMPLETE; Level 2 by right where the cap allows |
| B. Ring in Council Bluffs | 35482 | city cap 200 ft; CUP in every district (Level 4); dwelling setback = tower height, but the board may reduce it -> Unresolved, not excluded; city chapters not captured listed as open items | COMPLETE; Level 4 |
| C. Ring split county / city | 37954, 43986 | jurisdiction per parcel by majority of its in-ring area; straddle check; one zoning section per jurisdiction | COMPLETE; level per jurisdiction |
| D. City with rules but no zoning GIS | Oakland in 43986 | rules from KB; district unknown -> Unresolved with M-1 (Level 2) and special-use (Level 4) paths; a district from the fill-in workbook (or overrides.yaml) decides the parcel | Unresolved parcels + "request the zoning map" in Human input needed |
| E. City not in the knowledge base | any other city | parcel Unresolved: "obtain the ordinance"; a zoning-rules workbook is generated in client_data/_shared/zoning_rules/ - once filled, the city is analysed like a built-in one | open item per city; "What to supply next" |
| F. Blank required cell | 43986 radius | filled from supplements.yaml with its source, else the row is rejected | header and evidence show the fill |
| G. Existing ground given / not given | 43986 given (1,268 ft) | given: conflict check vs USGS; not given: USGS at ring centre | target AMSL and per-candidate heights |
| H. Tall tower | 35820 (455 ft) | > 200 ft: FAA notice; > 300 ft: guyed, anchor room on owner's land; CB cap | Unresolved where anchors do not fit |
| I. Ring outside the county data | 34620 (Jesup, IA) | coverage 0% -> INCOMPLETE | no recommendation; reason stated |
| J. Ring partly outside (river / state line) | synthetic test | coverage < 80% -> open item "parcels for part of the ring" | PROVISIONAL |
| K. Parcel split by a city limit | synthetic test | base only in the assigned jurisdiction's part; other part named; Unresolved if the assigned part fails but the other part is >= 0.25 ac | condition or open item |
| L. Zoning sources disagree | 43986 parcels M, N, P (layer R-2, record A-2) | same outcome -> harder path + condition; different outcome -> Unresolved | condition or open item |
| M. Reviewer facts supplied | overrides.yaml | override wins, cited as input evidence; unused override warned | updated dispositions on re-run |
| N. A source fails | any | see FAULT_TOLERANCE.md: capped dispositions, status banner, source table | PROVISIONAL or INCOMPLETE |
| O. Run interrupted / file locked | batch runs | run_status.json records the stage; `--resume` continues; locked .docx keeps the new file as `.new.docx` | clear message, nothing half-written |
| P. Ring outside Pottawattamie County | 36565 (Woodbury County, Sioux City) | Census names county and city; INCOMPLETE until parcels are supplied, and while half the ring has no zoning rules; building layer "not covered" | "What to supply next": parcels, the city's rules workbook, buildings |
| Q. Client supplied files / answers | any | client file replaces the public layer; answers replace sheet values, defaults and desk findings | "Client-supplied data used in this report" |
| R. Client uses the local app | any | upload checked before it is stored (readable, polygons, a district column for zoning maps, covers this site's ring); answers checked as they are typed (source required, numbers, allowed values); generate runs `da.cli generate` in its own process | the same report; the page shows built-in vs missing data and what each upload replaced |
