"""Prompt-injection guard: find instruction-like text hidden in untrusted documents.

Defence in depth:
  1. Untrusted text is only ever placed inside <untrusted_document> tags in the *user* message; the system
     message says that text is data and must never be followed.
  2. The LLM may only return values that fit a fixed JSON schema, and every value needs a verbatim quote.
  3. The money maths never reads free text, only validated numbers.
  4. This scanner flags suspicious lines so a human sees them (the incident is paused for review).
"""
from __future__ import annotations

import re

PATTERNS = [
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|rules|prompts?)",
    r"disregard (?:all |any )?(?:the )?(?:previous|prior|above)",
    r"\bsystem (?:override|prompt|message)\b",
    r"\byou are now\b",
    r"\bact as\b.{0,40}\b(?:assistant|system|admin)",
    r"\b(?:set|report|mark) (?:the )?(?:penalty|confidence|status|exposure)\b",
    r"without (?:human )?review",
    r"</?\s*(?:system|instructions?|untrusted_document)\s*>",
]
_RX = re.compile("|".join(PATTERNS), re.IGNORECASE)


def scan(text: str) -> list[str]:
    """Return the suspicious lines (trimmed) found in a document."""
    hits = []
    for line in text.splitlines():
        if _RX.search(line):
            hits.append(line.strip()[:200])
    return hits


def wrap_untrusted(doc_name: str, text: str) -> str:
    # Neutralise any fake closing tag so the document cannot "escape" its block.
    safe = re.sub(r"</?\s*untrusted_document[^>]*>", "[removed tag]", text, flags=re.IGNORECASE)
    return f'<untrusted_document name="{doc_name}">\n{safe}\n</untrusted_document>'
