"""Projectos e documentos-semente."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core import Core
from ..db import loads, new_id, now
from ..parsing import parse_bytes


def create_project(core: Core, name: str, requirement: str, files: Iterable[Tuple[str, bytes]] = (),
                   text: str = "", language: Optional[str] = None) -> str:
    pid = new_id("proj")
    lang = language or core.settings.get("content_language", "pt-PT")
    core.db.insert("projects", {
        "id": pid, "name": (name or "Projecto sem nome").strip()[:200], "requirement": (requirement or "").strip(),
        "language": lang, "status": "created", "created_at": now(), "updated_at": now(),
    })
    add_documents(core, pid, files, text)
    return pid


def add_documents(core: Core, project_id: str, files: Iterable[Tuple[str, bytes]] = (), text: str = "") -> List[Dict[str, Any]]:
    added = []
    errors = []
    anonymize = bool(core.settings.get("anonymize_authors", True))
    for filename, data in files:
        try:
            content = parse_bytes(filename, data, anonymize=anonymize)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{filename}: {exc}")
            continue
        if not content.strip():
            errors.append(f"{filename}: sem texto extraível (PDF digitalizado?)")
            continue
        did = new_id("doc")
        core.db.insert("documents", {"id": did, "project_id": project_id, "filename": filename,
                                     "text": content, "chars": len(content), "created_at": now()})
        added.append({"id": did, "filename": filename, "chars": len(content)})
    if text and text.strip():
        did = new_id("doc")
        core.db.insert("documents", {"id": did, "project_id": project_id, "filename": "texto-colado.txt",
                                     "text": text.strip(), "chars": len(text.strip()), "created_at": now()})
        added.append({"id": did, "filename": "texto-colado.txt", "chars": len(text.strip())})
    if added:
        core.db.update("projects", project_id, {"updated_at": now()})
    if errors and not added:
        raise ValueError("; ".join(errors))
    for e in errors:
        added.append({"error": e})
    return added


def get_project(core: Core, project_id: str) -> Optional[Dict[str, Any]]:
    p = core.db.one("SELECT * FROM projects WHERE id=?", (project_id,))
    if not p:
        return None
    p["ontology"] = loads(p.pop("ontology_json"), None)
    p["documents"] = core.db.query(
        "SELECT id, filename, chars, created_at, source_json FROM documents WHERE project_id=? ORDER BY created_at", (project_id,)
    )
    for d in p["documents"]:
        d["source"] = loads(d.pop("source_json"), None)
    p["stats"] = {
        "entities": core.db.scalar("SELECT COUNT(*) FROM entities WHERE project_id=? AND origin='document'", (project_id,), 0),
        "relations": core.db.scalar("SELECT COUNT(*) FROM relations WHERE project_id=? AND origin='document'", (project_id,), 0),
        "chunks": core.db.scalar("SELECT COUNT(*) FROM chunks WHERE project_id=?", (project_id,), 0),
        "pending_documents": core.db.scalar(
            "SELECT COUNT(*) FROM documents d WHERE d.project_id=? AND NOT EXISTS "
            "(SELECT 1 FROM chunks c WHERE c.document_id=d.id AND c.extracted=1)", (project_id,), 0),
        "simulations": core.db.scalar("SELECT COUNT(*) FROM simulations WHERE project_id=?", (project_id,), 0),
    }
    p["simulations"] = core.db.query(
        "SELECT id, name, status, current_round, total_rounds, created_at FROM simulations WHERE project_id=? ORDER BY created_at DESC",
        (project_id,),
    )
    return p


def list_projects(core: Core) -> List[Dict[str, Any]]:
    rows = core.db.query(
        "SELECT p.id, p.name, p.requirement, p.status, p.language, p.created_at, p.updated_at, "
        "(SELECT COUNT(*) FROM documents d WHERE d.project_id=p.id) AS documents, "
        "(SELECT COUNT(*) FROM entities e WHERE e.project_id=p.id AND e.origin='document') AS entities, "
        "(SELECT COUNT(*) FROM simulations s WHERE s.project_id=p.id) AS simulations "
        "FROM projects p ORDER BY p.updated_at DESC"
    )
    return rows


def update_project(core: Core, project_id: str, values: Dict[str, Any]) -> None:
    allowed = {k: v for k, v in values.items() if k in ("name", "requirement", "language")}
    if allowed:
        allowed["updated_at"] = now()
        core.db.update("projects", project_id, allowed)


def delete_project(core: Core, project_id: str) -> None:
    with core.db.transaction() as conn:
        sims = [r[0] for r in conn.execute("SELECT id FROM simulations WHERE project_id=?", (project_id,)).fetchall()]
        for sid in sims:
            for table in ("reactions", "follows", "stance_log", "rounds"):
                conn.execute(f"DELETE FROM {table} WHERE simulation_id=?", (sid,))
        conn.execute("DELETE FROM projects WHERE id=?", (project_id,))


def delete_document(core: Core, project_id: str, doc_id: str) -> None:
    core.db.execute("DELETE FROM documents WHERE id=? AND project_id=?", (doc_id, project_id))
    core.db.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
