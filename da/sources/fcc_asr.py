"""FCC Antenna Structure Registration (ASR) from the FCC's weekly public bulk file.

r_tower.zip contains pipe-delimited tables keyed by registration number:
  RA.dat  registration: [3] reg no, [8] status code, [12] date constructed, [13] date dismantled,
          [23] address, [24] city, [25] state, [28] structure height (m), [29] ground elevation (m),
          [30] overall height AGL (m), [32] structure type
  CO.dat  coordinates:  [3] reg no, [6..9] lat d/m/s/dir, [11..14] lon d/m/s/dir
  EN.dat  entities:     [3] reg no, [5] entity type (O = owner), [9] name
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from ..geo import haversine_ft
from .http import download, CACHE_DIR

URL = "https://data.fcc.gov/download/pub/uls/complete/r_tower.zip"
SEARCH_URL = "https://wireless2.fcc.gov/UlsApp/AsrSearch/asrRegistrationSearch.jsp"
STATUS = {"C": "Constructed", "G": "Granted", "A": "Granted (not constructed)", "D": "Dismantled",
          "T": "Terminated", "I": "Dismissed", "R": "Cancelled", "W": "Withdrawn", "P": "Pending"}
M2FT = 3.28084


def _dms(d, mnt, s, hemi):
    try:
        v = float(d) + float(mnt or 0) / 60 + float(s or 0) / 3600
    except ValueError:
        return None
    return -v if hemi in ("S", "W") else v


def _build_state_index(zpath: Path, state: str) -> list[dict]:
    out_path = CACHE_DIR / f"asr_{state}.json"
    if out_path.exists() and out_path.stat().st_mtime >= zpath.stat().st_mtime:
        return json.loads(out_path.read_text())
    z = zipfile.ZipFile(zpath)
    ra = {}
    with z.open("RA.dat") as f:
        for line in io.TextIOWrapper(f, encoding="latin1"):
            p = line.rstrip("\n").split("|")
            if len(p) < 33 or p[25] != state:
                continue
            ra[p[3]] = p
    co = {}
    with z.open("CO.dat") as f:
        for line in io.TextIOWrapper(f, encoding="latin1"):
            p = line.rstrip("\n").split("|")
            if len(p) > 14 and p[3] in ra and p[3] not in co:
                lat, lon = _dms(p[6], p[7], p[8], p[9]), _dms(p[11], p[12], p[13], p[14])
                if lat is not None and lon is not None:
                    co[p[3]] = (lat, lon)
    owners = {}
    with z.open("EN.dat") as f:
        for line in io.TextIOWrapper(f, encoding="latin1"):
            p = line.rstrip("\n").split("|")
            if len(p) > 9 and p[3] in ra and p[5] == "O":
                owners[p[3]] = p[9]
    recs = []
    for reg, p in ra.items():
        if reg not in co:
            continue
        def fnum(x):
            try:
                return round(float(x) * M2FT)
            except ValueError:
                return None
        recs.append({
            "reg": reg, "status": STATUS.get(p[8], p[8]), "status_code": p[8],
            "constructed": p[12], "dismantled": p[13], "address": p[23], "city": p[24],
            "height_ft": fnum(p[28]), "overall_agl_ft": fnum(p[30]), "ground_ft": fnum(p[29]),
            "type": p[32], "owner": owners.get(reg, ""), "lat": co[reg][0], "lon": co[reg][1],
        })
    out_path.write_text(json.dumps(recs))
    return recs


GONE = ("D", "T", "I", "R", "W")       # dismantled, terminated, dismissed, cancelled, withdrawn
BUILT, GRANTED = ("C",), ("G", "A")    # the DA counts "constructed/granted" towers; pending (P) is listed apart


def towers_near(lat: float, lon: float, radius_ft: float, state: str = "IA", include_gone: bool = False):
    """Registrations within radius_ft of the point, nearest first. Gone registrations are skipped unless
    include_gone (used to explain count differences with human audits)."""
    zpath, retrieved = download(URL, CACHE_DIR / "r_tower.zip")
    recs = _build_state_index(zpath, state)
    hits = []
    for r in recs:
        if r["status_code"] in GONE and not include_gone:
            continue
        d = haversine_ft(lat, lon, r["lat"], r["lon"])
        if d <= radius_ft:
            hits.append({**r, "dist_ft": round(d)})
    hits.sort(key=lambda r: r["dist_ft"])
    return hits, retrieved


def split_counts(towers: list[dict]) -> dict:
    return {"constructed": sum(t["status_code"] in BUILT for t in towers),
            "granted": sum(t["status_code"] in GRANTED for t in towers),
            "pending": sum(t["status_code"] == "P" for t in towers),
            "other": sum(t["status_code"] not in BUILT + GRANTED + ("P",) for t in towers)}
