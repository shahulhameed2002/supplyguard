"""Contract library: load MSA PDFs, split them into numbered sections, and search them with BM25.

A section (e.g. "8.2 Late Delivery Liquidated Damages") is the unit we cite, so every quote carries
the document name, the section number and the page.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
from rank_bm25 import BM25Okapi

log = logging.getLogger("supplyguard.contracts")

# "8.2 Late Delivery Liquidated Damages" or "12. Force Majeure"
HEADING = re.compile(r"^(\d{1,2}(?:\.\d{1,2})?)\.?\s+([A-Z][A-Za-z ,&()'\-]{2,80})$")
AGREEMENT_NO = re.compile(r"Agreement No\.?\s*:\s*([A-Z0-9][A-Z0-9\-]+)", re.IGNORECASE)
TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


@dataclass
class Section:
    contract_id: str
    doc_name: str
    number: str          # "8.2"
    title: str           # "Late Delivery Liquidated Damages"
    text: str            # body text, whitespace collapsed
    page: int

    @property
    def label(self) -> str:
        return f"Section {self.number} ({self.title})"


@dataclass
class Contract:
    contract_id: str
    doc_name: str
    parties: str
    sections: list[Section] = field(default_factory=list)
    full_text: str = ""
    bm25: BM25Okapi | None = None

    def section(self, number: str) -> Section | None:
        return next((s for s in self.sections if s.number == number), None)

    def search(self, query: str, k: int = 4) -> list[tuple[Section, float]]:
        if not self.bm25 or not self.sections:
            return []
        scores = self.bm25.get_scores(tokenize(query))
        ranked = sorted(zip(self.sections, scores), key=lambda x: -x[1])
        return [(s, float(sc)) for s, sc in ranked[:k] if sc > 0]


def parse_contract(path: Path) -> Contract:
    with pdfplumber.open(path) as pdf:
        pages = [(i + 1, p.extract_text() or "") for i, p in enumerate(pdf.pages)]
    full = "\n".join(t for _, t in pages)
    m = AGREEMENT_NO.search(full)
    contract_id = m.group(1).upper() if m else path.stem.upper()
    parties = ""
    pm = re.search(r"between (.+?) \(the \"Seller\"\)\s*and (.+?) \(the \"Customer\"\)", re.sub(r"\s+", " ", full))
    if pm:
        parties = f"{pm.group(1)} and {pm.group(2)}"

    sections: list[Section] = []
    cur_num, cur_title, cur_page, buf = None, None, 1, []

    def flush():
        if cur_num and buf:
            body = re.sub(r"\s+", " ", " ".join(buf)).strip()
            if body:
                sections.append(Section(contract_id, path.name, cur_num, cur_title, body, cur_page))

    for page_no, text in pages:
        for line in text.split("\n"):
            s = line.strip()
            hm = HEADING.match(s)
            if hm:
                flush()
                cur_num, cur_title, cur_page, buf = hm.group(1), hm.group(2).strip(), page_no, []
            elif cur_num:
                buf.append(s)
    flush()
    c = Contract(contract_id=contract_id, doc_name=path.name, parties=parties, sections=sections, full_text=full)
    if sections:
        c.bm25 = BM25Okapi([tokenize(f"{s.title} {s.text}") for s in sections])
    return c


class ContractLibrary:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.contracts: dict[str, Contract] = {}

    def load(self) -> "ContractLibrary":
        self.contracts = {}
        for path in sorted(self.folder.glob("*.pdf")):
            try:
                c = parse_contract(path)
                self.contracts[c.contract_id] = c
                log.info("contract %s: %d sections from %s", c.contract_id, len(c.sections), path.name)
            except Exception as e:  # one bad PDF must not stop the service
                log.error("could not read contract %s: %s", path.name, e)
        return self

    def get(self, contract_id: str) -> Contract | None:
        return self.contracts.get(contract_id.upper())

    @property
    def ready(self) -> bool:
        return bool(self.contracts) and all(c.sections for c in self.contracts.values())
