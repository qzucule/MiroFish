"""Passo 3 — Motor de simulação social dual-plataforma (substitui o OASIS).

Dois mundos paralelos — um microblog estilo Twitter e um fórum estilo
Reddit — onde os agentes, conduzidos pelo LLM, lêem um feed personalizado
(recência, popularidade, relevância, rede de seguidores e câmara de eco),
publicam, comentam, gostam, partilham e seguem. Cada ronda representa um
intervalo de tempo simulado com ritmos circadianos. Os acontecimentos da
simulação são escritos no grafo como factos temporais (memória dinâmica).
O utilizador pode pausar, retomar, parar e injectar eventos ("visão de Deus").
"""

from __future__ import annotations

import math
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import prompts
from ..core import Core, Job
from ..db import dumps, loads, now
from ..textutil import as_str, clamp, norm_name, overlap_score, tokenize, truncate
from .graph import GraphMerger

ALLOWED = {
    "twitter": {"CREATE_POST", "COMMENT", "LIKE_POST", "REPOST", "QUOTE_POST", "FOLLOW", "DO_NOTHING"},
    "reddit": {"CREATE_POST", "COMMENT", "LIKE_POST", "DISLIKE_POST", "FOLLOW", "DO_NOTHING"},
}
SYNONYMS = {
    "POST": "CREATE_POST", "TWEET": "CREATE_POST", "NEW_POST": "CREATE_POST",
    "REPLY": "COMMENT", "CREATE_COMMENT": "COMMENT", "REPLY_POST": "COMMENT",
    "LIKE": "LIKE_POST", "UPVOTE": "LIKE_POST", "UPVOTE_POST": "LIKE_POST", "LIKE_COMMENT": "LIKE_POST",
    "DISLIKE": "DISLIKE_POST", "DOWNVOTE": "DISLIKE_POST", "DOWNVOTE_POST": "DISLIKE_POST", "DISLIKE_COMMENT": "DISLIKE_POST",
    "RETWEET": "REPOST", "SHARE": "REPOST", "QUOTE": "QUOTE_POST", "QUOTE_TWEET": "QUOTE_POST",
    "FOLLOW_USER": "FOLLOW", "NOTHING": "DO_NOTHING", "IDLE": "DO_NOTHING", "NONE": "DO_NOTHING",
}
STANCES = ("supportive", "opposing", "neutral", "observer")


class SimControl:
    def __init__(self) -> None:
        self.stop = threading.Event()
        self.pause = threading.Event()


RUNNING: Dict[str, SimControl] = {}
_RUN_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Controlo
# ---------------------------------------------------------------------------


def start_simulation(core: Core, simulation_id: str) -> str:
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
    if not sim:
        raise ValueError("Simulação inexistente")
    if not sim["config_json"]:
        raise ValueError("Prepare o ambiente (passo 2) antes de iniciar a simulação.")
    with _RUN_LOCK:
        if simulation_id in RUNNING:
            ctl = RUNNING[simulation_id]
            ctl.pause.clear()
            core.db.update("simulations", simulation_id, {"status": "running"})
            latest = core.jobs.latest("simulation", simulation_id)
            return latest["id"] if latest else ""
        if sim["current_round"] >= sim["total_rounds"]:
            raise ValueError("A simulação já terminou. Aumente o número de rondas ou reinicie-a.")
        ctl = SimControl()
        RUNNING[simulation_id] = ctl
    return core.jobs.start("simulation", simulation_id, _run, core, simulation_id, ctl)


def pause_simulation(core: Core, simulation_id: str) -> None:
    ctl = RUNNING.get(simulation_id)
    if ctl:
        ctl.pause.set()
        core.db.update("simulations", simulation_id, {"status": "paused"})


def stop_simulation(core: Core, simulation_id: str) -> None:
    ctl = RUNNING.get(simulation_id)
    if ctl:
        ctl.stop.set()
        ctl.pause.clear()
    else:
        sim = core.db.one("SELECT status FROM simulations WHERE id=?", (simulation_id,))
        if sim and sim["status"] in ("running", "paused"):
            core.db.update("simulations", simulation_id, {"status": "stopped"})


def inject_event(core: Core, simulation_id: str, content: str, round_no: Optional[int] = None) -> Dict[str, Any]:
    content = as_str(content)
    if not content:
        raise ValueError("Descreva o evento a injectar.")
    sim = core.db.one("SELECT current_round, total_rounds FROM simulations WHERE id=?", (simulation_id,))
    if not sim:
        raise ValueError("Simulação inexistente")
    r = sim["current_round"] if round_no is None else int(round_no)
    r = max(sim["current_round"], r)
    eid = core.db.insert("events", {"simulation_id": simulation_id, "round": r, "kind": "injected",
                                    "content": truncate(content, 1200), "applied": 0, "created_at": now()})
    return {"id": eid, "round": r}


def reset_simulation(core: Core, simulation_id: str) -> None:
    if simulation_id in RUNNING:
        raise ValueError("Pare a simulação antes de a reiniciar.")
    with core.db.transaction() as conn:
        for table in ("posts", "actions", "reactions", "stance_log", "rounds"):
            conn.execute(f"DELETE FROM {table} WHERE simulation_id=?", (simulation_id,))
        conn.execute("DELETE FROM follows WHERE simulation_id=? AND round>0", (simulation_id,))
        conn.execute("DELETE FROM relations WHERE simulation_id=? AND origin='simulation' AND sim_round IS NOT NULL", (simulation_id,))
        conn.execute("UPDATE events SET applied=0 WHERE simulation_id=?", (simulation_id,))
        conn.execute("DELETE FROM events WHERE simulation_id=? AND kind='injected'", (simulation_id,))
        for a in conn.execute("SELECT id, activity_json FROM agents WHERE simulation_id=?", (simulation_id,)).fetchall():
            init = loads(a[1], {}).get("initial_stance")
            if init:
                conn.execute("UPDATE agents SET stance=? WHERE id=?", (init, a[0]))
        conn.execute("UPDATE simulations SET current_round=0, status='ready', error=NULL, started_at=NULL, finished_at=NULL WHERE id=?",
                     (simulation_id,))


def mark_interrupted(core: Core) -> None:
    core.db.execute("UPDATE simulations SET status='interrupted' WHERE status IN ('running','paused')")
    core.db.execute("UPDATE simulations SET status='created', error='Preparação interrompida' WHERE status='preparing'")


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------


def _cleanup_partial(core: Core, simulation_id: str, from_round: int) -> None:
    """Remove vestígios de uma ronda incompleta (após interrupção) e recalcula contadores."""
    with core.db.transaction() as conn:
        if from_round <= 0:
            conn.execute("DELETE FROM posts WHERE simulation_id=?", (simulation_id,))
            conn.execute("DELETE FROM actions WHERE simulation_id=?", (simulation_id,))
            conn.execute("DELETE FROM reactions WHERE simulation_id=?", (simulation_id,))
        else:
            conn.execute("DELETE FROM posts WHERE simulation_id=? AND round>=?", (simulation_id, from_round))
            conn.execute("DELETE FROM actions WHERE simulation_id=? AND round>=?", (simulation_id, from_round))
            conn.execute("DELETE FROM reactions WHERE simulation_id=? AND post_id NOT IN (SELECT id FROM posts WHERE simulation_id=?)",
                         (simulation_id, simulation_id))
        conn.execute("DELETE FROM rounds WHERE simulation_id=? AND round>=?", (simulation_id, from_round))
        conn.execute("DELETE FROM stance_log WHERE simulation_id=? AND round>=?", (simulation_id, from_round))
        conn.execute("DELETE FROM follows WHERE simulation_id=? AND round>0 AND round>=?", (simulation_id, max(1, from_round)))
        conn.execute("DELETE FROM relations WHERE simulation_id=? AND sim_round>=?", (simulation_id, from_round))
        conn.execute(
            "UPDATE posts SET likes=(SELECT COUNT(*) FROM reactions r WHERE r.post_id=posts.id AND r.kind='like'), "
            "dislikes=(SELECT COUNT(*) FROM reactions r WHERE r.post_id=posts.id AND r.kind='dislike'), "
            "comments=(SELECT COUNT(*) FROM posts c WHERE c.parent_id=posts.id), "
            "reposts=(SELECT COUNT(*) FROM posts c WHERE c.repost_of=posts.id OR c.quote_of=posts.id) WHERE simulation_id=?",
            (simulation_id,),
        )
        conn.execute("UPDATE events SET applied=0 WHERE simulation_id=? AND round>=?", (simulation_id, from_round))


def _run(job: Job, core: Core, simulation_id: str, ctl: SimControl) -> Dict[str, Any]:
    try:
        return _run_inner(job, core, simulation_id, ctl)
    except Exception as exc:
        core.db.update("simulations", simulation_id, {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:1000]})
        raise
    finally:
        with _RUN_LOCK:
            RUNNING.pop(simulation_id, None)


def _run_inner(job: Job, core: Core, simulation_id: str, ctl: SimControl) -> Dict[str, Any]:
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
    project = core.db.one("SELECT * FROM projects WHERE id=?", (sim["project_id"],))
    config = loads(sim["config_json"], {})
    settings = core.settings.all()
    if not config.get("start_iso"):
        base = datetime.now().replace(hour=int(config.get("start_hour", 8)), minute=0, second=0, microsecond=0) + timedelta(days=1)
        config["start_iso"] = base.isoformat(timespec="minutes")
        core.db.update("simulations", simulation_id, {"config_json": dumps(config)})
    start_round = int(sim["current_round"])
    _cleanup_partial(core, simulation_id, start_round)

    core.db.update("simulations", simulation_id, {"status": "running", "started_at": sim["started_at"] or now(), "error": None})
    llm = core.llm()
    platforms = [p for p in config.get("enabled_platforms", ["twitter", "reddit"]) if p in ALLOWED]
    ontology = loads(project.get("ontology_json"), {}) or {}
    merger = GraphMerger(core, project["id"], ontology, simulation_id=simulation_id, origin="simulation")
    engines = {pf: PlatformEngine(core, project, sim, config, pf, llm, settings, merger) for pf in platforms}

    if start_round == 0:
        for eng in engines.values():
            eng.seed_initial_posts()

    total = int(config["total_rounds"])
    consecutive_fail = 0
    stopped = False
    pool = ThreadPoolExecutor(max_workers=max(1, len(engines)))
    try:
        for r in range(start_round, total):
            while ctl.pause.is_set() and not ctl.stop.is_set():
                time.sleep(0.4)
            if ctl.stop.is_set():
                stopped = True
                break
            core.db.update("simulations", simulation_id, {"status": "running"})
            events = core.db.query(
                "SELECT * FROM events WHERE simulation_id=? AND applied=0 AND round<=? ORDER BY id", (simulation_id, r)
            )
            for eng in engines.values():
                eng.apply_events(r, events)
            for ev in events:
                core.db.execute("UPDATE events SET applied=1 WHERE id=?", (ev["id"],))
            job.progress(100 * r / total, f"Ronda {r + 1}/{total} — {engines[platforms[0]].time_label(r)}")
            futures = {pf: pool.submit(eng.run_round, r, [e["content"] for e in events], ctl) for pf, eng in engines.items()}
            failures = 0
            for pf, fut in futures.items():
                res = fut.result()
                failures += res.get("failed_batches", 0) == res.get("batches", 0) and res.get("batches", 0) > 0
            consecutive_fail = consecutive_fail + 1 if failures == len(engines) else 0
            if consecutive_fail >= 3:
                raise RuntimeError("O LLM falhou em 3 rondas consecutivas. Verifique a ligação e as Definições.")
            core.db.update("simulations", simulation_id, {"current_round": r + 1})
            job.progress(100 * (r + 1) / total, f"Ronda {r + 1}/{total} concluída")
    finally:
        pool.shutdown(wait=True)

    final = core.db.one("SELECT current_round, total_rounds FROM simulations WHERE id=?", (simulation_id,))
    if stopped or final["current_round"] < final["total_rounds"]:
        core.db.update("simulations", simulation_id, {"status": "stopped"})
        return {"status": "stopped", "round": final["current_round"]}
    core.db.update("simulations", simulation_id, {"status": "finished", "finished_at": now()})
    return {"status": "finished", "rounds": final["current_round"]}


class PlatformEngine:
    def __init__(self, core: Core, project: Dict[str, Any], sim: Dict[str, Any], config: Dict[str, Any], platform: str,
                 llm, settings: Dict[str, Any], merger: GraphMerger):
        self.core = core
        self.db = core.db
        self.project = project
        self.sim_id = sim["id"]
        self.config = config
        self.platform = platform
        self.llm = llm
        self.settings = settings
        self.merger = merger
        self.lang = project["language"]
        self.pt = self.lang.startswith("pt")
        self.weights = config.get("platforms", {}).get(platform, {})
        self.lock = threading.RLock()
        self.start = datetime.fromisoformat(config["start_iso"])
        self.mpr = int(config["minutes_per_round"])
        self.hot = config.get("hot_topics", [])

        self.agents: Dict[int, Dict[str, Any]] = {}
        for a in self.db.query("SELECT * FROM agents WHERE simulation_id=?", (self.sim_id,)):
            a["activity"] = loads(a["activity_json"], {})
            a["profile"] = loads(a["profile_json"], {})
            a["tokens"] = set(tokenize(" ".join(a["profile"].get("interested_topics", [])) + " " + a["bio"] + " " + " ".join(self.hot)))
            self.agents[a["id"]] = a
        self.by_username = {a["username"].lower(): a["id"] for a in self.agents.values()}
        self.posts: Dict[int, Dict[str, Any]] = {}
        for p in self.db.query("SELECT * FROM posts WHERE simulation_id=? AND platform=?", (self.sim_id, platform)):
            p["tokens"] = set(tokenize(p["content"]))
            self.posts[p["id"]] = p
        self.reactions: Set[Tuple[int, int, str]] = {
            (r["agent_id"], r["post_id"], r["kind"])
            for r in self.db.query("SELECT agent_id, post_id, kind FROM reactions WHERE simulation_id=? AND platform=?", (self.sim_id, platform))
        }
        follows = self.db.query("SELECT follower_id, followee_id FROM follows WHERE simulation_id=? AND platform=?", (self.sim_id, platform))
        if not follows:  # plataforma activada depois da preparação: copiar rede inicial
            follows = self.db.query("SELECT DISTINCT follower_id, followee_id FROM follows WHERE simulation_id=? AND round=0", (self.sim_id,))
            self.db.executemany(
                "INSERT OR IGNORE INTO follows (simulation_id, platform, follower_id, followee_id, round) VALUES (?,?,?,?,0)",
                [(self.sim_id, platform, f["follower_id"], f["followee_id"]) for f in follows],
            )
        self.following: Dict[int, Set[int]] = {}
        for f in follows:
            self.following.setdefault(f["follower_id"], set()).add(f["followee_id"])
        self.last_seen: Dict[int, int] = {}
        self.entity_names = [
            (norm_name(e["name"]), e["id"], e["name"]) for e in self.db.query(
                "SELECT id, name FROM entities WHERE project_id=? AND origin='document' AND length(name)>=4", (project["id"],))
        ]
        for a in self.agents.values():
            if "initial_stance" not in a["activity"]:
                a["activity"]["initial_stance"] = a["stance"]
                self.db.update("agents", a["id"], {"activity_json": dumps(a["activity"])})

    # -- tempo ---------------------------------------------------------------
    def sim_time(self, r: int) -> datetime:
        return self.start + timedelta(minutes=r * self.mpr)

    def time_label(self, r: int) -> str:
        return self.sim_time(r).strftime("%Y-%m-%d %H:%M")

    def hour_multiplier(self, hour: int) -> float:
        if hour in self.config.get("peak_hours", []):
            return 1.5
        if hour in self.config.get("off_peak_hours", []):
            return 0.08
        if 6 <= hour <= 8:
            return 0.5
        if 9 <= hour <= 18:
            return 0.8
        return 1.0

    # -- escrita -------------------------------------------------------------
    def _insert_post(self, r: int, author_id: Optional[int], kind: str, content: str, sentiment: float = 0.0,
                     parent_id: Optional[int] = None, quote_of: Optional[int] = None, repost_of: Optional[int] = None) -> int:
        content = truncate(content, 280 if (self.platform == "twitter" and kind != "event") else 2000)
        pid = self.db.insert("posts", {
            "simulation_id": self.sim_id, "platform": self.platform, "round": r, "sim_time": self.time_label(r),
            "author_id": author_id, "parent_id": parent_id, "quote_of": quote_of, "repost_of": repost_of, "kind": kind,
            "content": content, "sentiment": round(clamp(sentiment, -1, 1, 0), 3), "created_at": now(),
        })
        self.posts[pid] = {
            "id": pid, "platform": self.platform, "round": r, "sim_time": self.time_label(r), "author_id": author_id,
            "parent_id": parent_id, "quote_of": quote_of, "repost_of": repost_of, "kind": kind, "content": content,
            "likes": 0, "dislikes": 0, "reposts": 0, "comments": 0, "sentiment": sentiment, "tokens": set(tokenize(content)),
        }
        return pid

    def _bump(self, post_id: int, col: str, delta: int = 1) -> None:
        self.db.execute(f"UPDATE posts SET {col} = {col} + ? WHERE id=?", (delta, post_id))
        if post_id in self.posts:
            self.posts[post_id][col] = self.posts[post_id].get(col, 0) + delta

    def _action(self, r: int, agent_id: Optional[int], atype: str, post_id=None, target_post_id=None, target_agent_id=None, content=None):
        self.db.insert("actions", {
            "simulation_id": self.sim_id, "platform": self.platform, "round": r, "sim_time": self.time_label(r),
            "agent_id": agent_id, "action_type": atype, "post_id": post_id, "target_post_id": target_post_id,
            "target_agent_id": target_agent_id, "content": content, "created_at": now(),
        })

    def seed_initial_posts(self) -> None:
        for ip in self.config.get("initial_posts", []):
            if ip.get("platform") not in ("both", self.platform):
                continue
            author = ip.get("agent_id") if ip.get("agent_id") in self.agents else None
            kind = "post" if author else "event"
            sent = self.agents[author]["activity"].get("sentiment_bias", 0) if author else 0
            pid = self._insert_post(0, author, kind, ip["content"], sent)
            self._action(0, author, "CREATE_POST" if author else "EVENT", post_id=pid, content=ip["content"])

    def apply_events(self, r: int, events: List[Dict[str, Any]]) -> None:
        for ev in events:
            pid = self._insert_post(r, None, "event", ev["content"], 0)
            self._action(r, None, "EVENT", post_id=pid, content=ev["content"])

    # -- activação -----------------------------------------------------------
    def select_active(self, r: int) -> List[int]:
        hour = self.sim_time(r).hour
        mult = self.hour_multiplier(hour)
        rng = random.Random(f"{self.sim_id}-{self.platform}-{r}")
        probs = {}
        for aid, a in self.agents.items():
            act = a["activity"]
            base = act.get("activity_level", 0.5) * mult
            base *= 1.25 if hour in act.get("active_hours", []) else 0.55
            rate = (act.get("posts_per_hour", 0.5) + act.get("comments_per_hour", 1.0)) * self.mpr / 60
            probs[aid] = clamp(base * min(1.5, 0.35 + rate / 3), 0.01, 0.95)
        chosen = [aid for aid, p in probs.items() if rng.random() < p]
        amin = int(self.config.get("agents_per_round_min", 1))
        amax = int(self.config.get("agents_per_round_max", max(1, len(self.agents) // 2)))
        lo = max(1, round(amin * min(1.0, mult * 1.2)))
        hi = max(lo, round(amax * min(1.5, mult)))
        if len(chosen) < lo:
            rest = sorted((aid for aid in probs if aid not in chosen), key=lambda x: -probs[x] * (0.5 + rng.random()))
            chosen += rest[: lo - len(chosen)]
        if len(chosen) > hi:
            chosen = sorted(chosen, key=lambda x: -probs[x] * (0.5 + rng.random()))[:hi]
        rng.shuffle(chosen)
        return chosen

    # -- observação ----------------------------------------------------------
    def build_feed(self, aid: int, r: int, k: int) -> List[Dict[str, Any]]:
        a = self.agents[aid]
        w_rec = self.weights.get("recency_weight", 0.4)
        w_pop = self.weights.get("popularity_weight", 0.3)
        w_rel = self.weights.get("relevance_weight", 0.3)
        echo = self.weights.get("echo_chamber_strength", 0.4)
        follows = self.following.get(aid, set())
        cands = [
            p for p in self.posts.values()
            if p["kind"] in ("post", "quote", "event", "repost") and p["author_id"] != aid and p["round"] >= r - 5
            and (aid, p["id"], "like") not in self.reactions and (aid, p["id"], "comment") not in self.reactions
        ]
        if len(cands) < k:
            cand_ids = {p["id"] for p in cands}
            older = sorted(
                (p for p in self.posts.values() if p["kind"] in ("post", "quote") and p["author_id"] != aid and p["id"] not in cand_ids),
                key=lambda p: -(p["likes"] + p["comments"] * 2 + p["reposts"] * 2),
            )
            cands += older[: k * 2]
        if not cands:
            return []
        max_eng = max(1, max(p["likes"] + 2 * p["comments"] + 2 * p["reposts"] for p in cands))
        scored = []
        for p in cands:
            src = self.posts.get(p["repost_of"]) if p["kind"] == "repost" else p
            if not src:
                continue
            author = self.agents.get(src["author_id"]) if src["author_id"] else None
            rec = 1.0 / (1 + max(0, r - p["round"]))
            eng = src["likes"] + 2 * src["comments"] + 2 * src["reposts"]
            pop = math.log1p(eng) / math.log1p(max_eng)
            rel = overlap_score(a["tokens"], src["tokens"])
            s = w_rec * rec + w_pop * pop + w_rel * rel
            if p["author_id"] in follows:
                s += 0.35
            if author:
                s += 0.04 * author["activity"].get("influence_weight", 1)
                s += echo * (0.25 if author["stance"] == a["stance"] else -0.08)
            if p["kind"] == "event":
                s += 1.0
            scored.append((s, p))
        scored.sort(key=lambda x: -x[0])
        out = []
        seen = set()
        for _, p in scored:
            target = self.posts.get(p["repost_of"]) if p["kind"] == "repost" else p
            if not target or target["id"] in seen:
                continue
            seen.add(target["id"])
            out.append({"post": target, "via": p if p["kind"] == "repost" else None})
            if len(out) >= k:
                break
        return out

    def notifications(self, aid: int, r: int) -> List[Dict[str, Any]]:
        since = self.last_seen.get(aid, -1)
        mine = {p["id"] for p in self.posts.values() if p["author_id"] == aid}
        if not mine:
            return []
        notes = [
            p for p in self.posts.values()
            if p["author_id"] not in (aid, None) and p["round"] > since
            and (p["parent_id"] in mine or p["quote_of"] in mine)
        ]
        notes.sort(key=lambda p: -p["id"])
        return notes[:3]

    def memory(self, aid: int) -> List[str]:
        own = [p for p in self.posts.values() if p["author_id"] == aid and p["content"]]
        own.sort(key=lambda p: -p["id"])
        return [f"R{p['round']} {p['kind']}: {truncate(p['content'], 160)}" for p in own[:3]]

    def _fmt_post(self, p: Dict[str, Any]) -> str:
        if p["kind"] == "event":
            return f"[#{p['id']}] 📢 {'ACONTECIMENTO' if self.pt else 'NEWS EVENT'}: {truncate(p['content'], 300)}"
        author = self.agents.get(p["author_id"], {})
        extra = ""
        if p["kind"] == "quote" and p["quote_of"] in self.posts:
            q = self.posts[p["quote_of"]]
            qa = self.agents.get(q["author_id"], {})
            extra = f' (citando @{qa.get("username", "?")}: "{truncate(q["content"], 100)}")'
        votes = f"{p['likes']}↑ {p['dislikes']}↓" if self.platform == "reddit" else f"{p['likes']} likes, {p['reposts']} reposts"
        return (f"[#{p['id']}] @{author.get('username', '?')} ({author.get('name', '?')}) · {votes} · {p['comments']} comments: "
                f"\"{truncate(p['content'], 300)}\"{extra}")

    def agent_block(self, aid: int, r: int) -> Tuple[str, Dict[str, Any]]:
        a = self.agents[aid]
        k = int(self.settings.get("feed_size", 6))
        feed = self.build_feed(aid, r, k)
        notes = self.notifications(aid, r)
        mem = self.memory(aid)
        lines = [
            f"### Agent {aid} — {a['name']} (@{a['username']}) · {a['entity_type']}",
            f"Persona: {truncate(a['persona'], 700)}",
            f"Current stance: {a['stance']} | sentiment bias {a['activity'].get('sentiment_bias', 0):+.1f} | "
            f"influence {a['activity'].get('influence_weight', 1):.1f} | followers {a['followers']}",
            f"Interests: {', '.join(a['profile'].get('interested_topics', [])) or '-'}",
            "Your recent activity:" + ("".join(f"\n- {m}" for m in mem) if mem else " none"),
        ]
        if notes:
            lines.append("Notifications (replies/quotes to you):")
            for p in notes:
                lines.append("- " + self._fmt_post(p))
        lines.append("Feed:" if feed else "Feed: (empty — nothing to read yet)")
        for item in feed:
            p = item["post"]
            prefix = ""
            if item["via"]:
                via = self.agents.get(item["via"]["author_id"], {})
                prefix = f"(reposted by @{via.get('username', '?')}) "
            lines.append("- " + prefix + self._fmt_post(p))
            if self.platform == "reddit":
                kids = sorted((c for c in self.posts.values() if c["parent_id"] == p["id"]), key=lambda c: -(c["likes"] - c["dislikes"]))[:2]
                for c in kids:
                    ca = self.agents.get(c["author_id"], {})
                    lines.append(f"    ↳ [#{c['id']}] @{ca.get('username', '?')} ({c['likes']}↑): \"{truncate(c['content'], 160)}\"")
        hint = {
            "id": aid, "name": a["name"], "username": a["username"], "stance": a["stance"], "type": a["entity_type"],
            "sentiment_bias": a["activity"].get("sentiment_bias", 0), "activity": a["activity"].get("activity_level", 0.5),
            "topics": a["profile"].get("interested_topics", []),
            "feed": [self._hint_post(i["post"]) for i in feed],
            "notifications": [self._hint_post(p) for p in notes],
        }
        return "\n".join(lines), hint

    def _hint_post(self, p: Dict[str, Any]) -> Dict[str, Any]:
        a = self.agents.get(p["author_id"], {})
        return {"id": p["id"], "author_id": p["author_id"], "username": a.get("username", "noticias"),
                "author": a.get("name", ""), "content": p["content"], "likes": p["likes"], "comments": p["comments"],
                "stance": a.get("stance")}

    # -- ronda ---------------------------------------------------------------
    def run_round(self, r: int, events: List[str], ctl: SimControl) -> Dict[str, Any]:
        active = self.select_active(r)
        batch_size = int(self.settings.get("agents_batch", 3))
        batches = [active[i:i + batch_size] for i in range(0, len(active), batch_size)]
        scenario = (
            f"SCENARIO / PREDICTION CONTEXT: {truncate(self.project['requirement'], 900)}\n"
            f"PLATFORM: {self.platform}\n"
            f"SIMULATED TIME: {self.time_label(r)} (round {r + 1} of {self.config['total_rounds']})\n"
            f"HOT TOPICS: {', '.join(self.hot) or '-'}"
        )
        if events:
            scenario += "\nBREAKING NEWS THIS ROUND:\n" + "\n".join(f"- {e}" for e in events)
        stats = {"active": len(active), "batches": len(batches), "failed_batches": 0}
        first_post_id = max(self.posts) + 1 if self.posts else 0

        def do_batch(batch: List[int]):
            if ctl.stop.is_set():
                return
            with self.lock:
                blocks, hints = zip(*(self.agent_block(aid, r) for aid in batch))
            try:
                data = self.llm.chat_json(
                    prompts.actions_messages(self.platform, scenario, "\n\n".join(blocks), self.lang),
                    purpose="actions",
                    temperature=float(self.settings.get("temperature", 0.7)),
                    hints={"platform": self.platform, "round": r, "total_rounds": self.config["total_rounds"],
                           "hot_topics": self.hot, "events": events, "agents": list(hints),
                           "requirement": self.project["requirement"]},
                )
            except Exception:  # noqa: BLE001 — ronda continua com os restantes lotes
                stats["failed_batches"] += 1
                return
            decisions = data.get("decisions") if isinstance(data, dict) else data
            if isinstance(decisions, dict):
                decisions = [decisions]
            with self.lock:
                for d in decisions or []:
                    if isinstance(d, dict):
                        self.apply_decision(r, d, set(batch))
                for aid in batch:
                    self.last_seen[aid] = r

        workers = int(self.settings.get("concurrency", 4))
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            list(ex.map(do_batch, batches))

        self.record_round(r, len(active), first_post_id)
        self.update_memory(r, first_post_id)
        return stats

    def apply_decision(self, r: int, d: Dict[str, Any], allowed_agents: Set[int]) -> None:
        m = re.search(r"\d+", str(d.get("agent_id", "")))
        if not m:
            return
        aid = int(m.group())
        if aid not in allowed_agents:
            return
        a = self.agents[aid]
        acts = d.get("actions") or []
        if isinstance(acts, dict):
            acts = [acts]
        for act in acts[:3]:
            if not isinstance(act, dict):
                continue
            t = as_str(act.get("type") or act.get("action")).upper().replace(" ", "_")
            t = SYNONYMS.get(t, t)
            if t not in ALLOWED[self.platform]:
                continue
            content = as_str(act.get("content") or act.get("text"))
            sentiment = clamp(act.get("sentiment"), -1, 1, a["activity"].get("sentiment_bias", 0) * 0.5)
            pid = act.get("post_id")
            try:
                pid = int(str(pid).lstrip("#")) if pid not in (None, "") else None
            except ValueError:
                pid = None
            target = self.posts.get(pid) if pid else None
            if target and target["kind"] == "repost":
                target = self.posts.get(target["repost_of"])
                pid = target["id"] if target else None
            if t == "CREATE_POST":
                if content:
                    new = self._insert_post(r, aid, "post", content, sentiment)
                    self._action(r, aid, t, post_id=new, content=content)
            elif t == "COMMENT":
                if content and target:
                    new = self._insert_post(r, aid, "comment", content, sentiment, parent_id=target["id"])
                    self._bump(target["id"], "comments")
                    root = target
                    while root.get("parent_id") and root["parent_id"] in self.posts:
                        root = self.posts[root["parent_id"]]
                        if root["id"] != target["id"]:
                            self._bump(root["id"], "comments")
                    self.reactions.add((aid, target["id"], "comment"))
                    self._action(r, aid, t, post_id=new, target_post_id=target["id"], target_agent_id=target["author_id"], content=content)
            elif t in ("LIKE_POST", "DISLIKE_POST"):
                kind = "like" if t == "LIKE_POST" else "dislike"
                if target and target["author_id"] != aid and (aid, target["id"], kind) not in self.reactions:
                    self.reactions.add((aid, target["id"], kind))
                    self.db.execute(
                        "INSERT OR IGNORE INTO reactions (simulation_id, platform, agent_id, post_id, kind) VALUES (?,?,?,?,?)",
                        (self.sim_id, self.platform, aid, target["id"], kind),
                    )
                    self._bump(target["id"], "likes" if kind == "like" else "dislikes")
                    self._action(r, aid, t, target_post_id=target["id"], target_agent_id=target["author_id"])
            elif t == "REPOST":
                if target and target["author_id"] != aid and target["kind"] in ("post", "quote", "event"):
                    new = self._insert_post(r, aid, "repost", "", 0, repost_of=target["id"])
                    self._bump(target["id"], "reposts")
                    self._action(r, aid, t, post_id=new, target_post_id=target["id"], target_agent_id=target["author_id"])
            elif t == "QUOTE_POST":
                if content and target:
                    new = self._insert_post(r, aid, "quote", content, sentiment, quote_of=target["id"])
                    self._bump(target["id"], "reposts")
                    self._action(r, aid, t, post_id=new, target_post_id=target["id"], target_agent_id=target["author_id"], content=content)
            elif t == "FOLLOW":
                uname = as_str(act.get("username") or act.get("user") or "").lstrip("@").lower()
                tid = self.by_username.get(uname)
                if tid is None and act.get("agent_id") not in (None, ""):
                    try:
                        tid = int(act.get("agent_id"))
                    except (TypeError, ValueError):
                        tid = None
                if tid in self.agents and tid != aid and tid not in self.following.get(aid, set()):
                    self.following.setdefault(aid, set()).add(tid)
                    self.db.execute(
                        "INSERT OR IGNORE INTO follows (simulation_id, platform, follower_id, followee_id, round) VALUES (?,?,?,?,?)",
                        (self.sim_id, self.platform, aid, tid, r),
                    )
                    self.db.execute("UPDATE agents SET followers = followers + 1 WHERE id=?", (tid,))
                    self.agents[tid]["followers"] += 1
                    self._action(r, aid, t, target_agent_id=tid)
            elif t == "DO_NOTHING":
                self._action(r, aid, t)
        stance = as_str(d.get("stance")).lower()
        if stance in STANCES:
            if stance != a["stance"]:
                a["stance"] = stance
                self.db.update("agents", aid, {"stance": stance})
            self.db.execute(
                "INSERT OR REPLACE INTO stance_log (simulation_id, platform, round, agent_id, stance) VALUES (?,?,?,?,?)",
                (self.sim_id, self.platform, r, aid, stance),
            )

    def record_round(self, r: int, active: int, first_post_id: int) -> None:
        counts = {row["action_type"]: row["n"] for row in self.db.query(
            "SELECT action_type, COUNT(*) n FROM actions WHERE simulation_id=? AND platform=? AND round=? GROUP BY action_type",
            (self.sim_id, self.platform, r),
        )}
        sents = [p["sentiment"] for p in self.posts.values() if p["round"] == r and p["author_id"] and p["content"]]
        self.db.execute(
            "INSERT OR REPLACE INTO rounds (simulation_id, platform, round, sim_time, active_agents, actions, posts, comments, likes, reposts, avg_sentiment) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.sim_id, self.platform, r, self.time_label(r), active, sum(v for k, v in counts.items() if k != "EVENT"),
             counts.get("CREATE_POST", 0), counts.get("COMMENT", 0),
             counts.get("LIKE_POST", 0) + counts.get("DISLIKE_POST", 0), counts.get("REPOST", 0) + counts.get("QUOTE_POST", 0),
             round(sum(sents) / len(sents), 3) if sents else None),
        )

    def update_memory(self, r: int, first_post_id: int) -> None:
        """Memória temporal dinâmica: acontecimentos da ronda viram factos no grafo."""
        label = "Twitter" if self.platform == "twitter" else "Reddit"
        when = self.time_label(r)
        for p in [p for pid, p in self.posts.items() if pid >= first_post_id and p["author_id"] and p["content"]]:
            a = self.agents.get(p["author_id"])
            if not a or not a.get("entity_id"):
                continue
            snippet = truncate(p["content"], 220)
            targets: List[Tuple[int, str, str]] = []
            ref = self.posts.get(p["parent_id"] or p["quote_of"] or -1)
            if ref and ref.get("author_id") in self.agents:
                ta = self.agents[ref["author_id"]]
                if ta.get("entity_id") and ta["entity_id"] != a["entity_id"]:
                    verb = "respondeu a" if self.pt else "replied to"
                    if p["kind"] == "quote":
                        verb = "citou" if self.pt else "quoted"
                    targets.append((ta["entity_id"], "REPLIED_TO" if p["kind"] == "comment" else "QUOTED",
                                    f"[{label} R{r + 1}, {when}] {a['name']} {verb} {ta['name']}: «{snippet}»"))
            norm_c = " " + norm_name(p["content"]) + " "
            for key, eid, ename in self.entity_names:
                if eid != a["entity_id"] and f" {key} " in norm_c and all(t[0] != eid for t in targets):
                    verb = "mencionou" if self.pt else "mentioned"
                    targets.append((eid, "MENTIONED", f"[{label} R{r + 1}, {when}] {a['name']} {verb} {ename}: «{snippet}»"))
                    if len(targets) >= 3:
                        break
            for tid, rtype, fact in targets:
                self.merger.add_relation_ids(a["entity_id"], tid, rtype, fact, sim_round=r, valid_at=when,
                                             weight=1 + p["likes"] * 0.1)


# ---------------------------------------------------------------------------
# Consultas para a interface e para o ReportAgent
# ---------------------------------------------------------------------------


def feed(core: Core, simulation_id: str, platform: str, limit: int = 60, after_id: int = 0, sort: str = "new") -> List[Dict[str, Any]]:
    order = "p.id DESC" if sort == "new" else "(p.likes + 2*p.comments + 2*p.reposts) DESC, p.id DESC"
    rows = core.db.query(
        "SELECT p.*, a.name AS author_name, a.username, a.entity_type, a.stance AS author_stance "
        "FROM posts p LEFT JOIN agents a ON a.id=p.author_id "
        f"WHERE p.simulation_id=? AND p.platform=? AND p.parent_id IS NULL AND p.id>? ORDER BY {order} LIMIT ?",
        (simulation_id, platform, after_id, limit),
    )
    ids = [r["id"] for r in rows]
    refs = {r["repost_of"] or r["quote_of"] for r in rows if r["repost_of"] or r["quote_of"]}
    ref_map = {}
    if refs:
        q = ",".join("?" for _ in refs)
        for x in core.db.query(
            f"SELECT p.id, p.content, p.likes, p.kind, a.name AS author_name, a.username FROM posts p LEFT JOIN agents a ON a.id=p.author_id WHERE p.id IN ({q})",
            tuple(refs),
        ):
            ref_map[x["id"]] = x
    comments: Dict[int, List[Dict[str, Any]]] = {}
    if ids:
        q = ",".join("?" for _ in ids)
        for c in core.db.query(
            f"SELECT p.id, p.parent_id, p.content, p.likes, p.dislikes, p.sentiment, p.round, a.name AS author_name, a.username "
            f"FROM posts p LEFT JOIN agents a ON a.id=p.author_id WHERE p.parent_id IN ({q}) ORDER BY p.id",
            tuple(ids),
        ):
            comments.setdefault(c["parent_id"], []).append(c)
    for r in rows:
        r["ref"] = ref_map.get(r["repost_of"] or r["quote_of"])
        r["replies"] = comments.get(r["id"], [])[:6]
    return rows


def timeline(core: Core, simulation_id: str) -> Dict[str, Any]:
    rounds = core.db.query("SELECT * FROM rounds WHERE simulation_id=? ORDER BY round, platform", (simulation_id,))
    stance = core.db.query(
        "SELECT round, stance, COUNT(*) n FROM stance_log WHERE simulation_id=? GROUP BY round, stance ORDER BY round",
        (simulation_id,),
    )
    events = core.db.query("SELECT id, round, kind, content, applied FROM events WHERE simulation_id=? ORDER BY round, id", (simulation_id,))
    return {"rounds": rounds, "stance": stance, "events": events}


def agent_stats(core: Core, simulation_id: str, limit: int = 15) -> List[Dict[str, Any]]:
    return core.db.query(
        "SELECT a.id, a.name, a.username, a.entity_type, a.stance, a.followers, a.kind, "
        "(SELECT COUNT(*) FROM posts p WHERE p.author_id=a.id AND p.kind IN ('post','quote')) AS posts, "
        "(SELECT COUNT(*) FROM posts p WHERE p.author_id=a.id AND p.kind='comment') AS comments, "
        "(SELECT COALESCE(SUM(p.likes + 2*p.reposts + p.comments),0) FROM posts p WHERE p.author_id=a.id) AS engagement "
        "FROM agents a WHERE a.simulation_id=? ORDER BY engagement DESC, posts DESC LIMIT ?",
        (simulation_id, limit),
    )


def stats_text(core: Core, simulation_id: str, pt: bool = True) -> str:
    """Resumo quantitativo da simulação (usado pelo ReportAgent e pela interface)."""
    sim = core.db.one("SELECT * FROM simulations WHERE id=?", (simulation_id,))
    config = loads(sim["config_json"], {}) or {}
    lines = []
    totals = core.db.query(
        "SELECT platform, COUNT(*) n, SUM(kind='post') posts, SUM(kind='comment') comments, SUM(kind IN ('repost','quote')) shares, "
        "SUM(likes) likes, AVG(CASE WHEN author_id IS NOT NULL AND content<>'' THEN sentiment END) sent "
        "FROM posts WHERE simulation_id=? GROUP BY platform",
        (simulation_id,),
    )
    n_agents = core.db.scalar("SELECT COUNT(*) FROM agents WHERE simulation_id=?", (simulation_id,), 0)
    if pt:
        lines.append(f"- Rondas executadas: {sim['current_round']} de {sim['total_rounds']} "
                     f"({config.get('minutes_per_round', '?')} min simulados por ronda); agentes: {n_agents}")
    else:
        lines.append(f"- Rounds run: {sim['current_round']} of {sim['total_rounds']} ({config.get('minutes_per_round', '?')} simulated min/round); agents: {n_agents}")
    for t in totals:
        s = t["sent"] if t["sent"] is not None else 0
        if pt:
            lines.append(f"- {t['platform']}: {t['posts'] or 0} publicações, {t['comments'] or 0} comentários, "
                         f"{t['shares'] or 0} partilhas/citações, {t['likes'] or 0} gostos; sentimento médio {s:+.2f}")
        else:
            lines.append(f"- {t['platform']}: {t['posts'] or 0} posts, {t['comments'] or 0} comments, {t['shares'] or 0} shares, "
                         f"{t['likes'] or 0} likes; mean sentiment {s:+.2f}")
    rounds = core.db.query(
        "SELECT round, AVG(avg_sentiment) s, SUM(actions) a FROM rounds WHERE simulation_id=? GROUP BY round ORDER BY round",
        (simulation_id,),
    )
    if rounds:
        series = ", ".join(f"R{x['round'] + 1}:{(x['s'] or 0):+.2f}" for x in rounds)
        acts = ", ".join(f"R{x['round'] + 1}:{x['a'] or 0}" for x in rounds)
        lines.append(("- Sentimento médio por ronda: " if pt else "- Mean sentiment by round: ") + series)
        lines.append(("- Acções por ronda: " if pt else "- Actions by round: ") + acts)
    first_r = core.db.scalar("SELECT MIN(round) FROM stance_log WHERE simulation_id=?", (simulation_id,))
    last_r = core.db.scalar("SELECT MAX(round) FROM stance_log WHERE simulation_id=?", (simulation_id,))
    agents = core.db.query("SELECT stance, activity_json FROM agents WHERE simulation_id=?", (simulation_id,))
    init = {}
    cur = {}
    for a in agents:
        s0 = loads(a["activity_json"], {}).get("initial_stance", a["stance"])
        init[s0] = init.get(s0, 0) + 1
        cur[a["stance"]] = cur.get(a["stance"], 0) + 1
    fmt = lambda d: ", ".join(f"{k}={v}" for k, v in sorted(d.items()))  # noqa: E731
    lines.append(("- Posições iniciais dos agentes: " if pt else "- Initial agent stances: ") + fmt(init))
    lines.append(("- Posições finais dos agentes: " if pt else "- Final agent stances: ") + fmt(cur))
    changed = core.db.scalar(
        "SELECT COUNT(*) FROM agents WHERE simulation_id=? AND stance <> COALESCE(json_extract(activity_json,'$.initial_stance'), stance)",
        (simulation_id,), 0,
    )
    lines.append((f"- Agentes que mudaram de posição: {changed}" if pt else f"- Agents who changed stance: {changed}"))
    top = core.db.query(
        "SELECT p.platform, p.round, p.content, p.likes, p.comments, p.reposts, a.name, a.username FROM posts p "
        "JOIN agents a ON a.id=p.author_id WHERE p.simulation_id=? AND p.content<>'' "
        "ORDER BY (p.likes + 2*p.comments + 2*p.reposts) DESC LIMIT 5",
        (simulation_id,),
    )
    if top:
        lines.append("- " + ("Publicações com mais envolvimento:" if pt else "Most engaging posts:"))
        for p in top:
            if pt:
                lines.append(f"  - [{p['platform']} R{p['round'] + 1}] @{p['username']} ({p['likes']} gostos, {p['comments']} coment., "
                             f"{p['reposts']} partilhas): «{truncate(p['content'], 200)}»")
            else:
                lines.append(f"  - [{p['platform']} R{p['round'] + 1}] @{p['username']} ({p['likes']} likes, {p['comments']} comments, "
                             f"{p['reposts']} shares): “{truncate(p['content'], 200)}”")
    ag = agent_stats(core, simulation_id, 5)
    if ag:
        lines.append("- " + ("Agentes mais influentes (envolvimento gerado):" if pt else "Most influential agents (engagement):"))
        for a in ag:
            if pt:
                lines.append(f"  - {a['name']} (@{a['username']}, {a['entity_type']}, posição final {a['stance']}): "
                             f"{a['posts']} publicações, {a['comments']} comentários, envolvimento {a['engagement']}")
            else:
                lines.append(f"  - {a['name']} (@{a['username']}, {a['entity_type']}, final stance {a['stance']}): "
                             f"{a['posts']} posts, {a['comments']} comments, engagement {a['engagement']}")
    events = core.db.query("SELECT round, kind, content FROM events WHERE simulation_id=? AND applied=1 ORDER BY round", (simulation_id,))
    for e in events:
        lines.append(f"- {'Evento' if pt else 'Event'} ({e['kind']}) R{e['round'] + 1}: {truncate(e['content'], 200)}")
    return "\n".join(lines)
