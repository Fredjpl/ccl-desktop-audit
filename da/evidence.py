"""Evidence registry: every material claim in the report points at one of these records.

Kinds:
  input     - a field from the tranche spreadsheet row
  dataset   - a record returned by a public API / dataset (URL + query + record id)
  document  - a quoted passage from an ordinance / statute (URL + section + page + quote)
  derived   - a computation made by this tool from other evidence (lists its inputs)
  assumption- a stated modelling assumption (not a fact)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Evidence:
    id: str
    kind: str
    title: str
    source: str = ""            # URL or file
    locator: str = ""           # section/page/record id/query
    quote: str = ""             # verbatim passage (documents) or key values (datasets)
    retrieved: str = ""         # ISO date of retrieval
    derived_from: list[str] = field(default_factory=list)
    verified: Optional[bool] = None   # for documents: did the quote match the source text?
    raw: list[str] = field(default_factory=list)   # raw responses on disk (data/cache/...) behind a dataset record

    def cite(self) -> str:
        return f"[{self.id}]"


class EvidenceLog:
    def __init__(self) -> None:
        self.items: list[Evidence] = []
        self._by_key: dict[str, Evidence] = {}

    def add(self, kind: str, title: str, key: Optional[str] = None, **kw) -> Evidence:
        if key and key in self._by_key:
            return self._by_key[key]
        ev = Evidence(id=f"E{len(self.items) + 1}", kind=kind, title=title, **kw)
        self.items.append(ev)
        if key:
            self._by_key[key] = ev
        return ev

    def get(self, key: str) -> Optional[Evidence]:
        return self._by_key.get(key)
