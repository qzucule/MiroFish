"""Servidor local que imita jornais, feeds e APIs de redes sociais (para testes)."""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARTICLE_WP = """<!DOCTYPE html><html lang="pt"><head><meta charset="utf-8">
<title>Operadora anuncia novos preços | Jornal Exemplo</title>
<meta property="og:title" content="Operadora anuncia novos preços">
<meta property="og:site_name" content="Jornal Exemplo">
<meta property="article:published_time" content="2026-12-10T09:30:00+02:00">
<meta name="author" content="Ana Repórter">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"WebSite","name":"Jornal Exemplo"},
{"@type":"NewsArticle","headline":"Operadora anuncia novos preços","datePublished":"2026-12-10T09:30:00+02:00","author":{"@type":"Person","name":"Ana Repórter"}}]}</script>
</head><body>
<header><nav><ul><li><a href="/">Início</a></li><li><a href="/politica">Política</a></li><li><a href="/economia">Economia e negócios do país</a></li></ul></nav></header>
<div class="sidebar"><p>Leia também: dez notícias mais lidas da semana que não têm nada a ver com este artigo.</p></div>
<article class="post"><div class="entry-content">
<p>A SatVision Moçambique anunciou esta quarta-feira um aumento de 18% no pacote Básico, que passa a custar 649 meticais.</p>
<p>Segundo o director-geral, Carlos Mabote, a decisão deve-se à desvalorização cambial e aos custos dos direitos desportivos.</p>
<h2>Reacções</h2>
<p>A Associação dos Consumidores criticou a medida e pediu a intervenção da Autoridade Reguladora das Comunicações.</p>
<div class="share-buttons"><p>Partilhe esta notícia no Facebook, no WhatsApp e no X com os seus amigos e familiares.</p></div>
</div></article>
<footer><p>© Jornal Exemplo — todos os direitos reservados, proibida a reprodução sem autorização.</p></footer>
<script>var x = "não deve aparecer";</script>
</body></html>"""

ARTICLE_DIV = """<html><head><meta charset="windows-1252"><title>Concorrente responde</title></head><body>
<div id="menu"><a href="/">Início</a> | <a href="/x">Desporto</a></div>
<div class="materia"><h1>Concorrente responde</h1>
<p>A StarTV África lançou uma promoção de três meses grátis para quem mudar de operadora esta semana.</p>
<p>A directora de marketing, Lúcia Matsinhe, disse que a família moçambicana merece televisão a preço justo.</p>
</div></body></html>""".encode("cp1252")

PAGE_WITH_FEED = """<html><head><title>Arquivo</title><link rel="alternate" type="application/rss+xml" href="/feed/"></head>
<body><p>Pouco texto.</p></body></html>"""


def rss(base: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Jornal Exemplo</title><link>{base}/</link>
<item><title>Operadora anuncia novos preços</title><link>{base}/artigo-1</link><pubDate>Thu, 10 Dec 2026 07:30:00 +0000</pubDate>
<dc:creator><![CDATA[Ana Repórter]]></dc:creator><description><![CDATA[<p>Resumo: aumento de 18% no pacote Básico.</p>]]></description></item>
<item><title>Concorrente responde & lança promoção</title><link>{base}/artigo-2</link><pubDate>Fri, 11 Dec 2026 10:00:00 +0000</pubDate>
<description>Resumo da promoção de três meses.</description></item>
<item><title>Notícia antiga de 2020</title><link>{base}/antiga</link><pubDate>Mon, 06 Jan 2020 10:00:00 +0000</pubDate>
<description>Isto é antigo.</description></item>
</channel></rss>"""


ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Blog Atom</title>
<entry><title>Entrada Atom</title><link rel="alternate" href="https://exemplo.org/atom-1"/><updated>2026-12-11T08:00:00Z</updated>
<summary type="html">&lt;p&gt;Texto do resumo Atom sobre televisão.&lt;/p&gt;</summary><author><name>Autor Atom</name></author></entry></feed>"""

GNEWS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>"SatVision Moçambique" - Google Notícias</title>
<item><title>SatVision anuncia novos pacotes - O País</title><link>https://news.google.com/rss/articles/abc</link>
<pubDate>Fri, 11 Dec 2026 10:00:00 GMT</pubDate><source url="https://opais.co.mz">O País</source></item>
<item><title>Clientes reagem aos preços - Carta de Moçambique</title><link>https://news.google.com/rss/articles/def</link>
<pubDate>Sat, 12 Dec 2026 08:00:00 GMT</pubDate></item></channel></rss>"""

SEM_RSS = """<html><head><title>Jornal Sem Feed</title></head><body>
<nav><a href="/categoria/politica-nacional-e-internacional/">Política nacional e internacional do país</a><a href="/sobre">Sobre o jornal e a equipa</a></nav>
<a href="/pt/noticias/nacional/operadora-anuncia-novos-precos-do-pacote/">Operadora anuncia novos preços do pacote</a>
<a href="/pt/noticias/nacional/operadora-anuncia-novos-precos-do-pacote/"><img src="x.jpg"></a>
<a href="/pt/noticias/economia/concorrente-lanca-tres-meses-gratis/">Concorrente lança três meses grátis para novos clientes</a>
<a href="https://outro-site.co.mz/pt/noticias/nacional/um-artigo-de-outro-site/">Artigo de outro site que não deve entrar</a>
<a href="/pt/noticias/nacional/reguladora-pede-explicacoes-a-operadora/">Reguladora pede explicações à operadora</a>
<a href="/curto">Curto</a>
</body></html>"""

TELEGRAM = """<html><body>
<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message">
<div class="tgme_widget_message_text js-message_text" dir="auto">Novos preços da TV entram em vigor<br/>no dia 1.</div>
<span class="tgme_widget_message_views">1.2K</span><time datetime="2026-12-11T10:00:00+00:00" class="time">10:00</time></div></div>
<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message">
<div class="tgme_widget_message_text js-message_text" dir="auto">Mensagem antiga</div>
<time datetime="2019-01-01T10:00:00+00:00" class="time">10:00</time></div></div>
</body></html>"""


class State:
    def __init__(self):
        self.hits = []
        self.x_mode = "ok"


def make_server(state: State):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="text/html; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body, ctype = json.dumps(body, ensure_ascii=False), "application/json; charset=utf-8"
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            path = u.path
            state.hits.append((path, q, self.headers.get("Authorization"), self.headers.get("User-Agent")))
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if path == "/robots.txt":
                return self._send(200, "User-agent: *\nDisallow: /privado/\n", "text/plain")
            if path == "/feed-partido/":
                body = rss(base).replace("Resumo da promoção", "Resumo\x0b da <br> promoção")  # carácter ilegal + XML partido
                return self._send(200, body, "application/rss+xml")
            if path == "/feed-vt/":
                return self._send(200, rss(base).replace("Resumo da promoção", "Resumo\x0bda promoção"), "application/rss+xml")
            if path == "/feed-bloqueado/":
                return self._send(403, "<h1>Forbidden</h1>")
            if path == "/wp-json/wp/v2/posts":
                return self._send(200, [{"date_gmt": "2026-12-11T18:01:40", "link": base + "/artigo-1",
                                         "title": {"rendered": "Operadora anuncia &#8220;novos&#8221; preços"},
                                         "excerpt": {"rendered": "<p>Resumo pela API.</p>"}}])
            if path == "/sem-rss":
                return self._send(200, SEM_RSS)
            if path == "/feed/":
                return self._send(200, rss(base), "application/rss+xml; charset=utf-8")
            if path == "/atom.xml":
                return self._send(200, ATOM, "application/atom+xml")
            if path == "/gnews":
                return self._send(200, GNEWS, "application/rss+xml")
            if path in ("/artigo-1", "/pt/noticias/nacional/operadora-anuncia-novos-precos-do-pacote/"):
                return self._send(200, ARTICLE_WP)
            if path == "/artigo-2":
                return self._send(200, ARTICLE_DIV, "text/html")
            if path == "/arquivo":
                return self._send(200, PAGE_WITH_FEED)
            if path.startswith("/privado/"):
                return self._send(200, "<p>segredo</p>")
            if path == "/s/canal_teste":
                return self._send(200, TELEGRAM)
            # YouTube
            if path == "/yt/search":
                assert q.get("key") == "YTKEY"
                return self._send(200, {"items": [{"id": {"videoId": "AAAAAAAAAAA"}}, {"id": {"videoId": "BBBBBBBBBBB"}}]})
            if path == "/yt/videos":
                return self._send(200, {"items": [
                    {"id": "AAAAAAAAAAA", "snippet": {"title": "Novos preços explicados", "channelTitle": "Canal Oficial", "publishedAt": "2026-12-10T10:00:00Z", "description": "Vídeo."},
                     "statistics": {"viewCount": "1500", "likeCount": "40", "commentCount": "3"}},
                    {"id": "BBBBBBBBBBB", "snippet": {"title": "Comentários fechados", "channelTitle": "Outro", "publishedAt": "2026-12-09T10:00:00Z"}, "statistics": {}}]})
            if path == "/yt/commentThreads":
                if q.get("videoId") == "BBBBBBBBBBB":
                    return self._send(403, {"error": {"message": "The video has disabled comments."}})
                if not q.get("pageToken"):
                    return self._send(200, {"items": [{"snippet": {"totalReplyCount": 2, "topLevelComment": {"snippet": {
                        "authorDisplayName": "João Silva", "textDisplay": "Muito caro!", "likeCount": 5, "publishedAt": "2026-12-10T11:00:00Z"}}}}],
                        "nextPageToken": "P2"})
                return self._send(200, {"items": [{"snippet": {"totalReplyCount": 0, "topLevelComment": {"snippet": {
                    "authorDisplayName": "Maria", "textDisplay": "Vale a pena pela qualidade.", "likeCount": 1, "publishedAt": "2026-12-10T12:00:00Z"}}}}]})
            # Graph API (Facebook / Instagram)
            if path.startswith("/v26.0/"):
                if q.get("access_token") != "FBTOKEN":
                    return self._send(400, {"error": {"message": "Invalid OAuth access token."}})
                if path == "/v26.0/me" and "instagram_business_account" in q.get("fields", ""):
                    return self._send(200, {"id": "PAGE1", "instagram_business_account": {"id": "IG1", "username": "satvision"}})
                if path in ("/v26.0/me", "/v26.0/PAGE1"):
                    return self._send(200, {"id": "PAGE1", "name": "SatVision Moçambique"})
                if path == "/v26.0/PAGE1/posts":
                    if q.get("after") == "C2":
                        return self._send(200, {"data": [{"id": "P2", "message": "Segunda publicação", "created_time": "2026-12-09T08:00:00+0000"}]})
                    return self._send(200, {"data": [{"id": "P1", "message": "Novos preços a partir de 1 de Janeiro.", "created_time": "2026-12-10T08:00:00+0000",
                                                       "permalink_url": "https://facebook.com/p1", "shares": {"count": 12},
                                                       "reactions": {"summary": {"total_count": 230}},
                                                       "comments": {"summary": {"total_count": 2}, "data": [
                                                           {"message": "Vou cancelar.", "created_time": "2026-12-10T09:00:00+0000", "like_count": 7, "from": {"name": "Pedro Cliente"}},
                                                           {"message": "Obrigado pelo comentário.", "created_time": "2026-12-10T09:30:00+0000", "like_count": 0, "from": {"name": "SatVision Moçambique"}}]}}],
                                            "paging": {"next": f"{base}/v26.0/PAGE1/posts?access_token=FBTOKEN&after=C2"}})
                if path == "/v26.0/IG1":
                    return self._send(200, {"id": "IG1", "username": "satvision"})
                if path == "/v26.0/IG1/media":
                    return self._send(200, {"data": [{"id": "M1", "caption": "Novidades!", "timestamp": "2026-12-11T08:00:00+0000", "permalink": "https://instagram.com/p/1",
                                                       "like_count": 99, "comments_count": 1,
                                                       "comments": {"data": [{"text": "Que caro", "timestamp": "2026-12-11T09:00:00+0000", "username": "cliente_x", "like_count": 2}]}}]})
            # X
            if path == "/2/tweets/search/recent":
                if self.headers.get("Authorization") != "Bearer XTOKEN":
                    return self._send(401, {"title": "Unauthorized"})
                if state.x_mode == "402":
                    return self._send(402, {"title": "CreditsDepleted", "detail": "credits depleted"})
                return self._send(200, {"data": [
                    {"id": "1", "text": "Os preços subiram outra vez", "author_id": "u1", "created_at": "2026-12-11T10:00:00Z",
                     "public_metrics": {"like_count": 3, "retweet_count": 1, "reply_count": 0}},
                    {"id": "2", "text": "Comunicado oficial sobre preços", "author_id": "u2", "created_at": "2026-12-11T11:00:00Z",
                     "public_metrics": {"like_count": 50, "retweet_count": 20, "reply_count": 5}}],
                    "includes": {"users": [{"id": "u1", "username": "pessoa_comum", "name": "Pessoa", "public_metrics": {"followers_count": 120}},
                                           {"id": "u2", "username": "jornal_oficial", "name": "Jornal Oficial", "verified": True, "public_metrics": {"followers_count": 90000}}]},
                    "meta": {"result_count": 2}})
            # Reddit
            if path.startswith("/bloqueado/"):
                if path.endswith(".json"):
                    return self._send(403, "<h1>blocked</h1>")
                if path == "/bloqueado/search.rss":
                    return self._send(200, f"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>pesquisa</title>
<entry><author><name>/u/redditor1</name></author><title>Preços da TV</title><link href="{base}/bloqueado/r/Mozambique/comments/abc/precos/"/>
<updated>2026-12-11T10:00:00+00:00</updated><content type="html">&lt;div&gt;Alguém sabe?&lt;/div&gt; submitted by /u/redditor1</content></entry></feed>""", "application/atom+xml")
                if path == "/bloqueado/r/Mozambique/comments/abc/precos/.rss":
                    return self._send(200, """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>c</title>
<entry><author><name>/u/redditor1</name></author><title>Preços da TV</title><content type="html">post</content></entry>
<entry><author><name>/u/redditor2</name></author><title>c</title><content type="html">&lt;p&gt;Está caríssimo.&lt;/p&gt;</content></entry></feed>""", "application/atom+xml")
            if path == "/search.json":
                return self._send(200, {"data": {"children": [{"data": {"title": "Preços da TV em Moçambique", "subreddit": "Mozambique", "author": "redditor1",
                                                                          "score": 12, "num_comments": 1, "permalink": "/r/Mozambique/comments/abc/precos/",
                                                                          "selftext": "Alguém sabe?", "created_utc": 1797000000}}]}})
            if path == "/r/Mozambique/comments/abc/precos.json":
                return self._send(200, [{}, {"data": {"children": [{"data": {"author": "redditor2", "score": 4, "body": "Está caríssimo."}}]}}])
            return self._send(404, "<h1>404</h1>")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
