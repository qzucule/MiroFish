"""Recolha web: extracção de artigos, RSS/Atom, Google Notícias e APIs de redes sociais."""

import pytest
from conftest import wait_job
from fake_web import State, make_server

from mirofish.services import graph, projects, sources
from mirofish.web import Fetcher, WebError, extract_article, parse_feed
from fake_web import ARTICLE_WP, ATOM


@pytest.fixture()
def web():
    state = State()
    srv = make_server(state)
    yield state, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


SETTINGS = {"respect_robots": True, "anonymize_authors": True, "web_max_items": 10, "youtube_api_key": "YTKEY",
            "facebook_token": "FBTOKEN", "facebook_api_version": "v26.0", "x_bearer_token": "XTOKEN"}


def test_extract_article_removes_boilerplate():
    a = extract_article(ARTICLE_WP, "https://exemplo/a")
    assert a.title == "Operadora anuncia novos preços"
    assert a.author == "Ana Repórter" and a.site == "Jornal Exemplo"
    assert a.published and a.published.year == 2026
    assert "aumento de 18%" in a.text and "Carlos Mabote" in a.text and "## Reacções" in a.text
    for junk in ("Leia também", "Partilhe esta", "direitos reservados", "não deve aparecer", "Política"):
        assert junk not in a.text


def test_extraction_survives_messy_html():
    import threading
    import time

    from mirofish.web import html_to_text

    para = "Parágrafo com texto suficiente para contar como conteúdo da notícia publicada hoje"
    pages = {
        "p": "<html><body><nav><a href='/'>Início</a></nav>" + "".join(f"<p>{para} {i}" for i in range(3000)) + "</body></html>",
        "font": "<html><body><div>" + "<font>texto curto " * 3000 + "</div></body></html>",
        "div": "<html><body>" + f"<div><p>{para}</p>" * 2500 + "</div>" * 2500 + "</body></html>",
        "li": "<ul>" + "<li>item de lista sem fecho nenhum aqui" * 3000 + "</ul>",
        "spread": "<html><body>" + f"<div class='bloco'><p>{para}</p></div>" * 400 + "</body></html>",
    }
    out = {}

    def run():
        for k, h in pages.items():
            t0 = time.time()
            out[k] = (len(extract_article(h, "https://x/").text), time.time() - t0)
        out["summary"] = html_to_text("<p>a" * 5000)

    th = threading.Thread(target=run)
    th.start()
    th.join(60)
    assert not th.is_alive()
    assert out["p"][0] > 200_000 and "Início" not in extract_article(pages["p"]).text
    assert out["font"][0] > 30_000 and out["div"][0] > 150_000 and out["li"][0] > 0
    assert out["spread"][0] > 30_000  # conteúdo repartido por blocos irmãos
    assert all(v[1] < 10 for k, v in out.items() if k != "summary") and out["summary"].startswith("a")


def test_parse_rss_and_atom(web):
    _, base = web
    from fake_web import rss
    title, items = parse_feed(rss(base))
    assert title == "Jornal Exemplo" and len(items) == 3
    assert items[0].author == "Ana Repórter" and items[0].summary.startswith("Resumo")
    assert items[1].title == "Concorrente responde & lança promoção"
    t2, atom = parse_feed(ATOM)
    assert t2 == "Blog Atom" and atom[0].link == "https://exemplo.org/atom-1" and "televisão" in atom[0].summary


def test_robots_and_charset(web):
    _, base = web
    f = Fetcher(respect_robots=True, delay=0)
    with pytest.raises(WebError, match="robots"):
        f.get(base + "/privado/x")
    art = extract_article(f.get(base + "/artigo-2").text(), base + "/artigo-2")
    assert "três meses grátis" in art.text and "Lúcia Matsinhe" in art.text and "Desporto" not in art.text
    assert Fetcher(respect_robots=False, delay=0).get(base + "/privado/x").status == 200


def test_rss_collection_with_full_text_and_period(web):
    _, base = web
    title, blocks, info = sources.collect_rss({"feeds": base + "/feed/", "days": 30, "full_text": True}, SETTINGS)
    text = "\n".join(blocks)
    assert info["count"] == 2  # a notícia de 2020 fica fora do período
    assert title == "Jornais — Jornal Exemplo" and blocks[0].startswith("# Jornal Exemplo")
    assert "Carlos Mabote" in text and "Lúcia Matsinhe" in text and "antiga" not in text
    _, blocks_kw, info_kw = sources.collect_rss({"feeds": base + "/feed/", "days": 0, "keyword": "promoção", "full_text": False}, SETTINGS)
    assert info_kw["count"] == 1


def test_resilient_feeds(web):
    _, base = web
    for path in ("/feed-vt/", "/feed-partido/"):
        title, blocks, info = sources.collect_rss({"feeds": base + path, "days": 0, "full_text": False}, SETTINGS)
        assert info["count"] == 3 and not info["errors"], path
        assert "Concorrente responde & lança promoção" in blocks[0] and "Ana Repórter" in blocks[0]
    title, blocks, info = sources.collect_rss({"feeds": base + "/feed-bloqueado/", "days": 30, "full_text": False}, SETTINGS)
    assert info["count"] == 1 and "WordPress" in info["errors"][0]
    assert "Operadora anuncia “novos” preços" in blocks[0] and "Resumo pela API." in blocks[0] and "2026-12-11" in blocks[0]
    title, blocks, info = sources.collect_rss({"feeds": base + "/sem-rss", "days": 7, "full_text": True}, SETTINGS)
    assert title == "Jornais — Jornal Sem Feed" and info["count"] == 3
    text = blocks[0]
    assert "Carlos Mabote" in text  # texto completo lido do artigo (404 nos outros fica só o título)
    assert "outro site" not in text and "Política nacional" not in text and "Sobre o jornal" not in text


def test_urls_and_feed_discovery(web):
    _, base = web
    title, blocks, info = sources.collect_urls({"urls": f"{base}/artigo-1\n{base}/arquivo\n{base}/privado/x\nnão-é-url"}, SETTINGS)
    assert info["count"] == 2 and len(info["errors"]) == 1 and "robots" in info["errors"][0]
    assert "Operadora anuncia novos preços" in blocks[0] and "Jornal Exemplo" in blocks[1]


def test_google_news(web):
    _, base = web
    title, blocks, info = sources.collect_google_news({"query": "SatVision Moçambique", "_url": base + "/gnews"}, SETTINGS)
    assert info["count"] == 2
    assert "**SatVision anuncia novos pacotes** — O País" in blocks[0]
    assert "**Clientes reagem aos preços** — Carta de Moçambique" in blocks[0]
    url = sources.google_news_url("SatVision", "pt-MZ", 7)
    assert "ceid=MZ%3Apt-150" in url and "when%3A7d" in url


def test_youtube(web):
    _, base = web
    title, blocks, info = sources.collect_youtube({"query": "preços", "max_comments": 10}, SETTINGS, base=base + "/yt")
    text = "\n".join(blocks)
    assert info["count"] == 2 and info["comments"] == 2 and not info["errors"]  # comentários desactivados não é erro
    assert "Visualizações: 1 500" in text and "Utilizador 1" in text and "João Silva" not in text
    with pytest.raises(sources.SourceError):
        sources.collect_youtube({"query": "x"}, {**SETTINGS, "youtube_api_key": ""})


def test_facebook_and_instagram(web):
    _, base = web
    title, blocks, info = sources.collect_facebook({"days": 0, "max_posts": 5}, SETTINGS, base=base)
    text = "\n".join(blocks)
    assert info["count"] == 2 and info["comments"] == 2  # paginação seguida
    assert "Reacções: 230" in text and "Utilizador 1" in text and "Pedro Cliente" not in text
    assert "SatVision Moçambique (0 gostos): Obrigado" in text  # a própria página não é anonimizada
    title, blocks, info = sources.collect_instagram({"days": 0}, SETTINGS, base=base)
    assert "@satvision" in title and "Utilizador 1" in blocks[1] and "cliente_x" not in blocks[1]


def test_x_and_credit_error(web):
    state, base = web
    title, blocks, info = sources.collect_x({"query": "preços TV"}, SETTINGS, base=base + "/2")
    assert info["count"] == 2
    assert "@jornal_oficial (Jornal Oficial)" in blocks[0] and "pessoa_comum" not in blocks[0]
    assert any("-is:retweet" in h[1].get("query", "") for h in state.hits if h[0] == "/2/tweets/search/recent")
    state.x_mode = "402"
    with pytest.raises(sources.SourceError, match="créditos"):
        sources.collect_x({"query": "x"}, SETTINGS, base=base + "/2")


def test_reddit_and_telegram(web):
    _, base = web
    title, blocks, info = sources.collect_reddit({"query": "TV Moçambique"}, SETTINGS, base=base)
    assert info["count"] == 1 and info["comments"] == 1 and "Está caríssimo" in blocks[1] and "redditor2" not in blocks[1]
    title, blocks, info = sources.collect_reddit({"query": "TV"}, SETTINGS, base=base + "/bloqueado")
    assert info["count"] == 1 and info["comments"] == 1 and "RSS" in info["errors"][0]
    assert "Alguém sabe?" in blocks[1] and "submitted" not in blocks[1] and "Está caríssimo" in blocks[1] and "redditor2" not in blocks[1]
    title, blocks, info = sources.collect_telegram({"channels": "@canal_teste", "days": 0}, SETTINGS, base=base)
    assert info["count"] == 2 and "entram em vigor\nno dia 1" in blocks[0] and "1.2K visualizações" in blocks[0]
    _, blocks7, info7 = sources.collect_telegram({"channels": "canal_teste", "days": 30}, SETTINGS, base=base)
    assert info7["count"] == 1


def test_collection_job_feeds_graph(core, web):
    _, base = web
    pid = projects.create_project(core, "Web", "Como vão reagir os clientes aos novos preços?", text="Documento inicial com SatVision Moçambique.")
    wait_job(core, core.jobs.start("graph", pid, graph.build_graph, core, pid))
    before = projects.get_project(core, pid)["stats"]
    job = core.jobs.start("collect", pid, sources.run_collection, core, pid, {"kind": "rss", "feeds": base + "/feed/", "days": 0})
    res = wait_job(core, job)["result"]
    assert res["count"] == 3 and res["chars"] > 500
    p = projects.get_project(core, pid)
    doc = [d for d in p["documents"] if d["source"]][0]
    assert doc["source"]["kind"] == "rss" and doc["filename"].startswith("Jornais")
    assert p["stats"]["pending_documents"] == 1
    wait_job(core, core.jobs.start("graph", pid, graph.build_graph, core, pid, False))  # actualização incremental
    after = projects.get_project(core, pid)["stats"]
    assert after["pending_documents"] == 0 and after["entities"] > before["entities"]
    preview = sources.preview(core, {"kind": "rss", "feeds": base + "/feed/", "days": 0})
    assert preview["count"] == 3 and "Operadora" in preview["sample"]
    with pytest.raises(sources.SourceError):
        sources.run_collection(None, core, pid, {"kind": "rss"})
