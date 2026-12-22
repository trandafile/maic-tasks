"""utils/effort_db.py — data access for proposals and effort planning
(EFFORT_MIGRATION_SQL). Pure logic in utils/effort.py."""

from __future__ import annotations

from core.supabase_client import supabase
from utils.effort import cell_operations

_PROPOSAL_FIELDS = {
    "name", "acronym", "programme", "role", "status", "success_probability",
    "submission_date", "expected_start", "duration_months", "budget_eur", "notes",
    "project_id", "is_archived",
}


def available() -> bool:
    try:
        supabase.table("effort_plan").select("id").limit(1).execute()
        supabase.table("users").select("is_staff, annual_capacity_hours").limit(1).execute()
        return True
    except Exception:
        return False


def _all(table: str, select: str = "*", **eq) -> list[dict]:
    """Every row (PostgREST returns at most 1000 per request: page through)."""
    out, start = [], 0
    while True:
        q = supabase.table(table).select(select)
        for k, v in eq.items():
            q = q.eq(k, v)
        chunk = q.order("id").range(start, start + 999).execute().data or []
        out += chunk
        if len(chunk) < 1000:
            return out
        start += 1000


def get_plan() -> list[dict]:
    return _all("effort_plan")


def get_proposals(include_archived: bool = False) -> list[dict]:
    rows = _all("proposals")
    return rows if include_archived else [r for r in rows if not r.get("is_archived")]


def save_proposal(payload: dict, proposal_id: int | None = None) -> tuple[bool, str, dict | None]:
    data = {k: v for k, v in payload.items() if k in _PROPOSAL_FIELDS}
    try:
        if proposal_id:
            res = supabase.table("proposals").update(data).eq("id", proposal_id).execute()
        else:
            res = supabase.table("proposals").insert(data).execute()
    except Exception as exc:
        return False, str(exc), None
    if not res.data:
        return False, "No row was written.", None
    return True, "Saved.", res.data[0]


def save_cells(cells: list[tuple], by: str | None = None) -> tuple[bool, str]:
    """Write [(email, 'project'|'proposal', item_id, year, hours)], leaving
    every other allocation as it is. Zero hours remove the allocation."""
    delete, update, insert = cell_operations(get_plan(), cells)
    try:
        for row_id, hours in update:
            res = supabase.table("effort_plan").update(
                {"hours": hours, "updated_by_email": by}).eq("id", row_id).execute()
            if not res.data:
                return False, "An allocation was changed elsewhere: reload the page."
        if insert:
            supabase.table("effort_plan").insert(
                [{**r, "updated_by_email": by} for r in insert]).execute()
        if delete:
            supabase.table("effort_plan").delete().in_("id", delete).execute()
    except Exception as exc:
        return False, f"Not everything was saved: {exc}"
    return True, f"{len(delete) + len(update) + len(insert)} allocation(s) saved."


def save_project_period(project_id: int, start, end) -> tuple[bool, str]:
    """Start and end dates of a project (the ones of Admin Panel → Projects)."""
    try:
        res = supabase.table("projects").update(
            {"start_date": start.isoformat(), "end_date": end.isoformat()}
        ).eq("id", project_id).execute()
    except Exception as exc:
        return False, str(exc)
    return (True, "Period saved.") if res.data else (False, "No row was written.")


def move_proposal_plan_to_project(proposal_id: int, project_id: int) -> tuple[bool, str]:
    """When a proposal is granted: its allocations become the project's
    (rows already planned on the project for the same person/year are summed)."""
    rows = [r for r in get_plan() if r.get("proposal_id") == proposal_id]
    have = {(r["user_email"], r["year"]): r for r in get_plan() if r.get("project_id") == project_id}
    try:
        for r in rows:
            k = (r["user_email"], r["year"])
            if k in have:
                tot = float(have[k]["hours"] or 0) + float(r["hours"] or 0)
                supabase.table("effort_plan").update({"hours": tot}).eq("id", have[k]["id"]).execute()
                supabase.table("effort_plan").delete().eq("id", r["id"]).execute()
            else:
                supabase.table("effort_plan").update(
                    {"project_id": project_id, "proposal_id": None}).eq("id", r["id"]).execute()
        supabase.table("proposals").update(
            {"project_id": project_id, "status": "Granted"}).eq("id", proposal_id).execute()
    except Exception as exc:
        return False, str(exc)
    return True, f"{len(rows)} allocation(s) moved to the project."


def update_people(changes: list[tuple[str, dict]]) -> int:
    """[(email, {is_staff, annual_capacity_hours})] → rows updated."""
    n = 0
    for email, data in changes:
        res = supabase.table("users").update(data).eq("email", email).execute()
        n += len(res.data or [])
    return n


def get_reported_manual() -> list[dict] | None:
    """Yearly reported hours entered by hand; None when the table is missing."""
    try:
        return _all_keyed("effort_reported")
    except Exception:
        return None


def _all_keyed(table: str) -> list[dict]:
    out, start = [], 0
    while True:
        chunk = (supabase.table(table).select("*").order("user_email").order("project_id")
                 .order("year").range(start, start + 999).execute().data or [])
        out += chunk
        if len(chunk) < 1000:
            return out
        start += 1000


def save_reported_manual(year: int, changes: list[tuple[str, int, float | None]],
                         by: str | None = None) -> tuple[bool, str]:
    """[(email, project_id, hours)] for one year: hours > 0 are written, empty
    or zero removes the row."""
    try:
        for email, pid, hours in changes:
            if hours:
                supabase.table("effort_reported").upsert(
                    {"user_email": email, "project_id": pid, "year": int(year),
                     "hours": float(hours), "updated_by_email": by},
                    on_conflict="user_email,project_id,year").execute()
            else:
                (supabase.table("effort_reported").delete().eq("user_email", email)
                 .eq("project_id", pid).eq("year", int(year)).execute())
    except Exception as exc:
        return False, str(exc)
    return True, f"{len(changes)} row(s) saved."


def get_timesheets_for_projects(project_ids: list[int]) -> tuple[list[dict], list[dict]]:
    """(timesheets, activities) of the given projects, for planned-vs-reported."""
    if not project_ids:
        return [], []
    try:
        ts, acts = [], []
        for pid in project_ids:
            ts += _all("timesheets", "id, user_email, project_id, year, month, grid",
                       project_id=pid)
            acts += _all("project_activities", "id, project_id, counts_to_project",
                         project_id=pid)
        return ts, acts
    except Exception:
        return [], []
