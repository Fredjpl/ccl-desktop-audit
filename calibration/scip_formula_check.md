# Tower-height formula check against the client's SCIPs

Checked 14 candidate columns in 12 client SCIP workbooks (client Drive, `Project example - Desktop Audit/SCIP`). Formula: Target AMSL = existing ground + requested RAD; Proposed RAD = Target AMSL - candidate ground (Proposed AMSL), rounded up to 5 ft; Max Allowed Tower Height = Proposed RAD + 5 ft. **12 of 14 reproduce exactly; 13 of 14 reproduce RAD and tower height from the SCIP's own target AMSL.**

| SCIP workbook | Existing ground + RAD = target | Candidate ground | SCIP RAD / max tower | Formula RAD / tower | Tower type | Match |
|---|---|---|---|---|---|---|
| 10082465_Tinlam_HYDRA SCIP_West_Northern Plai | 761 + 244 = 1005 | 749 | 260 / 265 | 260 / 265 | Self Support | yes |
| 10082679_TINLAM_HYDRA 4 SCIP_WEST_NORTHERN PL | 906 + 295 = 1081 (sum differs) | 936 | 295 / 300 | 145 / 150 | Self Support | NO - SCIP internally inconsistent (target is not ground + RAD; tower kept at requested RAD) |
| 10589537_Tinlam_HYDRA SCIP_Central_MI IN - MO | 1268 + 215 = 1483 | 1244 | 240 / 245 | 240 / 245 | Self Support | yes |
| 10589537_Tinlam_HYDRA SCIP_Central_MI IN - MO | 1268 + 215 = 1483 | 1250 | 235 / 240 | 235 / 240 | Self Support | yes |
| TI-OPP-34630_SCIP_07372024_07312024.xlsx | 619 + 220 = 839 | 614 | 225 / 230 | 225 / 230 | Self Support | yes |
| TI-OPP-42825_10009320_Tinlam_HYDRA SCIP_Centr | 601 + 190 = 791 | 596 | 195 / 200 | 195 / 200 | Self Support | yes |
| TI-OPP-44127_10017425_Tinlam SCIP_East_GA SC  | 233 + 185 = 418 | 242 | 180 / 185 | 180 / 185 | Self Support | yes |
| TI-OPP-44129_10017443 Tinlam SCIP_East_GA SC  | 199 + 247 = 445 (sum differs by 1 ft - ground rounding) | 154 | 295 / 300 | 295 / 300 | Self Support | yes (from target) |
| TI-OPP-44205_10018601_SCIP_East_GA SC NC_07.0 | 109 + 300 = 409 | 99 | 310 / 315 | 310 / 315 | Guyed | yes |
| TI-OPP-44206_Tinlam_HYDRA SCIP_GA SC NC_06.12 | 136 + 300 = 436 | 124 | 315 / 320 | 315 / 320 | Guyed | yes |
| TI-OPP-44577_10032676_Tinlam_HYDRA SCIP_MI IN | 650 + 250 = 900 | 645 | 255 / 260 | 255 / 260 | Self Support | yes |
| TI-OPP-44737_Tinlam_HYDRA SCIP_East_VA WV PA_ | 1529 + 284 = 1813 | 1497 | 320 / 325 | 320 / 325 | Guyed | yes |
| TI-OPP-44737_Tinlam_HYDRA SCIP_East_VA WV PA_ | 1529 + 284 = 1813 | 1401 | 415 / 420 | 415 / 420 | Guyed | yes |
| TI-OPP-44738_10082440_SCIP_Central_NORTHERN P | 699 + 240 = 939 | 696 | 245 / 250 | 245 / 250 | Self Support | yes |

Notes:

- Tower type in the SCIPs: self-support up to 300 ft, guyed from 315 ft. The 2026 SCIP training states the Tinlam standard
  as guyed from 275 ft, so the generator reports 275-300 ft as "self-support or guyed" and tests guy-anchor room only
  above 300 ft.
- The DA training (2022) said ground "within ~30 ft" of the existing site is acceptable and lower ground is a concern,
  which the generator flags per candidate.
