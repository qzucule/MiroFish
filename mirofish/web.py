"""Acesso à web sem dependências: pedidos HTTP educados (robots.txt, limites,
pausas por domínio), extracção do texto principal de artigos e leitura de RSS/Atom.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from . import __version__
from .llm import _get_ssl

DEFAULT_UA = (
    f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    f"Chrome/131.0 Safari/537.36 MiroFishStandalone/{__version__}"
)
ROBOTS_UA = "MiroFishStandalone"
MAX_BYTES = 6 * 1024 * 1024


class WebError(RuntimeError):
    pass


@dataclass
class Response:
    url: str
    status: int
    headers: Dict[str, str]
    body: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").lower()

    def text(self) -> str:
        return decode_body(self.body, self.content_type)

    def json(self) -> Any:
        return json.loads(self.text())


def decode_body(body: bytes, content_type: str = "") -> str:
    m = re.search(r"charset=([\w\-]+)", content_type or "")
    candidates = [m.group(1)] if m else []
    head = body[:2048].decode("ascii", errors="ignore")
    m2 = re.search(r"<meta[^>]+charset=[\"']?([\w\-]+)", head, re.I) or re.search(r"<\?xml[^>]+encoding=[\"']([\w\-]+)", head, re.I)
    if m2:
        candidates.append(m2.group(1))
    candidates += ["utf-8", "cp1252", "latin-1"]
    for enc in candidates:
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


class Fetcher:
    """Cliente HTTP partilhado: robots.txt em cache, pausa mínima por domínio, tentativas."""

    def __init__(self, user_agent: str = "", respect_robots: bool = True, timeout: int = 25, delay: float = 1.0):
        self.user_agent = user_agent or DEFAULT_UA
        self.respect_robots = respect_robots
        self.timeout = timeout
        self.delay = delay
        self._robots: Dict[str, Optional[urllib.robotparser.RobotFileParser]] = {}
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urllib.parse.urlsplit(url)
        base = f"{p.scheme}://{p.netloc}"
        with self._lock:
            rp = self._robots.get(base, "missing")
        if rp == "missing":
            rp = None
            try:
                resp = self._raw_get(base + "/robots.txt", {}, timeout=10)
                if resp.status == 200:
                    rp = urllib.robotparser.RobotFileParser()
                    rp.parse(resp.text().splitlines())
            except Exception:
                rp = None  # sem robots.txt legível → permitido
            with self._lock:
                self._robots[base] = rp
        if rp is None:
            return True
        return rp.can_fetch(ROBOTS_UA, url) and rp.can_fetch("*", url)

    def _pause(self, url: str) -> None:
        host = urllib.parse.urlsplit(url).netloc
        with self._lock:
            wait = self._last.get(host, 0) + self.delay - time.time()
            self._last[host] = max(time.time(), self._last.get(host, 0) + self.delay)
        if wait > 0:
            time.sleep(min(wait, 5))

    def _raw_get(self, url: str, headers: Dict[str, str], timeout: Optional[int] = None) -> Response:
        hdrs = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        }
        hdrs.update(headers or {})
        req = urllib.request.Request(url, headers=hdrs, method="GET")
        ctx = _get_ssl() if url.startswith("https") else None
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout, context=ctx) as resp:
                body = resp.read(MAX_BYTES + 1)
                status = resp.status
                rh = {k.lower(): v for k, v in resp.headers.items()}
                final = resp.geturl()
        except urllib.error.HTTPError as exc:
            body = exc.read()[:MAX_BYTES] if hasattr(exc, "read") else b""
            status = exc.code
            rh = {k.lower(): v for k, v in (exc.headers or {}).items()}
            final = url
        enc = rh.get("content-encoding", "")
        try:
            if "gzip" in enc:
                body = gzip.decompress(body)
            elif "deflate" in enc:
                body = zlib.decompress(body, -zlib.MAX_WBITS) if body[:1] != b"x" else zlib.decompress(body)
        except Exception:
            pass
        return Response(final, status, rh, body[:MAX_BYTES])

    def get(self, url: str, headers: Optional[Dict[str, str]] = None, check_robots: bool = True, retries: int = 2) -> Response:
        if not re.match(r"^https?://", url or "", re.I):
            raise WebError(f"Endereço inválido: {url}")
        if check_robots and not self.allowed(url):
            raise WebError(f"O site não autoriza recolha automática desta página (robots.txt): {url}")
        last: Optional[Exception] = None
        for attempt in range(retries + 1):
            self._pause(url)
            try:
                resp = self._raw_get(url, headers or {})
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last = exc
                time.sleep(1.5 * (attempt + 1))
                continue
            if resp.status in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2.0 * (attempt + 1))
                last = WebError(f"HTTP {resp.status}")
                continue
            return resp
        raise WebError(f"Não foi possível obter {url}: {last}")

    def get_json(self, url: str, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Any:
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        resp = self.get(url, headers=headers, check_robots=False)
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError):
            raise WebError(f"Resposta não-JSON (HTTP {resp.status}) de {redact(url)}")
        if resp.status >= 400:
            msg = data.get("error") if isinstance(data, dict) else None
            if isinstance(msg, dict):
                msg = msg.get("message") or json.dumps(msg)[:300]
            if not msg and isinstance(data, dict):
                msg = data.get("detail") or data.get("title") or json.dumps(data)[:300]
            raise WebError(f"HTTP {resp.status}: {msg}")
        return data


def redact(url: str) -> str:
    return re.sub(r"(key|access_token|token)=[^&]+", r"\1=•••", url)


# ---------------------------------------------------------------------------
# Datas
# ---------------------------------------------------------------------------


def parse_date(value: Any) -> Optional[datetime]:
    if not value:
        return None
    s = str(value).strip()
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    s2 = s.replace("Z", "+00:00")
    s2 = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s2)
    for cand in (s2, s2[:19], s2[:10]):
        try:
            d = datetime.fromisoformat(cand)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def fmt_date(d: Optional[datetime]) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if d else ""


# ---------------------------------------------------------------------------
# Extracção de artigos
# ---------------------------------------------------------------------------

SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "form", "button", "select", "template", "canvas", "video", "audio"}
BOILER_TAGS = {"nav", "header", "footer", "aside"}
BOILER_HINTS = re.compile(
    r"(comment|sidebar|share|social|related|newsletter|cookie|advert|promo|menu|footer|header|widget|breadcrumb|subscribe|"
    r"popup|modal|banner|tags|author-box|byline|navigation|pagination|outbrain|taboola|recommend)", re.I)
CONTENT_HINTS = re.compile(r"(article|content|entry|post|story|body|texto|materia|noticia)", re.I)
BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "td", "div", "section", "article", "figcaption"}


@dataclass
class Node:
    tag: str
    attrs: Dict[str, str]
    parent: Optional["Node"] = None
    children: List[Any] = field(default_factory=list)  # Node | str


class _TreeBuilder(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root", {})
        self.cur = self.root
        self.meta: Dict[str, str] = {}
        self.title = ""
        self._in_title = False
        self.jsonld: List[str] = []
        self._in_jsonld = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"])
            return
        if tag == "title":
            self._in_title = True
        if tag == "script" and "ld+json" in a.get("type", ""):
            self._in_jsonld = True
            self.jsonld.append("")
            return
        if self._skip or tag in SKIP_TAGS:
            if tag not in self.VOID:
                self._skip += 1
            return
        if tag in self.VOID:
            if tag == "br":
                self.cur.children.append("\n")
            return
        node = Node(tag, a, self.cur)
        self.cur.children.append(node)
        self.cur = node

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if self._in_jsonld and tag == "script":
            self._in_jsonld = False
            return
        if self._skip:
            if tag in SKIP_TAGS or tag not in self.VOID:
                self._skip -= 1
            return
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        if self._in_jsonld:
            self.jsonld[-1] += data
            return
        if self._in_title:
            self.title += data
        if self._skip:
            return
        self.cur.children.append(data)


def _text(node: Node) -> str:
    out: List[str] = []

    def walk(n: Node):
        for c in n.children:
            if isinstance(c, str):
                out.append(c)
            else:
                if c.tag in BLOCK_TAGS:
                    out.append("\n")
                walk(c)
                if c.tag in BLOCK_TAGS:
                    out.append("\n")

    walk(node)
    txt = "".join(out)
    txt = re.sub(r"[ \t ]+", " ", txt)
    txt = re.sub(r"\s*\n\s*", "\n", txt)
    return txt.strip()


def _is_boiler(n: Node) -> bool:
    if n.tag in BOILER_TAGS:
        return True
    ident = (n.attrs.get("class", "") + " " + n.attrs.get("id", "") + " " + n.attrs.get("role", "")).strip()
    return bool(ident and BOILER_HINTS.search(ident) and not CONTENT_HINTS.search(n.attrs.get("id", "")))


def _paragraph_text(n: Node) -> Tuple[str, int]:
    """Texto dos parágrafos (p, h2-h4, li, blockquote) sob n, ignorando zonas acessórias."""
    parts: List[str] = []

    def walk(x: Node):
        for c in x.children:
            if isinstance(c, Node):
                if _is_boiler(c):
                    continue
                if c.tag in ("p", "blockquote", "h2", "h3", "h4", "li", "pre"):
                    t = _text(c)
                    if len(t) >= 25 or c.tag in ("h2", "h3", "h4"):
                        parts.append(("## " + t) if c.tag in ("h2", "h3") and len(t) < 160 else t)
                else:
                    walk(c)

    walk(n)
    body = "\n\n".join(p for p in parts if p)
    return body, sum(len(p) for p in parts if not p.startswith("## "))


def _candidates(root: Node) -> List[Node]:
    out = []

    def walk(n: Node):
        for c in n.children:
            if isinstance(c, Node):
                if _is_boiler(c):
                    continue
                if c.tag in ("article", "main", "div", "section", "td"):
                    out.append(c)
                walk(c)

    walk(root)
    return out


@dataclass
class Article:
    url: str
    title: str = ""
    text: str = ""
    published: Optional[datetime] = None
    author: str = ""
    site: str = ""
    description: str = ""
    lang: str = ""
    paywalled: bool = False

    def as_markdown(self) -> str:
        meta = [f"Fonte: {self.site or urllib.parse.urlsplit(self.url).netloc}", f"URL: {self.url}"]
        if self.published:
            meta.append(f"Data: {fmt_date(self.published)}")
        if self.author:
            meta.append(f"Autor: {self.author}")
        body = self.text or self.description
        note = "\n\n_(Texto possivelmente parcial — conteúdo reservado a assinantes.)_" if self.paywalled else ""
        return f"## {self.title or self.url}\n\n" + "  \n".join(meta) + "\n\n" + body + note


def _jsonld_article(blocks: List[str]) -> Dict[str, Any]:
    for raw in blocks:
        try:
            data = json.loads(raw.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop(0)
            if not isinstance(d, dict):
                continue
            if "@graph" in d and isinstance(d["@graph"], list):
                stack.extend(d["@graph"])
            t = d.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(str(x).endswith(("Article", "NewsArticle", "BlogPosting", "ReportageNewsArticle")) for x in types if x):
                return d
    return {}


def extract_article(html_text: str, url: str = "") -> Article:
    tb = _TreeBuilder()
    try:
        tb.feed(html_text)
        tb.close()
    except Exception:
        pass
    meta = tb.meta
    ld = _jsonld_article(tb.jsonld)
    title = html.unescape(
        (ld.get("headline") if ld else "") or meta.get("og:title") or meta.get("twitter:title") or tb.title or ""
    ).strip()
    title = re.sub(r"\s+[|–—-]\s+[^|–—-]{2,40}$", "", title) if not (ld and ld.get("headline")) else title
    author = ""
    if ld:
        a = ld.get("author")
        if isinstance(a, list) and a:
            a = a[0]
        author = (a.get("name") if isinstance(a, dict) else a) or ""
    author = author or meta.get("author") or meta.get("article:author") or ""
    published = parse_date((ld.get("datePublished") if ld else None) or meta.get("article:published_time")
                           or meta.get("og:article:published_time") or meta.get("date") or meta.get("dc.date")
                           or meta.get("pubdate") or meta.get("datepublished"))
    site = meta.get("og:site_name") or ((ld.get("publisher") or {}).get("name") if ld and isinstance(ld.get("publisher"), dict) else "") or ""
    description = html.unescape(meta.get("og:description") or meta.get("description") or "").strip()

    body = ""
    ld_body = (ld.get("articleBody") or "") if ld else ""
    best_len = 0
    for cand in _candidates(tb.root):
        txt, n = _paragraph_text(cand)
        bonus = 1.25 if cand.tag in ("article", "main") or CONTENT_HINTS.search(cand.attrs.get("class", "") + cand.attrs.get("id", "")) else 1.0
        score = n * bonus
        if score > best_len:
            best_len, body = score, txt
    if ld_body and len(ld_body) > len(body) * 0.8:
        body = re.sub(r"\s*\n\s*", "\n\n", html.unescape(ld_body)).strip()
    if not body:
        body, _ = _paragraph_text(tb.root)
    paywalled = bool(ld and str(ld.get("isAccessibleForFree", "")).lower() in ("false", "0")) or (
        len(body) < 600 and bool(re.search(r"subscribe|assin(e|atura)|sign in to read|paywall", html_text[:200000], re.I)))
    return Article(url=url, title=title, text=body.strip(), published=published, author=str(author).strip(),
                   site=html.unescape(site), description=description, lang=meta.get("og:locale", ""), paywalled=paywalled)


def html_to_text(html_text: str) -> str:
    tb = _TreeBuilder()
    try:
        tb.feed(html_text)
        tb.close()
    except Exception:
        pass
    return _text(tb.root)


# ---------------------------------------------------------------------------
# RSS / Atom
# ---------------------------------------------------------------------------


@dataclass
class FeedItem:
    title: str
    link: str
    published: Optional[datetime]
    summary: str
    source: str = ""
    author: str = ""


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_feed(xml_text: str) -> Tuple[str, List[FeedItem]]:
    xml_text = re.sub(r"^﻿", "", xml_text.strip())
    xml_text = re.sub(r"&(?!(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);)", "&amp;", xml_text)
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError as exc:
        raise WebError(f"O endereço não devolveu um feed RSS/Atom válido ({exc}).")
    feed_title = ""
    items: List[FeedItem] = []
    for el in root.iter():
        t = _strip_ns(el.tag)
        if t == "title" and not feed_title:
            feed_title = (el.text or "").strip()
        if t not in ("item", "entry"):
            continue
        d: Dict[str, str] = {}
        link = ""
        for c in el:
            ct = _strip_ns(c.tag)
            if ct == "link":
                href = c.get("href")
                if href and (c.get("rel") in (None, "alternate")):
                    link = link or href
                elif c.text and not href:
                    link = link or c.text.strip()
            elif ct == "source":
                d["source"] = (c.text or "").strip()
            elif ct in ("author", "creator"):
                name = c.findtext("{http://www.w3.org/2005/Atom}name") or c.text or ""
                d["author"] = name.strip()
            else:
                d[ct] = ("".join(c.itertext()) if ct in ("encoded", "content", "summary", "description") else (c.text or "")).strip()
        summary = d.get("encoded") or d.get("content") or d.get("description") or d.get("summary") or ""
        summary = html_to_text(summary) if "<" in summary else html.unescape(summary)
        items.append(FeedItem(
            title=html.unescape(d.get("title", "")).strip(),
            link=link or d.get("guid", ""),
            published=parse_date(d.get("pubDate") or d.get("published") or d.get("updated") or d.get("date")),
            summary=summary.strip(),
            source=d.get("source", ""),
            author=d.get("author", ""),
        ))
    return feed_title, items


def discover_feed(html_text: str, base_url: str) -> Optional[str]:
    for m in re.finditer(r"<link[^>]+>", html_text[:300000], re.I):
        tag = m.group(0)
        if re.search(r"type=[\"']application/(rss|atom)\+xml", tag, re.I):
            href = re.search(r"href=[\"']([^\"']+)", tag, re.I)
            if href:
                return urllib.parse.urljoin(base_url, html.unescape(href.group(1)))
    return None
