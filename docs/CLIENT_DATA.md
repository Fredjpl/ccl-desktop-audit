# Adding your own data (for users who do not write code)

Each Desktop Audit says what it could not find. This guide shows how to supply the missing data and generate the
report again. You never edit code, YAML or settings files.

## 1. The app (easiest)

Double-click **`Start Desktop Audit app.bat`** in the main folder. Your browser opens on the app. Keep the black
window open while you work; close it to stop the app. The app runs on this computer only and sends nothing anywhere.

1. **Choose a site** on the left (type its number in the search box) and click **Generate report**. The first run of
   a site fetches public data and can take a minute; later runs take seconds.
2. **Read the page.**
   - The top shows the result (Complete / Provisional / Incomplete), the recommendation, and **Download report**.
   - **What the report still needs from you**: one card per missing item, with why it matters, where to get it and
     what to provide.
   - **Data for this site**: every kind of data with its status. *Built in* means the tool already has it: there
     is nothing to upload. *Needed* means a card above asks for it.
3. **Supply each item on its card.**
   - **A file**: drop it on the card, or click to choose it. Pick *This site only* or *Every site it covers* (for
     example a whole county's parcels). The app checks the file at once and says *Accepted* (with what it found:
     number of parcels, columns used, how many shapes are at this ring) or *Not accepted* and why. A refused file is
     not stored.
   - **Zoning rules for a city or county the tool does not know**: upload the ordinance, download the rules
     template, fill it in Excel, and upload it (section 5).
   - **A question** (district, guy anchors, RF, field visit ...): click *Answer it below*, type the answer and its
     source, click *Save*. An answer without a source is refused.
4. **Generate again.** A yellow note reminds you when you have added data since the last report. Repeat until the
   card list says *Nothing is missing*.

**Your files** lists everything you have supplied, with the result of its check. *Remove* takes a file out of use
(it is moved to `client_data/_removed/`, not deleted). *Answers as Excel* downloads the same answers as a workbook.

What the app checks is whether a file **can be used**: readable, polygons (areas), the right columns, at this
site. It does not check whether the content is **true**: the report takes your data as correct and cites it as
yours. Use files from the issuing office where you can.

## 2. Without the app: folders and Excel

1. **Generate the report.** Double-click `Generate report.bat` in the main folder and type the site number(s),
   e.g. `36565`. (Command line: `python -m da.cli generate --xlsx "inputs/Tinlam Tranche Release.xlsx" --ids 36565`.)
2. **See what is missing.** Each report has a **What to supply next** table, and its status box points to the same
   list. Each row says:
   - what is missing;
   - why it matters;
   - where to get it;
   - what to provide;
   - where to put it.

   The same list is in `client_data/TI-OPP-xxxxx/TI-OPP-xxxxx_fill_in.xlsx`, sheet **Start here**.
3. **Get the data.** Use a field visit, a call to the planning office, the county GIS download page, or RF
   engineering.
4. **Put it in place:**
   - files go into the folder named;
   - answers go into the yellow cells of the fill-in workbook, each with its source.
5. **Re-run** (step 1). The new report uses what you supplied and lists all of it in **Client-supplied data used in
   this report**. The workbook is refreshed: your answers stay, and solved items drop off the list.

## 3. Where things go

```
client_data/
  README.txt                         short version of this guide
  TI-OPP-36565/                      one folder per site (created on its first run)
    TI-OPP-36565_fill_in.xlsx        what is missing + cells for your answers
    parcels/        city_limits/     zoning_map/     buildings/     ordinances/
  _shared/                           data that covers many sites
    parcels/  city_limits/  zoning_map/  buildings/  ordinances/
    zoning_rules/                    one workbook per city / county whose rules the tool does not have
```

Each folder has a `_WHAT_GOES_HERE.txt` note. Use `_shared/` for data that covers several rings, such as a
whole county's parcels; the tool uses only the part near each ring.

**Map files accepted:**
- GeoJSON (`.geojson`);
- Shapefile: the `.shp` with its `.dbf` and `.prj` next to it, or all of them in one `.zip`;
- KML / KMZ (Google Earth).

No GIS software is needed to supply them. Column names are matched automatically. For example, a parcel number can
be called `PIN`, `PARCELID`, `Parcel_Number` or `APN`; an owner `OWNER` or `OwnerName`; a zoning district `ZONING`
or `ZoneCode`. The report says which column it used for what.

## 4. The fill-in workbook

| Sheet | What you enter | Examples |
|---|---|---|
| Start here | nothing; it is the to-do list | - |
| Site values | a value that replaces the tranche sheet or a tool default | ground elevation, ring radius, RAD, a fixed tower height, compound size, floodplain policy, Oakland 'radio tower' interpretation |
| Parcel questions | the answer to an open question on one parcel | district from the official map, guy-anchor easement (Yes/No), RF accepts the lower antenna (Yes/No), Board of Adjustment relief (Yes/No) |
| Field visit | ring-drive results per parcel | exclude this parcel (Yes), road access (Yes/No), a note |

**Every answer needs a source.** Examples: "County zoning map PDF, 2026-11", "RF email J. Smith 2026-12-01",
"Ring drive A. Lee 2026-12-04". An answer without a source is not used. The report says so in the list of items it
could not use.

## 5. Zoning rules for a city or county the tool does not know

When a ring lies in a jurisdiction with no built-in rules (for example Sioux City), the tool leaves a workbook in
`client_data/_shared/zoning_rules/`, e.g. `City of Sioux City.xlsx`. To fill it:

1. Save the ordinance (PDF, TXT or HTML) in `client_data/_shared/ordinances/`. Name the file on the
   **Jurisdiction** sheet (`ordinance_files`). Also fill `filled_by`: who filled the workbook, and when.
2. **General rules** sheet: height limit, setback and separations. Write each as feet (`50`), tower height (`H`)
   or a percentage of it (`110%H`). Give the section and a quote copied word for word.
3. **Districts** sheet: one row per district:
   - towers allowed? (By right / Conditional / By right up to a height / Not allowed);
   - the section;
   - the quote, word for word;
   - last column, "Keep towers away from this district?": write `Yes` for each district the ordinance keeps towers
     away from (e.g. "200 feet from any residential district"). The distance goes in `separation_districts` on the
     General rules sheet. `separation_towers` there is the distance from other FCC-registered towers.

When the report is generated, every quote is searched for in the ordinance file. A quote that is not found is
marked "not verified" in the report. A workbook without `filled_by` is not used.

Do not type rules from memory: the report cites them as the jurisdiction's rules.

## 6. What you supply wins

| You supply | It replaces | Shown in the report as |
|---|---|---|
| a parcel file | the county's public parcel layer (for that ring) | Data source status: "client file"; an input evidence item with file name, coordinate system, columns used, file fingerprint |
| a city-limits file | the county municipal layer / US Census places | the same |
| a zoning map file | the public zoning layers (the parcel record's zoning field is still cross-checked; a disagreement is flagged as before) | district source "client zoning map" |
| a building file | the county building footprints | the same |
| a district answer | the zoning layer and the parcel record for that parcel | an input evidence item, cited on the parcel |
| a site value | the tranche sheet / SCIP formula / tool default | "Client-supplied value: ... (replaces ...)" |
| a field-visit exclusion / "no road access" | every desk finding for that parcel (it becomes Do not pursue) | "Client: excluded after the field visit (field visit, <who / date>)" |
| a zoning-rules workbook | "rules unknown" (parcels Unresolved) | a section for that jurisdiction, with each quote's verification |

The older files `inputs/overrides.yaml` and `inputs/supplements.yaml` still work. Where both give a value, the
workbook wins.

## 7. Outside Pottawattamie County

The built-in public data (parcels, zoning, buildings, city limits) covers Pottawattamie County, Iowa. For a ring
elsewhere, the tool:
- names the county and city from the US Census;
- uses Census city limits;
- marks the building layer "not covered", so no separation test counts as passed;
- returns **INCOMPLETE**, with no recommendation, until parcels are supplied. It also stays INCOMPLETE while half
  or more of the ring has no zoning rules.

The fill-in list then names exactly what that county needs, for example for 36565:

| # | What is missing | Where to put it |
|---|---|---|
| 1 | Parcel boundaries for Woodbury County | `client_data/TI-OPP-36565/parcels/` or `client_data/_shared/parcels/` |
| 2 | Zoning rules for City of Sioux City | the ordinance in `_shared/ordinances/`, the filled workbook in `_shared/zoning_rules/` |
| 3 | Road access / frontage of candidate parcels | fill-in workbook, sheet "Field visit" |
| 4 | Building footprints for Woodbury County | `client_data/TI-OPP-36565/buildings/` |

Flood zones (FEMA), wetlands (USFWS), airports (FAA), towers (FCC) and elevation (USGS) are national and work
everywhere.

## 8. When something is not used

The report's **Client-supplied data used** section ends with a "Not used (fix and re-run)" line. The same items
appear on the Start here sheet. Typical reasons:
- the file has no coordinate system: a shapefile without its `.prj`;
- the file holds points or lines instead of polygons;
- a missing source;
- an answer that is not one of the allowed values;
- a rules workbook without `filled_by`;
- an ordinance file named in a workbook but not found in the folder.

If a report is open in Word while you re-run, the new one is saved as `...Desktop_Audit.new.docx`. Close Word and
run again.
