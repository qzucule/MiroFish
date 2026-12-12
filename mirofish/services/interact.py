"""Passo 5 — Interacção profunda: conversar com qualquer agente ou com o ReportAgent,
e entrevistas em lote ao mundo simulado."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .. import prompts
from ..core import Core, Job
from ..db import loads, new_id, now
from ..textutil import truncate
from .graph import SearchIndex, format_hits


def agent_memory(core: Core, agent_id: int, limit: int = 10) -> List[str]:
    rows = core.db.query(
        "SELECT p.platform, p.round, p.kind, p.content, p.likes, p.comments, r.content AS ref, ra.name AS ref_author "
        "FROM posts p LEFT JOIN posts r ON r.id = COALESCE(p.parent_id, p.quote_of, p.repost_of) "
        "LEFT JOIN agents ra ON ra.id = r.author_id WHERE p.author_id=? ORDER BY p.id DESC LIMIT ?",
        (agent_id, limit),
    )
    out = []
    for p in rows:
        line = f"[{p['platform']} R{p['round'] + 1}] {p['kind']}"
        if p["ref"]:
            line += f" → {p['ref_author'] or '?'}: «{truncate(p['ref'], 90)}»"
        if p["content"]:
            line += f": «{truncate(p['content'], 220)}» ({p['likes']} gostos, {p['comments']} coment.)"
        out.append(line)
    return out


def _agent(core: Core, agent_id: int) -> Dict[str, Any]:
    a = core.db.one("SELECT * FROM agents WHERE id=?", (agent_id,))
    if not a:
        raise ValueError("Agente inexistente")
    a["profile"] = loads(a.pop("profile_json"), {})
    a["activity"] = loads(a.pop("activity_json"), {})
    return a


def ask_agent(core: Core, simulation_id: str, agent_id: int, question: str, history: Optional[List[Dict[str, str]]] = None,
              purpose: str = "chat_agent") -> str:
    sim = core.db.one("SELECT project_id FROM simulations WHERE id=?", (simulation_id,))
    project = core.db.one("SELECT requirement, language FROM projects WHERE id=?", (sim["project_id"],))
    a = _agent(core, agent_id)
    mem = agent_memory(core, agent_id, 10)
    idx = SearchIndex.for_project(core, sim["project_id"], simulation_id)
    hits = idx.search(f"{a['name']} {question}", k=6, kinds={"fact", "entity"})
    facts = format_hits(hits, project["language"].startswith("pt"))
    system = prompts.agent_system(a, "\n".join(f"- {m}" for m in mem), facts, truncate(project["requirement"], 800), project["language"])
    messages = [{"role": "system", "content": system}]
    for h in (history or [])[-10:]:
        messages.append({"role": "assistant" if h["role"] == "assistant" else "user", "content": h["content"]})
    messages.append({"role": "user", "content": question})
    llm = core.llm()
    return llm.chat(
        messages, purpose=purpose, temperature=0.8, max_tokens=600,
        hints={"agent": {"id": a["id"], "name": a["name"], "stance": a["stance"], "profession": a["profile"].get("profession")},
               "question": question,
               "memory_posts": [r["content"] for r in core.db.query(
                   "SELECT content FROM posts WHERE author_id=? AND content<>'' AND kind IN ('post','comment','quote') ORDER BY id DESC LIMIT 6",
                   (agent_id,))]},
    ).strip()


def chat(core: Core, simulation_id: str, target: str, message: str, agent_id: Optional[int] = None) -> Dict[str, Any]:
    message = (message or "").strip()
    if not message:
        raise ValueError("Mensagem vazia")
    if target == "agent":
        if agent_id is None:
            raise ValueError("Escolha um agente")
        history = core.db.query(
            "SELECT role, content FROM chats WHERE simulation_id=? AND target='agent' AND agent_id=? ORDER BY id",
            (simulation_id, agent_id),
        )
        answer = ask_agent(core, simulation_id, int(agent_id), message, history)
    else:
        history = core.db.query(
            "SELECT role, content FROM chats WHERE simulation_id=? AND target='report' ORDER BY id", (simulation_id,)
        )
        answer = ask_report(core, simulation_id, message, history)
        agent_id = None
    core.db.insert("chats", {"simulation_id": simulation_id, "target": target, "agent_id": agent_id, "role": "user",
                             "content": message, "created_at": now()})
    core.db.insert("chats", {"simulation_id": simulation_id, "target": target, "agent_id": agent_id, "role": "assistant",
                             "content": answer, "created_at": now()})
    return {"answer": answer}


def ask_report(core: Core, simulation_id: str, question: str, history: List[Dict[str, str]]) -> str:
    sim = core.db.one("SELECT project_id FROM simulations WHERE id=?", (simulation_id,))
    project = core.db.one("SELECT requirement, language FROM projects WHERE id=?", (sim["project_id"],))
    rep = core.db.one("SELECT markdown FROM reports WHERE simulation_id=? AND markdown IS NOT NULL ORDER BY created_at DESC LIMIT 1",
                      (simulation_id,))
    report_md = truncate(rep["markdown"], 14000) if rep else "(relatório ainda não gerado)"
    idx = SearchIndex.for_project(core, sim["project_id"], simulation_id)
    evidence = format_hits(idx.search(question, k=10), project["language"].startswith("pt"))
    system = prompts.report_chat_system(report_md, evidence, truncate(project["requirement"], 800), project["language"])
    messages = [{"role": "system", "content": system}]
    for h in history[-10:]:
        messages.append({"role": "assistant" if h["role"] == "assistant" else "user", "content": h["content"]})
    messages.append({"role": "user", "content": question})
    return core.llm().chat(messages, purpose="chat_report", temperature=0.4, max_tokens=1200,
                           hints={"question": question, "report_md": report_md, "evidence": evidence}).strip()


def chat_history(core: Core, simulation_id: str, target: str, agent_id: Optional[int] = None) -> List[Dict[str, Any]]:
    if target == "agent":
        return core.db.query("SELECT role, content, created_at FROM chats WHERE simulation_id=? AND target='agent' AND agent_id=? ORDER BY id",
                             (simulation_id, agent_id))
    return core.db.query("SELECT role, content, created_at FROM chats WHERE simulation_id=? AND target='report' ORDER BY id",
                         (simulation_id,))


def interview_batch(job: Job, core: Core, simulation_id: str, question: str, agent_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    if agent_ids:
        ids = [int(x) for x in agent_ids]
    else:
        ids = [a["id"] for a in core.db.query("SELECT id FROM agents WHERE simulation_id=?", (simulation_id,))]
    batch = new_id("ivw")
    total = len(ids)
    done = 0
    results = []

    def run(aid: int):
        try:
            return aid, ask_agent(core, simulation_id, aid, question, None, purpose="interview")
        except Exception as exc:  # noqa: BLE001
            return aid, f"(erro: {exc})"

    with ThreadPoolExecutor(max_workers=int(core.settings.get("concurrency", 4))) as ex:
        for aid, ans in ex.map(run, ids):
            core.db.insert("interviews", {"simulation_id": simulation_id, "batch_id": batch, "source": "user",
                                          "agent_id": aid, "question": question, "answer": ans, "created_at": now()})
            results.append(aid)
            done += 1
            job.progress(100 * done / max(1, total), f"Entrevistas: {done}/{total}")
    return {"batch_id": batch, "answers": len(results)}


def interviews(core: Core, simulation_id: str, batch_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if batch_id:
        where, params = "i.simulation_id=? AND i.batch_id=?", (simulation_id, batch_id)
    else:
        where, params = "i.simulation_id=?", (simulation_id,)
    return core.db.query(
        "SELECT i.id, i.batch_id, i.source, i.question, i.answer, i.created_at, a.id AS agent_id, a.name, a.username, a.stance, a.entity_type "
        f"FROM interviews i JOIN agents a ON a.id=i.agent_id WHERE {where} ORDER BY i.id DESC LIMIT 300",
        params,
    )
