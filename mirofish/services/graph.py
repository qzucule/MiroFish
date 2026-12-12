"""Passo 1 — Construção do grafo de conhecimento (GraphRAG local).

Substitui o Zep Cloud do MiroFish original: ontologia gerada por LLM,
extracção de entidades/relações por bloco de texto (em paralelo),
fusão de entidades duplicadas e pesquisa BM25 sobre factos, entidades e
publicações simuladas.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from .. import prompts
from ..core import Core, Job
from ..db import dumps, loads, now
from ..textutil import (BM25, as_str, chunk_text, norm_name, pascal_case, truncate,
                        upper_snake)

FALLBACK_TYPES = ("Person", "Organization")


# ---------------------------------------------------------------------------
# Ontologia
# ---------------------------------------------------------------------------


def _normalize_ontology(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    seen = set()
    etypes = []
    for t in raw.get("entity_types") or []:
        if isinstance(t, str):
            t = {"name": t}
        if not isinstance(t, dict):
            continue
        name = pascal_case(t.get("name", ""))
        if name in seen or name in FALLBACK_TYPES:
            continue
        seen.add(name)
        etypes.append({"name": name, "description": as_str(t.get("description")),
                       "examples": [as_str(x) for x in (t.get("examples") or [])][:5]})
    etypes = etypes[:8]
    etypes.append({"name": "Person", "description": "Pessoa individual (tipo genérico)", "examples": []})
    etypes.append({"name": "Organization", "description": "Organização (tipo genérico)", "examples": []})
    edges = []
    seen_e = set()
    for e in raw.get("edge_types") or []:
        if isinstance(e, str):
            e = {"name": e}
        if not isinstance(e, dict):
            continue
        name = upper_snake(e.get("name", ""))
        if name in seen_e:
            continue
        seen_e.add(name)
        st = []
        for pair in e.get("source_targets") or []:
            if isinstance(pair, dict) and pair.get("source") and pair.get("target"):
                st.append({"source": pascal_case(pair["source"]), "target": pascal_case(pair["target"])})
        edges.append({"name": name, "description": as_str(e.get("description")), "source_targets": st})
    edges = edges[:10]
    if "RELATED_TO" not in seen_e:
        edges.append({"name": "RELATED_TO", "description": "Relação genérica", "source_targets": []})
    return {"entity_types": etypes, "edge_types": edges, "analysis_summary": as_str(raw.get("analysis_summary"))}


def generate_ontology(core: Core, project: Dict[str, Any], docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    budget = 12000
    per_doc = max(1500, budget // max(1, len(docs)))
    excerpt = "\n\n---\n\n".join(f"[{d['filename']}]\n{d['text'][:per_doc]}" for d in docs)[:budget]
    llm = core.llm()
    raw = llm.chat_json(
        prompts.ontology_messages(project["requirement"], excerpt, project["language"]),
        purpose="ontology",
        temperature=0.3,
        hints={"text": excerpt, "requirement": project["requirement"]},
    )
    return _normalize_ontology(raw)


# ---------------------------------------------------------------------------
# Fusão no grafo
# ---------------------------------------------------------------------------


class GraphMerger:
    """Funde entidades e relações extraídas na base de dados (thread-safe)."""

    def __init__(self, core: Core, project_id: str, ontology: Dict[str, Any], simulation_id: Optional[str] = None,
                 origin: str = "document"):
        self.core = core
        self.project_id = project_id
        self.simulation_id = simulation_id
        self.origin = origin
        self.types = {t["name"] for t in ontology.get("entity_types", [])} or set(FALLBACK_TYPES)
        self.edge_types = {t["name"] for t in ontology.get("edge_types", [])}
        self.lock = threading.Lock()
        self.by_key: Dict[str, Dict[str, Any]] = {}
        for e in core.db.query("SELECT id, name, norm_name, type, summary FROM entities WHERE project_id=?", (project_id,)):
            self.by_key.setdefault(e["norm_name"], e)
        self.rel_keys = set()
        for r in core.db.query("SELECT source_id, target_id, type, fact FROM relations WHERE project_id=?", (project_id,)):
            self.rel_keys.add((r["source_id"], r["target_id"], r["type"], norm_name(r["fact"])[:120]))

    def _fix_type(self, t: str, name: str) -> str:
        t = pascal_case(t or "")
        if t in self.types:
            return t
        lowered = t.lower()
        if any(k in lowered for k in ("person", "people", "individual", "human", "citizen", "expert", "leader")):
            return "Person"
        if len(name.split()) in (2, 3) and not name.isupper():
            return "Person" if "Person" in self.types else "Organization"
        return "Organization"

    def _resolve(self, name: str) -> Optional[Dict[str, Any]]:
        key = norm_name(name)
        if not key:
            return None
        if key in self.by_key:
            return self.by_key[key]
        toks = key.split()
        if len(toks) == 1 and len(key) >= 4:
            # apelido isolado ("Mabote") ou marca abreviada ("SatVision") → entidade única que o contém
            cands = {e["id"]: e for k, e in self.by_key.items() if len(k.split()) > 1 and toks[0] in (k.split()[0], k.split()[-1])}
            if len(cands) == 1:
                return next(iter(cands.values()))
        elif len(toks) > 1:
            # nome longo cuja forma curta já existe ("SatVision" → "SatVision Moçambique")
            short = self.by_key.get(toks[0])
            if short and len(toks[0]) >= 5 and not any(
                    len(k.split()) > 1 and k.split()[0] == toks[0] and k != key for k in self.by_key):
                if short.get("type") not in ("Person",):
                    return short
        return None

    def add_entity(self, name: str, etype: str, summary: str = "", attributes: Optional[Dict[str, Any]] = None) -> Optional[int]:
        name = truncate(as_str(name), 120)
        key = norm_name(name)
        if not key or len(key) < 2:
            return None
        etype = self._fix_type(etype, name)
        summary = truncate(as_str(summary), 400)
        with self.lock:
            existing = self._resolve(name)
            if existing:
                new_summary = existing.get("summary") or ""
                if summary and norm_name(summary)[:60] not in norm_name(new_summary) and len(new_summary) < 900:
                    new_summary = (new_summary + " " + summary).strip()
                better_name = name if len(name) > len(existing["name"]) and norm_name(existing["name"]) in key else existing["name"]
                self.core.db.execute(
                    "UPDATE entities SET mentions = mentions + 1, summary=?, name=? WHERE id=?",
                    (new_summary, better_name, existing["id"]),
                )
                existing["summary"] = new_summary
                existing["name"] = better_name
                self.by_key.setdefault(key, existing)  # alias
                return existing["id"]
            eid = self.core.db.insert("entities", {
                "project_id": self.project_id, "simulation_id": self.simulation_id, "name": name, "norm_name": key,
                "type": etype, "summary": summary, "attributes_json": dumps(attributes or {}), "mentions": 1,
                "origin": self.origin, "created_at": now(),
            })
            self.by_key[key] = {"id": eid, "name": name, "norm_name": key, "type": etype, "summary": summary}
            return eid

    def add_relation(self, source: str, target: str, rtype: str, fact: str, sim_round: Optional[int] = None,
                     valid_at: Optional[str] = None, weight: float = 1.0) -> Optional[int]:
        with self.lock:
            s = self._resolve(source)
            t = self._resolve(target)
        if not s or not t or s["id"] == t["id"]:
            return None
        return self.add_relation_ids(s["id"], t["id"], rtype, fact or f"{s['name']} {rtype} {t['name']}",
                                     sim_round=sim_round, valid_at=valid_at, weight=weight)

    def add_relation_ids(self, sid: int, tid: int, rtype: str, fact: str, sim_round: Optional[int] = None,
                         valid_at: Optional[str] = None, weight: float = 1.0) -> Optional[int]:
        rtype = upper_snake(rtype)
        if self.edge_types and rtype not in self.edge_types and self.origin == "document":
            rtype = "RELATED_TO"
        fact = truncate(as_str(fact), 500)
        k = (sid, tid, rtype, norm_name(fact)[:120])
        with self.lock:
            if k in self.rel_keys:
                return None
            self.rel_keys.add(k)
        return self.core.db.insert("relations", {
            "project_id": self.project_id, "simulation_id": self.simulation_id, "source_id": sid, "target_id": tid,
            "type": rtype, "fact": fact, "weight": weight, "origin": self.origin, "sim_round": sim_round,
            "valid_at": valid_at, "created_at": now(),
        })

    def merge_extraction(self, data: Any) -> Tuple[int, int]:
        data = data if isinstance(data, dict) else {}
        ne = nr = 0
        for e in data.get("entities") or []:
            if not isinstance(e, dict):
                continue
            if self.add_entity(e.get("name", ""), e.get("type", ""), e.get("summary", ""), e.get("attributes")):
                ne += 1
        for r in data.get("relations") or []:
            if not isinstance(r, dict):
                continue
            if self.add_relation(as_str(r.get("source")), as_str(r.get("target")), as_str(r.get("type")) or "RELATED_TO",
                                 as_str(r.get("fact"))):
                nr += 1
        return ne, nr


# ---------------------------------------------------------------------------
# Construção
# ---------------------------------------------------------------------------


def build_graph(job: Job, core: Core, project_id: str, rebuild: bool = False) -> Dict[str, Any]:
    project = core.db.one("SELECT * FROM projects WHERE id=?", (project_id,))
    if not project:
        raise ValueError("Projecto inexistente")
    docs = core.db.query("SELECT * FROM documents WHERE project_id=? ORDER BY created_at", (project_id,))
    if not docs:
        raise ValueError("Carregue pelo menos um documento-semente antes de construir o grafo.")
    settings = core.settings.all()
    core.db.update("projects", project_id, {"status": "building_graph", "updated_at": now()})

    if rebuild:
        core.db.execute("DELETE FROM relations WHERE project_id=? AND origin='document'", (project_id,))
        core.db.execute("DELETE FROM entities WHERE project_id=? AND origin='document'", (project_id,))
        core.db.execute("DELETE FROM chunks WHERE project_id=?", (project_id,))
        core.db.update("projects", project_id, {"ontology_json": None})
        project["ontology_json"] = None

    # 1. segmentação
    job.progress(2, "A segmentar documentos…")
    chunked = {r["document_id"] for r in core.db.query("SELECT DISTINCT document_id FROM chunks WHERE project_id=?", (project_id,))}
    rows = []
    for d in docs:  # só documentos ainda não segmentados (permite actualizações incrementais)
        if d["id"] in chunked:
            continue
        for i, ch in enumerate(chunk_text(d["text"], settings["chunk_size"], settings["chunk_overlap"])):
            rows.append((project_id, d["id"], i, ch))
    if rows:
        core.db.executemany("INSERT INTO chunks (project_id, document_id, idx, text) VALUES (?,?,?,?)", rows)
    chunks = core.db.query("SELECT id, text FROM chunks WHERE project_id=? AND extracted=0 ORDER BY id", (project_id,))
    max_chunks = int(settings["max_chunks"])  # orçamento por execução
    skipped = 0
    if len(chunks) > max_chunks:
        # amostra uniforme para cobrir todo o material; o resto fica pendente para a próxima actualização
        step = len(chunks) / max_chunks
        skipped = len(chunks) - max_chunks
        chunks = [chunks[int(i * step)] for i in range(max_chunks)]

    # 2. ontologia
    ontology = loads(project.get("ontology_json"), None)
    if not ontology:
        job.progress(5, "A desenhar a ontologia (tipos de actores e relações)…")
        ontology = generate_ontology(core, project, docs)
        core.db.update("projects", project_id, {"ontology_json": dumps(ontology), "summary": ontology.get("analysis_summary", "")})

    # 3. extracção em paralelo
    merger = GraphMerger(core, project_id, ontology)
    llm = core.llm()
    lang = project["language"]
    etypes = [t["name"] for t in ontology["entity_types"]]
    rtypes = [t["name"] for t in ontology["edge_types"]]
    totals = {"entities": 0, "relations": 0, "chunks": 0, "errors": 0}

    def work(chunk: Dict[str, Any]):
        data = llm.chat_json(
            prompts.extract_messages(chunk["text"], ontology, project["requirement"], lang),
            purpose="extract",
            temperature=0.1,
            hints={"chunk": chunk["text"], "entity_types": etypes, "edge_types": rtypes},
        )
        return chunk["id"], data

    n = len(chunks)
    errors: List[str] = []
    if n:
        with ThreadPoolExecutor(max_workers=int(settings["concurrency"])) as ex:
            futures = [ex.submit(work, c) for c in chunks]
            for i, fut in enumerate(as_completed(futures), 1):
                if job.cancelled:
                    for f in futures:
                        f.cancel()
                    job.progress(10, "A cancelar…")
                try:
                    cid, data = fut.result()
                    ne, nr = merger.merge_extraction(data)
                    totals["entities"] += ne
                    totals["relations"] += nr
                    core.db.execute("UPDATE chunks SET extracted=1 WHERE id=?", (cid,))
                except Exception as exc:  # noqa: BLE001
                    totals["errors"] += 1
                    errors.append(str(exc)[:200])
                totals["chunks"] = i
                job.progress(10 + 85 * i / n, f"Extracção: bloco {i}/{n} — {len(merger.by_key)} entidades")
        if totals["errors"] == n:
            core.db.update("projects", project_id, {"status": "error", "updated_at": now()})
            raise RuntimeError("Todas as extracções falharam: " + (errors[0] if errors else ""))

    core.db.update("projects", project_id, {"status": "graph_ready", "updated_at": now()})
    stats = graph_stats(core, project_id)
    stats.update({"chunks_processed": totals["chunks"], "chunk_errors": totals["errors"], "chunks_skipped": skipped})
    job.progress(100, "Grafo concluído")
    return stats


# ---------------------------------------------------------------------------
# Consulta
# ---------------------------------------------------------------------------


def graph_stats(core: Core, project_id: str, simulation_id: Optional[str] = None) -> Dict[str, Any]:
    sim_filter, params = _sim_filter(simulation_id)
    by_type = core.db.query(
        f"SELECT type, COUNT(*) n FROM entities WHERE project_id=? AND {sim_filter} GROUP BY type ORDER BY n DESC",
        (project_id, *params),
    )
    rel_types = core.db.query(
        f"SELECT type, COUNT(*) n FROM relations WHERE project_id=? AND {sim_filter} GROUP BY type ORDER BY n DESC",
        (project_id, *params),
    )
    return {
        "entities": sum(r["n"] for r in by_type),
        "relations": sum(r["n"] for r in rel_types),
        "entity_types": by_type,
        "relation_types": rel_types,
    }


def _sim_filter(simulation_id: Optional[str]) -> Tuple[str, tuple]:
    if simulation_id:
        return "(simulation_id IS NULL OR simulation_id=?)", (simulation_id,)
    return "simulation_id IS NULL", ()


def graph_data(core: Core, project_id: str, simulation_id: Optional[str] = None, limit: int = 350) -> Dict[str, Any]:
    sim_filter, params = _sim_filter(simulation_id)
    ents = core.db.query(
        f"SELECT id, name, type, summary, mentions, origin FROM entities WHERE project_id=? AND {sim_filter}",
        (project_id, *params),
    )
    rels = core.db.query(
        f"SELECT id, source_id, target_id, type, fact, origin, sim_round FROM relations WHERE project_id=? AND {sim_filter}",
        (project_id, *params),
    )
    degree: Dict[int, int] = {}
    for r in rels:
        degree[r["source_id"]] = degree.get(r["source_id"], 0) + 1
        degree[r["target_id"]] = degree.get(r["target_id"], 0) + 1
    for e in ents:
        e["degree"] = degree.get(e["id"], 0)
    ents.sort(key=lambda e: (-(e["degree"] + e["mentions"])))
    keep = {e["id"] for e in ents[:limit]}
    nodes = [e for e in ents if e["id"] in keep]
    edges = [
        {"id": r["id"], "source": r["source_id"], "target": r["target_id"], "type": r["type"], "fact": r["fact"],
         "origin": r["origin"], "round": r["sim_round"]}
        for r in rels if r["source_id"] in keep and r["target_id"] in keep
    ]
    return {"nodes": nodes, "edges": edges[:2500], "total_nodes": len(ents), "total_edges": len(rels)}


def entity_detail(core: Core, entity_id: int) -> Optional[Dict[str, Any]]:
    e = core.db.one("SELECT * FROM entities WHERE id=?", (entity_id,))
    if not e:
        return None
    e["attributes"] = loads(e.pop("attributes_json"), {})
    e["relations"] = core.db.query(
        "SELECT r.id, r.type, r.fact, r.origin, r.sim_round, s.name AS source, t.name AS target "
        "FROM relations r JOIN entities s ON s.id=r.source_id JOIN entities t ON t.id=r.target_id "
        "WHERE r.source_id=? OR r.target_id=? ORDER BY r.id LIMIT 200",
        (entity_id, entity_id),
    )
    return e


class SearchIndex:
    """Índice BM25 sobre factos, resumos de entidades e (opcionalmente) publicações."""

    _cache: Dict[Tuple[str, Optional[str]], Tuple[Tuple[int, int, int], "SearchIndex"]] = {}
    _lock = threading.Lock()

    def __init__(self, docs: List[Tuple[Any, str]], meta: Dict[Any, Dict[str, Any]]):
        self.bm25 = BM25(docs)
        self.meta = meta

    @classmethod
    def for_project(cls, core: Core, project_id: str, simulation_id: Optional[str] = None) -> "SearchIndex":
        sim_filter, params = _sim_filter(simulation_id)
        sig = (
            core.db.scalar(f"SELECT COUNT(*) FROM relations WHERE project_id=? AND {sim_filter}", (project_id, *params), 0),
            core.db.scalar(f"SELECT COUNT(*) FROM entities WHERE project_id=? AND {sim_filter}", (project_id, *params), 0),
            core.db.scalar("SELECT COUNT(*) FROM posts WHERE simulation_id=?", (simulation_id,), 0) if simulation_id else 0,
        )
        key = (project_id, simulation_id)
        with cls._lock:
            cached = cls._cache.get(key)
            if cached and cached[0] == sig:
                return cached[1]
        docs: List[Tuple[Any, str]] = []
        meta: Dict[Any, Dict[str, Any]] = {}
        rel_where = (
            "r.project_id=? AND (r.simulation_id IS NULL OR r.simulation_id=?)" if simulation_id
            else "r.project_id=? AND r.simulation_id IS NULL"
        )
        for r in core.db.query(
            "SELECT r.id, r.type, r.fact, r.origin, r.sim_round, s.name sname, t.name tname FROM relations r "
            f"JOIN entities s ON s.id=r.source_id JOIN entities t ON t.id=r.target_id WHERE {rel_where}",
            (project_id, *params),
        ):
            k = ("fact", r["id"])
            docs.append((k, f"{r['fact']} ({r['sname']} {r['type']} {r['tname']})"))
            meta[k] = {"kind": "fact", "id": r["id"], "text": r["fact"], "type": r["type"], "origin": r["origin"],
                       "round": r["sim_round"], "source": r["sname"], "target": r["tname"]}
        for e in core.db.query(
            f"SELECT id, name, type, summary FROM entities WHERE project_id=? AND {sim_filter}", (project_id, *params)
        ):
            k = ("entity", e["id"])
            docs.append((k, f"{e['name']} {e['type']} {e['summary']}"))
            meta[k] = {"kind": "entity", "id": e["id"], "text": f"{e['name']} ({e['type']}): {e['summary']}"}
        if simulation_id:
            for p in core.db.query(
                "SELECT p.id, p.platform, p.round, p.sim_time, p.kind, p.content, p.likes, p.comments, p.sentiment, a.name, a.username "
                "FROM posts p LEFT JOIN agents a ON a.id=p.author_id WHERE p.simulation_id=? AND p.content<>''",
                (simulation_id,),
            ):
                k = ("post", p["id"])
                docs.append((k, f"{p['content']} {p['name'] or ''}"))
                meta[k] = {"kind": "post", "id": p["id"], "text": p["content"], "platform": p["platform"],
                           "round": p["round"], "author": p["name"], "username": p["username"], "likes": p["likes"],
                           "comments": p["comments"], "sentiment": p["sentiment"], "post_kind": p["kind"]}
        idx = cls(docs, meta)
        with cls._lock:
            cls._cache[key] = (sig, idx)
        return idx

    def search(self, query: str, k: int = 10, kinds: Optional[set] = None) -> List[Dict[str, Any]]:
        out = []
        for key, score, _ in self.bm25.search(query, k=k * 4 if kinds else k):
            m = dict(self.meta[key])
            if kinds and m["kind"] not in kinds:
                continue
            m["score"] = round(score, 3)
            out.append(m)
            if len(out) >= k:
                break
        return out


def format_hits(hits: List[Dict[str, Any]], pt: bool = True) -> str:
    lines = []
    for h in hits:
        if h["kind"] == "fact":
            tag = (f"simulação R{h['round']}" if pt else f"simulation R{h['round']}") if h.get("origin") == "simulation" else ("documento" if pt else "document")
            lines.append(f"- [facto/{tag}] {h['text']}")
        elif h["kind"] == "entity":
            lines.append(f"- [entidade] {truncate(h['text'], 300)}")
        else:
            lines.append(
                f"- [{h['platform']} R{h['round']}] @{h.get('username') or '?'} ({h.get('likes', 0)} gostos, "
                f"{h.get('comments', 0)} coment., sentimento {h.get('sentiment', 0):+.2f}): {truncate(h['text'], 260)}"
            )
    return "\n".join(lines)
