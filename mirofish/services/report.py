"""Passo 4 — ReportAgent: relatório de previsão com ciclo ReAct e ferramentas.

Ferramentas (equivalentes às do MiroFish original):
insight_forge, panorama_search, quick_search, interview_agents e
simulation_stats.
"""

from __future__ import annotations

import html
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .. import prompts
from ..core import Core, Job
from ..db import dumps, loads, new_id, now
from ..textutil import BM25, as_list, as_str, clamp, extract_json, truncate
from .graph import SearchIndex, format_hits, graph_stats
from .interact import agent_memory, ask_agent
from .simulation import stats_text


class ReportAgent:
    def __init__(self, core: Core, simulation_id: str, report_id: str):
        self.core = core
        self.sim_id = simulation_id
        self.report_id = report_id
        self.sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
        self.project = core.db.one("SELECT * FROM projects WHERE id=?", (self.sim["project_id"],))
        self.lang = self.project["language"]
        self.pt = self.lang.startswith("pt")
        self.settings = core.settings.all()
        self.llm = core.llm()
        self.log: List[Dict[str, Any]] = []
        self.log_lock = threading.Lock()
        self.t0 = time.time()
        self.batch_id = new_id("ivw")

    # -- registo ---------------------------------------------------------------
    def _log(self, kind: str, **data: Any) -> None:
        with self.log_lock:
            self.log.append({"t": round(time.time() - self.t0, 1), "kind": kind, **data})
            self.core.db.update("reports", self.report_id, {"log_json": dumps(self.log[-400:])})

    # -- contexto --------------------------------------------------------------
    def context(self) -> str:
        gs = graph_stats(self.core, self.project["id"], self.sim_id)
        types = ", ".join(f"{t['type']}={t['n']}" for t in gs["entity_types"][:8])
        cfg = loads(self.sim["config_json"], {}) or {}
        return (
            f"{'Resumo do material' if self.pt else 'Material summary'}: {truncate(self.project.get('summary') or '', 900)}\n"
            f"{'Grafo' if self.pt else 'Graph'}: {gs['entities']} {'entidades' if self.pt else 'entities'} ({types}); "
            f"{gs['relations']} {'factos' if self.pt else 'facts'}\n"
            f"{'Temas quentes' if self.pt else 'Hot topics'}: {', '.join(cfg.get('hot_topics', []))}\n"
            f"{'Direcção narrativa' if self.pt else 'Narrative direction'}: {cfg.get('narrative_direction', '')}\n"
            f"{'Métricas' if self.pt else 'Metrics'}:\n{stats_text(self.core, self.sim_id, self.pt)}"
        )

    # -- ferramentas -----------------------------------------------------------
    def _index(self) -> SearchIndex:
        return SearchIndex.for_project(self.core, self.project["id"], self.sim_id)

    def tool_quick_search(self, query: str = "", limit: Any = 10) -> str:
        hits = self._index().search(query or self.project["requirement"], k=int(clamp(limit, 3, 25, 10)))
        return format_hits(hits, self.pt) or ("(sem resultados)" if self.pt else "(no results)")

    def tool_panorama_search(self, query: str = "", **_: Any) -> str:
        idx = self._index()
        hits = idx.search(query or self.project["requirement"], k=30)
        docs = [h for h in hits if h["kind"] in ("fact", "entity") and h.get("origin") != "simulation"][:8]
        sim = [h for h in hits if h["kind"] == "post" or h.get("origin") == "simulation"]
        sim.sort(key=lambda h: (h.get("round") or 0))
        out = ("## Contexto documental\n" if self.pt else "## Document context\n") + (format_hits(docs, self.pt) or "-")
        out += ("\n\n## Linha temporal da simulação\n" if self.pt else "\n\n## Simulation timeline\n") + (format_hits(sim[:18], self.pt) or "-")
        return out

    def tool_insight_forge(self, query: str = "", **_: Any) -> str:
        query = query or self.project["requirement"]
        try:
            data = self.llm.chat_json(
                prompts.subqueries_messages(query, truncate(self.project["requirement"], 400), self.lang),
                purpose="subqueries", temperature=0.3, hints={"query": query},
            )
            subs = [as_str(q) for q in as_list(data.get("queries") if isinstance(data, dict) else data) if as_str(q)][:5]
        except Exception:  # noqa: BLE001
            subs = []
        subs = subs or [query]
        idx = self._index()
        parts = []
        seen = set()
        for q in subs:
            hits = [h for h in idx.search(q, k=8) if (h["kind"], h["id"]) not in seen][:5]
            seen.update((h["kind"], h["id"]) for h in hits)
            parts.append(f"### {q}\n" + (format_hits(hits, self.pt) or "-"))
        return "\n\n".join(parts)

    def tool_interview_agents(self, topic: str = "", max_agents: Any = 5, **_: Any) -> str:
        topic = topic or self.project["requirement"]
        n = int(clamp(max_agents, 2, 10, 5))
        agents = self.core.db.query("SELECT * FROM agents WHERE simulation_id=?", (self.sim_id,))
        if not agents:
            return "(sem agentes)" if self.pt else "(no agents)"
        # relevância (persona + publicações) com diversidade de posições
        docs = []
        for a in agents:
            posts = " ".join(p["content"] for p in self.core.db.query(
                "SELECT content FROM posts WHERE author_id=? AND content<>'' ORDER BY id DESC LIMIT 6", (a["id"],)))
            docs.append((a["id"], f"{a['name']} {a['bio']} {a['persona']} {posts}"))
        scores = dict(zip([d[0] for d in docs], BM25(docs).scores(topic)))
        by_id = {a["id"]: a for a in agents}
        chosen: List[Dict[str, Any]] = []
        by_stance: Dict[str, List[Dict[str, Any]]] = {}
        for a in sorted(agents, key=lambda a: -(scores.get(a["id"], 0) + 0.2 * loads(a["activity_json"], {}).get("influence_weight", 1))):
            by_stance.setdefault(a["stance"], []).append(a)
        while len(chosen) < n and any(by_stance.values()):
            for s in list(by_stance):
                if by_stance[s] and len(chosen) < n:
                    chosen.append(by_stance[s].pop(0))
        question = (f"Numa entrevista para um relatório de análise: qual é a sua opinião sobre «{topic}»? "
                    "O que espera que aconteça a seguir e porquê?") if self.pt else (
                    f"In an interview for an analysis report: what is your view on “{topic}”? What do you expect to happen next and why?")

        def run(a):
            return a, ask_agent(self.core, self.sim_id, a["id"], question, history=None, purpose="interview")

        with ThreadPoolExecutor(max_workers=int(self.settings.get("concurrency", 4))) as ex:
            results = list(ex.map(run, chosen))
        lines = []
        for a, ans in results:
            self.core.db.insert("interviews", {"simulation_id": self.sim_id, "batch_id": self.batch_id, "source": "report",
                                               "agent_id": a["id"], "question": question, "answer": ans, "created_at": now()})
            lines.append(f"- **{a['name']}** (@{a['username']}, {a['entity_type']}, {a['stance']}): {ans}")
        return (f"{'Pergunta' if self.pt else 'Question'}: {question}\n\n" + "\n".join(lines))

    def tool_simulation_stats(self, **_: Any) -> str:
        return stats_text(self.core, self.sim_id, self.pt)

    TOOLS = ("insight_forge", "panorama_search", "quick_search", "interview_agents", "simulation_stats")

    def run_tool(self, name: str, args: Dict[str, Any]) -> str:
        name = as_str(name).lower().strip()
        if name not in self.TOOLS:
            return (f"Ferramenta desconhecida: {name}. Disponíveis: {', '.join(self.TOOLS)}" if self.pt
                    else f"Unknown tool: {name}. Available: {', '.join(self.TOOLS)}")
        args = args if isinstance(args, dict) else {}
        if name in ("insight_forge", "panorama_search", "quick_search"):
            args.setdefault("query", args.pop("q", None) or args.pop("question", None) or "")
        if name == "interview_agents":
            args.setdefault("topic", args.pop("interview_topic", None) or args.pop("query", None) or "")
        fn = getattr(self, f"tool_{name}")
        try:
            return fn(**{k: v for k, v in args.items() if k in fn.__code__.co_varnames})
        except Exception as exc:  # noqa: BLE001
            return f"Erro na ferramenta {name}: {exc}"

    # -- geração -----------------------------------------------------------------
    def plan(self, context: str) -> Dict[str, Any]:
        n_max = int(self.settings.get("report_max_sections", 5))
        data = self.llm.chat_json(
            prompts.outline_messages(self.project["requirement"], context, n_max, self.lang),
            purpose="report_outline", temperature=0.4,
            hints={"requirement": self.project["requirement"], "n_max": n_max},
        )
        data = data if isinstance(data, dict) else {}
        sections = [
            {"title": as_str(s.get("title")), "goal": as_str(s.get("goal"))}
            for s in (data.get("sections") or []) if isinstance(s, dict) and as_str(s.get("title"))
        ][:n_max]
        if len(sections) < 2:
            sections = [{"title": "Previsão" if self.pt else "Prediction", "goal": self.project["requirement"]},
                        {"title": "Riscos e recomendações" if self.pt else "Risks and recommendations", "goal": ""}]
        return {"title": as_str(data.get("title")) or ("Relatório de previsão" if self.pt else "Prediction report"),
                "summary": as_str(data.get("summary")), "sections": sections}

    def write_section(self, outline: Dict[str, Any], idx: int, context: str, previous: str) -> str:
        section = outline["sections"][idx]
        max_tools = int(self.settings.get("report_max_tool_calls", 4))
        messages = prompts.section_messages(self.project["requirement"], outline, section, context, previous, max_tools, self.lang)
        tools_done: List[str] = []
        observations: List[str] = []
        for step in range(max_tools + 2):
            force_final = len(tools_done) >= max_tools
            if force_final:
                messages.append({"role": "user", "content": (
                    "Limite de ferramentas atingido. Escreve agora a secção final em JSON {\"final\": \"...\"}." if self.pt
                    else "Tool limit reached. Write the final section now as JSON {\"final\": \"...\"}.")})
            data = self.llm.chat_json(
                messages, purpose="report_step", temperature=float(self.settings.get("temperature", 0.7)) * 0.7,
                hints={"section_index": idx, "section_title": section["title"], "goal": section.get("goal"),
                       "tool_calls_done": tools_done, "observations": observations, "max_tools": max_tools},
            )
            data = data if isinstance(data, dict) else {}
            thought = as_str(data.get("thought"))
            final = data.get("final") or data.get("content") or data.get("answer")
            tool = as_str(data.get("tool") or data.get("action"))
            if final and (tools_done or force_final or not tool):
                if not tools_done and not force_final and step == 0:
                    # obriga a pelo menos uma consulta de evidência
                    messages.append({"role": "assistant", "content": dumps(data)[:3000]})
                    messages.append({"role": "user", "content": (
                        "Antes de escrever, chama pelo menos uma ferramenta para recolher evidência." if self.pt
                        else "Before writing, call at least one tool to gather evidence.")})
                    continue
                self._log("section_done", section=section["title"], index=idx, thought=thought)
                return clean_section(as_str(final), section["title"])
            if not tool or tool.lower() == "final":
                messages.append({"role": "assistant", "content": dumps(data)[:3000]})
                messages.append({"role": "user", "content": "Responde com uma chamada de ferramenta ou com {\"final\": ...}." if self.pt
                                 else "Reply with a tool call or {\"final\": ...}."})
                continue
            args = data.get("args") or data.get("parameters") or data.get("input") or {}
            self._log("tool_call", section=section["title"], index=idx, tool=tool, args=args, thought=thought)
            result = self.run_tool(tool, args)
            tools_done.append(tool)
            observations.append(result)
            self._log("tool_result", section=section["title"], index=idx, tool=tool, result=truncate(result, 1500))
            messages.append({"role": "assistant", "content": dumps({"thought": thought, "tool": tool, "args": args})})
            messages.append({"role": "user", "content": f"{'Resultado de' if self.pt else 'Result of'} {tool}:\n{truncate(result, 7000)}\n\n"
                             + ("Continua: outra ferramenta ou a secção final (JSON)." if self.pt else "Continue: another tool or the final section (JSON).")})
        return clean_section("\n\n".join(truncate(o, 1500) for o in observations[-2:]), section["title"])

    def generate(self, job: Job) -> Dict[str, Any]:
        job.progress(2, "A reunir contexto da simulação…")
        context = self.context()
        self._log("start", requirement=self.project["requirement"])
        job.progress(6, "A planear o índice do relatório…")
        outline = self.plan(context)
        self.core.db.update("reports", self.report_id, {"title": outline["title"], "outline_json": dumps(outline)})
        self._log("outline", outline=outline)
        sections_md: List[str] = []
        n = len(outline["sections"])
        for i, sec in enumerate(outline["sections"]):
            job.progress(10 + 85 * i / n, f"Secção {i + 1}/{n}: {sec['title']}")
            self._log("section_start", section=sec["title"], index=i)
            previous = "\n".join(f"- {outline['sections'][j]['title']}: {truncate(sections_md[j], 300)}" for j in range(len(sections_md)))
            body = self.write_section(outline, i, context, previous)
            sections_md.append(body)
            partial = assemble(outline, sections_md, None, self.pt)
            self.core.db.update("reports", self.report_id, {"markdown": partial})
        appendix = self.appendix()
        md = assemble(outline, sections_md, appendix, self.pt)
        self.core.db.update("reports", self.report_id, {"markdown": md, "status": "done", "finished_at": now()})
        self._log("done", seconds=round(time.time() - self.t0, 1))
        job.progress(100, "Relatório concluído")
        return {"report_id": self.report_id, "sections": n}

    def appendix(self) -> str:
        cfg = loads(self.sim["config_json"], {}) or {}
        llm = "motor de demonstração (sem LLM)" if self.llm.is_demo else self.llm.label
        if self.pt:
            return (
                "## Anexo metodológico\n\n"
                f"- **Motor**: MiroFish Standalone — grafo de conhecimento local + simulação social dual-plataforma (Twitter/Reddit).\n"
                f"- **Modelo**: {llm}\n"
                f"- **Tempo simulado**: {cfg.get('total_rounds')} rondas × {cfg.get('minutes_per_round')} min "
                f"(início {cfg.get('start_iso', '-')})\n"
                f"- **Plataformas**: {', '.join(cfg.get('enabled_platforms', []))}\n"
                f"- **Raciocínio do director da simulação**: {cfg.get('reasoning') or '-'}\n\n"
                "### Métricas da simulação\n\n" + stats_text(self.core, self.sim_id, True) + "\n\n"
                "> As previsões resultam de uma simulação de agentes conduzidos por um modelo de linguagem a partir do material fornecido. "
                "São cenários plausíveis, não certezas; devem ser confrontadas com dados reais e com o juízo de especialistas."
            )
        return (
            "## Methodological appendix\n\n"
            f"- **Engine**: MiroFish Standalone — local knowledge graph + dual-platform social simulation.\n"
            f"- **Model**: {llm}\n- **Simulated time**: {cfg.get('total_rounds')} rounds × {cfg.get('minutes_per_round')} min\n"
            f"- **Platforms**: {', '.join(cfg.get('enabled_platforms', []))}\n\n"
            "### Simulation metrics\n\n" + stats_text(self.core, self.sim_id, False) + "\n\n"
            "> Predictions are plausible scenarios produced by LLM-driven agents from the provided material, not certainties."
        )


def clean_section(text: str, title: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", text).strip()
    lines = text.splitlines()
    if lines and lines[0].lstrip("# ").strip().lower() == title.strip().lower():
        lines = lines[1:]
    text = "\n".join(lines).strip()
    text = re.sub(r"^#\s+", "### ", text, flags=re.M)
    text = re.sub(r"^##\s+", "### ", text, flags=re.M)
    return text


def assemble(outline: Dict[str, Any], sections: List[str], appendix: Optional[str], pt: bool) -> str:
    parts = [f"# {outline['title']}"]
    if outline.get("summary"):
        parts.append("> " + outline["summary"].replace("\n", "\n> "))
    toc = "\n".join(f"{i + 1}. {s['title']}" for i, s in enumerate(outline["sections"]))
    parts.append(("**Índice**\n\n" if pt else "**Contents**\n\n") + toc)
    for i, body in enumerate(sections):
        parts.append(f"## {i + 1}. {outline['sections'][i]['title']}\n\n{body}")
    if appendix:
        parts.append(appendix)
    return "\n\n".join(parts) + "\n"


def start_report(core: Core, simulation_id: str) -> Dict[str, str]:
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
    if not sim:
        raise ValueError("Simulação inexistente")
    if sim["current_round"] == 0:
        raise ValueError("Execute a simulação (passo 3) antes de gerar o relatório.")
    rid = new_id("rep")
    core.db.insert("reports", {"id": rid, "simulation_id": simulation_id, "status": "running", "log_json": "[]", "created_at": now()})

    def run(job: Job):
        agent = ReportAgent(core, simulation_id, rid)
        try:
            return agent.generate(job)
        except Exception as exc:
            core.db.update("reports", rid, {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:1000]})
            raise

    job_id = core.jobs.start("report", simulation_id, run)
    return {"report_id": rid, "job_id": job_id}


def get_report(core: Core, report_id: Optional[str] = None, simulation_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if report_id:
        r = core.db.one("SELECT * FROM reports WHERE id=?", (report_id,))
    else:
        r = core.db.one("SELECT * FROM reports WHERE simulation_id=? ORDER BY created_at DESC LIMIT 1", (simulation_id,))
    if not r:
        return None
    r["outline"] = loads(r.pop("outline_json"), None)
    r["log"] = loads(r.pop("log_json"), [])
    return r


# ---------------------------------------------------------------------------
# Exportação HTML (auto-contida, pronta a imprimir em PDF)
# ---------------------------------------------------------------------------


def _inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![*\w])\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', s)
    return s


def markdown_to_html(md: str) -> str:
    out: List[str] = []
    lines = md.splitlines()
    i = 0
    list_stack: List[str] = []

    def close_lists(level: int = 0):
        while len(list_stack) > level:
            out.append(f"</{list_stack.pop()}>")

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            close_lists()
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            close_lists()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{_inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if line.startswith(">"):
            close_lists()
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                buf.append(lines[i][1:].strip())
                i += 1
            out.append(f"<blockquote>{_inline(' '.join(buf))}</blockquote>")
            continue
        if "|" in line and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            close_lists()
            head = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and "|" in lines[i]:
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><thead><tr>" + "".join(f"<th>{_inline(h)}</th>" for h in head) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")
            continue
        m = re.match(r"^(\s*)([-*•]|\d+\.)\s+(.*)", line)
        if m:
            indent = len(m.group(1)) // 2
            tag = "ol" if m.group(2)[0].isdigit() else "ul"
            while len(list_stack) < indent + 1:
                out.append(f"<{tag}>")
                list_stack.append(tag)
            close_lists(indent + 1)
            out.append(f"<li>{_inline(m.group(3))}</li>")
            i += 1
            continue
        if re.match(r"^-{3,}$", line.strip()):
            close_lists()
            out.append("<hr>")
            i += 1
            continue
        close_lists()
        buf = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,6}\s|>|\s*([-*•]|\d+\.)\s|\|)", lines[i]):
            buf.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline(' '.join(buf))}</p>")
    close_lists()
    return "\n".join(out)


def report_html(report: Dict[str, Any]) -> str:
    body = markdown_to_html(report.get("markdown") or "")
    title = html.escape(report.get("title") or "Relatório")
    return f"""<!DOCTYPE html>
<html lang="pt"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font-family:Georgia,'Times New Roman',serif;max-width:820px;margin:40px auto;padding:0 24px;color:#1b2430;line-height:1.6;font-size:16px}}
h1{{font-family:Arial,Helvetica,sans-serif;color:#0D2B45;font-size:28px;border-bottom:3px solid #D08C00;padding-bottom:8px}}
h2{{font-family:Arial,Helvetica,sans-serif;color:#1F5E9E;font-size:21px;margin-top:36px}}
h3{{font-family:Arial,Helvetica,sans-serif;color:#0D2B45;font-size:17px}}
blockquote{{border-left:4px solid #00A9E0;background:#f3f8fb;margin:16px 0;padding:10px 16px;color:#33475b}}
table{{border-collapse:collapse;width:100%;margin:12px 0;font-size:14px}}
th,td{{border:1px solid #cfd8e3;padding:6px 8px;text-align:left}} th{{background:#0D2B45;color:#fff}}
code{{background:#eef2f6;padding:1px 4px;border-radius:3px}}
.footer{{margin-top:48px;font-size:12px;color:#6b7c8f;border-top:1px solid #dde4ec;padding-top:8px}}
@media print{{body{{margin:0}} a{{color:inherit}}}}
</style></head><body>
{body}
<div class="footer">Gerado pelo MiroFish Standalone · {time.strftime('%Y-%m-%d %H:%M')}</div>
</body></html>"""
