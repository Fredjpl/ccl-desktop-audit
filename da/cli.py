"""Command line entry point.

  python -m da.cli generate --xlsx "inputs/Tinlam Tranche Release.xlsx" --ids 35820 34659
  python -m da.cli generate --xlsx new_inputs.xlsx --all
  python -m da.cli validate --xlsx new_inputs.xlsx
  python -m da.cli kb-check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import profile as prof, pipeline, maps, report, zoning_kb, trace
from .inputs import load_rows, find_rows, load_supplements, load_overrides, InputError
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
        "completeness": ctx.completeness,
        "completeness_notes": ctx.completeness_notes,
        "proceed": ctx.recommendation.get("proceed"),
        "reason": ctx.recommendation.get("reason"),
        "reco_summary": ctx.recommendation.get("summary"),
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
        "sources": {k: {x: v[x] for x in ("status", "retrieved", "error", "n")} for k, v in ctx.sources.items()},
        "coverage": None if ctx.coverage is None else round(ctx.coverage, 3),
        # read by the local app (da/web.py): what is still missing, and what the client supplied
        "needs": ctx.needs,
        "place": {k: v for k, v in (ctx.place or {}).items() if isinstance(v, (str, int, float, type(None)))},
        "kb_jurisdictions": sorted(k for k in ctx.kb if not k.startswith("client:")),
        "client": {"files": {k: lay.files for k, lay in (ctx.client_layers or {}).items() if lay.files},
                   "values": {k: {x: v.get(x) for x in ("value", "source")} for k, v in (ctx.client_values or {}).items()},
                   "problems": list(ctx.client_problems or [])},
    }


def _row_hash(row, overrides) -> str:
    raw = json.dumps([row.opp_id, row.lat, row.lon, row.rad_ft, row.radius_ft, row.ground_ft,
                      {k: v.get("value") for k, v in (row.filled or {}).items()},
                      {p: {k: v for k, v in o.items() if k != "ev"} for p, o in (overrides.get("parcels") or {}).items()}],
                     sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def _swap(tmp: Path, final: Path, tries: int = 25):
    """os.replace with a short retry. On Windows a replace fails while another process has the target open for
    a moment - the local app reading run_status.json to show progress, OneDrive syncing, an antivirus scan."""
    for i in range(tries):
        try:
            os.replace(tmp, final)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.04 * (i + 1))


class RunStatus:
    """output/<id>/run_status.json records the stage a run reached. A run that is killed or fails leaves the stage
    it stopped in; `--resume` skips sites whose last run completed with the same inputs."""

    def __init__(self, site_dir: Path, row_hash: str):
        self.path, self.h = site_dir / "run_status.json", row_hash
        site_dir.mkdir(parents=True, exist_ok=True)

    def done(self) -> bool:
        try:
            st = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return st.get("stage") == "complete" and st.get("input_hash") == self.h

    def set(self, stage: str, **kw):
        blob = {"stage": stage, "input_hash": self.h,
                "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **kw}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob, indent=2), encoding="utf-8")
        _swap(tmp, self.path)


def _replace(tmp: Path, final: Path):
    """Move a finished file into place. Word locks an open .docx; say so instead of failing obscurely."""
    try:
        _swap(tmp, final, tries=5)
    except PermissionError as e:
        raise PermissionError(f"{final.name} is open in another program (Word?) - close it and re-run with "
                              f"--resume; the new version is kept as {tmp.name}") from e


def _run_site(row, ov, a, site_dir: Path):
    """Generate one site. Returns ("ok", profile) | ("failed", None) | ("interrupted", None). Runs in the main
    process, or in a worker process with --jobs > 1."""
    st = RunStatus(site_dir, _row_hash(row, ov))
    t0 = time.time()
    logging.info("=== %s (lat %.5f lon %.5f, ring %.0f ft, RAD %.0f ft)", row.opp_id, row.lat, row.lon,
                 row.radius_ft, row.rad_ft)
    stage = "fetch+analyse"
    pr = prof.start(row.opp_id, a.mode)
    try:
        st.set(stage)
        ctx = pipeline.run(row, ov)
        from . import client_data
        client_data.ensure_folders(row.opp_id)
        for name, applies in client_data.rules_needed(ctx):
            client_data.write_rules_template(name, applies)
        stage = "maps"; st.set(stage)
        with prof.stage("maps"):
            m = maps.render_all(ctx, site_dir / "maps")
        stage = "report"; st.set(stage)
        final = site_dir / f"{row.opp_id}_Desktop_Audit.docx"
        tmp = site_dir / f"{row.opp_id}_Desktop_Audit.new.docx"
        with prof.stage("report (.docx build)"):
            report.build(ctx, m, tmp)
        with prof.stage("write summary + trace"):
            summ = _summary(ctx)
            for name, blob in (("summary.json", summ), ("trace.json", trace.build(ctx, a.mode))):
                (site_dir / (name + ".tmp")).write_text(json.dumps(blob, indent=2, default=str), encoding="utf-8")
                _swap(site_dir / (name + ".tmp"), site_dir / name)
        wbp = client_data.write_workbook(ctx, ctx.needs)     # before the .docx swap: Word may hold the old report
        if wbp:
            logging.info("what to supply next: %s (%d item(s))", wbp, len(ctx.needs))
        _replace(tmp, final)
        prof.stop()
        pj = pr.to_json()
        (site_dir / "profile.json").write_text(json.dumps(pj, indent=2), encoding="utf-8")
        logging.info("profile: %s", ", ".join(f"{s['name']} {s['seconds']:.1f}s" for s in pr.stages
                                              if s["depth"] == 0))
        st.set("complete", completeness=ctx.completeness, proceed=ctx.recommendation.get("proceed"),
               seconds=round(time.time() - t0))
        logging.info("wrote %s in %.0fs | %s | proceed=%s level=%s | %s | warnings=%d", final, time.time() - t0,
                     ctx.completeness, ctx.recommendation.get("proceed"), ctx.recommendation.get("level"),
                     summ["dispositions"], len(ctx.warnings))
        for w in ctx.warnings:
            logging.warning("  %s", w)
        return "ok", pj
    except KeyboardInterrupt:
        prof.stop()
        st.set("interrupted", failed_stage=stage)
        logging.error("interrupted during %s of %s - re-run with --resume to continue; API answers already "
                      "fetched are cached, so finished steps are not repeated over the network", stage, row.opp_id)
        return "interrupted", None
    except Exception as e:  # noqa: BLE001 - one site's failure must not stop the others
        prof.stop()
        st.set("failed", failed_stage=stage, error=f"{type(e).__name__}: {e}"[:500])
        logging.exception("failed on %s during %s", row.opp_id, stage)
        return "failed", None


def _worker_init(mode: str, verbose: bool):
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(levelname)s [%(processName)s] %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    http.MODE = mode


def _run_site_worker(args):
    row, ov, a, site_dir = args
    try:
        return row.opp_id, _run_site(row, ov, a, site_dir)
    except KeyboardInterrupt:
        return row.opp_id, ("interrupted", None)


def cmd_generate(a):
    rows, errors = load_rows(a.xlsx, load_supplements(a.supplements))
    overrides = load_overrides(a.overrides)
    for e in errors:
        logging.warning("input rejected: %s", e)
    missing = []
    if a.all:
        sel = rows
    else:
        sel, missing = find_rows(rows, a.ids)
        for mi in missing:
            bad = [e for e in errors if mi in e]
            logging.error("id %s not generated: %s", mi, bad[0] if bad else "not found in sheet")
    out_root = Path(a.out)
    ok = skipped = 0
    profiles: list[dict] = []
    todo = []
    for row in sel:
        site_dir = out_root / row.opp_id
        ov = overrides.get(row.opp_id.upper(), {})
        if a.resume and RunStatus(site_dir, _row_hash(row, ov)).done():
            logging.info("=== %s already complete with the same inputs - skipped (--resume)", row.opp_id)
            ok += 1; skipped += 1
            continue
        todo.append((row, ov, a, site_dir))
    jobs = max(1, min(a.jobs, len(todo)))
    if jobs == 1:
        for args in todo:
            res, pj = _run_site(*args)
            if res == "interrupted":
                return 130
            if res == "ok":
                ok += 1; profiles.append(pj)
    else:
        # Sites are independent: run them in worker processes (matplotlib and the .docx build are CPU-bound, so
        # threads would not help). The FCC bulk file is shared - fetch it once here so workers do not race for it.
        try:
            fcc_asr.towers_near(todo[0][0].lat, todo[0][0].lon, 1, state=todo[0][0].state or "IA")
        except Exception as e:  # noqa: BLE001 - each site will record the ASR failure itself
            logging.warning("FCC ASR warm-up failed: %s", e)
        from concurrent.futures import ProcessPoolExecutor
        logging.info("running %d sites in %d processes", len(todo), jobs)
        with ProcessPoolExecutor(max_workers=jobs, initializer=_worker_init,
                                 initargs=(a.mode, a.verbose)) as ex:
            try:
                for opp, (res, pj) in ex.map(_run_site_worker, todo):
                    if res == "ok":
                        ok += 1; profiles.append(pj)
            except KeyboardInterrupt:
                ex.shutdown(cancel_futures=True)
                logging.error("interrupted - re-run with --resume to continue")
                return 130
    if skipped:
        logging.info("%d site(s) skipped as already complete", skipped)
    if profiles:
        out_root.mkdir(parents=True, exist_ok=True)
        prof.batch_report(profiles, out_root / "profile_report.md")
        logging.info("timing per stage: %s", out_root / "profile_report.md")
    # non-zero when any requested site was not produced (rejected row, unknown id, failed run)
    return 0 if ok == len(sel) and sel and not missing else 1


def cmd_validate(a):
    rows, errors = load_rows(a.xlsx, load_supplements(a.supplements))
    print(f"{len(rows)} valid rows")
    for r in rows:
        for k, f in (r.filled or {}).items():
            print(f"FILLED: {r.opp_id} {k} = {f['value']} from {f['source']}")
    for e in errors:
        print("REJECTED:", e)
    return 1 if errors else 0


def cmd_profile(a):
    """Rebuild output/profile_report.md from every site's last profile.json."""
    out = Path(a.out)
    ps = prof.load_all(out)
    if not ps:
        print(f"no profile.json under {out} - run generate first")
        return 1
    prof.batch_report(ps, out / "profile_report.md")
    print(f"{len(ps)} site(s) -> {out / 'profile_report.md'}")
    return 0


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
    g.add_argument("--resume", action="store_true",
                   help="skip sites whose last run completed with the same inputs (after an interrupted batch)")
    g.add_argument("--jobs", type=int, default=1,
                   help="sites to run at the same time in separate processes (default 1)")
    g.add_argument("--overrides", default=str(ROOT / "inputs" / "overrides.yaml"),
                   help="YAML of reviewer-supplied facts (e.g. a parcel's district from a paper zoning map)")
    g.set_defaults(fn=cmd_generate)
    v = sub.add_parser("validate"); v.add_argument("--xlsx", required=True); v.set_defaults(fn=cmd_validate)
    k = sub.add_parser("kb-check"); k.set_defaults(fn=cmd_kb)
    pf = sub.add_parser("profile", help="rebuild output/profile_report.md from each site's profile.json")
    pf.add_argument("--out", default=str(ROOT / "output")); pf.set_defaults(fn=cmd_profile)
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
