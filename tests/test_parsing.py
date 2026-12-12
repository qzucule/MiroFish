import io
import zipfile

import pytest

from mirofish.parsing import UnsupportedFile, parse_bytes


def make_docx(paragraphs):
    buf = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_docx():
    text = parse_bytes("a.docx", make_docx(["Primeiro parágrafo.", "Segundo &amp; último."]))
    assert "Primeiro parágrafo." in text and "Segundo & último." in text


def test_xlsx():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Vendas"
    ws.append(["Província", "GA"])
    ws.append(["Maputo", 120])
    buf = io.BytesIO()
    wb.save(buf)
    text = parse_bytes("dados.xlsx", buf.getvalue())
    assert "Folha: Vendas" in text and "Maputo\t120" in text


def test_text_encodings_and_html():
    assert parse_bytes("a.txt", "acção".encode("cp1252")) == "acção"
    assert parse_bytes("a.md", "﻿olá".encode("utf-8")) == "olá"
    assert "Título" in parse_bytes("p.html", b"<html><script>x</script><h1>T\xc3\xadtulo</h1></html>")


def test_unsupported():
    with pytest.raises(UnsupportedFile):
        parse_bytes("a.exe", b"MZ")
