"""Servidor falso compatível com a API OpenAI, para testar o caminho "LLM real".

Só vê o texto dos prompts (como um LLM verdadeiro): responde com JSON válido
deduzido dos prompts, às vezes embrulhado em <think> ou blocos de código,
rejeita response_format (como alguns fornecedores) e falha uma vez com 500.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class State:
    def __init__(self):
        self.calls = 0
        self.auth_headers = set()
        self.rejected_json_mode = 0
        self.failed_once = False
        self.lock = threading.Lock()


def _names(text):
    out = []
    for m in re.finditer(r"\b([A-ZÀ-Ý][\wÀ-ÿ]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ý][\wÀ-ÿ]+)+)", text):
        n = m.group(1)
        if n not in out and len(out) < 12:
            out.append(n)
    return out


def respond(messages):
    system = messages[0]["content"] if messages else ""
    user = messages[-1]["content"] if messages else ""
    allu = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "ontology designer" in system:
        return {"entity_types": [{"name": "Company", "description": "Empresa"}, {"name": "regulator agency", "description": "Regulador"},
                                 {"name": "MediaOutlet", "description": "Media"}, {"name": "Person"}, {"name": "Organization"}],
                "edge_types": [{"name": "regulates", "description": "regula"}, {"name": "criticises"}, {"name": "WORKS_FOR"}],
                "analysis_summary": "Resumo de teste."}
    if "extract a knowledge graph" in system:
        text = user.split("TEXT:", 1)[-1]
        names = _names(text)
        ents = [{"name": n, "type": "Person" if len(n.split()) == 2 else "Company", "summary": f"{n} aparece no texto."} for n in names]
        rels = [{"source": a, "target": b, "type": "criticises", "fact": f"{a} critica {b}."} for a, b in zip(names, names[1:])]
        rels.append({"source": "Inexistente", "target": names[0] if names else "X", "type": "X", "fact": "inválido"})
        return {"entities": ents, "relations": rels}
    if "realistic social-media personas" in system:
        names = re.findall(r"- name: (.+)", user)
        return {"profiles": [{"entity_name": n, "username": n.lower().replace(" ", "_"), "display_name": n, "bio": "Bio.",
                              "persona": f"{n} tem opiniões fortes.", "age": "41", "stance": ["support", "opposing", "neutral"][i % 3],
                              "sentiment_bias": "-0.3", "activity_level": 0.8, "active_hours": "8, 12, 20, 25", "influence_weight": 9}
                             for i, n in enumerate(names)]}
    if "ordinary members of the public" in system:
        n = int(re.search(r"Create exactly (\d+)", user).group(1))
        return {"profiles": [{"display_name": f"Cidadão Teste {i}", "username": f"cid{i}", "persona": "Pessoa comum.",
                              "stance": "neutral"} for i in range(n)]}
    if "director of a social-media swarm simulation" in system:
        names = re.findall(r"^- (.+?) \(@", user, re.M)
        return {"total_hours": 48, "minutes_per_round": 30, "hot_topics": ["preço"], "narrative_direction": "teste",
                "initial_posts": [{"author": names[0], "platform": "both", "content": "Abertura do debate."}] if names else [],
                "scheduled_events": [{"at_hour": 5, "content": "Novo dado relevante."}], "reasoning": "teste"}
    if "You simulate the behaviour" in system:
        decisions = []
        for block in re.split(r"(?=^### Agent )", user, flags=re.M):
            m = re.match(r"### Agent (\d+)", block)
            if not m:
                continue
            ids = re.findall(r"\[#(\d+)\]", block)
            acts = [{"type": "post", "content": f"Opinião do agente {m.group(1)}.", "sentiment": -0.2}]
            if ids:
                acts.append({"type": "reply", "post_id": f"#{ids[0]}", "content": "Discordo.", "sentiment": -0.5})
                acts.append({"type": "upvote", "post_id": int(ids[-1])})
                acts.append({"type": "LIKE_POST", "post_id": 999999})  # inválido: deve ser ignorado
            decisions.append({"agent_id": m.group(1), "actions": acts, "stance": "opposing"})
        return {"decisions": decisions}
    if "senior foresight analyst" in system:
        return {"title": "Relatório de teste", "summary": "Resumo.", "sections": [{"title": "Tendência", "goal": "x"}, {"title": "Riscos", "goal": "y"}]}
    if "writing ONE section" in system:
        if "Result of" in allu or "Resultado de" in allu:
            return {"thought": "ok", "final": "### Análise\n\n- Ponto com evidência.\n\nTexto final."}
        return {"thought": "preciso de dados", "tool": "simulation_stats", "args": {}}
    if "sub-questions" in system:
        return {"queries": ["a", "b"]}
    if system.startswith("You ARE"):
        return "Na minha opinião, o aumento é injusto."
    if "You are ReportAgent, the analyst" in system:
        return "O cenário mais provável é a contestação."
    return {"ok": True, "msg": "pronto"}


def make_server(state: State, reject_json_mode=True, fail_first=True, wrap=True):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length))
            with state.lock:
                state.calls += 1
                state.auth_headers.add(self.headers.get("Authorization"))
                fail = fail_first and not state.failed_once and state.calls >= 3
                if fail:
                    state.failed_once = True
            if self.path != "/v1/chat/completions":
                return self._send(404, {"error": "no"})
            if fail:
                return self._send(500, {"error": {"message": "falha temporária"}})
            if reject_json_mode and "response_format" in req:
                with state.lock:
                    state.rejected_json_mode += 1
                return self._send(400, {"error": {"message": "response_format not supported"}})
            out = respond(req["messages"])
            content = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            if wrap and not isinstance(out, str):
                content = f"<think>a pensar…</think>\nAqui está:\n```json\n{content}\n```"
            self._send(200, {"choices": [{"message": {"role": "assistant", "content": content}}],
                             "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
