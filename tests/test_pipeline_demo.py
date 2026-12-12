"""Pipeline completo (grafo → ambiente → simulação → relatório → interacção) em modo demonstração."""

from conftest import REQUIREMENT, SAMPLE, wait_job

from mirofish.services import environment, graph, interact, projects, report, simulation


def test_full_pipeline(core):
    pid = projects.create_project(core, "Teste", REQUIREMENT, [(SAMPLE.name, SAMPLE.read_bytes())])
    wait_job(core, core.jobs.start("graph", pid, graph.build_graph, core, pid))
    p = projects.get_project(core, pid)
    assert p["status"] == "graph_ready"
    assert p["stats"]["entities"] >= 10
    assert p["ontology"]["entity_types"][-2:] == [
        {"name": "Person", "description": "Pessoa individual (tipo genérico)", "examples": []},
        {"name": "Organization", "description": "Organização (tipo genérico)", "examples": []},
    ]
    names = {e["name"] for e in core.db.query("SELECT name FROM entities WHERE project_id=?", (pid,))}
    assert "SatVision Moçambique" in names and "Autoridade Reguladora das Comunicações" in names

    sid = environment.create_simulation(core, pid, {"max_rounds": 4, "max_agents": 10, "crowd_agents": 4})
    wait_job(core, core.jobs.start("prepare", sid, environment.prepare_simulation, core, sid))
    agents = core.db.query("SELECT * FROM agents WHERE simulation_id=?", (sid,))
    assert len(agents) == 14
    assert len({a["username"] for a in agents}) == 14  # nomes de utilizador únicos
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (sid,))
    assert sim["status"] == "ready" and 1 <= sim["total_rounds"] <= 4

    simulation.inject_event(core, sid, "A concorrente anuncia três meses grátis.", 1)
    wait_job(core, simulation.start_simulation(core, sid))
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (sid,))
    assert sim["status"] == "finished" and sim["current_round"] == sim["total_rounds"]
    for pf in ("twitter", "reddit"):
        assert core.db.scalar("SELECT COUNT(*) FROM posts WHERE simulation_id=? AND platform=? AND kind='post'", (sid, pf)) > 0
    assert core.db.scalar("SELECT COUNT(*) FROM events WHERE simulation_id=? AND applied=1", (sid,)) >= 1
    assert core.db.scalar("SELECT COUNT(*) FROM rounds WHERE simulation_id=?", (sid,)) == 2 * sim["total_rounds"]
    # memória dinâmica: factos da simulação escritos no grafo
    assert core.db.scalar("SELECT COUNT(*) FROM relations WHERE simulation_id=? AND origin='simulation'", (sid,)) > 0
    # contadores coerentes com as reacções gravadas
    likes = core.db.scalar("SELECT SUM(likes) FROM posts WHERE simulation_id=?", (sid,), 0)
    assert likes == core.db.scalar("SELECT COUNT(*) FROM reactions WHERE simulation_id=? AND kind='like'", (sid,))

    feed = simulation.feed(core, sid, "twitter", 20)
    assert feed and all(p["parent_id"] is None for p in feed)
    assert "Sentimento médio por ronda" in simulation.stats_text(core, sid, True)

    rep = report.start_report(core, sid)
    wait_job(core, rep["job_id"])
    r = report.get_report(core, report_id=rep["report_id"])
    assert r["status"] == "done"
    md = r["markdown"]
    assert md.startswith("# ") and "## 1." in md and "Anexo metodológico" in md
    assert any(e["kind"] == "tool_call" for e in r["log"])
    html = report.report_html(r)
    assert "<h1>" in html and "<table" not in html or "</table>" in html

    ans = interact.chat(core, sid, "agent", "O que pensa do aumento?", agents[0]["id"])
    assert ans["answer"]
    ans2 = interact.chat(core, sid, "report", "Qual é o cenário mais provável?")
    assert ans2["answer"]
    assert len(interact.chat_history(core, sid, "agent", agents[0]["id"])) == 2
    wait_job(core, core.jobs.start("interview", sid, interact.interview_batch, core, sid, "Mudaria de opinião?", None))
    assert len(interact.interviews(core, sid)) >= len(agents)


def test_resume_after_stop_and_reset(core):
    pid = projects.create_project(core, "Teste 2", REQUIREMENT, [(SAMPLE.name, SAMPLE.read_bytes())])
    wait_job(core, core.jobs.start("graph", pid, graph.build_graph, core, pid))
    sid = environment.create_simulation(core, pid, {"max_rounds": 4, "max_agents": 6, "crowd_agents": 0})
    wait_job(core, core.jobs.start("prepare", sid, environment.prepare_simulation, core, sid))
    environment.update_config(core, sid, {"total_rounds": 2})
    wait_job(core, simulation.start_simulation(core, sid))
    assert core.db.one("SELECT current_round FROM simulations WHERE id=?", (sid,))["current_round"] == 2
    # prolongar e retomar
    environment.update_config(core, sid, {"total_rounds": 3})
    wait_job(core, simulation.start_simulation(core, sid))
    assert core.db.one("SELECT current_round, status FROM simulations WHERE id=?", (sid,)) == {"current_round": 3, "status": "finished"}
    simulation.reset_simulation(core, sid)
    s = core.db.one("SELECT current_round, status FROM simulations WHERE id=?", (sid,))
    assert s == {"current_round": 0, "status": "ready"}
    assert core.db.scalar("SELECT COUNT(*) FROM posts WHERE simulation_id=?", (sid,)) == 0
