"""Load and validate rows from a Tinlam tranche spreadsheet."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import openpyxl
import yaml

# Normalised header -> attribute name. Headers are matched after lower-casing and
# collapsing whitespace, so "Tinlam  Region" and "Tinlam Region" both work.
HEADER_MAP = {
    "tinlam opportunity id": "opp_id",
    "relo site fa number": "fa_number",
    "tinlam sam": "sam",
    "tinlam intake": "intake",
    "customer market": "customer_market",
    "state": "state",
    "tta region": "customer_region",
    "tinlam region": "tinlam_region",
    "original site latitude": "lat",
    "original site longitude": "lon",
    "requested rad": "rad_ft",
    "search ring radius": "radius_ft",
    # optional: the SCIP's "Existing Ground Elevation: (AMSL)" - not in the current tranche sheet
    "existing ground elevation": "ground_ft",
    "existing ground elevation (amsl)": "ground_ft",
    "existing ground elevation: (amsl)": "ground_ft",
}
REQUIRED = ["opp_id", "lat", "lon", "rad_ft", "radius_ft"]
# Plausibility bounds: a value outside them is almost always a unit or typing error, so the row is rejected with
# the reason rather than run (never guessed). Client rings seen: 779-3,281 ft; RADs 120-500 ft.
MIN_RADIUS_FT, MAX_RADIUS_FT = 100, 26400     # 5 miles
MAX_RAD_FT = 2000


class InputError(ValueError):
    pass


@dataclass
class SiteRow:
    opp_id: str
    fa_number: str
    customer_market: str
    state: str
    customer_region: str
    tinlam_region: str
    lat: float
    lon: float
    rad_ft: float
    radius_ft: float
    sheet: str
    row_number: int
    source_file: str
    filled: dict = None        # field -> supplement record (value, source, quote) for cells blank in the sheet
    ground_ft: float | None = None   # existing site ground elevation AMSL, if given (sheet column or supplement)

    @property
    def short_id(self) -> str:
        m = re.search(r"(\d+)$", self.opp_id)
        return m.group(1) if m else self.opp_id


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "")).strip().lower()


def load_supplements(path: str | Path | None) -> dict:
    """Optional YAML of values for cells that are blank in the sheet, each with the document it came from."""
    if not path or not Path(path).exists():
        return {}
    return {k.upper(): v for k, v in (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).items()}


def load_overrides(path: str | Path | None) -> dict:
    """Optional YAML of facts a reviewer supplies after the first run (docs/FAULT_TOLERANCE.md, "human input"):
        TI-OPP-43986:
          parcels:
            "754012476019": {district: M-1, source: "Oakland zoning map from the City Clerk, 2026-12-10"}
    Every entry must name its source; one without a source is rejected, so the report never shows an unsourced fact."""
    if not path or not Path(path).exists():
        return {}
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = {}
    for opp, blob in raw.items():
        parcels = {}
        for pin, o in ((blob or {}).get("parcels") or {}).items():
            if not isinstance(o, dict) or not str(o.get("source") or "").strip():
                raise InputError(f"overrides: {opp} parcel {pin} has no 'source' - every reviewer fact must cite one")
            parcels[str(pin)] = dict(o)
        out[str(opp).upper()] = {"parcels": parcels}
    return out


def load_rows(path: str | Path, supplements: dict | None = None) -> tuple[list[SiteRow], list[str]]:
    """Return (valid rows, list of validation errors). Invalid rows are reported, never guessed.
    A blank required cell may be filled from `supplements` (a sourced value); a filled cell is never overridden."""
    path = Path(path)
    supplements = supplements or {}
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise InputError(f"{path.name}: empty sheet")
    header = [_norm(h) for h in rows[0]]
    col = {}
    for i, h in enumerate(header):
        if h in HEADER_MAP:
            col[HEADER_MAP[h]] = i
    missing = [k for k in REQUIRED if k not in col]
    if missing:
        raise InputError(f"{path.name}: missing required columns {missing}; found {header}")

    good, errors, seen = [], [], {}
    for rn, r in enumerate(rows[1:], start=2):
        if not any(v not in (None, "") for v in r):
            continue
        get = lambda k: r[col[k]] if k in col and col[k] < len(r) else None  # noqa: E731
        opp = str(get("opp_id") or "").strip()
        problems = []
        vals, filled = {}, {}
        sup = supplements.get(opp.upper(), {})
        for k in ("lat", "lon", "rad_ft", "radius_ft"):
            v = get(k)
            if k in sup:
                if v in (None, ""):
                    v = sup[k]["value"]
                    filled[k] = sup[k]
                elif float(v) != float(sup[k]["value"]):
                    errors.append(f"row {rn} {opp}: supplement for {k} ({sup[k]['value']}) ignored - sheet has {v}")
            try:
                vals[k] = float(v)
            except (TypeError, ValueError):
                problems.append(f"{k} is missing or not numeric ({v!r})")
        ground = get("ground_ft") if "ground_ft" in col else None
        if ground in (None, "") and "ground_ft" in sup:
            ground = sup["ground_ft"]["value"]
            filled["ground_ft"] = sup["ground_ft"]
        try:
            ground = float(ground) if ground not in (None, "") else None
        except (TypeError, ValueError):
            problems.append(f"existing ground elevation is not numeric ({ground!r})")
            ground = None
        lat, lon = vals.get("lat"), vals.get("lon")
        swapped = lat is not None and lon is not None and 18 <= lon <= 72 and -180 <= lat <= -60
        if swapped:
            problems.append(f"latitude/longitude look swapped ({lat}, {lon})")
        elif "lat" in vals and not (-90 <= vals["lat"] <= 90):
            problems.append(f"latitude out of range ({vals['lat']})")
        if "lon" in vals and not swapped and not (-180 <= vals["lon"] <= 180):
            problems.append(f"longitude out of range ({vals['lon']})")
        if vals.get("radius_ft", 1) <= 0 or vals.get("rad_ft", 1) <= 0:
            problems.append("RAD and search ring radius must be positive")
        else:
            if not (MIN_RADIUS_FT <= vals.get("radius_ft", MIN_RADIUS_FT) <= MAX_RADIUS_FT):
                problems.append(f"search ring radius {vals['radius_ft']:g} ft is outside the plausible range "
                                f"{MIN_RADIUS_FT}-{MAX_RADIUS_FT:,} ft (unit error?)")
            if vals.get("rad_ft", 0) > MAX_RAD_FT:
                problems.append(f"requested RAD {vals['rad_ft']:g} ft is above {MAX_RAD_FT} ft (unit error?)")
        if lat is not None and lon is not None and not problems:
            if 60 <= lon <= 180 and 18 <= lat <= 72:
                problems.append(f"longitude {lon} is positive - a US site needs a negative (west) longitude")
            elif not (18 <= lat <= 72 and -180 <= lon <= -60):
                problems.append(f"coordinates ({lat}, {lon}) are outside the United States")
        if not opp:
            problems.append("opportunity id is blank")
        elif opp.upper() in seen:
            problems.append(f"duplicate opportunity id (first seen in row {seen[opp.upper()]})")
        if problems:
            errors.append(f"row {rn} {opp or '?'}: " + "; ".join(problems))
            continue
        seen[opp.upper()] = rn
        fa = get("fa_number")
        if isinstance(fa, float) and fa.is_integer():
            fa = int(fa)
        good.append(SiteRow(
            opp_id=opp, fa_number=str(fa or ""),
            customer_market=str(get("customer_market") or ""), state=str(get("state") or ""),
            customer_region=str(get("customer_region") or ""), tinlam_region=str(get("tinlam_region") or ""),
            lat=vals["lat"], lon=vals["lon"], rad_ft=vals["rad_ft"], radius_ft=vals["radius_ft"],
            sheet=ws.title, row_number=rn, source_file=path.name, filled=filled,
            ground_ft=ground,
        ))
    return good, errors


def find_rows(rows: list[SiteRow], ids: list[str]) -> tuple[list[SiteRow], list[str]]:
    """Match ids like '35820' or 'TI-OPP-35820'."""
    out, missing = [], []
    for want in ids:
        w = want.strip().upper()
        hit = [r for r in rows if r.opp_id.upper() == w or r.short_id == w.split("-")[-1]]
        if hit:
            out.append(hit[0])
        else:
            missing.append(want)
    return out, missing
