# The local app: decisions, trade-offs and next steps

Moved out of ARCHITECTURE.md (section f) to keep that note within two pages.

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
| A new tranche sheet is opened from the app (v0.8): checked by the same loader as the CLI before it is kept; a sheet of the same name is moved to `inputs/_replaced/` | the evaluation sheet can be opened during a live review without the command line | the loader accepts renamed headers and units, but a sheet with no latitude / longitude / radius column is refused, never guessed |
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
4. An automated browser test of the page (Playwright), once installing it is approved.
5. A map preview of an uploaded file over the ring, so the client sees it landed in the right place.
