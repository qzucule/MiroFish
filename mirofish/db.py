"""Armazenamento local em SQLite (substitui o Zep Cloud e os ficheiros do OASIS).

Uma única base de dados ``mirofish.db`` guarda projectos, documentos,
grafo de conhecimento (entidades + factos temporais), simulações,
publicações, acções, relatórios e conversas.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    requirement TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'pt-PT',
    status TEXT NOT NULL DEFAULT 'created',
    ontology_json TEXT,
    summary TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    text TEXT NOT NULL,
    chars INTEGER NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    extracted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    simulation_id TEXT,
    name TEXT NOT NULL,
    norm_name TEXT NOT NULL,
    type TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    attributes_json TEXT NOT NULL DEFAULT '{}',
    mentions INTEGER NOT NULL DEFAULT 1,
    origin TEXT NOT NULL DEFAULT 'document',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_entities_project ON entities(project_id, norm_name);

CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    simulation_id TEXT,
    source_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    type TEXT NOT NULL,
    fact TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1,
    origin TEXT NOT NULL DEFAULT 'document',
    sim_round INTEGER,
    valid_at TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_relations_project ON relations(project_id, simulation_id);

CREATE TABLE IF NOT EXISTS simulations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'created',
    params_json TEXT NOT NULL DEFAULT '{}',
    config_json TEXT,
    current_round INTEGER NOT NULL DEFAULT 0,
    total_rounds INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);

CREATE TABLE IF NOT EXISTS agents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    entity_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'entity',
    username TEXT NOT NULL,
    name TEXT NOT NULL,
    entity_type TEXT NOT NULL DEFAULT 'Person',
    bio TEXT NOT NULL DEFAULT '',
    persona TEXT NOT NULL DEFAULT '',
    profile_json TEXT NOT NULL DEFAULT '{}',
    activity_json TEXT NOT NULL DEFAULT '{}',
    stance TEXT NOT NULL DEFAULT 'neutral',
    followers INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_agents_sim ON agents(simulation_id);

CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    round INTEGER NOT NULL,
    sim_time TEXT NOT NULL,
    author_id INTEGER,
    parent_id INTEGER,
    quote_of INTEGER,
    repost_of INTEGER,
    kind TEXT NOT NULL DEFAULT 'post',
    content TEXT NOT NULL DEFAULT '',
    likes INTEGER NOT NULL DEFAULT 0,
    dislikes INTEGER NOT NULL DEFAULT 0,
    reposts INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    sentiment REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_posts_sim ON posts(simulation_id, platform, round);

CREATE TABLE IF NOT EXISTS reactions (
    simulation_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    agent_id INTEGER NOT NULL,
    post_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (simulation_id, agent_id, post_id, kind)
);

CREATE TABLE IF NOT EXISTS follows (
    simulation_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    follower_id INTEGER NOT NULL,
    followee_id INTEGER NOT NULL,
    round INTEGER NOT NULL,
    PRIMARY KEY (simulation_id, platform, follower_id, followee_id)
);

CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    round INTEGER NOT NULL,
    sim_time TEXT NOT NULL,
    agent_id INTEGER,
    action_type TEXT NOT NULL,
    post_id INTEGER,
    target_post_id INTEGER,
    target_agent_id INTEGER,
    content TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_actions_sim ON actions(simulation_id, platform, round);

CREATE TABLE IF NOT EXISTS stance_log (
    simulation_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    round INTEGER NOT NULL,
    agent_id INTEGER NOT NULL,
    stance TEXT NOT NULL,
    PRIMARY KEY (simulation_id, platform, round, agent_id)
);

CREATE TABLE IF NOT EXISTS rounds (
    simulation_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    round INTEGER NOT NULL,
    sim_time TEXT NOT NULL,
    active_agents INTEGER NOT NULL DEFAULT 0,
    actions INTEGER NOT NULL DEFAULT 0,
    posts INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    reposts INTEGER NOT NULL DEFAULT 0,
    avg_sentiment REAL,
    PRIMARY KEY (simulation_id, platform, round)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    round INTEGER NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    applied INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'running',
    title TEXT,
    outline_json TEXT,
    markdown TEXT,
    log_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    created_at REAL NOT NULL,
    finished_at REAL
);

CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    target TEXT NOT NULL,
    agent_id INTEGER,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS interviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id TEXT NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'user',
    agent_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT,
    result_json TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_jobs_ref ON jobs(ref_id, kind);

CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    ms INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
"""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def now() -> float:
    return time.time()


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: Optional[str], default: Any = None) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


class Database:
    """Ligação por thread + bloqueio de escrita global (SQLite em modo WAL)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        with self._write_lock:
            conn = self.conn()
            conn.executescript(SCHEMA)
            self._migrate(conn)
            conn.commit()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Migrações aditivas para bases de dados de versões anteriores."""
        cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
        if "source_json" not in cols:
            conn.execute("ALTER TABLE documents ADD COLUMN source_json TEXT")

    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=60, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=60000")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    # -- leitura -----------------------------------------------------------
    def query(self, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
        cur = self.conn().execute(sql, tuple(params))
        return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
        cur = self.conn().execute(sql, tuple(params))
        row = cur.fetchone()
        return dict(row) if row else None

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        cur = self.conn().execute(sql, tuple(params))
        row = cur.fetchone()
        if not row or row[0] is None:
            return default
        return row[0]

    # -- escrita -----------------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._write_lock:
            conn = self.conn()
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return cur.lastrowid if cur.lastrowid is not None else cur.rowcount

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._write_lock:
            conn = self.conn()
            conn.executemany(sql, [tuple(r) for r in rows])
            conn.commit()

    def insert(self, table: str, values: Dict[str, Any]) -> Any:
        cols = list(values.keys())
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
        rowid = self.execute(sql, [values[c] for c in cols])
        return values.get("id", rowid)

    def update(self, table: str, key: Any, values: Dict[str, Any], key_col: str = "id") -> None:
        if not values:
            return
        sets = ", ".join(f"{c} = ?" for c in values)
        self.execute(f"UPDATE {table} SET {sets} WHERE {key_col} = ?", [*values.values(), key])

    def transaction(self):
        """Contexto para várias escritas atómicas."""
        db = self

        class _Tx:
            def __enter__(self_inner):
                db._write_lock.acquire()
                return db.conn()

            def __exit__(self_inner, exc_type, exc, tb):
                try:
                    if exc_type is None:
                        db.conn().commit()
                    else:
                        db.conn().rollback()
                finally:
                    db._write_lock.release()
                return False

        return _Tx()
