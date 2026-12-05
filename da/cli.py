"""Command line entry point.

  python -m da.cli generate --xlsx "inputs/Tinlam Tranche Release.xlsx" --ids 35820 34659
  python -m da.cli generate --xlsx new_inputs.xlsx --all
  python -m da.cli validate --xlsx new_inputs.xlsx
  python -m da.cli kb-check
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

from . import pipeline, maps, report, zoning_kb
from .inputs import load_rows, find_rows, load_supplements, InputError
from .sources import http, fcc_asr

ROOT = Path(__file__).resolve().parents[1]


def _summary(ctx) -> dict:
    from collections import Counter
    return {
        "opp_id": ctx.row.opp_id,
        "tower_h_ft": ctx.tower_h,
        "radius_ft": ctx.row.radius_ft,
        "rad_ft": ctx.row.rad_ft,
        "airport_flags": ctx.airport_flags,
        "proceed": ctx.recommendation.get("proceed"),
        "reason": ctx.recommendation.get("reason"),
        "level": ctx.recommendation.get("level"),
        "jurisdictions": [{k: v for k, v in j.items() if k != "districts"} | {"districts": j["districts"]}
                          for j in ctx.jurisdictions],
        "dispositions": dict(Counter(r.disposition for r in ctx.results)),
        "parcels": [{"letter": r.letter, "pin": r.pin, "owner": r.owner, "district": r.district,
                     "jurisdiction": r.jurisdiction, "permission": r.permission, "disposition": r.disposition,
                     "in_ring_acres": round(r.in_ring_acres, 2), "tower_h": r.tower_h,
                     "ground_ft": None if r.candidate_elev_ft is None else round(r.candidate_elev_ft)} for r in ctx.results],
        "towers_2mi": len(ctx.towers),
        "towers_2mi_split": fcc_asr.split_counts(ctx.towers),
        "towers_gone_2mi": [{k: t[k] for k in ("reg", "status", "owner", "dist_ft")} for t in ctx.towers_gone],
        "towers_edge": [{k: t[k] for k in ("reg", "status", "owner", "dist_ft")} for t in ctx.towers_edge],
        "base_ground_ft": ctx.base_ground_ft,
        "base_ground_src": ctx.base_ground_src,
        "target_amsl": ctx.target_amsl,
        "n_landlords_pursue": ctx.recommendation.get("n_landlords"),
        "ranking": ctx.ranking,
        "towers_half_mi": sum(1 for t in ctx.towers if t["dist_ft"] <= 2640),
        "relo": next(({k: t[k] for k in ("reg", "owner", "type", "overall_agl_ft", "dist_ft")}
                      for t in ctx.towers if t["dist_ft"] <= 300), None),
        "filled_inputs": {k: f["source"] for k, f in (ctx.row.filled or {}).items()},
        "warnings": ctx.warnings,
    }


def cmd_generate(a):
    rows, errors = load_rows(a.xlsx, load_supplements(a.supplements))
    for e in errors:
        logging.warning("input rejected: %s", e)
    if a.all:
        sel = rows
    else:
        sel, missing = find_rows(rows, a.ids)
        for mi in missing:
            bad = [e for e in errors if mi in e]
            logging.error("id %s not generated: %s", mi, bad[0] if bad else "not found in sheet")
    out_root = Path(a.out)
    ok = 0
    for row in sel:
        t0 = time.time()
        logging.info("=== %s (lat %.5f lon %.5f, ring %.0f ft, RAD %.0f ft)", row.opp_id, row.lat, row.lon,
                     row.radius_ft, row.rad_ft)
        try:
            ctx = pipeline.run(row)
            site_dir = out_root / row.opp_id
            m = maps.render_all(ctx, site_dir / "maps")
            path = report.build(ctx, m, site_dir / f"{row.opp_id}_Desktop_Audit.docx")
            (site_dir / "summary.json").write_text(json.dumps(_summary(ctx), indent=2), encoding="utf-8")
            logging.info("wrote %s in %.0fs | proceed=%s level=%s | %s | warnings=%d", path, time.time() - t0,
                         ctx.recommendation.get("proceed"), ctx.recommendation.get("level"),
                         _summary(ctx)["dispositions"], len(ctx.warnings))
            for w in ctx.warnings:
                logging.warning("  %s", w)
            ok += 1
        except Exception:  # noqa: BLE001
            logging.exception("failed on %s", row.opp_id)
    return 0 if ok == len(sel) and sel else 1


def cmd_validate(a):
    rows, errors = load_rows(a.xlsx, load_supplements(a.supplements))
    print(f"{len(rows)} valid rows")
    for r in rows:
        for k, f in (r.filled or {}).items():
            print(f"FILLED: {r.opp_id} {k} = {f['value']} from {f['source']}")
    for e in errors:
        print("REJECTED:", e)
    return 1 if errors else 0


def cmd_kb(a):
    bad = 0
    for k, j in zoning_kb.load_all().items():
        print(f"{k}: {len(j.problems)} problem(s)")
        for p in j.problems:
            print("   ", p)
        bad += len(j.problems)
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="da", description="Generate Desktop Audit .docx reports from a tranche sheet")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--mode", choices=["auto", "refresh", "offline"], default="auto",
                    help="auto: use cache if present else network; refresh: always hit network; offline: cache only")
    ap.add_argument("--supplements", default=str(ROOT / "inputs" / "supplements.yaml"),
                    help="YAML of sourced values for cells that are blank in the sheet (never overrides the sheet)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--xlsx", required=True)
    g.add_argument("--ids", nargs="*", default=[])
    g.add_argument("--all", action="store_true")
    g.add_argument("--out", default=str(ROOT / "output"))
    g.set_defaults(fn=cmd_generate)
    v = sub.add_parser("validate"); v.add_argument("--xlsx", required=True); v.set_defaults(fn=cmd_validate)
    k = sub.add_parser("kb-check"); k.set_defaults(fn=cmd_kb)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    http.MODE = a.mode
    try:
        return a.fn(a)
    except InputError as e:
        logging.error(str(e))
        return 2


if __name__ == "__main__":
    sys.exit(main())
