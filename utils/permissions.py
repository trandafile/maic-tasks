"""utils/permissions.py — who may do what on projects, deliverables and tasks.

Four levels (same idea as the ANTECNICA app, `persona.gestore_task`):

    user           sees the projects they are involved in; edits the items
                   they own or supervise; creates tasks; archives their own.
    task manager   intermediate level (users.is_task_manager): sees every
                   project; creates, edits, reassigns, archives and deletes
                   any deliverable, task or subtask; imports from YAML/JSON.
                   No access to the admin pages (users, contracts, people,
                   effort planning, Gantt, admin panel).
    superuser      role 'superuser': a user who also opens People, Project
                   Gantt and Master Status Report, limited to the projects
                   they are enabled on (users.superuser_project_ids, or every
                   project with users.superuser_all_projects). The Gantt also
                   lists the projects they are involved in. No Admin Panel,
                   Contracts or Effort Planning.
    admin          everything.

Deliverable sign-off stays with the supervisor (or an admin): it is a quality
gate, not task management.
"""

from __future__ import annotations

import streamlit as st

ROLES = ["user", "superuser", "admin"]

# Pages of the «Admin» block of the sidebar, per role.
ADMIN_PAGES = ["People", "Contracts", "Effort Planning", "Project Gantt",
               "Admin Panel", "Master Status Report"]
SUPERUSER_PAGES = ["People", "Project Gantt", "Master Status Report"]


def is_admin() -> bool:
    return st.session_state.get("user_role") == "admin"


def is_superuser() -> bool:
    return st.session_state.get("user_role") == "superuser"


def is_task_manager() -> bool:
    """Admin, or a user with the task-manager flag."""
    return is_admin() or bool(st.session_state.get("is_task_manager"))


def admin_area_pages() -> list[str]:
    """Pages of the Admin block the signed-in user may open."""
    if is_admin():
        return list(ADMIN_PAGES)
    if is_superuser():
        return list(SUPERUSER_PAGES)
    return []


def can_open(page: str) -> bool:
    return page in admin_area_pages()


def scoped_project_ids(include_involved: bool = False) -> set[int] | None:
    """Projects the signed-in user may see on the admin-area pages.

    None means every project (admin, or superuser enabled on all of them).
    A superuser gets the projects enabled for them; with `include_involved`
    also the ones where they own or supervise something. Anyone else: none.
    """
    if is_admin():
        return None
    if not is_superuser():
        return set()
    from db import get_involved_project_ids, get_superuser_scope
    email = st.session_state.get("user_email")
    all_projects, ids = get_superuser_scope(email)
    if all_projects:
        return None
    if include_involved:
        ids = ids | get_involved_project_ids(email)
    return ids


def filter_projects(projects: list[dict], allowed: set[int] | None) -> list[dict]:
    """Keep the projects in `allowed` (None = all)."""
    if allowed is None:
        return list(projects or [])
    return [p for p in (projects or []) if p.get("id") in allowed]


def can_edit_item(item: dict, email: str | None = None) -> bool:
    """Owner or supervisor of the item, or a task manager/admin."""
    if is_task_manager():
        return True
    email = email or st.session_state.get("user_email")
    return bool(email) and email in (item.get("owner_email"), item.get("supervisor_email"))


def role_label() -> str:
    if is_superuser():
        role = "SuperUser"
    else:
        role = str(st.session_state.get("user_role") or "").capitalize()
    if not is_admin() and st.session_state.get("is_task_manager"):
        return f"{role} · task manager"
    return role
