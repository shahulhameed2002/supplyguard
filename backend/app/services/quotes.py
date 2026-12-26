"""Verbatim quote checker: a quote counts only if its words really appear in the source text."""
from __future__ import annotations

import re


def norm(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_in(quote: str, source: str) -> bool:
    q = norm(quote).strip(" .")
    return bool(q) and q in norm(source)


def whole_sentence(quote: str, source: str) -> str:
    """The full source sentence that contains the quote. PDFs wrap lines, so a model may copy only the first half
    ("... delayed by 6" / "days."). The returned text always comes from the source, never from the model."""
    if quote_in(quote, source):
        for unit in split_sentences(source):
            if quote_in(quote, unit):
                return unit
    return quote


def numbers_in(value: str) -> list[str]:
    return re.findall(r"\d+(?:[.,]\d+)*", value)


def _as_numbers(text: str) -> set:
    from decimal import Decimal, InvalidOperation
    out = set()
    for n in numbers_in(text):
        try:
            out.add(Decimal(n.replace(",", "")).normalize())
        except InvalidOperation:
            pass
    return out


def value_in_quote(value, quote: str) -> bool:
    """Every number in the value must appear in the quote as a whole number (25000 matches "25,000";
    0 does NOT match "25,000")."""
    wanted = _as_numbers(str(value))
    return bool(wanted) and wanted <= _as_numbers(quote)


_HEADER = re.compile(r"^[A-Za-z][A-Za-z .()/&-]{0,40}:\s*\S")


def split_sentences(text: str) -> list[str]:
    """Split a document into quotable units: header lines ("Date: ...") stand alone, body text is split
    into sentences. Wrapped PDF lines are joined back first, so a quote is one whole sentence."""
    units: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            joined = re.sub(r"\s+", " ", " ".join(buf)).strip()
            units.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"(])", joined) if s.strip())
            buf.clear()

    for line in text.split("\n"):
        s = line.strip()
        if not s:
            flush()
            continue
        if _HEADER.match(s) or (s.isupper() and len(s) < 80):
            flush()
            units.append(s)
        else:
            buf.append(s)
    flush()
    return units
