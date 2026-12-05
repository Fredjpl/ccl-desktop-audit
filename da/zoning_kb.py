"""Load the curated zoning knowledge base and verify every quoted anchor against its source text.

The knowledge base (kb/*.yaml) is written once per jurisdiction (by a person, optionally helped by an AI agent).
At run time this module re-reads the source document and checks that every anchor quote really occurs in it,
and on the cited page. Anything that fails is marked unverified and surfaces in the report and the CLI log.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
KB_DIR = ROOT / "kb"


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("�", "'")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _pages(local_file: Path) -> list[str]:
    cache = local_file.with_suffix(local_file.suffix + ".pages.json")
    if cache.exists() and cache.stat().st_mtime >= local_file.stat().st_mtime:
        return json.loads(cache.read_text(encoding="utf-8"))
    if local_file.suffix.lower() == ".pdf":
        import pdfplumber
        with pdfplumber.open(local_file) as pdf:
            pages = [(p.extract_text() or "") for p in pdf.pages]
    else:
        pages = [local_file.read_text(encoding="utf-8")]
    cache.write_text(json.dumps(pages), encoding="utf-8")
    return pages


@dataclass
class Provision:
    id: str
    jurisdiction: str
    section: str
    anchor: str
    topic: str = ""
    page: int | None = None
    found_page: int | None = None
    verified: bool = False

    def where(self, src_title: str) -> str:
        pg = self.found_page or self.page
        return f"{src_title} § {self.section}" + (f", PDF p. {pg}" if pg else "")


@dataclass
class Jurisdiction:
    key: str
    name: str
    kind: str
    source: dict
    contacts: list
    general: dict[str, Provision]
    districts: dict
    process: dict
    raw: dict
    problems: list[str] = field(default_factory=list)

    def provision(self, pid: str) -> Provision:
        return self.general[pid]


def _verify(p: Provision, pages: list[str], norm_pages: list[str]) -> None:
    a = _norm(p.anchor)
    if not a:
        return
    order = list(range(len(pages)))
    if p.page:  # check the cited page and its neighbours first
        pref = [p.page - 1, p.page - 2, p.page]
        order = [i for i in pref if 0 <= i < len(pages)] + [i for i in order if i not in pref]
    for i in order:
        if a in norm_pages[i]:
            p.verified, p.found_page = True, (i + 1 if len(pages) > 1 else None)
            return
    # anchors may straddle a page break
    for i in range(len(pages) - 1):
        if a in norm_pages[i] + norm_pages[i + 1]:
            p.verified, p.found_page = True, i + 1
            return


def load(key: str) -> Jurisdiction:
    raw = yaml.safe_load((KB_DIR / f"{key}.yaml").read_text(encoding="utf-8"))
    src = raw["source"]
    local = ROOT / src["local_file"]
    problems = []
    pages = _pages(local) if local.exists() else []
    if not pages:
        problems.append(f"source file missing: {local}")
    norm_pages = [_norm(t) for t in pages]
    if local.suffix == ".txt" and pages:
        m = re.search(r"RETRIEVED:\s*(\S+)", pages[0])
        src.setdefault("retrieved", m.group(1) if m else "")
    elif local.exists():
        meta = local.with_suffix(local.suffix + ".meta.json")
        if meta.exists():
            src.setdefault("retrieved", json.loads(meta.read_text())["retrieved"])
        else:
            import datetime
            src.setdefault("retrieved", datetime.date.fromtimestamp(local.stat().st_mtime).isoformat())

    general = {}
    for g in raw.get("general", []):
        p = Provision(id=g["id"], jurisdiction=key, section=str(g["section"]), anchor=" ".join(g["anchor"].split()),
                      topic=g.get("topic", ""), page=g.get("page"))
        _verify(p, pages, norm_pages)
        if not p.verified:
            problems.append(f"{key}: anchor for {p.id} (§{p.section}) not found in source")
        general[p.id] = p

    districts = {}
    for code, d in (raw.get("districts") or {}).items():
        d = dict(d)
        for part in ("by_right", "conditional", "setbacks"):
            if isinstance(d.get(part), dict) and d[part].get("anchor"):
                pr = Provision(id=f"{key}:{code}:{part}", jurisdiction=key, section=str(d[part]["section"]),
                               anchor=" ".join(d[part]["anchor"].split()), page=d[part].get("page"))
                _verify(pr, pages, norm_pages)
                if not pr.verified:
                    problems.append(f"{key}: anchor for {code} {part} (§{pr.section}) not found in source")
                d[part + "_prov"] = pr
        districts[code] = d

    # other published copies of the same ordinance: every anchor must also be found there
    provs = list(general.values()) + [d[x] for d in districts.values() for x in ("by_right_prov", "conditional_prov", "setbacks_prov") if x in d]
    for alt in src.get("also_verified", []) or []:
        apath = ROOT / alt["local_file"]
        if not apath.exists():
            problems.append(f"{key}: alternate copy missing: {apath}")
            continue
        joined = _norm(" ".join(_pages(apath)))
        missing = [p.id for p in provs if _norm(p.anchor) not in joined]
        alt["result"] = f"{len(provs) - len(missing)}/{len(provs)} anchors found"
        for pid in missing:
            problems.append(f"{key}: anchor {pid} not found in alternate copy {alt['url']}")

    return Jurisdiction(key=key, name=raw["name"], kind=raw["kind"], source=src, contacts=raw.get("contacts", []),
                        general=general, districts=districts, process=raw.get("process", {}), raw=raw,
                        problems=problems)


def load_all() -> dict[str, Jurisdiction]:
    """Every kb/*.yaml file is one jurisdiction (files starting with '_' are ignored)."""
    return {f.stem: load(f.stem) for f in sorted(KB_DIR.glob("*.yaml")) if not f.stem.startswith("_")}


def city_index(kb: dict[str, Jurisdiction]) -> dict[str, str]:
    """Lower-cased municipal-boundary name -> KB key, for cities that have a knowledge-base file."""
    return {j.raw["municipal_name"].strip().lower(): k for k, j in kb.items() if j.raw.get("municipal_name")}


if __name__ == "__main__":
    for k, j in load_all().items():
        n = len(j.general) + sum(1 for d in j.districts.values() for x in ("by_right_prov", "conditional_prov", "setbacks_prov") if x in d)
        print(f"{k}: {n} anchors, {len(j.problems)} problems")
        for alt in j.source.get("also_verified", []) or []:
            print(f"    also checked {alt['url']}: {alt.get('result')}")
        for p in j.problems:
            print("   ", p)
        for p in j.general.values():
            if p.page and p.found_page and p.page != p.found_page:
                print(f"    note: {p.id} cited p.{p.page}, found p.{p.found_page}")
        for code, d in j.districts.items():
            for x in ("by_right_prov", "conditional_prov", "setbacks_prov"):
                pr = d.get(x)
                if pr and pr.page and pr.found_page and pr.page != pr.found_page:
                    print(f"    note: {code} {x} cited p.{pr.page}, found p.{pr.found_page}")
