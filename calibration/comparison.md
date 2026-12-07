# Calibration comparison

Generated audits vs. the client's human audits for the five calibration sites. The human audits are a reference, not ground truth - the client confirmed that the 35820 audit contains human errors. Each difference states which result the evidence supports. Generated facts trace to `calibration/<site>/summary.json` and the Evidence appendix of each .docx; human facts trace to `calibration/baselines/<site>.yaml`, a transcription of the human .docx.

## Site-level results

| Site | Ring / RAD (sheet) | Tower ht: existing ground / Pursue range | Jurisdictions (share) | Recommendation | Level | Pursue / Unres. / Do not | Landlords with Pursue | Human: rec. / levels |
|---|---|---|---|---|---|---|---|---|
| TI-OPP-35820 | 3,281 / 450 ft | 455 / 430-550 ft | Pottawattamie County (unincorporated) 100% (A-2 100%) | Proceed to SCIP | county 2 | 26 / 2 / 11 | 10 | Proceed to SCIP / county none |
| TI-OPP-34659 | 3,281 / 270 ft | 275 / 275-380 ft | Pottawattamie County (unincorporated) 100% (A-4 52%, A-2 48%) | Proceed to SCIP | county 2 | 27 / 3 / 7 | 12 | Proceed to SCIP / county none |
| TI-OPP-35482 | 779 / 125 ft | 130 / 135-200 ft | City of Council Bluffs, IA 100% (R-1 81%, A-2 19%) | Proceed to SCIP | council bluffs 4 | 6 / 10 / 4 | 6 | Proceed to SCIP / council bluffs none |
| TI-OPP-37954 | 979 / 120 ft | 125 / 125-215 ft | Pottawattamie County (unincorporated) 21% (R-2 100%); City of Council Bluffs, IA 79% (R-1 97%, R-3 3%) | Proceed to SCIP | county 4, council bluffs 4 | 10 / 14 / 69 | 9 | Proceed to SCIP / council bluffs 3, county 4 |
| TI-OPP-43986 | 3,281 * / 215 ft | 220 / 235-325 ft | Pottawattamie County (unincorporated) 59% (R-2 96%, A-2 4%); City of Oakland, IA 41% | Proceed to SCIP | county 4, oakland 4 | 25 / 92 / 188 | 14 | Proceed to SCIP / oakland 4, county 3 |

\* ring radius blank in the tranche sheet; filled from the client's DA/SCIP (`inputs/supplements.yaml`).

## TI-OPP-35820 - against the human audit (2024-05-30, `Tinlam_Desktop Audit -TI-OPP-35820 w Zoning.docx`)

| Item | Human audit | Generated audit | Agree? | Which the evidence supports |
|---|---|---|---|---|
| Ring / RAD | 3281 / 450 ft | 3,281 / 450 ft | yes | Generated uses the tranche sheet (the input of record). |
| Recommendation | Proceed to SCIP | Proceed to SCIP | yes | See parcel results below. |
| Existing relo tower | 480' guyed tower owned by Omaha Cellular Telephone Company (1004578) | 495' tower, Omaha Cellular Telephone Company (ASR 1004578) | check | FCC ASR weekly bulk file; an unregistered tower cannot appear in it. |
| Share - Pottawattamie County (unincorporated) | 100% | 100% | yes | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - Pottawattamie County (unincorporated) | none given | 2 | - | County text: towers are by right up to the district cap (A-2/A-3 500 ft, R 100 ft) - Level 2; conditional use above the cap or in A-4 - Level 4 on the brief's scale (the client template calls a typical CUP Level 3). The level shown is the easiest path for a Pursue parcel. |
| Constructed/granted towers within 2 mi | 1 | 1 (1 constructed + 0 granted) | yes | Generated: FCC ASR weekly file on the run date, counting Constructed and Granted (as the DA training says: 'If it says terminated or canceled, do not count it'). |

### Parcels named in the human audit

| Human ltr | Human owner / PIN | Current county record | Generated ltr / disposition | Generated pursuit rank | Note |
|---|---|---|---|---|---|
| A | BLUE SPRUCE FEEDLOTS INC / 754124300001 | BLUE SPRUCE FEEDLOTS INC | S / Pursue | 2 of 10 | + other properties |
| B | APPLEGATE DONALD-LADONNA TRUST / 754124400001 | APPLEGATE, DONALD-LADONNA TRUST | C / Pursue | 3 of 10 | + other properties |
| C | SKYVIEW FARMS LTD / 754019300003 | SKYVIEW FARMS LTD | D / Pursue | 8 of 10 | match |
| D | BIGGS RUSSELL L-KAREN L / 754124400004 | BIGGS, RUSSELL L-KAREN L | B / Do not pursue | - | match |
| E | DONALD C ECKMAN / 754124400003 | MERRICK, CHRIS | A / Do not pursue | - | owner differs (county record read on the run date) |
| F | DOYLE LAND LLC / 754123400007 | DOYLE LAND LLC | R / Unresolved | - | match |
| G | BARBARA L SCHORSCH / 754123400008 | SCHORSCH, BARBARA L | N / Pursue | 9 of 10 | + other properties |
| H | ERIC & HEATHER MAUER / 754125100001 | WILLIAMS, AUSTIN BRADLEY-TEEGAN RENEE | O / Do not pursue | - | owner differs (county record read on the run date) |
| I | CHRISTOPHER MICHAEL & REBECCA LEANN HANSEN / 754125100003 | WHITE, COLTON F | M / Unresolved | - | owner differs (county record read on the run date) |
| J | JERRY B & CAROLYN L DYKE TRUSTS / 754125100002 | DYKE, NICHOLAS B | P / Do not pursue | - | match |
| K | M&K FOX RIDGE LLC / 754125200001 | M & K FOX RIDGE LLC | H / Pursue | 1 of 10 | existing tower on property; + other properties |
| L | VORTHMANN LEGACY FARMS LLC / 754030100001 | VORTHMANN LEGACY FARMS LLC | E / Pursue | 7 of 10 | + other properties |
| M | JOHN S & RAMONA L CROOKHAM TRUST / 754125100005 | SOMERS, WILLIAM C-COLLEEN S TRUST | K / Pursue | 10 of 10 | owner differs (county record read on the run date); + other properties |
| N | SUNNY RIDGE FARMS LTD / 754125300001 | SUNNY RIDGE FARMS LTD | J / Pursue | 4 of 10 | match |
| O | NIDA CORP / 754125300002 | NIDA CORP | I / Pursue | 6 of 10 | + other properties |
| P | DOUGLAS A & JOYCE C CLARK / 7541254000012 | CLARK, DOUGLAS A-JOYCE C | G / Pursue | 5 of 10 | human PIN typo (7541254000012 -> 754125400002) |

The generated audit lists every parcel intersecting the ring (39); 24 are not named in the human audit (often further parcels of owners the human grouped as '+ other property', or small residential lots the human did not list).

### Errors visible in the human audit itself

- Client confirmed (e-mail 2026-12-02) that this audit contains human errors and must not be used as a golden set.
- PIN for parcel P has 13 digits (7541254000012) - likely 754125400002.
- Wetlands section left 'Pending'.
- Cites the older ordinance copy zoning_ordinance_39864.pdf.

## TI-OPP-34659 - against the human audit (2024-05-30, `Tinlam_Desktop Audit -TI-OPP-34659 COMPLETE.docx`)

| Item | Human audit | Generated audit | Agree? | Which the evidence supports |
|---|---|---|---|---|
| Ring / RAD | 3281 / 270 ft | 3,281 / 270 ft | yes | Generated uses the tranche sheet (the input of record). |
| Recommendation | Proceed to SCIP | Proceed to SCIP | yes | See parcel results below. |
| Existing relo tower | 450' guyed tower owned by American Tower (1207232) | 470' tower, SpectraSite Communications, LLC. through American Towers, LLC. (ASR 1207232) | check | FCC ASR weekly bulk file; an unregistered tower cannot appear in it. |
| Share - Pottawattamie County (unincorporated) | 100% | 100% | yes | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - Pottawattamie County (unincorporated) | none given | 2 | - | County text: towers are by right up to the district cap (A-2/A-3 500 ft, R 100 ft) - Level 2; conditional use above the cap or in A-4 - Level 4 on the brief's scale (the client template calls a typical CUP Level 3). The level shown is the easiest path for a Pursue parcel. |
| Constructed/granted towers within 2 mi | 1 | 2 (1 constructed + 1 granted) | NO | Generated: FCC ASR weekly file on the run date, counting Constructed and Granted (as the DA training says: 'If it says terminated or canceled, do not count it'). No boundary or retired registration explains the gap; the human list may be incomplete. |

### Parcels named in the human audit

| Human ltr | Human owner / PIN | Current county record | Generated ltr / disposition | Generated pursuit rank | Note |
|---|---|---|---|---|---|
| A | FREDERICK E & BARBARA M SCHMIDT / 774303400003 | SCHMIDT, BARBARA M | Q / Pursue | 1 of 12 | existing relo tower; + other property |
| B | RICHARD & ALICE GOODELL / 774302300003 | not intersecting the ring | - | - | + other properties |
| C | JEFFREY L & KATHLEES R MORGAN TRUST / 774303400002 | MORGAN, JEFFREY L-KATHLEEN R TRUST | C / Pursue | 3 of 12 | + other properties |
| D | ROGER T MCEVOY / 774310200005 | MCEVOY, ROGER T | M / Pursue | 4 of 12 | match |
| E | DAVID & KATHY J DAWSON / 774310200002 | DAWSON, DAVID-KATHY J | J / Pursue | 2 of 12 | match |
| F | JEFFERY L & BEVERLY J ROCKWELL / 774311100001 | ROCKWELL, JEFFERY L-BEVERLY J | H / Unresolved | - | match |
| G | JAMES L & BERNADETTE I EBERT / 774311100002 | EBERT, JAMES L-BERNADETTE I | F / Pursue | 10 of 12 | match |
| H | MJG TRUST / 774311100004 | M J G TRUST | L / Pursue | 9 of 12 | match |
| I | RBR FARMS LLC / 774310200004 | R B R FARMS LLC | K / Pursue | 8 of 12 | owner differs (county record read on the run date) |
| J | JOYCE E SCHMIDT / 774310100006 | SCHMIDT, JOYCE E | O / Pursue | 5 of 12 | match |
| K | J-J WITT LLC / 774310100004 | J-J WITT LLC | P / Pursue | 11 of 12 | match |
| L | DUANE & SHARON WITT TRUST / 774310100001 | WITT, DUANE-SHARON TRUST | R / Pursue | 12 of 12 | match |
| M | DAVID & AMY WOHLERS / 774303200004 | WOHLERS, DAVID G-AMY L | A / Pursue | 7 of 12 | match |

The generated audit lists every parcel intersecting the ring (37); 25 are not named in the human audit (often further parcels of owners the human grouped as '+ other property', or small residential lots the human did not list).

### Errors visible in the human audit itself

- Cites an older ordinance copy (zoning_ordinance_39864.pdf); the county's GIS links _53666.pdf and the 2026 DA cites _86947.pdf (tower text identical in both).
- No zoning level label (template predates the level scale).
- No per-parcel disposition; 13 parcels listed, all implicitly pursuable.

## TI-OPP-35482 - against the human audit (2024-05-30, `Tinlam_Desktop Audit -TI-OPP-35482 with Zoning.docx`)

| Item | Human audit | Generated audit | Agree? | Which the evidence supports |
|---|---|---|---|---|
| Ring / RAD | 779 / 125 ft | 779 / 125 ft | yes | Generated uses the tranche sheet (the input of record). |
| Recommendation | Proceed to SCIP | Proceed to SCIP | yes | See parcel results below. |
| Existing relo tower | 122' monopole owned by American Towers (unregistered) | no registered structure within 300 ft of ring centre | check | FCC ASR weekly bulk file; an unregistered tower cannot appear in it. |
| Share - City of Council Bluffs, IA | 100% | 100% | yes | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - City of Council Bluffs, IA | none given | 4 | - | CBMC 15.31.020: CUP before the Board of Adjustment in every district. The brief's scale puts CUP at Level 4; the client template calls a 'typical CUP' Level 3 - a labelling difference, not a different path. |
| Constructed/granted towers within 2 mi | 21 | 20 (19 constructed + 1 granted) | NO | Generated: FCC ASR weekly file on the run date, counting Constructed and Granted (as the DA training says: 'If it says terminated or canceled, do not count it'). 4 registration(s) inside 2 mi are now dismissed, terminated - a human count that included them, or was made before the status changed, is higher. 2 live registration(s) sit just outside 2 mi (2.05 mi, 2.16 mi) - the human ASR search uses 3.2 km (1.99 mi) around DMS-rounded coordinates, so boundary towers can fall either way. |

### Parcels named in the human audit

| Human ltr | Human owner / PIN | Current county record | Generated ltr / disposition | Generated pursuit rank | Note |
|---|---|---|---|---|---|
| A | SHARLENE D ANDERSON / 754329326004 | ANDERSON, SHARLENE D | Q / Pursue | 1 of 6 | Preclusive zoning (cannot meet setbacks) |
| B | RANDALL T & CHRISTY L NASH / 754329177010 | NASH, RANDALL T-CHRISTY L | R / Pursue | 3 of 6 | Primary pursuit in A-1 |
| C | DANIEL B & NANCY S STUBBLEFIELD / 754329326001 | not intersecting the ring | - | - |  |
| D | CAIN LYLE EDWARD JR TRUST / 754329326005 | CAIN, LYLE EDWARD JR TRUST | B / Unresolved | - | + other property |
| E | JOHN M SHULL / 754329177006 | SHULL, JOHN M | A / Unresolved | - | Primary pursuit in A-1 |
| F | WILLIAM F & LISA LYN BUHRMAN / 754329327011 | BUHRMAN, WILLIAM F-LISA LYN | G / Pursue | 6 of 6 | match |
| G | PAUL D SMITH / 754329327014 | SMITH, PAUL D | H / Pursue | 4 of 6 | match |
| H | KIMBERLY K LAWLESS / 754329327012 | LAWLESS, KIMBERLEY K | K / Pursue | 5 of 6 | match |

The generated audit lists every parcel intersecting the ring (20); 13 are not named in the human audit (often further parcels of owners the human grouped as '+ other property', or small residential lots the human did not list).

### Errors visible in the human audit itself

- Parcels B and E are marked 'Primary pursuit in A-1', but the recommendation text and the city zoning layer give A-2 for the north part of the ring (there is no A-1 here).
- Only 8 parcels listed; no disposition except parcel A.
- No zoning level label.
- Parcel A (Anderson) is marked 'Preclusive zoning (cannot meet setbacks)', but the footprint test finds ~3.3 ac of the parcel at least 135 ft from every mapped dwelling and 20 ft from its lot lines (generated letter Q, Pursue) - the evidence supports pursuing it, subject to field check.

## TI-OPP-37954 - against the human audit (2024-11-26, `TI-OPP-37954_Desktop Audit_11262024 UPDATED.docx`)

| Item | Human audit | Generated audit | Agree? | Which the evidence supports |
|---|---|---|---|---|
| Ring / RAD | 979 / 120 ft (979' expanded to 1,076' (expansion not in the tranche sheet)) | 979 / 120 ft | yes | Generated uses the tranche sheet (the input of record). |
| Recommendation | Proceed to SCIP | Proceed to SCIP | yes | See parcel results below. |
| Existing relo tower | 180' monopole owned by Alltel Corporation (ASR# 1228914) | 199' mast, Alltel Corporation (ASR 1228914) | check | FCC ASR weekly bulk file; an unregistered tower cannot appear in it. |
| Share - Pottawattamie County (unincorporated) | 40% | 21% | NO | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - Pottawattamie County (unincorporated) | 4 | 4 | yes | County text: towers are by right up to the district cap (A-2/A-3 500 ft, R 100 ft) - Level 2; conditional use above the cap or in A-4 - Level 4 on the brief's scale (the client template calls a typical CUP Level 3). The level shown is the easiest path for a Pursue parcel. |
| Share - City of Council Bluffs, IA | 60% | 79% | NO | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - City of Council Bluffs, IA | 3 | 4 | NO | CBMC 15.31.020: CUP before the Board of Adjustment in every district. The brief's scale puts CUP at Level 4; the client template calls a 'typical CUP' Level 3 - a labelling difference, not a different path. |
| Constructed/granted towers within 2 mi | 18 | 15 (14 constructed + 1 granted) | NO | Generated: FCC ASR weekly file on the run date, counting Constructed and Granted (as the DA training says: 'If it says terminated or canceled, do not count it'). 2 registration(s) inside 2 mi are now dismissed, terminated - a human count that included them, or was made before the status changed, is higher. 3 live registration(s) sit just outside 2 mi (2.04 mi, 2.05 mi, 2.13 mi) - the human ASR search uses 3.2 km (1.99 mi) around DMS-rounded coordinates, so boundary towers can fall either way. |

### Errors visible in the human audit itself

- County section is copied from another county's template: 'Marshall County Emergency Management Office', 641 area-code phone numbers, and 'Special Use Permit in the A1, Agricultural District' while the ring is R-2.
- Says 'south 60%' in Council Bluffs; the county municipal-boundary layer gives about 79% and the parcel records' Council Bluffs zoning field about 77% (radius 979 or 1,076 ft makes <2 pts difference).
- Two level lines (3 and 4) are listed without saying which jurisdiction each belongs to; read in order they make Council Bluffs 3 and the county 4.
- No parcel list or dispositions.

## TI-OPP-43986 - against the human audit (2026-05-02, `TI-OPP-43986 Desktop Audit-with zoning_5.02.26 - MOST RECENT DA DOCUMENT.docx`)

| Item | Human audit | Generated audit | Agree? | Which the evidence supports |
|---|---|---|---|---|
| Ring / RAD | 3281 / 215 ft | 3,281 / 215 ft | yes | Generated uses the tranche sheet (the input of record). |
| Recommendation | Proceed to SCIP | Proceed to SCIP | yes | See parcel results below. |
| Existing relo tower | 250' registered self-support tower owned by Array Digital Infrastructure (ASR 1257292) | 260' ltower, ARRAY DIGITAL INFRASTRUCTURE, INC. (ASR 1257292) | check | FCC ASR weekly bulk file; an unregistered tower cannot appear in it. |
| Share - Pottawattamie County (unincorporated) | listed, no share | 59% | - | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - Pottawattamie County (unincorporated) | 3 | 4 | NO | County text: towers are by right up to the district cap (A-2/A-3 500 ft, R 100 ft) - Level 2; conditional use above the cap or in A-4 - Level 4 on the brief's scale (the client template calls a typical CUP Level 3). The level shown is the easiest path for a Pursue parcel. |
| Share - City of Oakland, IA | listed, no share | 41% | - | Generated: area of the ring inside the county municipal-boundary layer (GIS measurement, not an estimate). |
| Level - City of Oakland, IA | 4 | 4 | yes | Oakland: M-1 by right (2) or Council special use / text amendment (4); district map not public, so Level 4 is reported until the map shows M-1 land. |
| Constructed/granted towers within 2 mi | 3 (2 constructed + 1 granted) | 2 (2 constructed + 0 granted) | NO | Generated: FCC ASR weekly file on the run date, counting Constructed and Granted (as the DA training says: 'If it says terminated or canceled, do not count it'). 1 registration(s) inside 2 mi are now dismissed - a human count that included them, or was made before the status changed, is higher. |

### Parcels named in the human audit

| Human ltr | Human owner / PIN | Current county record | Generated ltr / disposition | Generated pursuit rank | Note |
|---|---|---|---|---|---|
| A | R-L CLEAVELAND LLC / 753907176002 | R-L CLEAVELAND LLC | G / Pursue | 14 of 14 | match |
| B | CLEAVELAND RICHARD / 753907300008 | CLEAVELAND, RICHARD A | M / Pursue | 11 of 14 | match |
| C | RONALD & SUSAN ADAMS / 753907300010 | ADAMS, RONALD L-SUSAN E | L / Pursue | 8 of 14 | match |
| D | LOESS TRAILS FARMS INC / 753907300011 | LOESS TRAILS FARMS INC | N / Pursue | 2 of 14 | and 753907400007 |
| E | WHITE LISA CHRISTINE / 753918100001 | WHITE, LISA CHRISTINE | P / Pursue | 1 of 14 | and 753918100005, 753918100006, 753918200003 |
| F | HERITAGE FOX LTD / 753918100005 | HERITAGE FOX LTD | Q / Pursue | 6 of 14 | match |
| G | DAVIS LAND CORP / 753918300002 | DAVIS LAND CORP | R / Pursue | 13 of 14 | match |

The generated audit lists every parcel intersecting the ring (305); 298 are not named in the human audit (often further parcels of owners the human grouped as '+ other property', or small residential lots the human did not list).

### Tower height: our formula vs. the client's SCIP

**In short:** our tower-height formula gives exactly the SCIP's numbers for 2 of 2 candidates. The client's SCIP chose Lisa White and Loess Trails Farm Inc.; our audit ranked them #1 and #2 of its primary pursuit candidates. Where our tower height differs, the formula is the same; only the ground elevation it starts from differs.

How the height is set (the client's SCIP method, used by the generator for every candidate):
1. Target antenna height above sea level (AMSL) = existing site ground + requested RAD. SCIP: 1268 + 215 = 1483 ft. Our audit: 1,268 + 215 = 1,483 ft (existing ground taken from the client document).
2. At a candidate: RAD = target - ground at the candidate, rounded up to 5 ft; tower = RAD + 5 ft. Lower ground means a taller tower, so the antenna stays at the same height above sea level.

How to read the table: column 4 puts the SCIP's own ground into our formula - if it gives the SCIP's RAD and tower, the formula is the same (column 5). Columns 6-8 show what our audit found for the same landlord: our ground is the USGS elevation at our closest buildable point inside the ring; the SCIP's is a Google Earth reading at the point the site acquisition team picked, which may lie outside the ring.

| SCIP candidate | SCIP point in the ring? | SCIP: ground -> RAD -> tower | Our formula on the SCIP's ground | Same result? | Our audit, same landlord | Our ground -> tower | Why our tower differs |
|---|---|---|---|---|---|---|---|
| Lisa White | no (outside) | 1244 ft -> RAD 240 -> tower 245 ft | RAD 240 -> tower 245 ft | yes | parcel P, Pursue, ranked #1 | 1,241 ft -> 250 ft | ground 3 ft lower at our point: 1483 - 1,241 = 242, rounded up to RAD 245 (the SCIP's point is outside the ring; ours is inside it; USGS vs Google Earth) |
| Loess Trails Farm Inc. | yes | 1250 ft -> RAD 235 -> tower 240 ft | RAD 235 -> tower 240 ft | yes | parcel N, Pursue, ranked #2 | 1,251 ft -> 240 ft | same height |

### Errors visible in the human audit itself

- PIN 753918100005 is listed under both WHITE LISA CHRISTINE and HERITAGE FOX LTD.
- Oakland: says towers are only allowed in M-1 so a text amendment is needed, but Oakland Sec. 5.A.7 lists 'Radio tower or broadcasting station' as a City Council special use in any district - a possible path the audit does not mention.
- County block's Building Permit and Ancillary Permit lines say 'through the City of Oakland' (copied from the city block).
- Entitlement timeframe given twice with different values (4-5 months and 5-6 months) in each block.
- 'The entire search ring is partially within the City of Oakland' - self-contradictory; no share given.
- Header says Customer Region: East; the tranche sheet says WEST.
- Parcel map: the yellow 'Zoning Preclusions' overlay (hand-drawn) covers the Oakland part of the ring and continues south of Oakland's limit over unincorporated R-2 land (generated parcels AA, W, Y, V: Pursue). Both the county municipal-boundary layer and the City Clerk's zoning map end north of that land, which is under the same county CUP path as the audit's own candidates. Oakland itself is a judgement (text amendment), not a prohibition: the generated audit keeps those parcels Unresolved (Sec. 5 special-use path; no public district map).
- County zoning screenshot: the ring is not centred on the site. The site pin is just west of the north-south road at Oakland's east edge (the audit's own parcel map); in the screenshot that road and the city edge lie well west of the ring centre (about 1,500 ft at the ring's scale), so the district shares read from it are shifted.
- County Level 3 = a typical CUP in the template's wording; the county text agrees a CUP is needed (R-2 caps by-right towers at 100 ft, the tower is 220-250 ft) - same path, different scale.
