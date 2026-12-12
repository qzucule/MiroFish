from mirofish.textutil import BM25, chunk_text, extract_json, keywords, norm_name, pascal_case, upper_snake


def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Claro! ```json\n{"a": [1, 2]}\n``` fim') == {"a": [1, 2]}
    assert extract_json('<think>hmm {"x":0}</think>{"ok": true}') == {"ok": True}
    # vírgula final e estrutura truncada
    assert extract_json('{"a": [1, 2,], "b": {"c": "d"') == {"a": [1, 2], "b": {"c": "d"}}
    assert extract_json('texto antes [ {"k": "v"} ] depois') == [{"k": "v"}]


def test_chunking_respects_size_and_overlap():
    text = "\n\n".join(f"Parágrafo {i}. " + "palavra " * 60 for i in range(20))
    chunks = chunk_text(text, size=800, overlap=100)
    assert len(chunks) > 5
    assert all(len(c) <= 800 for c in chunks)
    assert "Parágrafo 0" in chunks[0] and "Parágrafo 19" in chunks[-1]


def test_bm25_ranks_relevant_first():
    idx = BM25([(1, "o regulador analisa o aumento de preços"), (2, "futebol no domingo"), (3, "preços dos pacotes de televisão")])
    hits = idx.search("aumento de preços do regulador", k=2)
    assert hits[0][0] == 1


def test_names_and_keywords():
    assert norm_name("A Autoridade Reguladora das Comunicações") == "autoridade reguladora das comunicacoes"
    assert pascal_case("media outlet") == "MediaOutlet"
    assert upper_snake("worksFor") == "WORKS_FOR"
    kw = keywords(["O preço subiu. O preço do pacote. Preço alto em Maputo e Maputo."], 3)
    assert kw[0] == "preço"
    assert "Maputo" in kw
