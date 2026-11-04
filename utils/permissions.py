"""utils/permissions.py — who may do what on projects, deliverables and tasks.

Three levels (same idea as the ANTECNICA app, `persona.gestore_task`):

    user           sees the projects they are involved in; edits the items
                   they own or supervise; creates tasks; archives their own.
    task manager   intermediate level (users.is_task_manager): sees every
                   project; creates, edits, reassigns, archives and deletes
                   any deliverable, task or subtask; imports from YAML/JSON.
                   No access to the admin pages (users, contracts, people,
                   effort planning, Gantt, admin panel).
    admin          everything.

Deliverable sign-off stays with the supervisor (or an admin): it is a quality
gate, not task management.
"""

from __future__ import annotations

import streamlit as st


def is_admin() -> bool:
    return st.session_state.get("user_role") == "admin"


def is_task_manager() -> bool:
    """Admin, or a user with the task-manager flag."""
    return is_admin() or bool(st.session_state.get("is_task_manager"))


def can_edit_item(item: dict, email: str | None = None) -> bool:
    """Owner or supervisor of the item, or a task manager/admin."""
    if is_task_manager():
        return True
    email = email or st.session_state.get("user_email")
    return bool(email) and email in (item.get("owner_email"), item.get("supervisor_email"))


def role_label() -> str:
    role = str(st.session_state.get("user_role") or "").capitalize()
    if not is_admin() and st.session_state.get("is_task_manager"):
        return f"{role} · task manager"
    return role
