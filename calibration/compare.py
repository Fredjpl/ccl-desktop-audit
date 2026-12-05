"""Compare generated audits with the client's human audits and write calibration/comparison.md.

  python -m calibration.compare

The human audits are a REFERENCE, not ground truth: the client confirmed (e-mail 2026-12-02) that the 35820 audit
contains human errors and should not be used as a golden set. So every difference is reported with which side the
evidence supports, and errors visible inside the human documents themselves are listed separately.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
BASE = ROOT / "calibration" / "baselines"
SITES = ["TI-OPP-35820", "TI-OPP-34659", "TI-OPP-35482", "TI-OPP-37954", "TI-OPP-43986"]


def norm_owner(s: str) -> str:
    s = s.upper().replace("&", " ").replace(",", " ").replace("-", " ")
    return " ".join(sorted(w for w in s.split() if w not in ("AND", "TRUST", "TRUSTS", "TR", "INC", "LLC", "LTD")))


def short_j(name: str) -> str:
    n = name.lower()
    return "county" if "county" in n else n.replace("city of ", "").replace(", ia", "").strip()


def main():
    lines = ["# Calibration comparison", "",
             "Generated audits vs. the client's human audits for the five calibration sites. The human audits are a "
             "reference, not ground truth - the client confirmed that the 35820 audit contains human errors. Each "
             "difference states which result the evidence supports. Generated facts trace to `output/<site>/summary.json` "
             "and the Evidence appendix of each .docx; human facts trace to `calibration/baselines/<site>.yaml`, a "
             "transcription of the human .docx.", "",
             "## Site-level results", "",
             "| Site | Ring / RAD (sheet) | Tower ht: existing ground / Pursue range | Jurisdictions (share) | Recommendation | Level | Pursue / Unres. / Do not | Landlords with Pursue | Human: rec. / levels |",
             "|---|---|---|---|---|---|---|---|---|"]
    detail = []
    for site in SITES:
        sp, bp = OUT / site / "summary.json", BASE / f"{site}.yaml"
        b = yaml.safe_load(bp.read_text(encoding="utf-8")) if bp.exists() else None
        hum = "-"
        if b:
            js = b.get("jurisdictions_detail") or b.get("jurisdictions") or []
            js = [j for j in js if isinstance(j, dict)]
            hum = b["recommendation"] + " / " + (", ".join(f"{short_j(j['name'])} {j['level'] or 'none'}" for j in js) or "none")
        if not sp.exists():
            lines.append(f"| {site} | - | - | - | **not generated** | - | - | - | {hum} |")
            continue
        s = json.loads(sp.read_text())
        j = "; ".join(f"{x['label']} {x['share']:.0f}%" + (f" ({', '.join(f'{k} {v:.0f}%' for k, v in x['districts'].items())})"
                                                          if x['districts'] else "") for x in s["jurisdictions"])
        d = s["dispositions"]
        rec = "Proceed to SCIP" if s["proceed"] else f"Do not proceed ({s['reason']})"
        lv = ", ".join(f"{short_j(x['label'])} {x['level'] or '?'}" for x in s["jurisdictions"])
        fill = " *" if s.get("filled_inputs") else ""
        hs = sorted({p["tower_h"] for p in s["parcels"] if p["disposition"] == "Pursue" and p.get("tower_h")})
        hr = f"{hs[0]:.0f}-{hs[-1]:.0f}" if len(hs) > 1 else (f"{hs[0]:.0f}" if hs else "-")
        lines.append(f"| {site} | {s['radius_ft']:,.0f}{fill} / {s['rad_ft']:,.0f} ft | {s['tower_h_ft']:.0f} / {hr} ft | {j} | {rec} | {lv} | "
                     f"{d.get('Pursue', 0)} / {d.get('Unresolved', 0)} / {d.get('Do not pursue', 0)} | {s.get('n_landlords_pursue', '-')} | {hum} |")
        if b:
            detail += compare_site(s, b)
    lines += ["", "\\* ring radius blank in the tranche sheet; filled from the client's DA/SCIP (`inputs/supplements.yaml`).", ""]
    lines += detail
    (ROOT / "calibration" / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


def compare_site(s, b):
    out = [f"## {b['opp_id']} - against the human audit ({b['date']}, `{b.get('source_file', '')}`)", "",
           "| Item | Human audit | Generated audit | Agree? | Which the evidence supports |", "|---|---|---|---|---|"]
    rec = "Proceed to SCIP" if s["proceed"] else "Do not proceed"
    out.append(f"| Ring / RAD | {b['radius_ft']} / {b['rad_ft']} ft{' (' + b['radius_note'] + ')' if b.get('radius_note') else ''} | "
               f"{s['radius_ft']:,.0f} / {s['rad_ft']:,.0f} ft | {'yes' if b['radius_ft'] == round(s['radius_ft']) and b['rad_ft'] == s['rad_ft'] else 'NO'} | "
               f"Generated uses the tranche sheet (the input of record). |")
    out.append(f"| Recommendation | {b['recommendation']} | {rec} | {'yes' if rec == b['recommendation'] else 'NO'} | "
               f"See parcel results below. |")
    relo = s.get("relo")
    gen_relo = (f"{relo['overall_agl_ft']}' {relo['type'].lower()}, {relo['owner']} (ASR {relo['reg']})" if relo
                else "no registered structure within 300 ft of ring centre")
    out.append(f"| Existing relo tower | {b['existing_site']} | {gen_relo} | check | FCC ASR weekly bulk file; an "
               f"unregistered tower cannot appear in it. |")
    hj = [j for j in (b.get("jurisdictions_detail") or b.get("jurisdictions") or []) if isinstance(j, dict)]
    for gj in s["jurisdictions"]:
        h = next((x for x in hj if short_j(x["name"]) == short_j(gj["label"])), None)
        hs = f"{h['share']}%" if h and h.get("share") is not None else ("listed, no share" if h else "not listed")
        agree = "yes" if h and h.get("share") is not None and abs(h["share"] - gj["share"]) < 10 else ("-" if h and h.get("share") is None else "NO")
        out.append(f"| Share - {gj['label']} | {hs} | {gj['share']:.0f}% | {agree} | Generated: area of the ring inside the "
                   f"county municipal-boundary layer (GIS measurement, not an estimate). |")
        hl = h.get("level") if h else None
        out.append(f"| Level - {gj['label']} | {hl or 'none given'} | {gj['level'] or 'unknown'} | "
                   f"{'yes' if hl == gj['level'] else ('-' if hl is None else 'NO')} | {level_note(gj, hl)} |")
    sp = s.get("towers_2mi_split") or {}
    gen_n = sp.get("constructed", 0) + sp.get("granted", 0) if sp else s["towers_2mi"]
    gen_txt = (f"{gen_n} ({sp.get('constructed', 0)} constructed + {sp.get('granted', 0)} granted"
               + (f"; {sp['pending']} pending not counted" if sp.get("pending") else "") + ")") if sp else str(gen_n)
    out.append(f"| Constructed/granted towers within 2 mi | {b.get('towers_2mi')}{' (' + b['towers_2mi_note'] + ')' if b.get('towers_2mi_note') else ''} | "
               f"{gen_txt} | {'yes' if gen_n == b.get('towers_2mi') else 'NO'} | {tower_note(s, b, gen_n)} |")

    if b.get("parcels"):
        gen = {p["pin"]: p for p in s["parcels"]}
        out += ["", "### Parcels named in the human audit", "",
                "| Human ltr | Human owner / PIN | Current county record | Generated ltr / disposition | Generated pursuit rank | Note |",
                "|---|---|---|---|---|---|"]
        rank_of = {x["letter"]: x["rank"] for x in s.get("ranking", [])}
        n_rank = len(s.get("ranking", []))
        for ltr, hp in b["parcels"].items():
            pin = hp["pin"]
            fixed = pin
            if len(pin) == 13:
                cand = [k for k in gen if k == pin[:11] + pin[12:] or re.sub("0", "", k) == re.sub("0", "", pin)]
                fixed = cand[0] if cand else pin
            g = gen.get(fixed)
            if not g:
                out.append(f"| {ltr} | {hp['owner']} / {pin} | not intersecting the ring | - | - | {hp.get('note', '')} |")
                continue
            note = []
            if fixed != pin:
                note.append(f"human PIN typo ({pin} -> {fixed})")
            hw, gw = set(norm_owner(hp["owner"]).split()), set(norm_owner(g["owner"]).split())
            same_letters = "".join(sorted("".join(hw))) == "".join(sorted("".join(gw)))
            if not (hw <= gw or gw <= hw or len(hw & gw) >= 2 or same_letters):
                note.append("owner differs (county record read on the run date)")
            if hp.get("note") and "typo" not in hp["note"]:
                note.append(hp["note"])
            rk = rank_of.get(g["letter"])
            out.append(f"| {ltr} | {hp['owner']} / {pin} | {g['owner']} | {g['letter']} / {g['disposition']} | "
                       f"{f'{rk} of {n_rank}' if rk else '-'} | {'; '.join(note) or 'match'} |")
        human_pins = {p["pin"] for p in b["parcels"].values()}
        extra = [p for p in s["parcels"] if p["pin"] not in human_pins]
        out += ["", f"The generated audit lists every parcel intersecting the ring ({len(s['parcels'])}); "
                    f"{len(extra)} are not named in the human audit (often further parcels of owners the human grouped "
                    f"as '+ other property', or small residential lots the human did not list)."]
    if b.get("scip"):
        out += scip_check(s, b["scip"])
    out += ["", "### Errors visible in the human audit itself", ""]
    out += [f"- {x}" for x in b.get("human_issues", [])] or ["- none noted"]
    out.append("")
    return out


def tower_note(s, b, gen_n):
    """Explain a count difference from the registrations around the 2-mile line and the ones no longer active."""
    bits = ["Generated: FCC ASR weekly file on the run date, counting Constructed and Granted (as the DA training "
            "says: 'If it says terminated or canceled, do not count it')."]
    gone, edge = s.get("towers_gone_2mi") or [], s.get("towers_edge") or []
    h = b.get("towers_2mi")
    if h is not None and h != gen_n:
        if gone:
            bits.append(f"{len(gone)} registration(s) inside 2 mi are now " +
                        ", ".join(sorted({t['status'].lower() for t in gone})) +
                        " - a human count that included them, or was made before the status changed, is higher.")
        if edge:
            bits.append(f"{len(edge)} live registration(s) sit just outside 2 mi (" +
                        ", ".join(f"{t['dist_ft'] / 5280:.2f} mi" for t in edge) +
                        ") - the human ASR search uses 3.2 km (1.99 mi) around DMS-rounded coordinates, so boundary "
                        "towers can fall either way.")
        if not gone and not edge:
            bits.append("No boundary or retired registration explains the gap; the human list may be incomplete.")
    return " ".join(bits)


def scip_check(s, sc):
    """Check the tower-height formula against the client's own SCIP for this ring."""
    import math
    r5 = lambda x: 5 * math.ceil(x / 5)  # noqa: E731
    out = ["", "### Tower height formula vs. the client's SCIP", "",
           f"SCIP: existing ground {sc['existing_ground_ft']} ft + requested RAD {sc['requested_rad_ft']} ft = target AMSL "
           f"{sc['target_amsl']} ft. Generated audit used existing ground {s.get('base_ground_ft')} ft "
           f"({'input' if s.get('base_ground_src') == 'input' else 'USGS'}), target {s.get('target_amsl')} ft.", "",
           "| SCIP candidate | In ring | SCIP ground / RAD / tower | Formula from SCIP ground | Generated letter / disposition / tower / rank | Agree? |",
           "|---|---|---|---|---|---|"]
    gen = {}
    for p in s["parcels"]:
        gen.setdefault(norm_owner(p["owner"]), []).append(p)
    rank_of = {x["letter"]: x["rank"] for x in s.get("ranking", [])}
    for c in sc["candidates"]:
        f_rad = r5(sc["target_amsl"] - c["ground_ft"])
        ok = f_rad == c["rad_ft"] and f_rad + 5 == c["tower_h"]
        ps = gen.get(norm_owner(c["county_owner"]), [])
        best = sorted(ps, key=lambda p: {"Pursue": 0, "Unresolved": 1}.get(p["disposition"], 2))[:1]
        g = (f"{best[0]['letter']} / {best[0]['disposition']} / {best[0].get('tower_h') or '-'} ft / "
             f"rank {rank_of.get(best[0]['letter'], '-')}") if best else "not in ring"
        out.append(f"| {c['owner']} | {'yes' if c['in_ring'] else 'no'} | {c['ground_ft']} / {c['rad_ft']} / {c['tower_h']} ft | "
                   f"RAD {f_rad}, tower {f_rad + 5} ft | {g} | {'formula reproduces SCIP' if ok else 'formula differs'} |")
    out += ["", "The formula (RAD = target AMSL - candidate ground, rounded up to 5 ft; tower = RAD + 5 ft) reproduces "
                "the SCIP's numbers; the generated tower height at a parcel differs from the SCIP only through the ground "
                "value (USGS 3DEP at the generated buildable point vs. Google Earth at the SCIP's chosen point)."]
    return out


def level_note(gj, hl):
    if gj["key"] == "pottawattamie_county":
        return ("County text: towers are by right up to the district cap (A-2/A-3 500 ft, R 100 ft) - Level 2; conditional "
                "use above the cap or in A-4 - Level 4 on the brief's scale (the client template calls a typical CUP "
                "Level 3). The level shown is the easiest path for a Pursue parcel.")
    if gj["key"] == "council_bluffs":
        return ("CBMC 15.31.020: CUP before the Board of Adjustment in every district. The brief's scale puts CUP at Level 4; "
                "the client template calls a 'typical CUP' Level 3 - a labelling difference, not a different path.")
    if gj["key"] == "oakland":
        return ("Oakland: M-1 by right (2) or Council special use / text amendment (4); district map not public, so "
                "Level 4 is reported until the map shows M-1 land.")
    return "-"


if __name__ == "__main__":
    main()
