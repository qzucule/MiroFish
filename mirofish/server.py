"""API HTTP (Flask) e servidor da interface web."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any, Dict

from flask import Flask, Response, abort, jsonify, request, send_from_directory

from . import APP_NAME, __version__
from .config import CONTENT_LANGUAGES, PROVIDER_PRESETS, SECRET_KEYS, static_dir
from .core import Core
from .db import loads
from .llm import LLMClient
from .parsing import SUPPORTED_EXTENSIONS
from .services import environment, graph, interact, projects, report, simulation, sources
from .web import WebError


def create_app(core: Core) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024
    app.json.ensure_ascii = False  # type: ignore[attr-defined]
    app.json.sort_keys = False  # type: ignore[attr-defined]
    simulation.mark_interrupted(core)
    STATIC = static_dir()

    def ok(data: Any = None, status: int = 200):
        return jsonify({"ok": True, "data": data}), status

    @app.errorhandler(ValueError)
    def _value_error(exc):
        return jsonify({"ok": False, "error": str(exc)}), 400

    @app.errorhandler(404)
    def _nf(exc):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Não encontrado"}), 404
        return send_from_directory(STATIC, "index.html")

    @app.errorhandler(413)
    def _too_big(exc):
        return jsonify({"ok": False, "error": "Ficheiro demasiado grande (máx. 100 MB)"}), 413

    @app.errorhandler(Exception)
    def _err(exc):
        if hasattr(exc, "code") and hasattr(exc, "description"):
            return jsonify({"ok": False, "error": exc.description}), exc.code
        app.logger.exception(exc)
        return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), 500

    def body() -> Dict[str, Any]:
        return request.get_json(silent=True) or {}

    # ------------------------------------------------------------------ estático
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:path>")
    def static_files(path):
        resp = send_from_directory(STATIC, path)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    # ------------------------------------------------------------------ sistema
    @app.get("/api/health")
    def health():
        return ok({"app": APP_NAME, "version": __version__, "home": str(core.home)})

    @app.get("/api/meta")
    def meta():
        s = core.settings.public()
        return ok({
            "app": APP_NAME, "version": __version__, "home": str(core.home),
            "providers": PROVIDER_PRESETS, "content_languages": CONTENT_LANGUAGES,
            "extensions": sorted(SUPPORTED_EXTENSIONS), "settings": s, "usage": core.usage_summary(),
        })

    @app.get("/api/settings")
    def get_settings():
        return ok(core.settings.public())

    @app.put("/api/settings")
    def put_settings():
        core.settings.update(body())
        return ok(core.settings.public())

    @app.post("/api/settings/test")
    def test_settings():
        values = core.settings.all()
        incoming = body()
        for k, v in incoming.items():
            if k in SECRET_KEYS and isinstance(v, str) and v.startswith("••"):
                continue
            values[k] = v
        values["max_retries"] = 0
        values["timeout"] = min(int(values.get("timeout", 60)), 60)
        try:
            res = LLMClient(values).test()
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "error": str(exc)}), 200
        return ok(res)

    @app.get("/api/jobs/<job_id>")
    def job(job_id):
        j = core.jobs.get(job_id)
        if not j:
            abort(404)
        return ok(j)

    @app.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id):
        return ok({"cancelled": core.jobs.cancel(job_id)})

    # ------------------------------------------------------------------ projectos
    @app.get("/api/projects")
    def list_projects():
        return ok(projects.list_projects(core))

    @app.post("/api/projects")
    def create_project():
        form = request.form if request.form else body()
        files = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
        pid = projects.create_project(
            core, form.get("name", ""), form.get("requirement", ""), files, form.get("text", ""), form.get("language") or None
        )
        return ok(projects.get_project(core, pid), 201)

    @app.get("/api/projects/<pid>")
    def get_project(pid):
        p = projects.get_project(core, pid)
        if not p:
            abort(404)
        p["graph_job"] = core.jobs.latest("graph", pid)
        p["collect_job"] = core.jobs.latest("collect", pid)
        return ok(p)

    @app.patch("/api/projects/<pid>")
    def patch_project(pid):
        projects.update_project(core, pid, body())
        return ok(projects.get_project(core, pid))

    @app.delete("/api/projects/<pid>")
    def delete_project(pid):
        projects.delete_project(core, pid)
        return ok({"deleted": pid})

    @app.post("/api/projects/<pid>/files")
    def add_files(pid):
        files = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
        added = projects.add_documents(core, pid, files, request.form.get("text", ""))
        return ok(added)

    @app.delete("/api/projects/<pid>/documents/<did>")
    def delete_document(pid, did):
        projects.delete_document(core, pid, did)
        return ok({"deleted": did})

    @app.get("/api/projects/<pid>/documents/<did>")
    def get_document(pid, did):
        d = core.db.one("SELECT * FROM documents WHERE id=? AND project_id=?", (did, pid))
        if not d:
            abort(404)
        return ok(d)

    # ------------------------------------------------------------------ fontes web
    @app.get("/api/sources/meta")
    def sources_meta():
        s = core.settings.all()
        return ok({
            "presets": sources.NEWS_PRESETS,
            "editions": {k: v[3] for k, v in sources.GOOGLE_NEWS_EDITIONS.items()},
            "kinds": sources.KIND_LABELS,
            "keys": {"youtube": bool(s.get("youtube_api_key")), "facebook": bool(s.get("facebook_token")),
                     "x": bool(s.get("x_bearer_token"))},
        })

    @app.post("/api/sources/preview")
    def sources_preview():
        try:
            return ok(sources.preview(core, body()))
        except (sources.SourceError, WebError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.post("/api/projects/<pid>/sources/collect")
    def sources_collect(pid):
        if not core.db.one("SELECT id FROM projects WHERE id=?", (pid,)):
            abort(404)
        spec = body()
        if spec.get("kind") not in sources.COLLECTORS:
            raise ValueError("Tipo de fonte desconhecido.")
        job_id = core.jobs.start("collect", pid, sources.run_collection, core, pid, spec)
        return ok({"job_id": job_id})

    # ------------------------------------------------------------------ grafo
    @app.post("/api/projects/<pid>/graph/build")
    def build_graph(pid):
        rebuild = bool(body().get("rebuild"))
        job_id = core.jobs.start("graph", pid, graph.build_graph, core, pid, rebuild)
        return ok({"job_id": job_id})

    @app.get("/api/projects/<pid>/graph")
    def get_graph(pid):
        sim_id = request.args.get("simulation_id") or None
        data = graph.graph_data(core, pid, sim_id)
        data["stats"] = graph.graph_stats(core, pid, sim_id)
        p = core.db.one("SELECT ontology_json, summary FROM projects WHERE id=?", (pid,))
        data["ontology"] = loads(p["ontology_json"], None) if p else None
        data["summary"] = p["summary"] if p else ""
        return ok(data)

    @app.get("/api/projects/<pid>/graph/search")
    def search_graph(pid):
        q = request.args.get("q", "")
        sim_id = request.args.get("simulation_id") or None
        idx = graph.SearchIndex.for_project(core, pid, sim_id)
        return ok(idx.search(q, k=int(request.args.get("k", 20))))

    @app.get("/api/entities/<int:eid>")
    def entity(eid):
        e = graph.entity_detail(core, eid)
        if not e:
            abort(404)
        return ok(e)

    # ------------------------------------------------------------------ simulações
    @app.post("/api/projects/<pid>/simulations")
    def create_sim(pid):
        if not core.db.one("SELECT id FROM projects WHERE id=?", (pid,)):
            abort(404)
        sid = environment.create_simulation(core, pid, body())
        job_id = core.jobs.start("prepare", sid, environment.prepare_simulation, core, sid)
        return ok({"simulation_id": sid, "job_id": job_id}, 201)

    @app.get("/api/simulations/<sid>")
    def get_sim(sid):
        s = core.db.one("SELECT * FROM simulations WHERE id=?", (sid,))
        if not s:
            abort(404)
        s["params"] = loads(s.pop("params_json"), {})
        s["config"] = loads(s.pop("config_json"), None)
        s["prepare_job"] = core.jobs.latest("prepare", sid)
        s["sim_job"] = core.jobs.latest("simulation", sid)
        s["report_job"] = core.jobs.latest("report", sid)
        s["running"] = sid in simulation.RUNNING
        s["counts"] = {
            "agents": core.db.scalar("SELECT COUNT(*) FROM agents WHERE simulation_id=?", (sid,), 0),
            "posts": core.db.scalar("SELECT COUNT(*) FROM posts WHERE simulation_id=? AND kind IN ('post','quote')", (sid,), 0),
            "comments": core.db.scalar("SELECT COUNT(*) FROM posts WHERE simulation_id=? AND kind='comment'", (sid,), 0),
            "actions": core.db.scalar("SELECT COUNT(*) FROM actions WHERE simulation_id=?", (sid,), 0),
        }
        return ok(s)

    @app.delete("/api/simulations/<sid>")
    def delete_sim(sid):
        if sid in simulation.RUNNING:
            raise ValueError("Pare a simulação antes de a apagar.")
        with core.db.transaction() as conn:
            for table in ("reactions", "follows", "stance_log", "rounds"):
                conn.execute(f"DELETE FROM {table} WHERE simulation_id=?", (sid,))
            conn.execute("DELETE FROM relations WHERE simulation_id=?", (sid,))
            conn.execute("DELETE FROM entities WHERE simulation_id=?", (sid,))
            conn.execute("DELETE FROM simulations WHERE id=?", (sid,))
        return ok({"deleted": sid})

    @app.post("/api/simulations/<sid>/prepare")
    def reprepare(sid):
        if sid in simulation.RUNNING:
            raise ValueError("Pare a simulação antes de a preparar de novo.")
        params = body()
        if params:
            s = core.db.one("SELECT params_json FROM simulations WHERE id=?", (sid,))
            merged = {**loads(s["params_json"], {}), **params}
            core.db.update("simulations", sid, {"params_json": json.dumps(merged, ensure_ascii=False)})
        job_id = core.jobs.start("prepare", sid, environment.prepare_simulation, core, sid)
        return ok({"job_id": job_id})

    @app.get("/api/simulations/<sid>/agents")
    def agents(sid):
        rows = core.db.query("SELECT * FROM agents WHERE simulation_id=? ORDER BY kind, id", (sid,))
        for a in rows:
            a["profile"] = loads(a.pop("profile_json"), {})
            a["activity"] = loads(a.pop("activity_json"), {})
        return ok(rows)

    @app.get("/api/agents/<int:aid>")
    def agent(aid):
        a = core.db.one("SELECT * FROM agents WHERE id=?", (aid,))
        if not a:
            abort(404)
        a["profile"] = loads(a.pop("profile_json"), {})
        a["activity"] = loads(a.pop("activity_json"), {})
        a["memory"] = interact.agent_memory(core, aid, 20)
        a["stance_history"] = core.db.query(
            "SELECT round, platform, stance FROM stance_log WHERE agent_id=? ORDER BY round", (aid,)
        )
        return ok(a)

    @app.put("/api/simulations/<sid>/config")
    def put_config(sid):
        return ok(environment.update_config(core, sid, body()))

    @app.post("/api/simulations/<sid>/start")
    def start(sid):
        return ok({"job_id": simulation.start_simulation(core, sid)})

    @app.post("/api/simulations/<sid>/pause")
    def pause(sid):
        simulation.pause_simulation(core, sid)
        return ok({"paused": True})

    @app.post("/api/simulations/<sid>/stop")
    def stop(sid):
        simulation.stop_simulation(core, sid)
        return ok({"stopping": True})

    @app.post("/api/simulations/<sid>/reset")
    def reset(sid):
        simulation.reset_simulation(core, sid)
        return ok({"reset": True})

    @app.post("/api/simulations/<sid>/inject")
    def inject(sid):
        b = body()
        return ok(simulation.inject_event(core, sid, b.get("content", ""), b.get("round")))

    @app.get("/api/simulations/<sid>/feed")
    def sim_feed(sid):
        return ok(simulation.feed(core, sid, request.args.get("platform", "twitter"), int(request.args.get("limit", 60)),
                                  int(request.args.get("after_id", 0)), request.args.get("sort", "new")))

    @app.get("/api/simulations/<sid>/timeline")
    def sim_timeline(sid):
        data = simulation.timeline(core, sid)
        data["top_agents"] = simulation.agent_stats(core, sid, 12)
        return ok(data)

    @app.get("/api/simulations/<sid>/actions")
    def sim_actions(sid):
        rows = core.db.query(
            "SELECT ac.*, a.name, a.username FROM actions ac LEFT JOIN agents a ON a.id=ac.agent_id "
            "WHERE ac.simulation_id=? ORDER BY ac.id DESC LIMIT ?",
            (sid, int(request.args.get("limit", 80))),
        )
        return ok(rows)

    @app.get("/api/simulations/<sid>/stats")
    def sim_stats(sid):
        lang = core.db.one("SELECT p.language FROM simulations s JOIN projects p ON p.id=s.project_id WHERE s.id=?", (sid,))
        return ok({"text": simulation.stats_text(core, sid, (lang or {}).get("language", "pt").startswith("pt"))})

    @app.get("/api/simulations/<sid>/export")
    def export_sim(sid):
        s = core.db.one("SELECT * FROM simulations WHERE id=?", (sid,))
        if not s:
            abort(404)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            def dump(name, rows):
                zf.writestr(name, json.dumps(rows, ensure_ascii=False, indent=1))
            dump("simulation.json", s)
            dump("agents.json", core.db.query("SELECT * FROM agents WHERE simulation_id=?", (sid,)))
            dump("posts.json", core.db.query("SELECT * FROM posts WHERE simulation_id=?", (sid,)))
            dump("actions.json", core.db.query("SELECT * FROM actions WHERE simulation_id=?", (sid,)))
            dump("rounds.json", core.db.query("SELECT * FROM rounds WHERE simulation_id=?", (sid,)))
            dump("events.json", core.db.query("SELECT * FROM events WHERE simulation_id=?", (sid,)))
            dump("interviews.json", core.db.query("SELECT * FROM interviews WHERE simulation_id=?", (sid,)))
            rep = report.get_report(core, simulation_id=sid)
            if rep and rep.get("markdown"):
                zf.writestr("report.md", rep["markdown"])
        return Response(buf.getvalue(), mimetype="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="mirofish-{sid}.zip"'})

    # ------------------------------------------------------------------ relatório
    @app.post("/api/simulations/<sid>/report")
    def gen_report(sid):
        return ok(report.start_report(core, sid))

    @app.get("/api/simulations/<sid>/report")
    def latest_report(sid):
        return ok(report.get_report(core, simulation_id=sid))

    @app.get("/api/reports/<rid>")
    def get_report(rid):
        r = report.get_report(core, report_id=rid)
        if not r:
            abort(404)
        return ok(r)

    @app.get("/api/reports/<rid>/download")
    def download_report(rid):
        r = report.get_report(core, report_id=rid)
        if not r or not r.get("markdown"):
            abort(404)
        fmt = request.args.get("format", "md")
        safe = "relatorio-mirofish"
        if fmt == "html":
            return Response(report.report_html(r), mimetype="text/html",
                            headers={"Content-Disposition": f'attachment; filename="{safe}.html"'})
        return Response(r["markdown"], mimetype="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{safe}.md"'})

    @app.get("/api/reports/<rid>/view")
    def view_report(rid):
        r = report.get_report(core, report_id=rid)
        if not r or not r.get("markdown"):
            abort(404)
        return Response(report.report_html(r), mimetype="text/html")

    # ------------------------------------------------------------------ interacção
    @app.post("/api/simulations/<sid>/chat")
    def post_chat(sid):
        b = body()
        return ok(interact.chat(core, sid, b.get("target", "agent"), b.get("message", ""), b.get("agent_id")))

    @app.get("/api/simulations/<sid>/chat")
    def get_chat(sid):
        aid = request.args.get("agent_id")
        return ok(interact.chat_history(core, sid, request.args.get("target", "agent"), int(aid) if aid else None))

    @app.post("/api/simulations/<sid>/interviews")
    def post_interviews(sid):
        b = body()
        q = (b.get("question") or "").strip()
        if not q:
            raise ValueError("Escreva a pergunta da entrevista.")
        job_id = core.jobs.start("interview", sid, interact.interview_batch, core, sid, q, b.get("agent_ids") or None)
        return ok({"job_id": job_id})

    @app.get("/api/simulations/<sid>/interviews")
    def get_interviews(sid):
        return ok(interact.interviews(core, sid, request.args.get("batch_id")))

    return app
