"""API HTTP (Flask) — fluxo completo como a interface o usa."""

import io
import time

import pytest
from conftest import REQUIREMENT, SAMPLE

from mirofish.server import create_app


@pytest.fixture()
def client(core):
    app = create_app(core)
    app.testing = True
    return app.test_client()


def ok(resp, code=200):
    assert resp.status_code == code, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["ok"] is True
    return body["data"]


def wait(client, job_id, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = ok(client.get(f"/api/jobs/{job_id}"))
        if j["status"] != "running":
            assert j["status"] == "done", j
            return j
        time.sleep(0.1)
    raise AssertionError("timeout")


def test_index_and_static(client):
    assert b"MiroFish" in client.get("/").data
    assert client.get("/static/js/app.js").status_code == 200
    assert client.get("/static/fonts/atkinson-hyperlegible-latin-400-normal.woff2").status_code == 200
    assert client.get("/qualquer/rota").status_code == 200  # SPA
    assert client.get("/api/nada").status_code == 404


def test_settings_mask_key(client):
    ok(client.put("/api/settings", json={"provider": "openai", "api_key": "sk-segredo-1234", "max_agents": 9999}))
    s = ok(client.get("/api/settings"))
    assert s["api_key"] == "••••1234" and s["has_api_key"] and s["max_agents"] == 200
    assert s["base_url"] == "https://api.openai.com/v1"
    ok(client.put("/api/settings", json={"api_key": s["api_key"], "provider": "demo"}))  # chave mascarada não substitui
    assert client.application.config  # noqa
    assert ok(client.get("/api/meta"))["settings"]["has_api_key"]


def test_flow(client):
    data = {"name": "API", "requirement": REQUIREMENT, "files": (io.BytesIO(SAMPLE.read_bytes()), "cenario.md")}
    p = ok(client.post("/api/projects", data=data, content_type="multipart/form-data"), 201)
    pid = p["id"]
    assert p["documents"][0]["chars"] > 1000
    wait(client, ok(client.post(f"/api/projects/{pid}/graph/build", json={}))["job_id"])
    g = ok(client.get(f"/api/projects/{pid}/graph"))
    assert g["nodes"] and g["ontology"]
    e = ok(client.get(f"/api/entities/{g['nodes'][0]['id']}"))
    assert e["name"]
    assert ok(client.get(f"/api/projects/{pid}/graph/search?q=regulador"))

    r = ok(client.post(f"/api/projects/{pid}/simulations", json={"max_rounds": 3, "max_agents": 8, "crowd_agents": 2}), 201)
    sid = r["simulation_id"]
    wait(client, r["job_id"])
    sim = ok(client.get(f"/api/simulations/{sid}"))
    assert sim["config"]["total_rounds"] <= 3 and sim["counts"]["agents"] == 10
    agents = ok(client.get(f"/api/simulations/{sid}/agents"))
    a = ok(client.get(f"/api/agents/{agents[0]['id']}"))
    assert a["persona"]
    ok(client.put(f"/api/simulations/{sid}/config", json={"total_rounds": 2, "enabled_platforms": ["twitter"]}))
    ok(client.post(f"/api/simulations/{sid}/inject", json={"content": "Notícia de última hora"}))
    wait(client, ok(client.post(f"/api/simulations/{sid}/start"))["job_id"])
    sim = ok(client.get(f"/api/simulations/{sid}"))
    assert sim["status"] == "finished" and sim["counts"]["posts"] > 0
    assert ok(client.get(f"/api/simulations/{sid}/feed?platform=twitter&sort=top"))
    assert ok(client.get(f"/api/simulations/{sid}/feed?platform=reddit")) == []  # plataforma desactivada
    tl = ok(client.get(f"/api/simulations/{sid}/timeline"))
    assert tl["rounds"] and tl["top_agents"]
    assert client.get(f"/api/simulations/{sid}/export").mimetype == "application/zip"

    rep = ok(client.post(f"/api/simulations/{sid}/report"))
    wait(client, rep["job_id"])
    md = client.get(f"/api/reports/{rep['report_id']}/download?format=md")
    assert md.status_code == 200 and md.data.decode().startswith("# ")
    assert b"<html" in client.get(f"/api/reports/{rep['report_id']}/download?format=html").data
    ans = ok(client.post(f"/api/simulations/{sid}/chat", json={"target": "report", "message": "Resumo?"}))
    assert ans["answer"]
    job = ok(client.post(f"/api/simulations/{sid}/interviews", json={"question": "Porquê?", "agent_ids": [agents[0]["id"]]}))
    wait(client, job["job_id"])
    assert len(ok(client.get(f"/api/simulations/{sid}/interviews"))) >= 1
    ok(client.delete(f"/api/projects/{pid}"))
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_validation_errors(client):
    p = ok(client.post("/api/projects", json={"name": "Vazio", "requirement": "x", "text": "Texto curto com Ana Silva e Banco Central."}), 201)
    r = client.post(f"/api/projects/{p['id']}/simulations", json={})
    sid = r.get_json()["data"]["simulation_id"]
    # a preparação falha com grafo vazio — e o erro fica legível
    for _ in range(100):
        j = client.get(f"/api/simulations/{sid}").get_json()["data"]["prepare_job"]
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "error" and "grafo" in j["error"].lower()
    bad = client.post(f"/api/simulations/{sid}/start")
    assert bad.status_code == 400 and bad.get_json()["ok"] is False
