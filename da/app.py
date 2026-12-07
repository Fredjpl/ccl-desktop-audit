"""Local app: generate reports, see what is missing, upload files and answer questions - in a browser.

    python -m da.app                 (or double-click "Start Desktop Audit app.bat")

Runs on this computer only (http://127.0.0.1:8765); nothing is sent anywhere. It is a thin layer over what already
exists: generating calls the same command line (`da.cli generate`) in a separate process, uploads go into the same
client_data/ folders, answers go into the same fill-in workbook. So the app, Excel and the folders can be mixed.

Standard library only (http.server): no web framework to install.
"""
from __future__ import annotations

import argparse
import base64
import itertools
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import client_data as cd, intake
from .inputs import load_rows, load_supplements, InputError

ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).resolve().parent / "app_static"
log = logging.getLogger("da.app")
OPP_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,40}$")     # any id a tranche sheet may use; no path characters


class Config:
    def __init__(self, xlsx: Path, out: Path, mode: str = "auto", python: str = sys.executable):
        self.xlsx, self.out, self.mode, self.python = Path(xlsx), Path(out), mode, python
        self.supplements = ROOT / "inputs" / "supplements.yaml"


# ---------------------------------------------------------------------------------------------- generate jobs
class Jobs:
    """One `da.cli generate` process per job; the app never runs the pipeline in its own process, so a crash or a
    long run cannot take the app down, and the command line and the app produce identical reports."""

    def __init__(self, cfg: Config):
        self.cfg, self.jobs, self.lock, self.ids = cfg, {}, threading.Lock(), itertools.count(1)

    def running_ids(self) -> set[str]:
        with self.lock:
            return {i for j in self.jobs.values() if j["proc"].poll() is None for i in j["ids"]}

    def start(self, ids: list[str]) -> dict:
        busy = self.running_ids() & set(ids)
        if busy:
            raise ValueError(f"already running: {', '.join(sorted(busy))}")
        logd = self.cfg.out / "_app_jobs"
        logd.mkdir(parents=True, exist_ok=True)
        jid = f"{datetime.now():%Y%m%d-%H%M%S}-{next(self.ids)}"
        logp = logd / f"{jid}.log"
        cmd = [self.cfg.python, "-m", "da.cli", "--mode", self.cfg.mode, "generate", "--xlsx", str(self.cfg.xlsx),
               "--out", str(self.cfg.out), "--ids", *ids]
        if len(ids) > 1:
            cmd += ["--jobs", str(min(4, len(ids)))]
        fh = open(logp, "w", encoding="utf-8")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DA_CLIENT_DIR": str(cd.CLIENT_DIR)}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env=env, creationflags=flags)
        with self.lock:
            self.jobs[jid] = {"proc": proc, "ids": ids, "log": logp, "fh": fh, "started": time.time()}
        return {"job": jid, "ids": ids}

    def status(self, jid: str) -> dict:
        with self.lock:
            j = self.jobs.get(jid)
        if not j:
            raise KeyError(jid)
        rc = j["proc"].poll()
        if rc is not None and not j["fh"].closed:
            j["fh"].close()
        text = j["log"].read_text(encoding="utf-8", errors="replace") if j["log"].exists() else ""
        sites = {i: _run_status(self.cfg, i) for i in j["ids"]}
        return {"job": jid, "ids": j["ids"], "running": rc is None, "exit_code": rc,
                "seconds": round(time.time() - j["started"]), "sites": sites,
                "problems": _log_problems(text), "log_tail": text.splitlines()[-12:]}


def _log_problems(text: str) -> list[str]:
    out = []
    for ln in text.splitlines():
        if "is open in another program" in ln:
            out.append("The report is open in Word. Close Word and generate again.")
        elif "is open in Excel" in ln:
            out.append("The fill-in workbook is open in Excel, so its question list was not refreshed. Close Excel "
                       "and generate again.")
        elif "PermissionError" in ln and "Access is denied" in ln:
            out.append("A file in the output folder was locked by another program (OneDrive sync, antivirus or Word). "
                       "Generate again.")
        elif ln.startswith("ERROR") and "Traceback" not in ln:
            out.append(ln[6:].strip())
    return list(dict.fromkeys(out))[:6]


# ---------------------------------------------------------------------------------------------- site data
def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _run_status(cfg: Config, opp: str) -> dict | None:
    st = _read_json(cfg.out / opp / "run_status.json")
    return st


def load_sites(cfg: Config):
    rows, errors = load_rows(cfg.xlsx, load_supplements(cfg.supplements))
    return {r.opp_id: r for r in rows}, errors


def site_list(cfg: Config) -> dict:
    rows, errors = load_sites(cfg)
    running = JOBS.running_ids() if JOBS else set()
    out = []
    for opp, r in rows.items():
        st = _run_status(cfg, opp) or {}
        summ = _read_json(cfg.out / opp / "summary.json") or {}
        out.append({"id": opp, "short": r.short_id, "market": r.customer_market, "lat": r.lat, "lon": r.lon,
                    "stage": st.get("stage"), "completeness": summ.get("completeness") if st.get("stage") == "complete"
                    else st.get("completeness") or summ.get("completeness"),
                    "proceed": summ.get("proceed"), "needs": len(summ.get("needs") or []) if summ else None,
                    "generated": st.get("updated_utc"), "running": opp in running})
    return {"sheet": cd._rel(cfg.xlsx), "sites": out, "rejected_rows": errors}


def _inputs_dir(cfg: Config) -> Path:
    return ROOT / "inputs"


def list_sheets(cfg: Config) -> dict:
    d = _inputs_dir(cfg)
    names = sorted(p.name for p in d.glob("*.xlsx") if not p.name.startswith(("~$", "_")))
    return {"current": cfg.xlsx.name, "sheets": names}


def use_sheet(cfg: Config, name: str) -> dict:
    p = _inputs_dir(cfg) / intake.safe_name(name)
    if p.suffix.lower() != ".xlsx" or not p.exists():
        return {"ok": False, "error": f"{name} is not a tranche sheet in inputs/"}
    try:
        rows, errors = load_rows(p, load_supplements(cfg.supplements))
    except InputError as e:
        return {"ok": False, "error": str(e)}
    cfg.xlsx = p
    return {"ok": True, "sheet": p.name, "n": len(rows), "rejected_rows": errors}


def upload_sheet(cfg: Config, name: str, data: bytes) -> dict:
    """Check a tranche sheet before it is kept: it must load, with at least one valid row. Rows it rejects are
    listed with the reason (never guessed). A sheet with the same name is moved to inputs/_replaced/."""
    import tempfile
    try:
        n = intake.safe_name(name)
    except intake.Rejected as e:
        return {"ok": False, "error": str(e)}
    if not n.lower().endswith(".xlsx"):
        return {"ok": False, "error": "a tranche sheet is an Excel .xlsx file"}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / n
        t.write_bytes(data)
        try:
            rows, errors = load_rows(t, load_supplements(cfg.supplements))
        except InputError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - not an Excel file, or a damaged one
            return {"ok": False, "error": f"{n} could not be read as an Excel workbook ({type(e).__name__})"}
        if not rows:
            return {"ok": False, "error": "no valid row in the sheet: " + "; ".join(errors[:5])}
        dest = _inputs_dir(cfg) / n
        if dest.exists():
            old = _inputs_dir(cfg) / "_replaced" / f"{datetime.now():%Y%m%d-%H%M%S}-{n}"
            old.parent.mkdir(parents=True, exist_ok=True)
            dest.replace(old)
        dest.write_bytes(data)
    cfg.xlsx = dest
    return {"ok": True, "sheet": n, "n": len(rows), "rejected_rows": errors,
            "ids": [r.opp_id for r in rows]}


DATA_ROWS = [  # key, label, national?
    ("parcels", "Parcel boundaries & owners", False), ("municipal", "City limits", False),
    ("rules", "Zoning rules (ordinance)", False), ("districts", "Zoning district of each parcel", False),
    ("buildings", "Building footprints", False), ("flood", "Flood zones (FEMA)", True),
    ("wetlands", "Wetlands (USFWS)", True), ("airports", "Airports (FAA)", True),
    ("asr", "Existing towers (FCC)", True), ("elevation", "Ground elevation (USGS)", True),
    ("access", "Road access (field visit)", False),
]


def checklist(summ: dict) -> list[dict]:
    """One row per kind of data: built in / supplied by you / missing. Built-in rows need nothing from the client."""
    src = summ.get("sources") or {}
    needs = {n["key"] for n in summ.get("needs") or []}
    files = (summ.get("client") or {}).get("files") or {}
    county = (summ.get("place") or {}).get("county") or "the county"
    kb = set(summ.get("kb_jurisdictions") or [])
    out = []

    def row(key, label, state, text, action=None):
        out.append({"key": key, "label": label, "state": state, "text": text, "action": action})

    for key, label, national in DATA_ROWS:
        s = src.get(key, {})
        if key == "parcels":
            if files.get("parcels"):
                row(key, label, "yours", f"Your file: {files['parcels'][0]['path'].split('/')[-1]}")
            elif "parcels" in needs or (summ.get("coverage") is not None and summ["coverage"] < 0.8):
                row(key, label, "missing", f"Not available for {county}" if not summ.get("coverage") else
                    f"Only {summ['coverage'] * 100:.0f}% of the ring is covered", "parcels")
            elif s.get("status") == "failed":
                row(key, label, "missing", "Public source failed on the last run - generate again", "parcels")
            else:
                cov = summ.get("coverage")
                row(key, label, "built_in", "Built in: Pottawattamie County GIS" +
                    (f" ({cov * 100:.0f}% of the ring)" if cov is not None and cov < 0.995 else ""))
        elif key == "municipal":
            if files.get("city_limits"):
                row(key, label, "yours", "Your file")
            elif s.get("status") == "failed":
                row(key, label, "missing", "Public source failed - generate again, or upload", "city_limits")
            else:
                row(key, label, "built_in", "Built in: US Census" if s.get("status") == "Census fallback"
                    else "Built in: county GIS")
        elif key == "rules":
            for j in summ.get("jurisdictions") or []:
                k = j["key"]
                name = k.split(":", 1)[-1]
                if k.startswith("client:"):
                    row(key, label, "yours", f"{j.get('label') or name}: your rules workbook")
                elif k in kb:
                    row(key, label, "built_in", f"{j.get('label') or name}: built in"
                        + (f" ({j['share']:.0f}% of the ring)" if isinstance(j.get("share"), (int, float)) else ""))
            for n in summ.get("needs") or []:
                if n["key"].startswith("rules:"):
                    row(key, label, "missing", n["what"].replace("Zoning rules for ", "") + ": not in the tool",
                        n["key"])
        elif key == "districts":
            if files.get("zoning_map"):
                row(key, label, "yours", "Your zoning map file")
            elif "district" in needs:
                row(key, label, "missing", "Some parcels: district unknown", "district")
            elif any((f.get("fields") or {}).get("ZONING") for f in files.get("parcels") or []):
                row(key, label, "yours", "From the zoning column of your parcel file")
            elif "parcels" in needs:
                row(key, label, "waiting", "Comes with the parcel file (zoning column) or a zoning map")
            else:
                row(key, label, "built_in", "Built in: zoning layers / parcel records")
        elif key == "buildings":
            if files.get("buildings"):
                row(key, label, "yours", "Your file")
            elif s.get("status") in ("not covered", "failed", "suspect"):
                row(key, label, "missing", f"Not available for {county}" if s.get("status") == "not covered"
                    else "Public source failed - generate again, or upload", "buildings")
            else:
                row(key, label, "built_in", "Built in: Pottawattamie County GIS")
        elif key == "access":
            disp = summ.get("dispositions") or {}
            if "access" in needs:
                row(key, label, "missing", "Answer after the ring drive", "access")
            elif not (disp.get("Pursue") or disp.get("Unresolved")):
                row(key, label, "waiting", "Asked once there are candidate parcels")
            else:
                row(key, label, "yours", "Answered (field visit)")
        elif national:
            if s.get("status") == "failed":
                row(key, label, "retry", "Source was down on the last run - generate again")
            else:
                row(key, label, "built_in", "Built in (national data)")
    return out


ACTIONS = {  # needs key (or its prefix) -> how the client resolves it in the app
    "parcels": {"type": "upload", "kind": "parcels", "scope": "shared"},
    "buildings": {"type": "upload", "kind": "buildings", "scope": "shared"},
    "district": {"type": "upload_or_answer", "kind": "zoning_map", "scope": "site", "sheet": cd.WB_PARCEL},
    "anchors": {"type": "answer", "sheet": cd.WB_PARCEL}, "rf_lower": {"type": "answer", "sheet": cd.WB_PARCEL},
    "cb_relief": {"type": "answer", "sheet": cd.WB_PARCEL}, "dwelling_sep": {"type": "answer", "sheet": cd.WB_PARCEL},
    "flood_policy": {"type": "answer", "sheet": cd.WB_SITE}, "oak_radio": {"type": "answer", "sheet": cd.WB_SITE},
    "access": {"type": "answer", "sheet": cd.WB_FIELD},
    "chapter": {"type": "upload", "kind": "ordinances", "scope": "shared"},
}


def task_list(summ: dict) -> list[dict]:
    out = []
    for n in summ.get("needs") or []:
        k = n["key"]
        if k.startswith("rules:"):
            act = {"type": "rules", "name": k.split(":", 1)[1], "template": cd.rules_file_name(k.split(":", 1)[1])}
        elif k.startswith("outage:"):
            kind = {"parcels": "parcels", "municipal": "city_limits", "buildings": "buildings",
                    "county_zoning": "zoning_map"}.get(k.split(":", 1)[1], "parcels")
            act = {"type": "upload", "kind": kind, "scope": "site", "or_retry": True}
        elif k.startswith("bad:"):
            act = {"type": "fix"}
        else:
            act = ACTIONS.get(k, {"type": "info"})
        out.append({**n, "action": act})
    return out


def site_detail(cfg: Config, opp: str) -> dict:
    rows, _ = load_sites(cfg)
    r = rows.get(opp)
    if not r:
        raise KeyError(opp)
    st = _run_status(cfg, opp) or {}
    summ = _read_json(cfg.out / opp / "summary.json") if st else None
    report = cfg.out / opp / f"{opp}_Desktop_Audit.docx"
    stp = cfg.out / opp / "run_status.json"
    generated_at = stp.stat().st_mtime if stp.exists() and st.get("stage") == "complete" else 0
    changed = intake.latest_change(opp)
    ans = cd.workbook_rows(opp)
    return {
        "id": opp, "row": {"market": r.customer_market, "fa": r.fa_number, "lat": r.lat, "lon": r.lon,
                           "radius_ft": r.radius_ft, "rad_ft": r.rad_ft, "state": r.state},
        "run": st, "running": opp in JOBS.running_ids() if JOBS else False,
        "summary": None if not summ else {k: summ.get(k) for k in (
            "completeness", "completeness_notes", "proceed", "reason", "reco_summary", "level", "dispositions", "tower_h_ft",
            "place", "warnings", "coverage")} | {"client_values": (summ.get("client") or {}).get("values"),
                                                  "client_problems": (summ.get("client") or {}).get("problems")},
        "has_report": report.exists(), "report_locked": (cfg.out / opp / f"{opp}_Desktop_Audit.new.docx").exists(),
        "stale": bool(generated_at and changed > generated_at + 1),
        "old_summary": bool(summ) and "needs" not in summ,    # made before the app existed: generate again
        "checklist": checklist(summ) if summ else [], "tasks": task_list(summ) if summ else [],
        "answers": {"site": ans.get(cd.WB_SITE, []), "parcel": ans.get(cd.WB_PARCEL, []),
                    "field": ans.get(cd.WB_FIELD, [])} if ans else None,
        "files": intake.list_files(opp),
        "workbook": cd._rel(cd.workbook_path(opp)) if cd.workbook_path(opp).exists() else None,
    }


# ---------------------------------------------------------------------------------------------- HTTP
CFG: Config | None = None
JOBS: Jobs | None = None


def _attachment(name: str) -> str:
    """Content-Disposition for any file name (an HTTP header must be Latin-1; the UTF-8 form carries the real name)."""
    plain = re.sub(r'[^A-Za-z0-9 ._()-]', "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"


FILE_TYPES = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".pdf": "application/pdf",
              ".txt": "text/plain; charset=utf-8", ".htm": "text/html; charset=utf-8", ".html": "text/html; charset=utf-8",
              ".geojson": "application/geo+json", ".json": "application/json", ".kml": "application/vnd.google-earth.kml+xml",
              ".kmz": "application/vnd.google-earth.kmz", ".zip": "application/zip", ".csv": "text/csv; charset=utf-8"}


class Handler(BaseHTTPRequestHandler):
    server_version = "DesktopAudit/1"

    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    # -- guards: this server is for the browser on this computer only
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code: int, body, ctype="application/json; charset=utf-8", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _err(self, code: int, msg: str):
        self._send(code, {"error": msg})

    def _file(self, p: Path, ctype: str, download_name: str | None = None):
        if not p.exists():
            return self._err(404, "not found")
        hdr = {"Content-Disposition": f'attachment; filename="{download_name}"'} if download_name else None
        self._send(200, p.read_bytes(), ctype, hdr)

    def _opp(self, s: str) -> str:
        s = s.upper()
        if not OPP_RE.match(s):
            raise ValueError("bad site id")
        return s

    def do_GET(self):
        if not self._host_ok():
            return self._err(403, "local use only")
        u = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        try:
            if not parts or parts == ["index.html"]:
                return self._file(STATIC / "index.html", "text/html; charset=utf-8")
            if parts == ["api", "sheets"]:
                return self._send(200, list_sheets(CFG))
            if parts == ["api", "sites"]:
                return self._send(200, site_list(CFG))
            if parts[:2] == ["api", "job"] and len(parts) == 3:
                return self._send(200, JOBS.status(parts[2]))
            if parts[:2] == ["api", "site"] and len(parts) >= 3:
                opp = self._opp(parts[2])
                if len(parts) == 3:
                    return self._send(200, site_detail(CFG, opp))
                if parts[3] == "report":
                    return self._file(CFG.out / opp / f"{opp}_Desktop_Audit.docx",
                                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                      f"{opp}_Desktop_Audit.docx")
                if parts[3] == "file":
                    q = parse_qs(u.query)
                    try:
                        data, name = intake.stored_file(opp, *((q.get(k) or [""])[0] for k in ("kind", "scope", "name")))
                    except intake.Rejected as e:
                        return self._err(404, str(e))
                    return self._send(200, data, FILE_TYPES.get(Path(name).suffix.lower(), "application/octet-stream"),
                                      {"Content-Disposition": _attachment(name)})
                if parts[3] == "workbook":
                    return self._file(cd.workbook_path(opp),
                                      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                      f"{opp}_fill_in.xlsx")
            if parts == ["api", "rules-template"]:
                name = cd.rules_file_name((parse_qs(u.query).get("name") or [""])[0])
                p = cd.CLIENT_DIR / cd.SHARED / "zoning_rules" / name
                if name == ".xlsx":
                    return self._err(400, "no name")
                if not p.exists():
                    cd.write_rules_template(name[:-5], "")
                return self._file(p, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", name)
            return self._err(404, "not found")
        except KeyError:
            return self._err(404, "not found")
        except ValueError as e:
            return self._err(400, str(e))
        except InputError as e:
            return self._err(500, f"The tranche sheet could not be read: {e}")
        except Exception as e:  # noqa: BLE001
            log.exception("GET %s", self.path)
            return self._err(500, f"{type(e).__name__}: {e}")

    def do_POST(self):
        # The custom header cannot be sent cross-site without a CORS pre-flight, which this server never approves:
        # a web page elsewhere cannot make this app upload, delete or run anything.
        if not self._host_ok() or self.headers.get("X-Desktop-Audit") != "1":
            return self._err(403, "local use only")
        n = int(self.headers.get("Content-Length") or 0)
        if n > intake.MAX_BYTES * 1.4:
            return self._err(413, "upload too large")
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._err(400, "bad request")
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        try:
            if parts == ["api", "sheet"]:              # switch to another tranche sheet in inputs/
                return self._send(200, use_sheet(CFG, body.get("name", "")))
            if parts == ["api", "sheet-upload"]:       # a new tranche sheet (e.g. the evaluation rings)
                return self._send(200, upload_sheet(CFG, body.get("name", ""), base64.b64decode(body.get("data", ""))))
            if parts == ["api", "generate"]:
                ids = [self._opp(i) for i in body.get("ids") or []]
                rows, _ = load_sites(CFG)
                unknown = [i for i in ids if i not in rows]
                if not ids or unknown:
                    return self._err(400, f"not in the tranche sheet: {', '.join(unknown) or 'no site given'}")
                return self._send(200, JOBS.start(ids))
            if parts[:2] == ["api", "site"] and len(parts) == 4:
                opp = self._opp(parts[2])
                rows, _ = load_sites(CFG)
                if opp not in rows:
                    return self._err(404, "site not in the tranche sheet")
                r = rows[opp]
                site = {"lat": r.lat, "lon": r.lon, "radius_ft": r.radius_ft}
                if parts[3] == "upload":
                    files = [(f["name"], base64.b64decode(f["data"])) for f in body.get("files") or []]
                    cd.ensure_folders(opp)
                    try:
                        res = intake.store(opp, body.get("kind", ""), body.get("scope", "site"), files, site)
                    except intake.Rejected as e:
                        return self._send(200, {"ok": False, "error": str(e)})
                    return self._send(200, res)
                if parts[3] == "check":         # check without storing (the page uses upload; kept for tests)
                    files = [(f["name"], base64.b64decode(f["data"])) for f in body.get("files") or []]
                    try:
                        return self._send(200, intake.check(opp, body.get("kind", ""), files, site))
                    except intake.Rejected as e:
                        return self._send(200, {"ok": False, "error": str(e)})
                if parts[3] == "remove":
                    try:
                        moved = intake.remove(opp, body.get("kind", ""), body.get("scope", "site"), body.get("name", ""))
                    except intake.Rejected as e:
                        return self._err(400, str(e))
                    return self._send(200, {"ok": True, "moved": moved})
                if parts[3] == "answer":
                    try:
                        clean = cd.save_answer(opp, body.get("sheet", ""), body.get("key", ""), body.get("fields") or {})
                    except cd.WorkbookLocked as e:
                        return self._send(200, {"ok": False, "error": str(e)})
                    except ValueError as e:
                        return self._send(200, {"ok": False, "error": str(e)})
                    return self._send(200, {"ok": True, "saved": clean})
                if parts[3] == "open-folder":
                    d = cd.ensure_folders(opp) if body.get("which") != "report" else CFG.out / opp
                    if hasattr(os, "startfile") and d.exists():
                        os.startfile(d)          # noqa: S606 - a folder of this app, on this computer
                    return self._send(200, {"ok": True, "folder": str(d)})
            return self._err(404, "not found")
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("POST %s", self.path)
            return self._err(500, f"{type(e).__name__}: {e}")


def make_server(cfg: Config, port: int = 8765) -> ThreadingHTTPServer:
    global CFG, JOBS
    CFG, JOBS = cfg, Jobs(cfg)
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="da.app", description="Local Desktop Audit app (browser)")
    ap.add_argument("--xlsx", default=str(ROOT / "inputs" / "Tinlam Tranche Release.xlsx"))
    ap.add_argument("--out", default=str(ROOT / "output"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--mode", choices=["auto", "refresh", "offline"], default="auto")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--client-dir", help="folder with the client's files and answers (default: client_data/); "
                                         "use a copy for a demo or training")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if a.client_dir:
        cd.CLIENT_DIR = Path(a.client_dir).resolve()
    try:
        srv = make_server(Config(a.xlsx, a.out, a.mode), a.port)
    except OSError:
        print(f"Port {a.port} is in use - the app is probably already running. Opening it.")
        webbrowser.open(f"http://127.0.0.1:{a.port}/")
        return 0
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Desktop Audit app: {url}\nKeep this window open while you use the app; close it to stop.")
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
