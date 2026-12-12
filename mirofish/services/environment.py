"""Passo 2 — Preparação do ambiente: agentes (personas) e configuração da simulação."""

from __future__ import annotations

import math
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from .. import prompts
from ..core import Core, Job
from ..db import dumps, loads, new_id, now
from ..textutil import as_list, as_str, clamp, keywords, norm_name, slugify, truncate
from .graph import GraphMerger

STANCES = ("supportive", "opposing", "neutral", "observer")
PLATFORMS = ("twitter", "reddit")
DEFAULT_HOURS = [7, 8, 9, 12, 13, 18, 19, 20, 21, 22]


def create_simulation(core: Core, project_id: str, params: Optional[Dict[str, Any]] = None) -> str:
    settings = core.settings.all()
    params = dict(params or {})
    platforms = [p for p in as_list(params.get("platforms") or list(PLATFORMS)) if p in PLATFORMS] or list(PLATFORMS)
    clean = {
        "max_agents": int(clamp(params.get("max_agents", settings["max_agents"]), 2, 200, settings["max_agents"])),
        "crowd_agents": int(clamp(params.get("crowd_agents", settings["crowd_agents"]), 0, 200, settings["crowd_agents"])),
        "max_rounds": int(clamp(params.get("max_rounds", settings["max_rounds"]), 1, 200, settings["max_rounds"])),
        "platforms": platforms,
    }
    sid = new_id("sim")
    n = core.db.scalar("SELECT COUNT(*) FROM simulations WHERE project_id=?", (project_id,), 0) + 1
    core.db.insert("simulations", {
        "id": sid, "project_id": project_id, "name": params.get("name") or f"Simulação {n}", "status": "created",
        "params_json": dumps(clean), "created_at": now(),
    })
    return sid


def _norm_profile(p: Dict[str, Any], fallback_name: str, etype: str) -> Dict[str, Any]:
    hours = [int(h) for h in as_list(p.get("active_hours")) if str(h).strip().lstrip("-").isdigit() and 0 <= int(h) <= 23]
    stance = as_str(p.get("stance")).lower()
    if stance not in STANCES:
        stance = {"support": "supportive", "oppose": "opposing", "against": "opposing", "positive": "supportive",
                  "negative": "opposing", "favour": "supportive", "favor": "supportive"}.get(stance, "neutral")
    age = p.get("age")
    try:
        age = int(age) if age not in (None, "", "n/a") else None
    except (TypeError, ValueError):
        age = None
    return {
        "name": truncate(as_str(p.get("display_name")) or fallback_name, 80),
        "username": slugify(as_str(p.get("username")) or fallback_name, 18),
        "bio": truncate(as_str(p.get("bio")), 200),
        "persona": truncate(as_str(p.get("persona")), 2000),
        "profile": {
            "age": age, "gender": as_str(p.get("gender")), "mbti": as_str(p.get("mbti"))[:4].upper(),
            "country": as_str(p.get("country")), "profession": as_str(p.get("profession")),
            "interested_topics": [as_str(t) for t in as_list(p.get("interested_topics"))][:8],
        },
        "activity": {
            "activity_level": clamp(p.get("activity_level"), 0.05, 1.0, 0.5),
            "posts_per_hour": clamp(p.get("posts_per_hour"), 0.0, 10.0, 0.5),
            "comments_per_hour": clamp(p.get("comments_per_hour"), 0.0, 20.0, 1.0),
            "active_hours": sorted(set(hours)) or DEFAULT_HOURS,
            "sentiment_bias": clamp(p.get("sentiment_bias"), -1.0, 1.0, 0.0),
            "influence_weight": clamp(p.get("influence_weight"), 0.2, 5.0, 1.0),
        },
        "stance": stance,
        "entity_type": etype,
    }


def _entities_block(core: Core, ents: List[Dict[str, Any]]) -> str:
    parts = []
    for e in ents:
        facts = core.db.query(
            "SELECT fact FROM relations WHERE (source_id=? OR target_id=?) AND origin='document' LIMIT 6", (e["id"], e["id"])
        )
        e["facts"] = [f["fact"] for f in facts]
        parts.append(
            f"- name: {e['name']}\n  type: {e['type']}\n  summary: {truncate(e['summary'], 400)}\n"
            + "".join(f"  fact: {truncate(f, 220)}\n" for f in e["facts"])
        )
    return "\n".join(parts)


def prepare_simulation(job: Job, core: Core, simulation_id: str) -> Dict[str, Any]:
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
    if not sim:
        raise ValueError("Simulação inexistente")
    project = core.db.one("SELECT * FROM projects WHERE id=?", (sim["project_id"],))
    params = loads(sim["params_json"], {})
    settings = core.settings.all()
    lang = project["language"]
    llm = core.llm()
    core.db.update("simulations", simulation_id, {"status": "preparing", "error": None})

    # limpar uma preparação anterior
    for table in ("agents", "posts", "actions", "events"):
        core.db.execute(f"DELETE FROM {table} WHERE simulation_id=?", (simulation_id,))
    for table in ("reactions", "follows", "stance_log", "rounds"):
        core.db.execute(f"DELETE FROM {table} WHERE simulation_id=?", (simulation_id,))
    core.db.execute("DELETE FROM relations WHERE simulation_id=?", (simulation_id,))
    core.db.execute("DELETE FROM entities WHERE simulation_id=?", (simulation_id,))

    # 1. escolher entidades
    job.progress(3, "A seleccionar actores do grafo…")
    ents = core.db.query(
        "SELECT e.*, (SELECT COUNT(*) FROM relations r WHERE r.source_id=e.id OR r.target_id=e.id) AS degree "
        "FROM entities e WHERE e.project_id=? AND e.origin='document'",
        (project["id"],),
    )
    if not ents:
        raise ValueError("O grafo está vazio. Construa o grafo (passo 1) primeiro.")
    ents.sort(key=lambda e: -(e["degree"] * 2 + e["mentions"]))
    ents = ents[: params["max_agents"]]

    # 2. personas em lotes paralelos
    batches = [ents[i:i + 4] for i in range(0, len(ents), 4)]
    profiles: Dict[int, Dict[str, Any]] = {}
    req = project["requirement"]

    def persona_batch(batch: List[Dict[str, Any]]):
        block = _entities_block(core, batch)
        data = llm.chat_json(
            prompts.persona_messages(req, block, lang),
            purpose="personas",
            temperature=0.8,
            hints={"entities": [{"name": e["name"], "type": e["type"], "summary": e["summary"], "facts": e.get("facts", [])} for e in batch],
                   "requirement": req},
        )
        items = data.get("profiles") if isinstance(data, dict) else data
        items = [x for x in (items or []) if isinstance(x, dict)]
        by_name = {norm_name(as_str(x.get("entity_name") or x.get("display_name"))): x for x in items}
        out = {}
        for i, e in enumerate(batch):
            p = by_name.get(norm_name(e["name"])) or (items[i] if i < len(items) else {})
            out[e["id"]] = _norm_profile(p, e["name"], e["type"])
        return out

    done = 0
    with ThreadPoolExecutor(max_workers=int(settings["concurrency"])) as ex:
        futures = [ex.submit(persona_batch, b) for b in batches]
        for fut in as_completed(futures):
            try:
                profiles.update(fut.result())
            except Exception as exc:  # noqa: BLE001 — perfil por regra se o LLM falhar
                job.progress(5 + 55 * done / max(1, len(batches)), f"Aviso: lote de personas falhou ({exc})")
            done += 1
            job.progress(5 + 55 * done / max(1, len(batches)), f"Personas: {len(profiles)}/{len(ents)}")
    for e in ents:  # garantia: nenhuma entidade fica sem agente
        if e["id"] not in profiles:
            profiles[e["id"]] = _norm_profile({"bio": truncate(e["summary"], 150), "persona": e["summary"]}, e["name"], e["type"])

    # 3. multidão (cidadãos fictícios)
    crowd: List[Dict[str, Any]] = []
    n_crowd = params.get("crowd_agents", 0)
    if n_crowd:
        job.progress(62, f"A gerar {n_crowd} cidadãos da multidão…")
        summary = project.get("summary") or truncate(" ".join(e["summary"] for e in ents[:8]), 1200)
        remaining = n_crowd
        while remaining > 0:
            k = min(8, remaining)
            try:
                data = llm.chat_json(
                    prompts.crowd_messages(req, summary, k, lang), purpose="crowd", temperature=0.9,
                    hints={"n": k, "requirement": req + str(len(crowd))},
                )
                items = data.get("profiles") if isinstance(data, dict) else data
                items = [x for x in (items or []) if isinstance(x, dict)][:k]
            except Exception:  # noqa: BLE001
                items = []
            if not items:
                break
            for p in items:
                crowd.append(_norm_profile(p, as_str(p.get("display_name") or p.get("entity_name")) or "Cidadão", "Person"))
            remaining -= len(items)

    # 4. gravar agentes
    job.progress(70, "A registar agentes…")
    ontology = loads(project.get("ontology_json"), {}) or {}
    merger = GraphMerger(core, project["id"], ontology, simulation_id=simulation_id, origin="simulation")
    used_usernames = set()
    agent_rows = []

    def unique_username(u: str) -> str:
        base = u or "agente"
        cand = base
        i = 2
        while cand in used_usernames:
            cand = f"{base[:15]}{i}"
            i += 1
        used_usernames.add(cand)
        return cand

    for e in ents:
        p = profiles[e["id"]]
        agent_rows.append((e["id"], "entity", p))
    for p in crowd:
        eid = merger.add_entity(p["name"], "Person", p["bio"] or p["persona"][:200])
        agent_rows.append((eid, "crowd", p))
    agent_ids = []
    for eid, kind, p in agent_rows:
        infl = p["activity"]["influence_weight"]
        followers = int(50 * infl ** 2 + random.Random(p["username"]).randint(0, 120))
        aid = core.db.insert("agents", {
            "simulation_id": simulation_id, "entity_id": eid, "kind": kind, "username": unique_username(p["username"]),
            "name": p["name"], "entity_type": p["entity_type"], "bio": p["bio"], "persona": p["persona"],
            "profile_json": dumps(p["profile"]), "activity_json": dumps(p["activity"]), "stance": p["stance"],
            "followers": followers,
        })
        agent_ids.append(aid)

    agents = core.db.query("SELECT * FROM agents WHERE simulation_id=?", (simulation_id,))
    # 5. rede social inicial: relações do grafo + multidão segue os influentes
    job.progress(76, "A construir a rede social inicial…")
    by_entity = {a["entity_id"]: a for a in agents if a["entity_id"]}
    follow_rows = set()
    for r in core.db.query("SELECT source_id, target_id FROM relations WHERE project_id=? AND origin='document'", (project["id"],)):
        a, b = by_entity.get(r["source_id"]), by_entity.get(r["target_id"])
        if a and b and a["id"] != b["id"]:
            follow_rows.add((a["id"], b["id"]))
            follow_rows.add((b["id"], a["id"]))
    influencers = sorted(agents, key=lambda a: -loads(a["activity_json"], {}).get("influence_weight", 1))
    for a in agents:
        rng = random.Random(f"follow-{a['id']}")
        for inf in influencers[: max(3, len(agents) // 4)]:
            if inf["id"] != a["id"] and rng.random() < 0.6:
                follow_rows.add((a["id"], inf["id"]))
    core.db.executemany(
        "INSERT OR IGNORE INTO follows (simulation_id, platform, follower_id, followee_id, round) VALUES (?,?,?,?,0)",
        [(simulation_id, pf, f, t) for pf in params["platforms"] for f, t in follow_rows],
    )

    # 6. configuração da simulação
    job.progress(82, "O director da simulação está a definir tempo, eventos e plataformas…")
    agents_block = "\n".join(
        f"- {a['name']} (@{a['username']}, {a['entity_type']}, stance={a['stance']}, "
        f"influence={loads(a['activity_json'], {}).get('influence_weight', 1)})"
        for a in agents
    )
    kw = keywords([req] + [d["text"][:4000] for d in core.db.query("SELECT text FROM documents WHERE project_id=?", (project["id"],))], 8)
    try:
        raw = llm.chat_json(
            prompts.simconfig_messages(req, project.get("summary") or "", agents_block, params["max_rounds"], lang),
            purpose="simconfig", temperature=0.5,
            hints={"agents": [{"name": a["name"], "type": a["entity_type"], "stance": a["stance"],
                               "influence": loads(a["activity_json"], {}).get("influence_weight", 1)} for a in agents],
                   "max_rounds": params["max_rounds"], "requirement": req, "keywords": kw},
        )
    except Exception as exc:  # noqa: BLE001 — configuração por omissão
        raw = {"reasoning": f"Configuração por omissão (falha do LLM: {exc})"}
    config = normalize_config(raw, agents, params, kw)

    # eventos iniciais e agendados
    name_map = {norm_name(a["name"]): a for a in agents}
    for ip in config["initial_posts"]:
        a = name_map.get(norm_name(ip["author"])) or next(
            (x for k, x in name_map.items() if norm_name(ip["author"]) and (norm_name(ip["author"]) in k or k in norm_name(ip["author"]))), None)
        ip["agent_id"] = a["id"] if a else None
    for ev in config["scheduled_events"]:
        core.db.insert("events", {"simulation_id": simulation_id, "round": ev["round"], "kind": "scheduled",
                                  "content": ev["content"], "applied": 0, "created_at": now()})
    core.db.update("simulations", simulation_id, {
        "config_json": dumps(config), "total_rounds": config["total_rounds"], "current_round": 0, "status": "ready",
    })
    job.progress(100, "Ambiente pronto")
    return {"agents": len(agents), "crowd": len(crowd), "total_rounds": config["total_rounds"]}


def normalize_config(raw: Any, agents: List[Dict[str, Any]], params: Dict[str, Any], kw: List[str]) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    max_rounds = int(params.get("max_rounds", 10))
    total_hours = int(clamp(raw.get("total_hours"), 1, 24 * 30, max(6, max_rounds * 2)))
    mpr = int(clamp(raw.get("minutes_per_round"), 10, 24 * 60, 120))
    rounds = max(1, math.ceil(total_hours * 60 / mpr))
    if rounds > max_rounds:
        mpr = math.ceil(total_hours * 60 / max_rounds)
        rounds = max(1, math.ceil(total_hours * 60 / mpr))
    rounds = min(rounds, max_rounds)
    n = len(agents)
    amin = int(clamp(raw.get("agents_per_round_min"), 1, max(1, n), max(1, n // 5)))
    amax = int(clamp(raw.get("agents_per_round_max"), amin, max(amin, n), max(amin, n // 2)))

    def hours(key, default):
        vals = [int(h) for h in as_list(raw.get(key)) if str(h).strip().isdigit() and 0 <= int(h) <= 23]
        return sorted(set(vals)) or default

    platforms_cfg = {}
    for pf in PLATFORMS:
        src = (raw.get("platforms") or {}).get(pf) if isinstance(raw.get("platforms"), dict) else None
        src = src if isinstance(src, dict) else {}
        default = {"recency_weight": 0.4, "popularity_weight": 0.3, "relevance_weight": 0.3, "echo_chamber_strength": 0.5} if pf == "twitter" \
            else {"recency_weight": 0.3, "popularity_weight": 0.4, "relevance_weight": 0.3, "echo_chamber_strength": 0.3}
        platforms_cfg[pf] = {k: round(clamp(src.get(k), 0.0, 1.0, v), 2) for k, v in default.items()}

    initial = []
    for ip in as_list(raw.get("initial_posts"))[:6]:
        if isinstance(ip, dict) and as_str(ip.get("content")):
            pf = as_str(ip.get("platform")).lower()
            initial.append({"author": as_str(ip.get("author")), "content": truncate(as_str(ip.get("content")), 1200),
                            "platform": pf if pf in PLATFORMS else "both"})
    events = []
    for ev in as_list(raw.get("scheduled_events"))[:4]:
        if isinstance(ev, dict) and as_str(ev.get("content")):
            at_h = clamp(ev.get("at_hour"), 0, total_hours, total_hours / 2)
            r = int(min(rounds - 1, max(1, round(at_h * 60 / mpr))))
            events.append({"round": r, "at_hour": at_h, "content": truncate(as_str(ev.get("content")), 800)})
    return {
        "total_hours": total_hours,
        "minutes_per_round": mpr,
        "total_rounds": rounds,
        "start_hour": int(clamp(raw.get("start_hour"), 0, 23, 8)),
        "peak_hours": hours("peak_hours", [19, 20, 21, 22]),
        "off_peak_hours": hours("off_peak_hours", [0, 1, 2, 3, 4, 5]),
        "agents_per_round_min": amin,
        "agents_per_round_max": amax,
        "hot_topics": [as_str(t) for t in as_list(raw.get("hot_topics")) if as_str(t)][:8] or kw[:6],
        "narrative_direction": as_str(raw.get("narrative_direction")),
        "initial_posts": initial,
        "scheduled_events": events,
        "platforms": platforms_cfg,
        "enabled_platforms": params.get("platforms") or list(PLATFORMS),
        "reasoning": as_str(raw.get("reasoning")),
    }


def update_config(core: Core, simulation_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
    if not sim or not sim["config_json"]:
        raise ValueError("Simulação ainda não preparada")
    if sim["status"] == "running":
        raise ValueError("Não é possível alterar a configuração durante a execução")
    config = loads(sim["config_json"], {})
    if "total_rounds" in values:
        config["total_rounds"] = int(clamp(values["total_rounds"], 1, 200, config["total_rounds"]))
    if "minutes_per_round" in values:
        config["minutes_per_round"] = int(clamp(values["minutes_per_round"], 10, 1440, config["minutes_per_round"]))
    for k in ("agents_per_round_min", "agents_per_round_max"):
        if k in values:
            config[k] = int(clamp(values[k], 1, 500, config[k]))
    if config["agents_per_round_max"] < config["agents_per_round_min"]:
        config["agents_per_round_max"] = config["agents_per_round_min"]
    if "hot_topics" in values:
        config["hot_topics"] = [as_str(t) for t in as_list(values["hot_topics"]) if as_str(t)][:10]
    if "enabled_platforms" in values:
        pfs = [p for p in as_list(values["enabled_platforms"]) if p in PLATFORMS]
        if pfs:
            config["enabled_platforms"] = pfs
    config["total_hours"] = round(config["total_rounds"] * config["minutes_per_round"] / 60, 1)
    core.db.update("simulations", simulation_id, {"config_json": dumps(config), "total_rounds": config["total_rounds"]})
    return config
