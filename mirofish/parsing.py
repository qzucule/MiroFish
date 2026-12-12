"""Leitura de documentos-semente: PDF, Word, Excel, PowerPoint, ODT, EPUB, e-mails
(.eml, .msg do Outlook, .mbox), CSV/Excel de redes sociais, Markdown, TXT, HTML, JSON."""

from __future__ import annotations

import csv
import email
import email.policy
import hashlib
import html
import io
import json
import mailbox
import os
import re
import struct
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from xml.etree import ElementTree as ET

SUPPORTED_EXTENSIONS = {
    ".pdf", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json",
    ".docx", ".xlsx", ".xlsm", ".html", ".htm", ".pptx", ".odt",
    ".epub", ".eml", ".msg", ".mbox",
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



# ---------------------------------------------------------------------------
# Apresentações, ODT e livros
# ---------------------------------------------------------------------------


def _pptx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = sorted((n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                       key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        slides = []
        for i, n in enumerate(names, 1):
            xml = zf.read(n).decode("utf-8", errors="replace")
            paras = []
            for para in re.findall(r"<a:p>.*?</a:p>|<a:p .*?</a:p>", xml, re.S):
                t = html.unescape("".join(re.findall(r"<a:t>(.*?)</a:t>", para, re.S))).strip()
                if t:
                    paras.append(t)
            if paras:
                slides.append(f"## Diapositivo {i}\n" + "\n".join(paras))
    return "\n\n".join(slides)


def _odt(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("content.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"<text:tab/>", "\t", xml)
    xml = re.sub(r"<text:line-break/>", "\n", xml)
    out = []
    for m in re.finditer(r"<text:(h|p)[^>]*>(.*?)</text:\1>", xml, re.S):
        t = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if t:
            out.append(("## " + t) if m.group(1) == "h" else t)
    return "\n\n".join(out)


def _epub(data: bytes) -> str:
    from .web import html_to_text

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        container = zf.read("META-INF/container.xml").decode("utf-8", errors="replace")
        opf_path = re.search(r'full-path="([^"]+)"', container).group(1)
        opf = zf.read(opf_path).decode("utf-8", errors="replace")
        base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
        title = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", opf, re.S)
        author = re.search(r"<dc:creator[^>]*>(.*?)</dc:creator>", opf, re.S)
        manifest = {m.group(1): m.group(2) for m in re.finditer(r'<item\b[^>]*\bid="([^"]+)"[^>]*\bhref="([^"]+)"', opf)}
        manifest.update({m.group(2): m.group(1) for m in re.finditer(r'<item\b[^>]*\bhref="([^"]+)"[^>]*\bid="([^"]+)"', opf)})
        spine = re.findall(r'<itemref\b[^>]*\bidref="([^"]+)"', opf)
        parts = []
        if title:
            parts.append("# " + html.unescape(title.group(1)).strip() + (f"\nAutor: {html.unescape(author.group(1)).strip()}" if author else ""))
        names = set(zf.namelist())
        for idref in spine:
            href = manifest.get(idref)
            if not href:
                continue
            path = re.sub(r"[^/]+/\.\./", "", base + href.split("#")[0])
            if path not in names:
                continue
            txt = html_to_text(zf.read(path).decode("utf-8", errors="replace"))
            if txt.strip():
                parts.append(txt)
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# E-mails: .eml, .mbox e .msg (Outlook)
# ---------------------------------------------------------------------------


def _email_body(msg) -> str:
    from .web import html_to_text

    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:
        part = None
    if part is None:
        return ""
    try:
        content = part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b""
        content = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        content = html_to_text(content)
    return content.strip()


def _format_email(subject: str, sender: str, to: str, date: str, body: str, attachments: List[str]) -> str:
    head = [f"## E-mail: {subject or '(sem assunto)'}", f"De: {sender}", f"Para: {to}", f"Data: {date}"]
    if attachments:
        head.append("Anexos: " + ", ".join(attachments))
    body = re.sub(r"\n{3,}", "\n\n", body or "")
    return "\n".join(head) + "\n\n" + body


def _eml_message(msg) -> str:
    atts = []
    try:
        for a in msg.iter_attachments():
            if a.get_filename():
                atts.append(a.get_filename())
    except Exception:
        pass
    return _format_email(str(msg.get("subject", "")), str(msg.get("from", "")), str(msg.get("to", "")),
                         str(msg.get("date", "")), _email_body(msg), atts)


def _eml(data: bytes) -> str:
    msg = email.message_from_bytes(data, policy=email.policy.default)
    return _eml_message(msg)


def _mbox(data: bytes) -> str:
    fd, path = tempfile.mkstemp(suffix=".mbox")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        box = mailbox.mbox(path, factory=lambda f: email.message_from_binary_file(f, policy=email.policy.default), create=False)
        parts = []
        for i, msg in enumerate(box):
            if i >= 2000:
                parts.append("[… mensagens adicionais omitidas …]")
                break
            parts.append(_eml_message(msg))
        box.close()
        return "\n\n---\n\n".join(parts)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _msg_streams(ole) -> Dict[str, Any]:
    """Lê as propriedades essenciais de um .msg do Outlook (formato OLE/CFB)."""

    def text(prop: str) -> str:
        for suffix, enc in (("001F", "utf-16-le"), ("001E", "cp1252")):
            name = f"__substg1.0_{prop}{suffix}"
            if ole.exists(name):
                return ole.openstream(name).read().decode(enc, errors="replace").rstrip("\x00").strip()
        return ""

    body = text("1000")
    if not body:
        for name in ("__substg1.0_10130102", "__substg1.0_1013001F"):
            if ole.exists(name):
                raw = ole.openstream(name).read()
                from .web import html_to_text

                body = html_to_text(raw.decode("utf-16-le" if name.endswith("001F") else "utf-8", errors="replace"))
                break
    date = ""
    if ole.exists("__properties_version1.0"):
        props = ole.openstream("__properties_version1.0").read()
        for off in range(32, len(props) - 15, 16):
            tag, _flags, value = struct.unpack("<IIQ", props[off:off + 16])
            if (tag & 0xFFFF) == 0x0040 and (tag >> 16) in (0x0039, 0x0E06):
                try:
                    d = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=value / 10)
                    date = d.strftime("%Y-%m-%d %H:%M UTC")
                    break
                except (OverflowError, ValueError):
                    continue
    attachments = []
    for entry in ole.listdir():
        if entry and entry[0].startswith("__attach_version1.0_") and len(entry) == 2 and entry[1] in ("__substg1.0_3707001F", "__substg1.0_3704001F"):
            attachments.append(ole.openstream(entry).read().decode("utf-16-le", errors="replace").rstrip("\x00"))
    sender = text("0C1A")
    email_addr = text("0C1F") or text("5D01")
    return {"subject": text("0037"), "sender": f"{sender} <{email_addr}>" if email_addr and email_addr not in sender else sender,
            "to": text("0E04"), "date": date, "body": body, "attachments": sorted(set(attachments))}


def _msg(data: bytes) -> str:
    import olefile

    ole = olefile.OleFileIO(io.BytesIO(data))
    try:
        m = _msg_streams(ole)
    finally:
        ole.close()
    return _format_email(m["subject"], m["sender"], m["to"], m["date"], m["body"], m["attachments"])


# ---------------------------------------------------------------------------
# CSV/Excel de redes sociais (exportações de Meta Business Suite, ferramentas de social listening…)
# ---------------------------------------------------------------------------

_COLS = {
    "text": ("message", "text", "content", "comment", "comentario", "comentário", "mensagem", "post", "caption", "texto",
             "body", "full_text", "tweet", "descricao", "descrição", "description", "conteudo", "conteúdo"),
    "date": ("date", "created_time", "created_at", "timestamp", "data", "published", "publish_time", "time", "hora", "datetime"),
    "author": ("author", "user", "username", "from", "name", "autor", "utilizador", "usuario", "usuário", "screen_name", "account", "conta"),
    "platform": ("platform", "source", "network", "rede", "canal", "channel", "plataforma", "site"),
    "likes": ("likes", "like_count", "reactions", "reacções", "reacoes", "gostos", "favorite_count", "score", "upvotes"),
    "comments": ("comments", "comment_count", "comentarios", "comentários", "replies", "reply_count", "num_comments"),
    "shares": ("shares", "share_count", "retweets", "retweet_count", "partilhas", "reposts"),
    "url": ("url", "link", "permalink", "permalink_url", "post_url"),
}


def _match_columns(header: List[str]) -> Dict[str, int]:
    norm = [re.sub(r"[^a-zà-ÿ_]", "", h.strip().lower().replace(" ", "_")) for h in header]
    found: Dict[str, int] = {}
    for key, names in _COLS.items():
        for i, h in enumerate(norm):
            if h in names or any(h.startswith(n) for n in names if len(n) > 4):
                found.setdefault(key, i)
                break
    return found


def social_table_to_text(rows: List[List[Any]], title: str, anonymize: bool = True) -> Optional[str]:
    if len(rows) < 2:
        return None
    header = [str(h or "") for h in rows[0]]
    cols = _match_columns(header)
    if "text" not in cols or len(set(cols) & {"date", "author", "platform", "likes", "comments", "shares"}) < 1:
        return None
    names: Dict[str, str] = {}

    def who(v: str) -> str:
        v = str(v or "").strip()
        if not v:
            return "anónimo"
        if not anonymize:
            return v
        k = hashlib.sha1(v.encode("utf-8")).hexdigest()
        names.setdefault(k, f"Utilizador {len(names) + 1}")
        return names[k]

    def cell(r: List[Any], key: str) -> str:
        i = cols.get(key)
        return "" if i is None or i >= len(r) or r[i] is None else str(r[i]).strip()

    out = [f"# Publicações importadas — {title}", f"{len(rows) - 1} linhas · colunas reconhecidas: {', '.join(sorted(cols))}", ""]
    for r in rows[1:20001]:
        text = cell(r, "text")
        if not text:
            continue
        meta = []
        for key in ("date", "platform"):
            if cell(r, key):
                meta.append(cell(r, key))
        m = []
        for key, label in (("likes", "gostos"), ("comments", "coment."), ("shares", "partilhas")):
            if cell(r, key):
                m.append(f"{cell(r, key)} {label}")
        line = "- " + (f"[{' · '.join(meta)}] " if meta else "") + who(cell(r, "author")) + (f" ({', '.join(m)})" if m else "") + ": " + text.replace("\n", " ")
        if cell(r, "url"):
            line += f" <{cell(r, 'url')}>"
        out.append(line)
    return "\n".join(out)


def _csv_rows(data: bytes) -> List[List[str]]:
    text = _decode(data)
    sample = text[:5000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if sample.count("\t") > sample.count(",") else csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect)]


def _xlsx_rows(data: bytes) -> List[List[Any]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        return [list(r) for i, r in enumerate(ws.iter_rows(values_only=True)) if i < 20001]
    finally:
        wb.close()


def parse_bytes(filename: str, data: bytes, anonymize: bool = True) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFile(
            f"Formato não suportado: {ext or '(sem extensão)'}. "
            f"Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )
    text: Optional[str] = None
    if ext == ".pdf":
        text = _pdf(data)
    elif ext == ".docx":
        text = _docx(data)
    elif ext == ".pptx":
        text = _pptx(data)
    elif ext == ".odt":
        text = _odt(data)
    elif ext == ".epub":
        text = _epub(data)
    elif ext == ".eml":
        text = _eml(data)
    elif ext == ".mbox":
        text = _mbox(data)
    elif ext == ".msg":
        text = _msg(data)
    elif ext in (".csv", ".tsv"):
        try:
            text = social_table_to_text(_csv_rows(data), filename, anonymize)
        except Exception:
            text = None
        if text is None:
            text = _decode(data)
    elif ext in (".xlsx", ".xlsm"):
        try:
            text = social_table_to_text(_xlsx_rows(data), filename, anonymize)
        except Exception:
            text = None
        if text is None:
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
