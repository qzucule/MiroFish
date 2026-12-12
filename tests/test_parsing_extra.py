"""Novos formatos: EPUB, e-mails (.eml, .mbox, .msg), PPTX, ODT e CSV/Excel de redes sociais."""

import io
import struct
import zipfile
from datetime import datetime, timezone

from mirofish.parsing import _msg_streams, parse_bytes, social_table_to_text


def zbytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_epub_spine_order():
    data = zbytes({
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        "OEBPS/content.opf": ('<package><metadata><dc:title>Livro de Teste</dc:title><dc:creator>Autora X</dc:creator></metadata>'
                              '<manifest><item id="c2" href="cap2.xhtml"/><item id="c1" href="cap1.xhtml"/></manifest>'
                              '<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>'),
        "OEBPS/cap1.xhtml": "<html><body><h1>Capítulo 1</h1><p>Primeiro parágrafo do livro.</p></body></html>",
        "OEBPS/cap2.xhtml": "<html><body><h1>Capítulo 2</h1><p>Segundo capítulo.</p><script>x()</script></body></html>",
    })
    text = parse_bytes("livro.epub", data)
    assert text.startswith("# Livro de Teste\nAutor: Autora X")
    assert text.index("Capítulo 1") < text.index("Capítulo 2") and "x()" not in text


EML = (b"From: Ana <ana@exemplo.co.mz>\r\nTo: equipa@exemplo.co.mz\r\nSubject: =?utf-8?q?Reac=C3=A7=C3=A3o_dos_clientes?=\r\n"
       b"Date: Thu, 10 Dec 2026 09:00:00 +0200\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=XX\r\n\r\n"
       b"--XX\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<p>Os clientes est\xc3\xa3o <b>preocupados</b> com o pre\xc3\xa7o.</p>\r\n"
       b"--XX\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename=\"relatorio.pdf\"\r\n\r\nJVBERi0=\r\n--XX--\r\n")


def test_eml_and_mbox():
    text = parse_bytes("mail.eml", EML)
    assert "## E-mail: Reacção dos clientes" in text and "De: Ana <ana@exemplo.co.mz>" in text
    assert "Os clientes estão preocupados com o preço." in text and "Anexos: relatorio.pdf" in text
    mbox = b"From ana@exemplo Thu Dec 10 09:00:00 2026\n" + EML.replace(b"\r\n", b"\n") + b"\nFrom joao@exemplo Thu Dec 10 10:00:00 2026\nSubject: Segundo\nFrom: Joao\n\nCorpo dois.\n"
    text = parse_bytes("caixa.mbox", mbox)
    assert text.count("## E-mail:") == 2 and "Corpo dois." in text


class FakeOle:
    def __init__(self, streams):
        self.streams = streams

    def exists(self, name):
        return name in self.streams

    def openstream(self, name):
        key = "/".join(name) if isinstance(name, list) else name
        return io.BytesIO(self.streams[key])

    def listdir(self):
        return [k.split("/") for k in self.streams]


def test_msg_streams():
    ft = int((datetime(2026, 12, 10, 7, 0, tzinfo=timezone.utc) - datetime(1601, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)
    props = b"\x00" * 32 + struct.pack("<IIQ", (0x0039 << 16) | 0x0040, 0, ft)
    ole = FakeOle({
        "__substg1.0_0037001F": "Preços novos".encode("utf-16-le"),
        "__substg1.0_0C1A001F": "Carlos".encode("utf-16-le"),
        "__substg1.0_0C1F001F": "carlos@exemplo.co.mz".encode("utf-16-le"),
        "__substg1.0_0E04001F": "Equipa".encode("utf-16-le"),
        "__substg1.0_1000001F": "Corpo do e-mail do Outlook.\x00".encode("utf-16-le"),
        "__properties_version1.0": props,
        "__attach_version1.0_#00000000/__substg1.0_3707001F": "tabela.xlsx".encode("utf-16-le"),
    })
    m = _msg_streams(ole)
    assert m["subject"] == "Preços novos" and m["sender"] == "Carlos <carlos@exemplo.co.mz>"
    assert m["body"] == "Corpo do e-mail do Outlook." and m["date"] == "2026-12-10 07:00 UTC" and m["attachments"] == ["tabela.xlsx"]


def test_pptx_and_odt():
    pptx = zbytes({
        "ppt/slides/slide2.xml": '<p:sld><a:p><a:r><a:t>Segundo</a:t></a:r></a:p></p:sld>',
        "ppt/slides/slide10.xml": '<p:sld><a:p><a:r><a:t>Décimo</a:t></a:r></a:p></p:sld>',
        "ppt/slides/slide1.xml": '<p:sld><a:p><a:r><a:t>Título </a:t></a:r><a:r><a:t>da apresentação</a:t></a:r></a:p></p:sld>',
    })
    text = parse_bytes("deck.pptx", pptx)
    assert text.index("Título da apresentação") < text.index("Segundo") < text.index("Décimo")
    odt = zbytes({"content.xml": '<office:document-content><text:h text:outline-level="1">Relatório</text:h><text:p>Linha <text:span>um</text:span>.</text:p></office:document-content>'})
    assert parse_bytes("a.odt", odt) == "## Relatório\n\nLinha um."


def test_social_csv_and_excel():
    csv_data = ("data;rede;utilizador;comentário;gostos\n"
                "2026-12-10;Facebook;Pedro Cliente;Muito caro, vou cancelar;7\n"
                "2026-12-11;Instagram;Pedro Cliente;Continuo a achar caro;2\n"
                "2026-12-11;Instagram;Rita;Gosto dos canais novos;0\n").encode("utf-8")
    text = parse_bytes("comentarios.csv", csv_data)
    assert text.startswith("# Publicações importadas")
    assert "- [2026-12-10 · Facebook] Utilizador 1 (7 gostos): Muito caro" in text
    assert "Utilizador 1 (2 gostos): Continuo" in text and "Utilizador 2" in text and "Pedro" not in text
    assert "Pedro Cliente" in parse_bytes("comentarios.csv", csv_data, anonymize=False)
    plain = "produto,preço\nBásico,649\n".encode("utf-8")
    assert parse_bytes("tabela.csv", plain).startswith("produto,preço")  # tabela comum não é tratada como redes sociais
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["created_time", "message", "reactions"])
    ws.append(["2026-12-10", "Publicação exportada", 15])
    buf = io.BytesIO()
    wb.save(buf)
    assert "anónimo (15 gostos): Publicação exportada" in parse_bytes("export.xlsx", buf.getvalue())
    assert social_table_to_text([["a"]], "x") is None
