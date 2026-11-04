"""utils/gantt_db.py — data access for the project Gantt (GANTT_MIGRATION_SQL).

Pure logic (parsing, months↔dates, progress) lives in utils/gantt.py.
"""

from __future__ import annotations

import datetime as _dt

from core.supabase_client import supabase
from utils.gantt import GanttRow


def available() -> bool:
    try:
        supabase.table("gantt_items").select("id").limit(1).execute()
        return True
    except Exception:
        return False


def _d(v) -> _dt.date | None:
    if not v:
        return None
    if isinstance(v, _dt.date):
        return v
    try:
        return _dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def list_items(project_id: int) -> list[dict]:
    rows = (supabase.table("gantt_items").select("*").eq("project_id", project_id)
            .order("sort_order").order("code").execute().data or [])
    for r in rows:
        r["start_date"], r["end_date"] = _d(r.get("start_date")), _d(r.get("end_date"))
    return rows


def get_item(item_id: int) -> dict | None:
    rows = supabase.table("gantt_items").select("*").eq("id", item_id).limit(1).execute().data
    return rows[0] if rows else None


def projects_with_gantt() -> dict[int, int]:
    """{project_id: number of items}."""
    out: dict[int, int] = {}
    for r in supabase.table("gantt_items").select("project_id").execute().data or []:
        out[r["project_id"]] = out.get(r["project_id"], 0) + 1
    return out


def linked_tasks(project_id: int) -> list[dict]:
    rows = (supabase.table("tasks")
            .select("id, name, status, deadline, owner_email, deliverable_id, gantt_item_id")
            .eq("project_id", project_id).eq("is_archived", False)
            .not_.is_("gantt_item_id", "null").execute().data or [])
    for r in rows:
        r["deadline"] = _d(r.get("deadline"))
    return rows


def linked_deliverables(project_id: int) -> list[dict]:
    return (supabase.table("deliverables").select("id, name, status, deadline, gantt_item_id")
            .eq("project_id", project_id).eq("is_archived", False)
            .not_.is_("gantt_item_id", "null").execute().data or [])


def _payload(project_id: int, r: GanttRow) -> dict:
    return {
        "project_id": project_id, "code": r.code, "name": r.title, "kind": r.kind,
        "start_date": r.start.isoformat() if r.start else None,
        "end_date": r.end.isoformat() if r.end else None,
        "start_month": r.start_month, "end_month": r.end_month,
        "lead": r.lead, "sort_order": r.order,
    }


def import_items(project_id: int, rows: list[GanttRow],
                 remove_missing: bool = False) -> dict[str, int]:
    """Insert or update the items by code (two bulk upserts: rows, then their
    parents). Items missing from the file stay unless ``remove_missing`` (the
    linked tasks only lose the link: FK on delete set null)."""
    existing = {r["code"]: r["id"] for r in (supabase.table("gantt_items")
                .select("id, code").eq("project_id", project_id).execute().data or [])}
    payload = [_payload(project_id, r) for r in rows]
    res = supabase.table("gantt_items").upsert(payload, on_conflict="project_id,code").execute()
    ids = {r["code"]: r["id"] for r in (res.data or [])}
    if len(ids) != len(rows):
        raise RuntimeError("the database did not return every imported item")
    parents = [{**p, "parent_id": ids.get(r.parent_code) if r.parent_code else None}
               for p, r in zip(payload, rows)]
    supabase.table("gantt_items").upsert(parents, on_conflict="project_id,code").execute()
    removed = 0
    if remove_missing:
        gone = [i for c, i in existing.items() if c not in ids]
        if gone:
            supabase.table("gantt_items").delete().in_("id", gone).execute()
            removed = len(gone)
    return {"inserted": sum(1 for r in rows if r.code not in existing),
            "updated": sum(1 for r in rows if r.code in existing), "removed": removed}


def delete_gantt(project_id: int) -> None:
    supabase.table("gantt_items").delete().eq("project_id", project_id).execute()


def link_many(table: str, pairs: list[tuple[int, int | None]]) -> int:
    """[(row id, gantt item id | None)] — returns how many rows changed."""
    if table not in ("tasks", "deliverables"):
        raise ValueError(table)
    n = 0
    for row_id, item_id in pairs:
        res = supabase.table(table).update({"gantt_item_id": item_id}).eq("id", row_id).execute()
        n += len(res.data or [])
    return n


def transfer(project: dict, items: list[dict], owners: dict, deliverable_id: int | None,
             supervisor: str | None, prefix_code: bool, me: str | None,
             deliverable_type: str | None) -> dict[str, int]:
    """Create the chosen Gantt items as work linked to them.

    task → task (deadline = end of the item; numbered E.n.m by the database
    trigger), deliverable → deliverable. WPs and milestones stay plan-only.
    """
    from db import log_status_change
    from utils import codes as K

    pid = project["id"]
    out = {"tasks": 0, "deliverables": 0}
    new_tasks, new_delivs = [], []
    for it in items:
        name = f"{it['code']} {it['name']}" if prefix_code else it["name"]
        due = it.get("end_date")
        due = due.isoformat() if isinstance(due, _dt.date) else due
        note = f"From the project Gantt: {it['code']}"
        if it.get("start_month") and it.get("end_month"):
            note += f" · M{it['start_month']}–M{it['end_month']}"
        if it.get("lead"):
            note += f" · lead: {it['lead']}"
        owner = owners.get(it["id"]) or me
        if it["kind"] == "task":
            new_tasks.append({
                "project_id": pid, "deliverable_id": deliverable_id, "name": name,
                "owner_email": owner, "supervisor_email": supervisor,
                "status": "Not started", "priority": "medium", "deadline": due,
                "notes": note, "sort_order": 999, "gantt_item_id": it["id"],
            })
        elif it["kind"] == "deliverable":
            new_delivs.append({
                "project_id": pid, "name": name, "type": deliverable_type,
                "status": "Not started", "deadline": due, "owner_email": owner,
                "supervisor_email": supervisor, "description": note,
                "gantt_item_id": it["id"],
            })
    if new_delivs:
        res = supabase.table("deliverables").insert(new_delivs).execute()
        out["deliverables"] = len(res.data or [])
    if new_tasks:
        res = supabase.table("tasks").insert(new_tasks).execute()
        out["tasks"] = len(res.data or [])
        for t in res.data or []:
            log_status_change("task", t["id"], pid, None, "Not started", me)
    if new_tasks or new_delivs:
        K.resync_project(pid)
    return out
