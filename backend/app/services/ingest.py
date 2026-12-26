"""Turn incoming notices (PDF bytes, plain text, emails) into Document objects with clean text."""
from __future__ import annotations

import asyncio
import base64
import io
import re
import uuid

import pdfplumber

from app.schemas import Document, NoticeIn


class BadInput(ValueError):
    pass


def pdf_to_text(data: bytes) -> str:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = [(p.extract_text() or "") for p in pdf.pages]
    except Exception as e:  # corrupt or not a PDF
        raise BadInput(f"could not read PDF: {e}") from e
    return "\n".join(pages)


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


async def document_from_bytes(filename: str, data: bytes) -> Document:
    is_pdf = data[:5] == b"%PDF-" or filename.lower().endswith(".pdf")
    if is_pdf:
        text = await asyncio.to_thread(pdf_to_text, data)
        kind = "pdf"
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        kind = "text"
    text = clean(text)
    if not text:
        raise BadInput(f"{filename}: no readable text")
    return Document(doc_id=str(uuid.uuid4())[:8], filename=filename, kind=kind, text=text)


async def document_from_notice(n: NoticeIn) -> Document:
    if n.pdf_base64:
        try:
            data = base64.b64decode(n.pdf_base64, validate=True)
        except Exception as e:
            raise BadInput(f"{n.filename}: pdf_base64 is not valid base64") from e
        return await document_from_bytes(n.filename if n.filename.lower().endswith(".pdf") else n.filename + ".pdf", data)
    if n.text and n.text.strip():
        return Document(doc_id=str(uuid.uuid4())[:8], filename=n.filename, kind="text", text=clean(n.text))
    raise BadInput(f"{n.filename}: give either text or pdf_base64")
