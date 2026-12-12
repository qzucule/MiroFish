"""Caminho com LLM 'real' (protocolo OpenAI) contra um servidor falso."""

import pytest
from conftest import REQUIREMENT, SAMPLE, wait_job
from fake_openai import State, make_server

from mirofish.llm import LLMClient, LLMError
from mirofish.services import environment, graph, interact, projects, report, simulation


@pytest.fixture()
def fake():
    state = State()
    srv = make_server(state)
    yield state, f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_client_fallbacks(fake):
    state, url = fake
    llm = LLMClient({"provider": "custom", "base_url": url, "api_key": "sk-teste", "model": "m", "max_retries": 2, "json_mode": "auto"})
    assert llm.chat_json([{"role": "user", "content": "JSON"}], purpose="test") == {"ok": True, "msg": "pronto"}
    assert state.rejected_json_mode == 1 and llm._json_supported is False
    assert "Bearer sk-teste" in state.auth_headers
    # a falha 500 (3.º pedido) é recuperada pelas novas tentativas
    for _ in range(3):
        assert llm.chat_json([{"role": "user", "content": "JSON"}], purpose="test")["ok"] is True
    assert state.failed_once


def test_errors_are_readable():
    llm = LLMClient({"provider": "custom", "base_url": "http://127.0.0.1:9/v1", "model": "m", "max_retries": 0, "timeout": 2})
    with pytest.raises(LLMError):
        llm.chat([{"role": "user", "content": "x"}])
    with pytest.raises(LLMError):
        LLMClient({"provider": "custom", "base_url": "", "model": "m"}).chat([{"role": "user", "content": "x"}])


def test_full_pipeline_over_http(core, fake):
    state, url = fake
    core.settings.update({"provider": "custom", "base_url": url, "api_key": "k", "model": "fake", "max_retries": 2})
    pid = projects.create_project(core, "HTTP", REQUIREMENT, [(SAMPLE.name, SAMPLE.read_bytes())])
    wait_job(core, core.jobs.start("graph", pid, graph.build_graph, core, pid))
    p = projects.get_project(core, pid)
    types = [t["name"] for t in p["ontology"]["entity_types"]]
    assert types == ["Company", "RegulatorAgency", "MediaOutlet", "Person", "Organization"]
    assert "REGULATES" in [t["name"] for t in p["ontology"]["edge_types"]]
    assert p["stats"]["entities"] > 5 and p["stats"]["relations"] > 3

    sid = environment.create_simulation(core, pid, {"max_rounds": 3, "max_agents": 6, "crowd_agents": 2})
    wait_job(core, core.jobs.start("prepare", sid, environment.prepare_simulation, core, sid))
    agents = core.db.query("SELECT * FROM agents WHERE simulation_id=?", (sid,))
    assert len(agents) == 8
    stances = {a["stance"] for a in agents}
    assert stances <= {"supportive", "opposing", "neutral", "observer"} and "supportive" in stances  # "support" normalizado
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (sid,))
    # 48 h / 30 min = 96 rondas → limitado a 3 rondas, com tempo por ronda ajustado
    assert sim["total_rounds"] == 3

    wait_job(core, simulation.start_simulation(core, sid))
    assert core.db.scalar("SELECT COUNT(*) FROM posts WHERE simulation_id=? AND kind='comment'", (sid,)) > 0
    assert core.db.scalar("SELECT COUNT(*) FROM actions WHERE simulation_id=? AND action_type='LIKE_POST'", (sid,)) > 0
    acted = core.db.scalar("SELECT COUNT(DISTINCT agent_id) FROM stance_log WHERE simulation_id=?", (sid,))
    assert acted >= 3
    assert core.db.scalar(
        "SELECT COUNT(*) FROM agents WHERE simulation_id=? AND stance='opposing' AND id IN (SELECT agent_id FROM stance_log WHERE simulation_id=?)",
        (sid, sid)) == acted

    rep = report.start_report(core, sid)
    wait_job(core, rep["job_id"])
    r = report.get_report(core, report_id=rep["report_id"])
    assert "# Relatório de teste" in r["markdown"] and "### Análise" in r["markdown"]
    assert interact.chat(core, sid, "agent", "Porquê?", agents[0]["id"])["answer"].startswith("Na minha opinião")
    usage = core.usage_summary()
    assert usage["calls"] > 10 and usage["prompt_tokens"] > 0
