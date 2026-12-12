"""Leitura de documentos-semente: PDF, Word, Excel, CSV, Markdown, TXT, HTML, JSON."""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Union

SUPPORTED_EXTENSIONS = {
    ".pdf", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json",
    ".docx", ".xlsx", ".xlsm", ".html", ".htm",
}

MAX_CHARS_PER_FILE = 600_000


class UnsupportedFile(ValueError):
    pass


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \u00a0]+", " ", text)
    text = re.sub(r"\t+", "\t", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_CHARS_PER_FILE]


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # páginas corrompidas não devem travar o resto
            continue
    return "\n\n".join(pages)


def _docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
    paragraphs = []
    for para in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        para = re.sub(r"<w:tab/>", "\t", para)
        para = re.sub(r"<w:br/>", "\n", para)
        texts = re.findall(r"<w:t(?: [^>]*)?>(.*?)</w:t>", para, re.S)
        line = html.unescape("".join(texts)).strip()
        if line:
            paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _xlsx(data: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= 3000:
                rows.append("[… linhas adicionais omitidas …]")
                break
            cells = ["" if v is None else str(v) for v in row]
            if any(c.strip() for c in cells):
                rows.append("\t".join(cells).rstrip())
        if rows:
            parts.append(f"## Folha: {ws.title}\n" + "\n".join(rows))
    wb.close()
    return "\n\n".join(parts)


def _html(data: bytes) -> str:
    text = _decode(data)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(text)


def _json(data: bytes) -> str:
    text = _decode(data)
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=1)
    except json.JSONDecodeError:
        return text


def parse_bytes(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFile(
            f"Formato não suportado: {ext or '(sem extensão)'}. "
            f"Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )
    if ext == ".pdf":
        text = _pdf(data)
    elif ext == ".docx":
        text = _docx(data)
    elif ext in (".xlsx", ".xlsm"):
        text = _xlsx(data)
    elif ext in (".html", ".htm"):
        text = _html(data)
    elif ext == ".json":
        text = _json(data)
    else:
        text = _decode(data)
    return _clean(text)


def parse_file(path: Union[str, Path]) -> str:
    p = Path(path)
    return parse_bytes(p.name, p.read_bytes())
