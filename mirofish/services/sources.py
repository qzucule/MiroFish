"""Fontes web: notícias (links e RSS), Google Notícias, YouTube, Facebook, Instagram,
X/Twitter, Reddit e canais públicos do Telegram.

Cada recolha cria um documento-semente no projecto (Markdown estruturado com
fonte, data, métricas e texto), que depois alimenta o grafo como qualquer outro
ficheiro. As redes sociais usam as APIs oficiais com as chaves do utilizador;
os jornais são lidos por RSS e páginas públicas, respeitando o robots.txt.
Os autores de comentários (pessoas particulares) são anonimizados por omissão.
"""

from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core import Core, Job
from ..db import dumps, loads, new_id, now
from ..textutil import as_list, as_str, clamp, truncate
from ..web import Article, FeedItem, Fetcher, WebError, discover_feed, extract_article, fmt_date, harvest_links, parse_date, parse_feed

# ---------------------------------------------------------------------------
# Predefinições
# ---------------------------------------------------------------------------

NEWS_PRESETS: List[Dict[str, str]] = [
    # Moçambique
    {"id": "opais", "name": "O País", "url": "https://opais.co.mz/feed/", "region": "Moçambique", "lang": "pt"},
    {"id": "cartamz", "name": "Carta de Moçambique", "url": "https://cartamz.com/feed/", "region": "Moçambique", "lang": "pt"},
    {"id": "verdade", "name": "@Verdade", "url": "https://verdade.co.mz/feed/", "region": "Moçambique", "lang": "pt"},
    {"id": "domingo", "name": "Jornal Domingo", "url": "https://jornaldomingo.co.mz/feed/", "region": "Moçambique", "lang": "pt"},
    {"id": "noticias", "name": "Jornal Notícias", "url": "https://www.jornalnoticias.co.mz/feed/", "region": "Moçambique", "lang": "pt"},
    {"id": "folhamaputo", "name": "Folha de Maputo", "url": "https://www.folhademaputo.co.mz/", "region": "Moçambique", "lang": "pt"},
    {"id": "clubmoz", "name": "Club of Mozambique", "url": "https://clubofmozambique.com/feed/", "region": "Moçambique", "lang": "en"},
    {"id": "zitamar", "name": "Zitamar News", "url": "https://www.zitamar.com/feed/", "region": "Moçambique", "lang": "en"},
    # Internacionais
    {"id": "aljazeera", "name": "Al Jazeera", "url": "https://www.aljazeera.com/xml/rss/all.xml", "region": "Internacional", "lang": "en"},
    {"id": "cnn_world", "name": "CNN — Mundo", "url": "http://rss.cnn.com/rss/edition_world.rss", "region": "Internacional", "lang": "en"},
    {"id": "cnn_africa", "name": "CNN — África", "url": "http://rss.cnn.com/rss/edition_africa.rss", "region": "Internacional", "lang": "en"},
    {"id": "bbc_africa", "name": "BBC News — África", "url": "https://feeds.bbci.co.uk/news/world/africa/rss.xml", "region": "Internacional", "lang": "en"},
    {"id": "nyt_world", "name": "The New York Times — Mundo", "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "region": "Internacional", "lang": "en"},
    {"id": "nyt_africa", "name": "The New York Times — África", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Africa.xml", "region": "Internacional", "lang": "en"},
    {"id": "bloomberg", "name": "Bloomberg — Mercados", "url": "https://feeds.bloomberg.com/markets/news.rss", "region": "Internacional", "lang": "en"},
    {"id": "guardian_moz", "name": "The Guardian — Moçambique", "url": "https://www.theguardian.com/world/mozambique/rss", "region": "Internacional", "lang": "en"},
]

GOOGLE_NEWS_EDITIONS = {
    "pt-MZ": ("pt-PT", "MZ", "MZ:pt-150", "Moçambique (português)"),
    "pt-PT": ("pt-PT", "PT", "PT:pt-150", "Portugal"),
    "pt-BR": ("pt-BR", "BR", "BR:pt-419", "Brasil"),
    "en-ZA": ("en-ZA", "ZA", "ZA:en", "África do Sul (inglês)"),
    "en-GB": ("en-GB", "GB", "GB:en", "Reino Unido"),
    "en-US": ("en-US", "US", "US:en", "Estados Unidos"),
}

KINDS = ("urls", "rss", "google_news", "youtube", "facebook", "instagram", "x", "reddit", "telegram")
KIND_LABELS = {
    "urls": "Páginas web", "rss": "Jornais (RSS)", "google_news": "Google Notícias", "youtube": "YouTube",
    "facebook": "Facebook", "instagram": "Instagram", "x": "X/Twitter", "reddit": "Reddit", "telegram": "Telegram",
}


class SourceError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------


class Anonymizer:
    """Substitui nomes de particulares por "Utilizador N" (estável dentro de cada recolha)."""

    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.map: Dict[str, str] = {}

    def __call__(self, name: str, public: bool = False) -> str:
        name = as_str(name) or "anónimo"
        if not self.enabled or public:
            return name
        key = hashlib.sha1(name.encode("utf-8")).hexdigest()
        if key not in self.map:
            self.map[key] = f"Utilizador {len(self.map) + 1}"
        return self.map[key]


def _since(days: Any) -> Optional[datetime]:
    d = int(clamp(days, 0, 3650, 0))
    return datetime.now(timezone.utc) - timedelta(days=d) if d else None


def _lines(value: Any) -> List[str]:
    if isinstance(value, list):
        out = [as_str(v) for v in value]
    else:
        out = re.split(r"[\n,; ]+", as_str(value))
    return [v.strip() for v in out if v and v.strip()]


def _fmt_num(n: Any) -> str:
    try:
        return f"{int(n):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "0"


def _fetcher(settings: Dict[str, Any]) -> Fetcher:
    return Fetcher(user_agent=settings.get("web_user_agent", ""), respect_robots=bool(settings.get("respect_robots", True)))


Progress = Callable[[float, str], None]


def _noop(p: float, m: str) -> None:
    pass


# ---------------------------------------------------------------------------
# Notícias: páginas, RSS, Google Notícias
# ---------------------------------------------------------------------------


def _article_block(a: Article, extra: str = "") -> str:
    return a.as_markdown() + (("\n\n" + extra) if extra else "")


def collect_urls(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop) -> Tuple[str, List[str], Dict[str, Any]]:
    urls = [u for u in _lines(spec.get("urls")) if re.match(r"^https?://", u, re.I)]
    if not urls:
        raise SourceError("Indique pelo menos um endereço começado por http:// ou https://")
    f = _fetcher(settings)
    blocks, errors = [], []
    for i, url in enumerate(urls[: int(settings.get("web_max_items", 30)) * 2]):
        progress(100 * i / len(urls), f"A ler {url}")
        try:
            resp = f.get(url)
            if resp.status >= 400:
                raise WebError(f"HTTP {resp.status}")
            text = resp.text()
            if "xml" in resp.content_type or re.match(r"\s*<\?xml|\s*<(rss|feed)\b", text[:300]):
                title, items = parse_feed(text)
                blocks.append(_feed_block(title or url, items[: int(settings.get("web_max_items", 30))], f, False, settings, progress))
                continue
            art = extract_article(text, resp.url)
            if len(art.text) < 150:
                feed = discover_feed(text, resp.url)
                if feed and spec.get("follow_feeds", True):
                    fr = f.get(feed)
                    title, items = parse_feed(fr.text())
                    blocks.append(_feed_block(title or feed, items[: int(settings.get("web_max_items", 30))], f, False, settings, progress))
                    continue
            blocks.append(_article_block(art))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
    title = f"Páginas web ({len(blocks)})"
    return title, blocks, {"errors": errors, "count": len(blocks)}


def _feed_block(title: str, items, fetcher: Fetcher, full_text: bool, settings: Dict[str, Any], progress: Progress) -> str:
    parts = [f"# {title}"]
    for i, it in enumerate(items):
        body = it.summary
        art: Optional[Article] = None
        if full_text and it.link:
            progress(100 * i / max(1, len(items)), f"{title}: artigo {i + 1}/{len(items)}")
            try:
                resp = fetcher.get(it.link)
                if resp.status < 400:
                    art = extract_article(resp.text(), resp.url)
            except Exception:  # noqa: BLE001 — fica o resumo do RSS
                art = None
        if art and len(art.text) > len(body):
            if not art.title:
                art.title = it.title
            if not art.published:
                art.published = it.published
            art.site = art.site or title
            parts.append(_article_block(art))
        else:
            meta = [f"Fonte: {it.source or title}", f"URL: {it.link}"]
            if it.published:
                meta.append(f"Data: {fmt_date(it.published)}")
            if it.author:
                meta.append(f"Autor: {it.author}")
            parts.append(f"## {it.title}\n\n" + "  \n".join(meta) + "\n\n" + truncate(body, 4000))
    return "\n\n".join(parts)


def _resolve_feeds(spec: Dict[str, Any]) -> List[Tuple[str, str]]:
    feeds: List[Tuple[str, str]] = []
    by_id = {p["id"]: p for p in NEWS_PRESETS}
    for pid in as_list(spec.get("presets")):
        p = by_id.get(as_str(pid))
        if p:
            feeds.append((p["name"], p["url"]))
    for u in _lines(spec.get("feeds")):
        if re.match(r"^https?://", u, re.I):
            feeds.append(("", u))  # nome vem do título do próprio feed
    return feeds


def _wp_posts(f: Fetcher, root: str, limit: int) -> List[FeedItem]:
    """Sites WordPress com o feed bloqueado: a API REST pública devolve as mesmas notícias."""
    api = root.rstrip("/") + "/wp-json/wp/v2/posts"
    if not f.allowed(api):
        return []
    data = f.get_json(api,
                      {"per_page": min(limit, 50), "_fields": "date_gmt,link,title,excerpt"})
    out = []
    for p in data if isinstance(data, list) else []:
        title = html.unescape(re.sub(r"<[^>]+>", "", ((p.get("title") or {}).get("rendered") or ""))).strip()
        summary = html.unescape(re.sub(r"<[^>]+>", " ", ((p.get("excerpt") or {}).get("rendered") or "")))
        out.append(FeedItem(title=title, link=p.get("link", ""), summary=re.sub(r"\s+", " ", summary).strip(),
                            published=parse_date((p.get("date_gmt") or "") + ("Z" if p.get("date_gmt") else ""))))
    return [i for i in out if i.link]


def _read_feed_or_site(f: Fetcher, url: str, limit: int) -> Tuple[str, List[FeedItem], str]:
    """Feed RSS → feed indicado pela página → API do WordPress → ligações da página inicial.

    Devolve (título, notícias, nota sobre o caminho alternativo usado)."""
    parts = urllib.parse.urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}/"
    first_error: Optional[Exception] = None
    try:
        resp = f.get(url)
        if resp.status >= 400:
            raise WebError(f"HTTP {resp.status}")
        text = resp.text()
        if re.search(r"<(rss|feed|rdf:RDF)\b", text[:2000], re.I):
            title, items = parse_feed(text)
            return title, items, ""
        found = discover_feed(text, resp.url)
        if found:
            try:
                title, items = parse_feed(f.get(found).text())
                return title, items, ""
            except Exception as exc:  # noqa: BLE001
                first_error = exc
        page_title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        items = harvest_links(text, resp.url, limit)
        if len(items) >= 3:
            return (html.unescape(page_title.group(1)).strip() if page_title else ""), items, ""
    except Exception as exc:  # noqa: BLE001
        first_error = first_error or exc
    try:
        items = _wp_posts(f, root, limit)
        if items:
            return "", items, "feed RSS indisponível — usada a API pública do WordPress"
    except Exception:  # noqa: BLE001
        pass
    try:
        home = f.get(root)
        items = harvest_links(home.text(), home.url, limit)
        if len(items) >= 3:
            return "", items, "feed RSS indisponível — usadas as ligações da página inicial"
    except Exception:  # noqa: BLE001
        pass
    raise first_error or WebError("o endereço não é um feed RSS e a página não tem ligações para notícias")


def collect_rss(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop) -> Tuple[str, List[str], Dict[str, Any]]:
    feeds = _resolve_feeds(spec)
    if not feeds:
        raise SourceError("Escolha pelo menos um jornal ou indique o endereço de um feed RSS.")
    since = _since(spec.get("days", 7))
    keyword = as_str(spec.get("keyword")).lower()
    limit = int(clamp(spec.get("max_items"), 1, 500, settings.get("web_max_items", 30)))
    full_text = bool(spec.get("full_text", True))
    f = _fetcher(settings)
    blocks, errors, total = [], [], 0
    used: List[str] = []
    for n, (name, url) in enumerate(feeds):
        host = urllib.parse.urlsplit(url).netloc
        progress(100 * n / len(feeds), f"A ler o feed de {name or host}")
        try:
            title, items, via = _read_feed_or_site(f, url, limit)
            if via:
                errors.append(f"{name or host}: {via}")
            name = name or (title or host).strip()[:80]
            used.append(name)
            if since:
                items = [i for i in items if not i.published or i.published >= since]
            if keyword:
                items = [i for i in items if keyword in (i.title + " " + i.summary).lower()]
            items = items[:limit]
            total += len(items)
            if items:
                blocks.append(_feed_block(name or title, items, f, full_text,
                                          settings, lambda p, m: progress(100 * (n + p / 100) / len(feeds), m)))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name or host}: {exc}")
    shown = used or [n or urllib.parse.urlsplit(u).netloc for n, u in feeds]
    names = ", ".join(shown[:3]) + ("…" if len(shown) > 3 else "")
    return f"Jornais — {names}", blocks, {"errors": errors, "count": total}


def google_news_url(query: str, edition: str = "pt-MZ", days: int = 7) -> str:
    hl, gl, ceid, _ = GOOGLE_NEWS_EDITIONS.get(edition, GOOGLE_NEWS_EDITIONS["pt-MZ"])
    q = query.strip() + (f" when:{int(days)}d" if days else "")
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": hl, "gl": gl, "ceid": ceid})


def collect_google_news(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop) -> Tuple[str, List[str], Dict[str, Any]]:
    query = as_str(spec.get("query"))
    if not query:
        raise SourceError("Escreva o que quer pesquisar no Google Notícias.")
    days = int(clamp(spec.get("days"), 0, 365, 7))
    limit = int(clamp(spec.get("max_items"), 1, 200, settings.get("web_max_items", 30)))
    f = _fetcher(settings)
    url = spec.get("_url") or google_news_url(query, as_str(spec.get("edition")) or "pt-MZ", days)
    progress(10, "A pesquisar no Google Notícias…")
    resp = f.get(url, check_robots=False)
    if resp.status >= 400:
        raise WebError(f"Google Notícias respondeu HTTP {resp.status}")
    _, items = parse_feed(resp.text())
    items = items[:limit]
    parts = [f"# Google Notícias — «{query}»", f"Edição: {as_str(spec.get('edition')) or 'pt-MZ'} · período: últimos {days} dias · {len(items)} notícias", ""]
    for it in items:
        title = it.title
        source = it.source
        m = re.match(r"^(.*)\s+-\s+([^-]{2,60})$", title)
        if m and not source:
            title, source = m.group(1), m.group(2)
        elif m and source and title.endswith(" - " + source):
            title = m.group(1)
        line = f"- **{title}** — {source or 'fonte desconhecida'}"
        if it.published:
            line += f" ({fmt_date(it.published)})"
        parts.append(line)
    parts.append("\n_Lista de títulos do Google Notícias. Para o texto completo, junte os artigos relevantes em «Páginas web»._")
    return f"Google Notícias — {query}", ["\n".join(parts)], {"errors": [], "count": len(items)}


# ---------------------------------------------------------------------------
# YouTube (YouTube Data API v3)
# ---------------------------------------------------------------------------

YT = "https://www.googleapis.com/youtube/v3"


def _yt_ids(text: str) -> List[str]:
    ids = []
    for u in _lines(text):
        m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", u)
        if m:
            ids.append(m.group(1))
        elif re.fullmatch(r"[A-Za-z0-9_-]{11}", u):
            ids.append(u)
    return ids


def collect_youtube(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop, base: str = YT) -> Tuple[str, List[str], Dict[str, Any]]:
    key = settings.get("youtube_api_key")
    if not key:
        raise SourceError("Configure a chave da YouTube Data API em Definições → Fontes e redes sociais.")
    f = _fetcher(settings)
    anon = Anonymizer(bool(settings.get("anonymize_authors", True)))
    query = as_str(spec.get("query"))
    ids = _yt_ids(as_str(spec.get("videos")))
    max_videos = int(clamp(spec.get("max_videos"), 1, 50, 5))
    max_comments = int(clamp(spec.get("max_comments"), 0, 1000, 100))
    if query and not ids:
        params = {"part": "snippet", "q": query, "type": "video", "maxResults": max_videos, "key": key,
                  "order": "date" if spec.get("order") == "date" else "relevance"}
        since = _since(spec.get("days", 30))
        if since:
            params["publishedAfter"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        if spec.get("region"):
            params["regionCode"] = as_str(spec.get("region"))[:2].upper()
        if spec.get("language"):
            params["relevanceLanguage"] = as_str(spec.get("language"))[:2]
        progress(5, "A pesquisar vídeos no YouTube…")
        data = f.get_json(base + "/search", params)
        ids = [i["id"]["videoId"] for i in data.get("items", []) if i.get("id", {}).get("videoId")]
    if not ids:
        raise SourceError("Nenhum vídeo encontrado. Indique uma pesquisa ou ligações de vídeos.")
    vids = f.get_json(base + "/videos", {"part": "snippet,statistics", "id": ",".join(ids[:50]), "key": key}).get("items", [])
    parts = [f"# YouTube — {('«' + query + '»') if query else 'vídeos seleccionados'}"]
    total_comments = 0
    errors = []
    for n, v in enumerate(vids):
        sn, st = v.get("snippet", {}), v.get("statistics", {})
        progress(10 + 85 * n / max(1, len(vids)), f"Comentários do vídeo {n + 1}/{len(vids)}")
        block = [
            f"## Vídeo: {sn.get('title', '')}",
            f"Canal: {sn.get('channelTitle', '')} · Publicado: {fmt_date(parse_date(sn.get('publishedAt')))} · "
            f"Visualizações: {_fmt_num(st.get('viewCount'))} · Gostos: {_fmt_num(st.get('likeCount'))} · Comentários: {_fmt_num(st.get('commentCount'))}",
            f"URL: https://www.youtube.com/watch?v={v.get('id')}",
            "",
            truncate(sn.get("description", ""), 1200),
        ]
        comments: List[str] = []
        token = None
        while max_comments and len(comments) < max_comments:
            try:
                data = f.get_json(base + "/commentThreads", {
                    "part": "snippet", "videoId": v.get("id"), "maxResults": min(100, max_comments - len(comments)),
                    "order": "relevance", "textFormat": "plainText", "pageToken": token, "key": key})
            except WebError as exc:
                if "disabled" not in str(exc).lower():
                    errors.append(f"{sn.get('title', v.get('id'))}: {exc}")
                break
            for it in data.get("items", []):
                c = it.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
                who = anon(c.get("authorDisplayName", ""))
                comments.append(f"- [{fmt_date(parse_date(c.get('publishedAt')))}] {who} ({_fmt_num(c.get('likeCount'))} gostos, "
                                f"{_fmt_num(it.get('snippet', {}).get('totalReplyCount'))} respostas): {truncate(html.unescape(c.get('textDisplay', '')), 800)}")
            token = data.get("nextPageToken")
            if not token:
                break
        total_comments += len(comments)
        if comments:
            block += ["", "### Comentários", *comments]
        parts.append("\n".join(block))
    return f"YouTube — {query or 'vídeos'}", parts, {"errors": errors, "count": len(vids), "comments": total_comments}


# ---------------------------------------------------------------------------
# Facebook e Instagram (Graph API da Meta, com token de página)
# ---------------------------------------------------------------------------


def _graph(settings: Dict[str, Any], base: Optional[str] = None) -> str:
    return (base or "https://graph.facebook.com") + "/" + (settings.get("facebook_api_version") or "v26.0")


def collect_facebook(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop, base: Optional[str] = None) -> Tuple[str, List[str], Dict[str, Any]]:
    token = settings.get("facebook_token")
    if not token:
        raise SourceError("Configure o token de página do Facebook em Definições → Fontes e redes sociais.")
    f = _fetcher(settings)
    g = _graph(settings, base)
    anon = Anonymizer(bool(settings.get("anonymize_authors", True)))
    page = as_str(spec.get("page")) or "me"
    max_posts = int(clamp(spec.get("max_posts"), 1, 200, 20))
    max_comments = int(clamp(spec.get("max_comments"), 0, 500, 50))
    progress(5, "A ligar à página do Facebook…")
    info = f.get_json(f"{g}/{page}", {"fields": "id,name", "access_token": token})
    fields = ("id,message,created_time,permalink_url,shares,"
              "reactions.summary(total_count).limit(0),"
              f"comments.summary(total_count).limit({max_comments}){{message,created_time,like_count,from}}")
    params: Dict[str, Any] = {"fields": fields, "limit": min(25, max_posts), "access_token": token}
    since = _since(spec.get("days", 30))
    if since:
        params["since"] = int(since.timestamp())
    url = f"{g}/{info.get('id', page)}/posts"
    posts: List[Dict[str, Any]] = []
    data = f.get_json(url, params)
    while True:
        posts.extend(data.get("data", []))
        nxt = (data.get("paging") or {}).get("next")
        if len(posts) >= max_posts or not nxt:
            break
        data = f.get_json(nxt)
    posts = posts[:max_posts]
    page_name = info.get("name", page)
    parts = [f"# Facebook — página {page_name}"]
    total_comments = 0
    for n, p in enumerate(posts):
        progress(20 + 75 * n / max(1, len(posts)), f"Publicação {n + 1}/{len(posts)}")
        reacts = ((p.get("reactions") or {}).get("summary") or {}).get("total_count", 0)
        csum = ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0)
        shares = (p.get("shares") or {}).get("count", 0)
        block = [f"## Publicação de {page_name} — {fmt_date(parse_date(p.get('created_time')))}",
                 f"Reacções: {_fmt_num(reacts)} · Comentários: {_fmt_num(csum)} · Partilhas: {_fmt_num(shares)}",
                 f"URL: {p.get('permalink_url', '')}", "", p.get("message", "(sem texto)")]
        comments = []
        for c in (p.get("comments") or {}).get("data", []):
            author = (c.get("from") or {}).get("name", "")
            who = anon(author, public=(author == page_name))
            comments.append(f"- [{fmt_date(parse_date(c.get('created_time')))}] {who} ({_fmt_num(c.get('like_count'))} gostos): "
                            f"{truncate(c.get('message', ''), 800)}")
        total_comments += len(comments)
        if comments:
            block += ["", "### Comentários", *comments]
        parts.append("\n".join(block))
    return f"Facebook — {page_name}", parts, {"errors": [], "count": len(posts), "comments": total_comments}


def collect_instagram(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop, base: Optional[str] = None) -> Tuple[str, List[str], Dict[str, Any]]:
    token = settings.get("facebook_token")
    if not token:
        raise SourceError("O Instagram usa o token de página do Facebook (conta profissional ligada à página). Configure-o nas Definições.")
    f = _fetcher(settings)
    g = _graph(settings, base)
    anon = Anonymizer(bool(settings.get("anonymize_authors", True)))
    ig = as_str(spec.get("account")) or settings.get("instagram_user_id")
    if not ig:
        me = f.get_json(f"{g}/me", {"fields": "instagram_business_account{id,username}", "access_token": token})
        ig = ((me.get("instagram_business_account") or {}).get("id"))
        if not ig:
            raise SourceError("Esta página não tem uma conta profissional do Instagram ligada. Indique o ID da conta nas Definições.")
    max_posts = int(clamp(spec.get("max_posts"), 1, 200, 20))
    max_comments = int(clamp(spec.get("max_comments"), 0, 500, 50))
    acct = f.get_json(f"{g}/{ig}", {"fields": "username,name", "access_token": token})
    fields = (f"id,caption,timestamp,permalink,like_count,comments_count,"
              f"comments.limit({max_comments}){{text,timestamp,username,like_count}}")
    data = f.get_json(f"{g}/{ig}/media", {"fields": fields, "limit": min(25, max_posts), "access_token": token})
    media: List[Dict[str, Any]] = []
    while True:
        media.extend(data.get("data", []))
        nxt = (data.get("paging") or {}).get("next")
        if len(media) >= max_posts or not nxt:
            break
        data = f.get_json(nxt)
    since = _since(spec.get("days", 30))
    if since:
        media = [m for m in media if not parse_date(m.get("timestamp")) or parse_date(m.get("timestamp")) >= since]
    media = media[:max_posts]
    uname = acct.get("username", ig)
    parts = [f"# Instagram — @{uname}"]
    total_comments = 0
    for m in media:
        block = [f"## Publicação de @{uname} — {fmt_date(parse_date(m.get('timestamp')))}",
                 f"Gostos: {_fmt_num(m.get('like_count'))} · Comentários: {_fmt_num(m.get('comments_count'))}",
                 f"URL: {m.get('permalink', '')}", "", m.get("caption", "(sem legenda)")]
        comments = [f"- [{fmt_date(parse_date(c.get('timestamp')))}] {anon(c.get('username', ''), public=c.get('username') == uname)} "
                    f"({_fmt_num(c.get('like_count'))} gostos): {truncate(c.get('text', ''), 800)}"
                    for c in (m.get("comments") or {}).get("data", [])]
        total_comments += len(comments)
        if comments:
            block += ["", "### Comentários", *comments]
        parts.append("\n".join(block))
    return f"Instagram — @{uname}", parts, {"errors": [], "count": len(media), "comments": total_comments}


# ---------------------------------------------------------------------------
# X / Twitter (API v2, pesquisa recente — 7 dias)
# ---------------------------------------------------------------------------


def collect_x(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop, base: str = "https://api.x.com/2") -> Tuple[str, List[str], Dict[str, Any]]:
    token = settings.get("x_bearer_token")
    if not token:
        raise SourceError("Configure o Bearer Token da API do X em Definições → Fontes e redes sociais.")
    query = as_str(spec.get("query"))
    if not query:
        raise SourceError("Escreva a pesquisa para o X (ex.: \"SatVision Moçambique\" lang:pt -is:retweet).")
    if spec.get("exclude_retweets", True) and "is:retweet" not in query:
        query += " -is:retweet"
    max_posts = int(clamp(spec.get("max_posts"), 10, 1000, 100))
    f = _fetcher(settings)
    anon = Anonymizer(bool(settings.get("anonymize_authors", True)))
    headers = {"Authorization": f"Bearer {token}"}
    tweets: List[Dict[str, Any]] = []
    users: Dict[str, Dict[str, Any]] = {}
    token_next = None
    while len(tweets) < max_posts:
        progress(10 + 80 * len(tweets) / max_posts, f"X: {len(tweets)} publicações")
        params = {"query": query, "max_results": max(10, min(100, max_posts - len(tweets))),
                  "tweet.fields": "created_at,public_metrics,lang,author_id", "expansions": "author_id",
                  "user.fields": "username,name,verified,public_metrics", "next_token": token_next}
        try:
            data = f.get_json(base + "/tweets/search/recent", params, headers=headers)
        except WebError as exc:
            if "402" in str(exc):
                raise SourceError("A API do X recusou por falta de créditos (HTTP 402). A pesquisa recente é paga por utilização: carregue créditos na consola de programadores do X.")
            raise
        for u in (data.get("includes") or {}).get("users", []):
            users[u["id"]] = u
        tweets.extend(data.get("data", []) or [])
        token_next = (data.get("meta") or {}).get("next_token")
        if not token_next:
            break
    tweets = tweets[:max_posts]
    parts = [f"# X/Twitter — pesquisa «{query}» (últimos 7 dias)", f"{len(tweets)} publicações", ""]
    for t in tweets:
        u = users.get(t.get("author_id"), {})
        followers = (u.get("public_metrics") or {}).get("followers_count", 0)
        public = bool(u.get("verified")) or followers >= 10000
        who = (f"@{u.get('username')} ({u.get('name')})" if public else anon(u.get("username", t.get("author_id", ""))))
        m = t.get("public_metrics") or {}
        parts.append(f"- [{fmt_date(parse_date(t.get('created_at')))}] {who} — {_fmt_num(m.get('like_count'))} gostos, "
                     f"{_fmt_num(m.get('retweet_count'))} partilhas, {_fmt_num(m.get('reply_count'))} respostas: {t.get('text', '')}")
    return f"X — {as_str(spec.get('query'))}", ["\n".join(parts)], {"errors": [], "count": len(tweets)}


# ---------------------------------------------------------------------------
# Reddit (JSON público) e Telegram (pré-visualização pública de canais)
# ---------------------------------------------------------------------------


REDDIT_HEADERS = {"User-Agent": "desktop:mirofish-standalone:1.1.1 (pesquisa de opinião; sem conta)"}


def _reddit_rss(f: Fetcher, url: str, params: Dict[str, Any], sub: str, query: str, anon: "Anonymizer",
                max_comments: int, progress: Progress) -> Tuple[str, List[str], Dict[str, Any]]:
    resp = f.get(url + "?" + urllib.parse.urlencode(params), headers=REDDIT_HEADERS)
    if resp.status >= 400:
        raise WebError(f"HTTP {resp.status}")
    _, entries = parse_feed(resp.text())
    parts = [f"# Reddit — {('r/' + sub + ' ') if sub else ''}{('«' + query + '»') if query else ''} (feed RSS)"]
    total = 0
    for n, e in enumerate(entries):
        progress(10 + 85 * n / max(1, len(entries)), f"Reddit: publicação {n + 1}/{len(entries)}")
        text = re.sub(r"\s*submitted by\s.*$", "", e.summary, flags=re.S | re.I).strip()
        block = [f"## {e.title}", f"{fmt_date(e.published)} · {anon(e.author.replace('/u/', ''))}", f"URL: {e.link}", "", truncate(text, 3000)]
        if max_comments and e.link:
            try:
                cr = f.get(e.link.rstrip("/") + "/.rss?" + urllib.parse.urlencode({"limit": max_comments}), headers=REDDIT_HEADERS)
                _, cs = parse_feed(cr.text())
                comments = [f"- {anon(c.author.replace('/u/', ''))}: {truncate(c.summary, 800)}"
                            for c in cs[1:max_comments + 1] if c.summary]
                total += len(comments)
                if comments:
                    block += ["", "### Comentários", *comments]
            except Exception:  # noqa: BLE001
                pass
        parts.append("\n".join(block))
    return f"Reddit — {sub or query}", parts, {"errors": ["JSON recusado — usado o feed RSS (sem votos)"], "count": len(entries), "comments": total}


def collect_reddit(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop, base: str = "https://www.reddit.com") -> Tuple[str, List[str], Dict[str, Any]]:
    query = as_str(spec.get("query"))
    sub = as_str(spec.get("subreddit")).replace("r/", "").strip("/")
    if not query and not sub:
        raise SourceError("Indique uma pesquisa ou um subreddit.")
    f = _fetcher(settings)
    anon = Anonymizer(bool(settings.get("anonymize_authors", True)))
    max_posts = int(clamp(spec.get("max_posts"), 1, 100, 15))
    max_comments = int(clamp(spec.get("max_comments"), 0, 200, 20))
    days = int(clamp(spec.get("days"), 1, 3650, 30))
    t = "day" if days <= 1 else "week" if days <= 7 else "month" if days <= 31 else "year" if days <= 365 else "all"
    if sub and query:
        url = f"{base}/r/{sub}/search.json"
        params = {"q": query, "restrict_sr": 1, "sort": "new", "t": t, "limit": max_posts}
    elif sub:
        url, params = f"{base}/r/{sub}/new.json", {"limit": max_posts}
    else:
        url, params = f"{base}/search.json", {"q": query, "sort": "relevance", "t": t, "limit": max_posts}
    progress(5, "A pesquisar no Reddit…")
    try:
        data = f.get_json(url, params, headers=REDDIT_HEADERS)
    except WebError as exc:
        try:  # o Reddit bloqueia muitas vezes o JSON sem conta; os feeds RSS continuam públicos
            return _reddit_rss(f, url[:-5] + ".rss", params, sub, query, anon, max_comments, progress)
        except Exception:  # noqa: BLE001
            raise SourceError(f"O Reddit recusou o pedido ({exc}). O acesso público é limitado; tente mais tarde ou use uma exportação CSV.")
    posts = [c.get("data", {}) for c in (data.get("data") or {}).get("children", [])]
    parts = [f"# Reddit — {('r/' + sub + ' ') if sub else ''}{('«' + query + '»') if query else ''}"]
    total_comments = 0
    for n, p in enumerate(posts):
        progress(10 + 85 * n / max(1, len(posts)), f"Reddit: publicação {n + 1}/{len(posts)}")
        created = datetime.fromtimestamp(p.get("created_utc", 0), tz=timezone.utc) if p.get("created_utc") else None
        block = [f"## {p.get('title', '')}",
                 f"r/{p.get('subreddit', '')} · {fmt_date(created)} · {anon(p.get('author', ''))} · {_fmt_num(p.get('score'))} votos · "
                 f"{_fmt_num(p.get('num_comments'))} comentários", f"URL: https://www.reddit.com{p.get('permalink', '')}", "",
                 truncate(p.get("selftext", ""), 3000)]
        if max_comments and p.get("permalink"):
            try:
                tree = f.get_json(f"{base}{p['permalink'].rstrip('/')}.json", {"limit": max_comments, "sort": "top"})
                comments = []
                for c in (tree[1].get("data") or {}).get("children", [])[:max_comments] if isinstance(tree, list) and len(tree) > 1 else []:
                    cd = c.get("data", {})
                    if cd.get("body"):
                        comments.append(f"- {anon(cd.get('author', ''))} ({_fmt_num(cd.get('score'))} votos): {truncate(cd.get('body', ''), 800)}")
                total_comments += len(comments)
                if comments:
                    block += ["", "### Comentários", *comments]
            except Exception:  # noqa: BLE001
                pass
        parts.append("\n".join(block))
    return f"Reddit — {sub or query}", parts, {"errors": [], "count": len(posts), "comments": total_comments}


def collect_telegram(spec: Dict[str, Any], settings: Dict[str, Any], progress: Progress = _noop, base: str = "https://t.me") -> Tuple[str, List[str], Dict[str, Any]]:
    channels = [re.sub(r"^(https?://)?(t\.me/)?(s/)?@?", "", c).strip("/") for c in _lines(spec.get("channels"))]
    channels = [c for c in channels if re.fullmatch(r"[A-Za-z0-9_]{4,64}", c)]
    if not channels:
        raise SourceError("Indique canais públicos do Telegram (ex.: @nome_do_canal).")
    f = _fetcher(settings)
    since = _since(spec.get("days", 7))
    blocks, errors, total = [], [], 0
    for n, ch in enumerate(channels):
        progress(100 * n / len(channels), f"Telegram: {ch}")
        try:
            resp = f.get(f"{base}/s/{ch}")
            page = resp.text()
            msgs = []
            for m in re.finditer(r'<div class="tgme_widget_message_wrap.*?(?=<div class="tgme_widget_message_wrap|\Z)', page, re.S):
                chunk = m.group(0)
                tm = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
                if not tm:
                    continue
                text = html.unescape(re.sub(r"<br\s*/?>", "\n", tm.group(1)))
                text = re.sub(r"<[^>]+>", "", text).strip()
                dm = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
                d = parse_date(dm.group(1)) if dm else None
                if since and d and d < since:
                    continue
                vm = re.search(r'tgme_widget_message_views">([^<]+)<', chunk)
                msgs.append(f"- [{fmt_date(d)}] {ch} ({vm.group(1) if vm else '?'} visualizações): {truncate(text, 2000)}")
            total += len(msgs)
            if msgs:
                blocks.append(f"# Telegram — canal @{ch}\n\n" + "\n".join(msgs))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{ch}: {exc}")
    return f"Telegram — {', '.join(channels[:3])}", blocks, {"errors": errors, "count": total}


COLLECTORS = {
    "urls": collect_urls, "rss": collect_rss, "google_news": collect_google_news, "youtube": collect_youtube,
    "facebook": collect_facebook, "instagram": collect_instagram, "x": collect_x, "reddit": collect_reddit,
    "telegram": collect_telegram,
}


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------


def _safe_filename(title: str) -> str:
    base = re.sub(r"[^\w\s.-]", "", title, flags=re.U).strip()
    base = re.sub(r"\s+", " ", base)[:80] or "fonte"
    return f"{base} {datetime.now().strftime('%Y-%m-%d %H%M')}.md"


def run_collection(job: Optional[Job], core: Core, project_id: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    kind = as_str(spec.get("kind"))
    if kind not in COLLECTORS:
        raise SourceError(f"Tipo de fonte desconhecido: {kind}")
    settings = core.settings.all()
    progress: Progress = (lambda p, m: job.progress(min(95, p), m)) if job else _noop
    title, blocks, info = COLLECTORS[kind](spec, settings, progress)
    if not blocks:
        msg = "A recolha não encontrou conteúdo."
        if info.get("errors"):
            msg += " Erros: " + "; ".join(info["errors"][:5])
        raise SourceError(msg)
    header = (f"# {title}\n\n_Recolhido pelo MiroFish Standalone em {datetime.now().strftime('%Y-%m-%d %H:%M')} "
              f"({KIND_LABELS.get(kind, kind)})._\n\n")
    text = header + "\n\n---\n\n".join(blocks)
    text = text[:600_000]
    did = new_id("doc")
    meta = {"kind": kind, "spec": {k: v for k, v in spec.items() if not k.startswith("_")}, **info,
            "collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    core.db.insert("documents", {"id": did, "project_id": project_id, "filename": _safe_filename(title), "text": text,
                                 "chars": len(text), "created_at": now(), "source_json": dumps(meta)})
    core.db.update("projects", project_id, {"updated_at": now()})
    if job:
        job.progress(100, f"{info.get('count', 0)} itens recolhidos")
    return {"document_id": did, "title": title, "chars": len(text), **info}


def preview(core: Core, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Teste rápido de uma fonte: recolhe pouco e devolve o início, sem gravar."""
    kind = as_str(spec.get("kind"))
    if kind not in COLLECTORS:
        raise SourceError(f"Tipo de fonte desconhecido: {kind}")
    settings = core.settings.all()
    small = dict(spec)
    for k in ("max_items", "max_posts", "max_videos"):
        small[k] = min(int(clamp(spec.get(k), 1, 1000, 3)), 3)
    small["max_comments"] = min(int(clamp(spec.get("max_comments"), 0, 1000, 5)), 5)
    small["full_text"] = False
    settings = dict(settings, web_max_items=3)
    title, blocks, info = COLLECTORS[kind](small, settings, _noop)
    text = "\n\n".join(blocks)
    return {"title": title, "count": info.get("count", 0), "errors": info.get("errors", []), "sample": truncate(text, 2500)}
