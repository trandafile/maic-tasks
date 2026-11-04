import streamlit as st
from utils.permissions import is_task_manager as _is_task_manager
import datetime
import json
import html as _html
from core.supabase_client import supabase
from db import (
    get_settings, log_status_change, now_iso, update_row,
    get_comments, add_comment, update_comment, delete_comment,
    get_subtask_comment_summary,
    can_sign_off, signoff_approvers, request_deliverable_completion,
    approve_deliverable_completion, reject_deliverable_completion,
    reopen_deliverable, MigrationMissing, SIGNOFF_PENDING,
    deliverable_open_work, open_work_message, archive_deliverable_closed_work,
)
from utils.md_editor import markdown_editor
from utils import codes as K
from utils.notifications import (
    send_task_assigned, send_task_comment,
    send_deliverable_signoff_request, send_deliverable_signoff_approved,
    send_deliverable_signoff_rejected,
)
from utils.helpers import parse_deliverable_tag_styles


def _fmt_date(d: str | None) -> str:
    """Format an ISO date string as DD/MM/YYYY, or return '—' if missing."""
    if not d:
        return "—"
    try:
        return datetime.date.fromisoformat(d).strftime("%d/%m/%Y")
    except Exception:
        return d or "—"

def get_status_color_map():
    return {
        "Not started": "⚪ Not started",
        "Working on": "🟡 Working on",
        "Blocked": "🔴 Blocked",
        "Completed": "🟢 Completed",
        "Cancelled": "⚫ Cancelled"
    }

def render_priority_badge(priority: str) -> str:
    if not priority:
        return "⚪ None"
    p = priority.lower()
    if p == "urgent":
        return "🔴 Urgent"
    elif p == "high":
        return "🟠 High"
    elif p == "medium":
        return "🔵 Medium"
    elif p == "low":
        return "🟢 Low"
    return f"⚪ {priority.capitalize()}"


# ── Shared person-pill helper ─────────────────────────────────────────────────

def person_pill_html(name: str, color: str, role: str = "owner",
                     compact: bool = False) -> str:
    """
    Colored avatar pill chip for owner/supervisor display.

    role: "owner" → violet pill
          "sup"   → amber pill
    compact: True  → compact spacing but still shows full name
    """
    parts = (name or "").split()
    if len(parts) >= 2:
        initials = (parts[0][0] + parts[-1][0]).upper()
    elif parts:
        initials = parts[0][:2].upper()
    else:
        initials = "?"

    if role == "owner":
        bg_pill  = "#EEEDFE"
        border   = "#AFA9EC"
        av_bg    = "#534AB7"
        av_fg    = "#EEEDFE"
        lbl_col  = "#3C3489"
        name_col = "#3C3489"
        lbl_text = "owner"
    else:  # sup
        bg_pill  = "#FAEEDA"
        border   = "#FAC775"
        av_bg    = "#BA7517"
        av_fg    = "#FAEEDA"
        lbl_col  = "#633806"
        name_col = "#633806"
        lbl_text = "sup"

    av_size = 16 if compact else 20
    av_fs   = 8 if compact else 9
    av_html = (
        f"<span style='background:{av_bg};color:{av_fg};border-radius:50%;"
        f"width:{av_size}px;height:{av_size}px;display:inline-flex;align-items:center;"
        f"justify-content:center;font-size:{av_fs}px;font-weight:700;"
        f"flex-shrink:0;'>{initials}</span>"
    )

    if compact:
        return (
            f"<span style='display:inline-flex;align-items:center;gap:4px;"
            f"padding:1px 6px 1px 3px;border-radius:99px;"
            f"background:{bg_pill};border:1px solid {border};"
            f"margin-right:4px;' title='{role}: {name}'>"
            f"{av_html}"
            f"<span style='font-size:10px;color:{name_col};line-height:1.1'>{name}</span>"
            f"</span>"
        )

    return (
        f"<span style='display:inline-flex;align-items:center;gap:4px;"
        f"padding:3px 8px 3px 4px;border-radius:99px;"
        f"background:{bg_pill};border:1px solid {border};"
        f"margin-right:6px;'>"
        f"{av_html}"
        f"<span style='font-size:10px;font-weight:700;color:{lbl_col};"
        f"margin:0 1px;'>{lbl_text}</span>"
        f"<span style='font-size:12px;color:{name_col};'>{name}</span>"
        f"</span>"
    )


# ── Context fetchers for modals ───────────────────────────────────────────────

def _fetch_task_ctx(task: dict):
    """Return (proj_dict, deliv_dict, user_map) for a task row."""
    proj: dict = {}
    deliv: dict = {}
    user_map: dict = {}
    try:
        if task.get("project_id"):
            res = supabase.table("projects").select("name, acronym").eq(
                "id", task["project_id"]
            ).execute().data
            proj = res[0] if res else {}
        if task.get("deliverable_id"):
            res = supabase.table("deliverables").select("name").eq(
                "id", task["deliverable_id"]
            ).execute().data
            deliv = res[0] if res else {}
        emails = [e for e in [task.get("owner_email"), task.get("supervisor_email")] if e]
        if emails:
            res = supabase.table("users").select("email, name, avatar_color").in_(
                "email", emails
            ).execute().data
            user_map = {u["email"]: u for u in res}
    except Exception:
        pass
    return proj, deliv, user_map


def _fetch_subtask_ctx(subtask: dict):
    """Return (parent_task_dict, proj_dict, deliv_dict, user_map) for a subtask row."""
    parent: dict = {}
    proj: dict = {}
    deliv: dict = {}
    user_map: dict = {}
    try:
        if subtask.get("task_id"):
            t_res = supabase.table("tasks").select(
                "id, name, sequence_id, project_id, deliverable_id"
            ).eq("id", subtask["task_id"]).execute().data
            parent = t_res[0] if t_res else {}
            if parent.get("project_id"):
                p_res = supabase.table("projects").select("name, acronym").eq(
                    "id", parent["project_id"]
                ).execute().data
                proj = p_res[0] if p_res else {}
            if parent.get("deliverable_id"):
                d_res = supabase.table("deliverables").select("name").eq(
                    "id", parent["deliverable_id"]
                ).execute().data
                deliv = d_res[0] if d_res else {}
        emails = [e for e in [subtask.get("owner_email"), subtask.get("supervisor_email")] if e]
        if emails:
            res = supabase.table("users").select("email, name, avatar_color").in_(
                "email", emails
            ).execute().data
            user_map = {u["email"]: u for u in res}
    except Exception:
        pass
    return parent, proj, deliv, user_map


def _breadcrumb_html(
    seq_id: str,
    proj: dict,
    deliv: dict,
    parent_task: dict | None = None,
) -> str:
    """Build breadcrumb HTML for a modal header (hierarchy only, no item name)."""
    acronym = proj.get("acronym") or proj.get("name", "")
    proj_name = proj.get("name", "")

    parts: list[str] = []
    if proj_name:
        parts.append(f"<b>{acronym}</b>: {proj_name}" if acronym else proj_name)
    if deliv:
        parts.append(deliv.get("name", ""))
    if parent_task:
        pt_name = parent_task.get("name", "")
        if pt_name:
            parts.append(pt_name)

    prefix = " &rsaquo; ".join(parts)
    current = f"{seq_id}"

    if prefix:
        return (
            f"<div style='font-size:11px;color:#888;margin-bottom:6px;line-height:1.7;'>"
            f"{prefix} &rsaquo; "
            f"<span style='color:#1a73e8;font-weight:500;'>{current}</span></div>"
        )
    return (
        f"<div style='font-size:11px;color:#1a73e8;font-weight:500;"
        f"margin-bottom:6px;'>{current}</div>"
    )


def _persons_pills_html(
    user_map: dict,
    owner_email: str | None,
    sup_email: str | None,
) -> str:
    """Build owner/supervisor pills HTML block."""
    pills = ""
    if owner_email:
        u = user_map.get(owner_email, {"name": owner_email, "avatar_color": "#888888"})
        pills += person_pill_html(
            u.get("name", owner_email),
            u.get("avatar_color", "#888888"),
            role="owner",
            compact=False,
        )
    if sup_email and sup_email != owner_email:
        u = user_map.get(sup_email, {"name": sup_email, "avatar_color": "#888888"})
        pills += person_pill_html(
            u.get("name", sup_email),
            u.get("avatar_color", "#888888"),
            role="sup",
            compact=False,
        )
    return f"<div style='margin-bottom:4px;'>{pills}</div>" if pills else ""


# ── Internal helpers ──────────────────────────────────────────────────────────

def _fetch_all_users() -> list[dict]:
    """Fetch all approved users ordered by name."""
    try:
        return supabase.table("users").select("email, name").eq(
            "is_approved", True
        ).order("name").execute().data or []
    except Exception:
        return []


def _user_opts(all_users: list[dict]) -> dict[str, str]:
    """Build {display_label: email} dict from user list."""
    return {f"{u['name']} ({u['email']})": u["email"] for u in all_users}


_UNASSIGNED = "— unassigned —"


def _people_choice(opts: dict[str, str], email: str | None,
                   none_label: str | None = None) -> tuple[list[str], int, dict]:
    """Options for an owner/supervisor selectbox that never moves the work
    silently: when the current person is missing (None, or no longer an
    approved user) an option keeping them is added and pre-selected — the old
    code fell back to index 0, so saving any other field reassigned the item
    to the alphabetically first user (and e-mailed them).

    Returns (labels, index, mapping label -> email|None)."""
    mapping: dict = dict(opts)
    labels = list(opts.keys())
    if none_label is not None:
        labels = [none_label] + labels
        mapping[none_label] = None
    cur = _find_display(opts, email)
    if cur is None:
        if email:
            keep = f"{email} (not an approved user)"
            labels = [keep] + labels
            mapping[keep] = email
            return labels, 0, mapping
        if none_label is not None:
            return labels, 0, mapping
        labels = [_UNASSIGNED] + labels
        mapping[_UNASSIGNED] = None
        return labels, 0, mapping
    return labels, labels.index(cur), mapping


def _find_display(opts: dict[str, str], email: str | None) -> str | None:
    """Return the display label for the given email, or None if not found."""
    if not email:
        return None
    return next((k for k, v in opts.items() if v == email), None)


def _parse_date(value: str | None) -> datetime.date | None:
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


# ── Comments thread ───────────────────────────────────────────────────────────

def _fmt_comment_ts(value: str | None) -> str:
    if not value:
        return ""
    try:
        clean = str(value).replace("Z", "+00:00")
        return datetime.datetime.fromisoformat(clean).strftime("%d/%m/%Y %H:%M")
    except Exception:
        return str(value)[:16].replace("T", " ")


def _can_edit_comment(comment: dict) -> bool:
    """A comment can be edited/deleted by its author or by any admin."""
    if st.session_state.get("user_role") == "admin":
        return True
    me = st.session_state.get("user_email")
    return bool(me) and comment.get("author_email") == me


# Callbacks run BEFORE the rerun, so the dialog re-renders with fresh data
# without us calling st.rerun() (which would close the dialog).

def _delete_comment_cb(comment_id: int):
    delete_comment(comment_id)
    st.session_state.pop(f"_edit_comment_{comment_id}", None)


def _start_edit_comment_cb(comment_id: int):
    st.session_state[f"_edit_comment_{comment_id}"] = True


def _cancel_edit_comment_cb(comment_id: int):
    st.session_state.pop(f"_edit_comment_{comment_id}", None)
    st.session_state.pop(f"_edit_body_{comment_id}", None)


def _save_edit_comment_cb(comment_id: int):
    body = st.session_state.get(f"_edit_body_{comment_id}", "")
    ok, _ = update_comment(comment_id, body)
    if ok:
        st.session_state.pop(f"_edit_comment_{comment_id}", None)
        st.session_state.pop(f"_edit_body_{comment_id}", None)


def _notify_comment(task: dict, author_email: str | None, body: str, project_name: str | None,
                    kind: str = "task"):
    """Email the owner and supervisor of the task/subtask (except the author)."""
    author_name = st.session_state.get("user_name") or author_email or "Someone"
    enriched = {**task, "project_name": project_name or task.get("project_name", "")}
    recipients = {
        e for e in (task.get("owner_email"), task.get("supervisor_email"))
        if e and e != author_email
    }
    for e in recipients:
        try:
            send_task_comment(enriched, e, author_name, body, kind=kind)
        except Exception as exc:  # never let a mail failure break the post
            print(f"[modals._notify_comment] {exc}")


def _render_one_comment(c: dict, me: str | None):
    cid = c.get("id")
    is_system = bool(c.get("is_system_event"))
    author = c.get("author_name") or c.get("author_email") or "?"
    ts = _fmt_comment_ts(c.get("created_at"))

    if st.session_state.get(f"_edit_comment_{cid}") and not is_system:
        st.text_area(
            "Edit comment", value=c.get("body", ""), key=f"_edit_body_{cid}",
            height=80, label_visibility="collapsed",
        )
        e1, e2, _ = st.columns([1, 1, 4])
        e1.button("💾 Save", key=f"_csave_{cid}", on_click=_save_edit_comment_cb, args=(cid,))
        e2.button("Cancel", key=f"_ccancel_{cid}", on_click=_cancel_edit_comment_cb, args=(cid,))
        return

    dot = "#2E7D32" if is_system else "#1565C0"
    st.html(
        f"<div style='display:flex;align-items:flex-start;gap:8px;padding:6px 0;"
        f"border-bottom:1px solid #f2f2f2'>"
        f"<span style='width:8px;height:8px;border-radius:50%;background:{dot};"
        f"margin-top:6px;flex-shrink:0'></span>"
        f"<div style='flex:1'>"
        f"<div style='font-size:11px;color:#888'>"
        f"<b style='color:#444'>{_html.escape(str(author))}</b>"
        f"{'  · system' if is_system else ''} · {ts}</div>"
        f"<div style='font-size:13px;color:#222;white-space:pre-wrap'>"
        f"{_html.escape(c.get('body','') or '')}</div>"
        f"</div></div>"
    )
    if not is_system and _can_edit_comment(c):
        b1, b2, _ = st.columns([1, 1, 6])
        b1.button("✏️ Edit", key=f"_cedit_{cid}", on_click=_start_edit_comment_cb, args=(cid,))
        b2.button("🗑️ Delete", key=f"_cdel_{cid}", on_click=_delete_comment_cb, args=(cid,))


def _render_task_comments(task: dict, can_edit: bool, project_name: str | None = None):
    """Discussion thread for a task (its own comments, not its subtasks')."""
    _render_comments(task, can_edit, project_name, task_id=task.get("id"))


def _render_comments(item: dict, can_edit: bool, project_name: str | None = None, *,
                     task_id: int | None, subtask_id: int | None = None,
                     deliverable_id: int | None = None):
    """Discussion thread for a task, a subtask (``subtask_id``) or a
    deliverable (``deliverable_id``) — one level at a time.

    Posting is restricted to admin / owner / supervisor of that item
    (``can_edit``); everyone who can open it can read it. A subtask comment is
    stored with its parent's task_id too, so deleting the task removes it.
    """
    if not task_id and deliverable_id is None:
        return
    kind = ("deliverable" if deliverable_id is not None
            else "subtask" if subtask_id is not None else "task")
    tag = f"{kind[0]}{deliverable_id if deliverable_id is not None else subtask_id if subtask_id is not None else task_id}"
    me = st.session_state.get("user_email")

    st.markdown("---")

    # Placeholder so the thread renders ABOVE the input but is filled AFTER the
    # post is processed (so a just-posted comment shows without st.rerun).
    thread_box = st.container()

    if can_edit:
        with st.form(f"comment_form_{tag}", clear_on_submit=True):
            new_body = st.text_area(
                "Add a comment", key=f"_new_comment_{tag}", height=80,
                label_visibility="collapsed", placeholder="Write a comment…",
            )
            posted = st.form_submit_button("💬 Post comment", type="primary")
        if posted:
            if not (new_body or "").strip():
                st.warning("Comment is empty.")
            else:
                ok, err = add_comment(task_id, me, new_body, subtask_id=subtask_id,
                                      deliverable_id=deliverable_id)
                if ok:
                    _notify_comment(item, me, new_body, project_name, kind=kind)
                    st.toast("Comment posted")
                else:
                    st.error(f"Could not post: {err}")
    elif me:
        st.caption(f"Only the {kind} owner, supervisor or an admin can post comments.")

    comments = get_comments(task_id, include_system=True, subtask_id=subtask_id,
                            deliverable_id=deliverable_id)
    user_comments = [c for c in comments if not c.get("is_system_event")]
    with thread_box:
        st.markdown(f"**💬 Comments ({len(user_comments)})**")
        if kind == "task":
            on_subs = sum(get_subtask_comment_summary(task_id).values())
            if on_subs:
                st.caption(f"Plus {on_subs} comment{'s' if on_subs != 1 else ''} on its "
                           "subtasks — open a subtask to read its thread.")
        if not comments:
            st.caption("No comments yet.")
        for c in comments:
            _render_one_comment(c, me)


# ── Modals ────────────────────────────────────────────────────────────────────

@st.dialog("Task Details", width="large")
def task_details_modal(task, can_edit, deliverables=None):
    # ── Header: breadcrumb → name → persons ──────────────────────────────────
    proj, deliv, user_map = _fetch_task_ctx(task)
    seq_id = task.get("sequence_id") or f"T-{task.get('id')}"
    st.html(_breadcrumb_html(seq_id=seq_id, proj=proj, deliv=deliv))

    curr_name = task.get("name", "") or ""
    pills_html = _persons_pills_html(
        user_map=user_map,
        owner_email=task.get("owner_email"),
        sup_email=task.get("supervisor_email"),
    )
    status_map = get_status_color_map()

    if can_edit:
        # ── Fetch supporting data ─────────────────────────────────────────────
        if deliverables is None:
            res = supabase.table("deliverables").select("id, name, project_id").eq(
                "project_id", task.get("project_id")
            ).execute()
            deliverables = res.data or []

        all_users = _fetch_all_users()
        user_opts = _user_opts(all_users)

        status_options = list(status_map.keys())
        display_options = list(status_map.values())

        curr_status = task.get("status") or "Not started"
        if curr_status not in status_options:
            curr_status = "Not started"

        deliv_opts = {d["name"]: d["id"] for d in deliverables}
        deliv_opts["None (Generic)"] = None
        curr_deliv_id = task.get("deliverable_id")
        curr_deliv_name = next((k for k, v in deliv_opts.items() if v == curr_deliv_id), "None (Generic)")

        owner_keys, owner_idx, owner_map = _people_choice(user_opts, task.get("owner_email"))
        curr_owner_disp = _find_display(user_opts, task.get("owner_email"))
        sup_keys, sup_idx, sup_map = _people_choice(
            user_opts, task.get("supervisor_email"), none_label="None")
        curr_sup_disp = _find_display(user_opts, task.get("supervisor_email")) or "None"

        curr_deadline = _parse_date(task.get("deadline"))

        # Admins can reassign; non-admin owners/supervisors keep current assignment
        _is_admin_modal = _is_task_manager()   # admins and task managers reassign

        # ── Edit form ─────────────────────────────────────────────────────────
        # The form is essential: the markdown editor syncs its content into a
        # hidden text_area, whose value only reaches the backend reliably when
        # a form submit commits all pending widget values. A plain st.button
        # reads a stale value and silently loses note edits. Keeping all the
        # other inputs in the same form also avoids intermediate reruns that
        # would remount the editor iframe while the user is typing.
        with st.form(f"task_edit_{task['id']}", border=False):
            new_name = st.text_input(
                "Task name",
                value=curr_name,
                key=f"task_name_{task.get('id')}",
            )
            st.html(pills_html)
            st.markdown("---")

            # ── Row 1: Status | Priority | Deliverable | No. ──────────────────
            _numbered = K.numbering_available()
            c1, c2, c3, c_no = st.columns([3, 3, 3, 1.2] if _numbered else [1, 1, 1, 0.001])
            with c1:
                new_status_display = st.selectbox(
                    "Status", display_options,
                    index=status_options.index(curr_status)
                )
            with c2:
                priority_options = ["none", "low", "medium", "high", "urgent"]
                curr_priority = task.get("priority", "medium")
                if curr_priority not in priority_options:
                    curr_priority = "medium"
                new_priority = st.selectbox(
                    "Priority", priority_options,
                    index=priority_options.index(curr_priority)
                )
            with c3:
                new_deliv_name = st.selectbox(
                    "Deliverable",
                    list(deliv_opts.keys()),
                    index=list(deliv_opts.keys()).index(curr_deliv_name)
                )
            with c_no:
                new_code_no = st.number_input(
                    "No.", min_value=1, step=1, value=int(task.get("code_no") or K.next_free(K.used_task_nos(
                        task.get("project_id"), task.get("deliverable_id")))),
                    key=f"task_no_{task['id']}",
                    help="Number within the deliverable. Any free number is accepted. "
                         "Moving the task keeps it if free there, else takes the first free.",
                ) if _numbered else None

            # ── Row 2: Assignee | Supervisor | Deadline ───────────────────────
            c4, c5, c6 = st.columns([2, 2, 1])
            with c4:
                if _is_admin_modal:
                    new_owner_disp = st.selectbox("Assignee", owner_keys, index=owner_idx)
                else:
                    st.caption("Assignee")
                    st.write(curr_owner_disp or task.get("owner_email") or "—")
                    new_owner_disp = None
            with c5:
                if _is_admin_modal:
                    new_sup_disp = st.selectbox("Supervisor", sup_keys, index=sup_idx)
                else:
                    st.caption("Supervisor")
                    st.write(curr_sup_disp if curr_sup_disp != "None" else "—")
                    new_sup_disp = None
            with c6:
                new_deadline = st.date_input("Deadline", value=curr_deadline, format="DD/MM/YYYY")

            # ── Markdown notes editor ─────────────────────────────────────────
            new_notes = markdown_editor(
                value=task.get("notes") or "",
                key=f"task_notes_{task['id']}",
                height=340,
                label="📝 Notes / Description",
            )

            st.markdown("---")

            c_save, c_empty, c_arch = st.columns([2, 2, 2])
            with c_save:
                submitted = st.form_submit_button(
                    "💾 Save Changes", type="primary", use_container_width=True
                )

        new_status = status_options[display_options.index(new_status_display)]
        new_deliv_id = deliv_opts[new_deliv_name]
        if _is_admin_modal:
            new_owner_email = owner_map.get(new_owner_disp)
            new_sup_email = sup_map.get(new_sup_disp)
        else:
            new_owner_email = task.get("owner_email")
            new_sup_email = task.get("supervisor_email")

        if submitted:
            try:
                if not (new_name or "").strip():
                    st.error("Task name is required.")
                    return
                update_data = {
                    "name":             (new_name or "").strip(),
                    "notes":            new_notes,
                    "status":           new_status,
                    "priority":         new_priority,
                    "deliverable_id":   new_deliv_id,
                    "owner_email":      new_owner_email,
                    "supervisor_email": new_sup_email,
                    "deadline":         new_deadline.isoformat() if new_deadline else None,
                }

                # Readable code: number within the (possibly new) deliverable
                if _numbered and new_code_no is not None:
                    old_no = task.get("code_no")
                    moved = new_deliv_id != curr_deliv_id
                    n = int(new_code_no)
                    if moved or n != old_no:
                        used = K.used_task_nos(task.get("project_id"), new_deliv_id)
                        if moved and n == old_no and n in used:
                            n = K.next_free(used)     # its number is taken over there
                        err = K.check_free(n, used, own=None if moved else old_no)
                        if err:
                            st.error(err)
                            return
                        update_data["code_no"] = n
                        if moved and K.is_code(task.get("sequence_id")):
                            update_data["code_history"] = K.append_history(
                                task.get("code_history"), task.get("sequence_id"))

                # Auto-manage completion date
                if new_status == "Completed" and curr_status != "Completed":
                    update_data["completion_date"] = datetime.datetime.now().date().isoformat()
                elif new_status != "Completed" and curr_status == "Completed":
                    update_data["completion_date"] = None

                # Only write fields that actually changed: avoids clobbering
                # concurrent edits by another user holding a stale snapshot.
                changed = {k: v for k, v in update_data.items() if task.get(k) != v}
                if not changed:
                    st.info("No changes to save.")
                    return

                # Any real edit refreshes the freshness signal, not just a
                # status change — writing where you are must clear "stale".
                changed["updated_at"] = now_iso()
                ok, err, _ = update_row("tasks", task["id"], changed)
                if not ok:
                    st.error(f"Save failed: {err}")
                    return

                if "status" in changed:
                    log_status_change(
                        "task", task["id"], task.get("project_id"),
                        task.get("status"), new_status,
                        st.session_state.get("user_email"),
                    )
                if "code_no" in changed or "deliverable_id" in changed:
                    K.resync_project(task.get("project_id"))

                # Notify on assignment changes
                assigner = st.session_state.get("user_name", st.session_state.get("user_email", ""))
                enriched = {**task, **update_data}
                old_owner = task.get("owner_email")
                old_sup   = task.get("supervisor_email")
                if new_owner_email and new_owner_email != old_owner:
                    send_task_assigned(enriched, new_owner_email, assigner)
                if new_sup_email and new_sup_email != old_sup and new_sup_email != new_owner_email:
                    send_task_assigned(enriched, new_sup_email, assigner)

                st.success("Saved!")
                _mde_key = f"task_notes_{task['id']}"
                st.session_state.pop(f"__mde_{_mde_key}", None)
                st.session_state.pop(f"{_mde_key}_ta", None)
                st.rerun()
            except Exception as e:
                st.error(f"Error: {e}")

        c_a1, c_a2, c_a3 = st.columns([2, 2, 2])
        with c_a3:
            if st.button("🗄️ Archive Task", use_container_width=True,
                         help="Task and subtasks leave the active views; restore them "
                              "from Projects → Show Archived."):
                from db import set_task_archived
                ok, err = set_task_archived(task["id"], True)
                if ok:
                    st.rerun()
                else:
                    st.error(f"Error: {err}")
    else:
        # ── Read-only view ────────────────────────────────────────────────────
        st.html(f"<div style='font-size:1.15rem;font-weight:700;margin-bottom:4px'>{curr_name}</div>")
        st.html(pills_html)
        st.markdown("---")
        st.write(f"**Status**: {status_map.get(task.get('status', 'Not started'))}")
        st.write(f"**Priority**: {render_priority_badge(task.get('priority'))}")
        if task.get("deadline"):
            st.write(f"**Deadline**: {_fmt_date(task.get('deadline'))}")
        if task.get("completion_date"):
            st.write(f"**Completed on**: {_fmt_date(task.get('completion_date'))}")
        st.write("**Notes/Description**:")
        st.markdown(task.get("notes") or "*No notes provided.*")

    # ── Comments thread (shown in both edit and read-only modes) ──────────────
    _render_task_comments(task, can_edit=can_edit, project_name=proj.get("name"))


@st.dialog("Subtask Details", width="large")
def subtask_details_modal(subtask, can_edit):
    # ── Header: breadcrumb → name → persons ──────────────────────────────────
    parent, proj, deliv, user_map = _fetch_subtask_ctx(subtask)
    seq_id = subtask.get("sequence_id") or f"S-{subtask.get('id')}"
    st.html(_breadcrumb_html(seq_id=seq_id, proj=proj, deliv=deliv, parent_task=parent or None))

    curr_name = subtask.get("name", "") or ""
    pills_html = _persons_pills_html(
        user_map=user_map,
        owner_email=subtask.get("owner_email"),
        sup_email=subtask.get("supervisor_email"),
    )
    status_map = get_status_color_map()

    if can_edit:
        # ── Fetch supporting data ─────────────────────────────────────────────
        all_users = _fetch_all_users()
        user_opts = _user_opts(all_users)

        status_options = list(status_map.keys())
        display_options = list(status_map.values())

        curr_status = subtask.get("status") or "Not started"
        if curr_status not in status_options:
            curr_status = "Not started"

        owner_keys, owner_idx, owner_map = _people_choice(user_opts, subtask.get("owner_email"))
        curr_owner_disp = _find_display(user_opts, subtask.get("owner_email"))
        sup_keys, sup_idx, sup_map = _people_choice(
            user_opts, subtask.get("supervisor_email"), none_label="None")
        curr_sup_disp = _find_display(user_opts, subtask.get("supervisor_email")) or "None"

        curr_deadline = _parse_date(subtask.get("deadline"))

        # Admins can reassign; non-admin owners/supervisors keep current assignment
        _is_admin_modal = _is_task_manager()   # admins and task managers reassign

        # ── Edit form ─────────────────────────────────────────────────────────
        # Same rationale as task_details_modal: the form submit is what
        # reliably commits the hidden markdown-editor sink textarea, and it
        # prevents intermediate reruns from remounting the editor iframe.
        with st.form(f"subtask_edit_{subtask['id']}", border=False):
            new_name = st.text_input(
                "Subtask name",
                value=curr_name,
                key=f"subtask_name_{subtask.get('id')}",
            )
            st.html(pills_html)
            st.markdown("---")

            # ── Row 1: Status | No. ───────────────────────────────────────────
            _numbered = K.numbering_available()
            if _numbered:
                c_st, c_no = st.columns([5, 1.2])
                with c_st:
                    new_status_display = st.selectbox(
                        "Status", display_options,
                        index=status_options.index(curr_status)
                    )
                with c_no:
                    new_code_no = st.number_input(
                        "No.", min_value=1, step=1, value=int(subtask.get("code_no") or K.next_free(
                            K.used_subtask_nos(subtask.get("task_id")))),
                        key=f"subtask_no_{subtask['id']}",
                        help="Number within the task. Any free number is accepted.")
            else:
                new_code_no = None
                new_status_display = st.selectbox(
                    "Status", display_options,
                    index=status_options.index(curr_status)
                )

            # ── Row 2: Assignee | Supervisor | Deadline ───────────────────────
            c1, c2, c3 = st.columns([2, 2, 1])
            with c1:
                if _is_admin_modal:
                    new_owner_disp = st.selectbox("Assignee", owner_keys, index=owner_idx)
                else:
                    st.caption("Assignee")
                    st.write(curr_owner_disp or subtask.get("owner_email") or "—")
                    new_owner_disp = None
            with c2:
                if _is_admin_modal:
                    new_sup_disp = st.selectbox("Supervisor", sup_keys, index=sup_idx)
                else:
                    st.caption("Supervisor")
                    st.write(curr_sup_disp if curr_sup_disp != "None" else "—")
                    new_sup_disp = None
            with c3:
                new_deadline = st.date_input("Deadline", value=curr_deadline, format="DD/MM/YYYY")

            # ── Markdown notes editor ─────────────────────────────────────────
            new_notes = markdown_editor(
                value=subtask.get("notes") or "",
                key=f"subtask_notes_{subtask['id']}",
                height=300,
                label="📝 Notes / Description",
            )

            st.markdown("---")

            c_save, c_empty, c_arch = st.columns([2, 2, 2])
            with c_save:
                submitted = st.form_submit_button(
                    "💾 Save Changes", type="primary", use_container_width=True
                )

        new_status = status_options[display_options.index(new_status_display)]
        if _is_admin_modal:
            new_owner_email = owner_map.get(new_owner_disp)
            new_sup_email = sup_map.get(new_sup_disp)
        else:
            new_owner_email = subtask.get("owner_email")
            new_sup_email = subtask.get("supervisor_email")

        if submitted:
            try:
                if not (new_name or "").strip():
                    st.error("Subtask name is required.")
                    return
                update_data = {
                    "name":             (new_name or "").strip(),
                    "notes":            new_notes,
                    "status":           new_status,
                    "owner_email":      new_owner_email,
                    "supervisor_email": new_sup_email,
                    "deadline":         new_deadline.isoformat() if new_deadline else None,
                }
                if _numbered and new_code_no is not None and int(new_code_no) != subtask.get("code_no"):
                    used = K.used_subtask_nos(subtask.get("task_id"))
                    err = K.check_free(new_code_no, used, own=subtask.get("code_no"))
                    if err:
                        st.error(err)
                        return
                    update_data["code_no"] = int(new_code_no)

                # Only write fields that actually changed: avoids clobbering
                # concurrent edits by another user holding a stale snapshot.
                changed = {k: v for k, v in update_data.items() if subtask.get(k) != v}
                if not changed:
                    st.info("No changes to save.")
                    return

                changed["updated_at"] = now_iso()
                ok, err, _ = update_row("subtasks", subtask["id"], changed)
                if not ok:
                    st.error(f"Save failed: {err}")
                    return

                if "status" in changed:
                    log_status_change(
                        "subtask", subtask["id"], (parent or {}).get("project_id"),
                        subtask.get("status"), new_status,
                        st.session_state.get("user_email"),
                    )
                if "code_no" in changed and parent:
                    K.resync_project(parent.get("project_id"))

                # Notify on assignment changes
                assigner = st.session_state.get("user_name", st.session_state.get("user_email", ""))
                enriched = {**subtask, **update_data}
                old_owner = subtask.get("owner_email")
                old_sup   = subtask.get("supervisor_email")
                if new_owner_email and new_owner_email != old_owner:
                    send_task_assigned(enriched, new_owner_email, assigner)
                if new_sup_email and new_sup_email != old_sup and new_sup_email != new_owner_email:
                    send_task_assigned(enriched, new_sup_email, assigner)

                st.success("Saved!")
                _mde_key = f"subtask_notes_{subtask['id']}"
                st.session_state.pop(f"__mde_{_mde_key}", None)
                st.session_state.pop(f"{_mde_key}_ta", None)
                st.rerun()
            except Exception as e:
                st.error(f"Error: {e}")

        c_a1, c_a2, c_a3 = st.columns([2, 2, 2])
        with c_a3:
            if st.button("🗄️ Archive Subtask", key="arch_st", use_container_width=True):
                from db import set_subtask_archived
                ok, err = set_subtask_archived(subtask["id"], True)
                if ok:
                    st.rerun()
                else:
                    st.error(f"Error: {err}")
    else:
        # ── Read-only view ────────────────────────────────────────────────────
        st.html(f"<div style='font-size:1.15rem;font-weight:700;margin-bottom:4px'>{curr_name}</div>")
        st.html(pills_html)
        st.markdown("---")
        st.write(f"**Status**: {status_map.get(subtask.get('status', 'Not started'))}")
        if subtask.get("deadline"):
            st.write(f"**Deadline**: {_fmt_date(subtask.get('deadline'))}")
        st.write("**Notes/Description**:")
        st.markdown(subtask.get("notes") or "*No notes provided.*")

    _render_comments(subtask, can_edit, (proj or {}).get("name"),
                     task_id=subtask.get("task_id"), subtask_id=subtask.get("id"))


# ── Deliverable Details Modal ─────────────────────────────────────────────────

# ── Deliverable completion sign-off ──────────────────────────────────────────
#
# The gate lives here, in the one dialog where a deliverable can be edited, so
# there is a single place where "Completed" can be written. Tasks and subtasks
# are untouched: they stay self-served.

_SIGNOFF_MIGRATION_HINT = (
    "The sign-off columns are missing from the database. Run the "
    "**Deliverable sign-off** migration (Admin Panel → Settings → Database "
    "schema) and try again."
)


def _display_name(email: str | None, users_map: dict) -> str:
    if not email:
        return "—"
    return users_map.get(email) or email.split("@")[0]


def _fmt_ts(value) -> str:
    if not value:
        return "—"
    try:
        return datetime.datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).strftime("%d/%m/%Y")
    except Exception:
        return str(value)[:10]


def _notify(fn, *args, **kwargs) -> bool:
    """E-mail must never roll back a decision that is already in the database."""
    try:
        return bool(fn(*args, **kwargs))
    except Exception as exc:
        print(f"[modals.signoff] notification failed: {exc}")
        return False


def _signoff_panel(deliverable: dict, can_edit: bool, users_map: dict) -> None:
    """Request / approve / send back. Rendered above the edit form."""
    d_id = deliverable.get("id")
    state = deliverable.get("completion_state")
    status = deliverable.get("status") or "Not started"
    user_email = st.session_state.get("user_email")
    is_admin = st.session_state.get("user_role") == "admin"
    may_sign = can_sign_off(deliverable, user_email, is_admin)
    approvers = signoff_approvers(deliverable)
    sup = deliverable.get("supervisor_email")
    me = st.session_state.get("user_name") or _display_name(user_email, users_map)
    # A deliverable is the sum of its tasks: while any is open it can be
    # neither declared finished nor signed off.
    blocking = open_work_message(deliverable_open_work(d_id)) \
        if status != "Completed" else ""

    # ── waiting for a countersignature ───────────────────────────────────────
    if state == SIGNOFF_PENDING:
        req_by = _display_name(deliverable.get("completion_requested_by"), users_map)
        st.warning(
            f"⏳ **Awaiting sign-off** — {req_by} declared this finished on "
            f"{_fmt_ts(deliverable.get('completion_requested_at'))}. "
            "It stays open until the supervisor confirms."
        )
        if deliverable.get("completion_note"):
            st.caption("Note from the requester")
            st.info(deliverable["completion_note"])

        if may_sign:
            note = st.text_area(
                "Sign-off note (optional)", key=f"signoff_note_{d_id}",
                placeholder="What you checked, or what still needs work.",
                height=80,
            )
            if blocking:
                st.error(f"🔒 Cannot be closed yet — {blocking} "
                         "Send it back, or reopen and finish the work first.")
            c_ok, c_back = st.columns(2)
            with c_ok:
                if not blocking and st.button("✅ Approve and close", key=f"signoff_ok_{d_id}",
                             type="primary", use_container_width=True):
                    try:
                        ok, err = approve_deliverable_completion(d_id, user_email, note)
                    except MigrationMissing:
                        st.error(_SIGNOFF_MIGRATION_HINT)
                        return
                    if not ok:
                        st.error(f"Could not approve: {err}")
                        return
                    for who in {deliverable.get("completion_requested_by"),
                                deliverable.get("owner_email")} - {None, user_email}:
                        _notify(send_deliverable_signoff_approved,
                                deliverable, who, me, note)
                    st.success("Approved — the deliverable is now closed.")
                    st.rerun()
            with c_back:
                if st.button("↩ Send back", key=f"signoff_no_{d_id}",
                             use_container_width=True):
                    if not (note or "").strip():
                        st.error("Say what needs work: the reason is sent to the owner.")
                        return
                    try:
                        ok, err = reject_deliverable_completion(d_id, user_email, note)
                    except MigrationMissing:
                        st.error(_SIGNOFF_MIGRATION_HINT)
                        return
                    if not ok:
                        st.error(f"Could not send it back: {err}")
                        return
                    for who in {deliverable.get("completion_requested_by"),
                                deliverable.get("owner_email")} - {None, user_email}:
                        _notify(send_deliverable_signoff_rejected,
                                deliverable, who, me, note)
                    st.success("Sent back to the owner with your reason.")
                    st.rerun()
        else:
            waiting = ", ".join(_display_name(a, users_map) for a in approvers) or "an admin"
            st.caption(f"Waiting on: {waiting}.")
            if can_edit and st.button("Withdraw the request", key=f"signoff_wd_{d_id}"):
                try:
                    ok, err = reject_deliverable_completion(d_id, user_email, "")
                except MigrationMissing:
                    st.error(_SIGNOFF_MIGRATION_HINT)
                    return
                st.success("Request withdrawn.") if ok else st.error(err)
                st.rerun()
        st.divider()
        return

    # ── already signed off ───────────────────────────────────────────────────
    if status == "Completed":
        by = deliverable.get("completion_decided_by")
        if by:
            st.success(
                f"✅ Signed off by {_display_name(by, users_map)} on "
                f"{_fmt_ts(deliverable.get('completion_decided_at'))}."
            )
            if deliverable.get("completion_decision_note"):
                st.caption(deliverable["completion_decision_note"])
        else:
            st.success("✅ Completed.")
        if may_sign and st.button("↩ Reopen", key=f"signoff_reopen_{d_id}",
                                  help="Back to 'Working on'."):
            try:
                ok, err = reopen_deliverable(d_id, user_email)
            except MigrationMissing:
                st.error(_SIGNOFF_MIGRATION_HINT)
                return
            st.success("Reopened.") if ok else st.error(err)
            st.rerun()
        st.divider()
        return

    # ── open, and the current user cannot close it alone ──────────────────────
    if can_edit and not may_sign:
        if deliverable.get("completion_decision_note"):
            st.info(
                f"↩ Sent back by "
                f"{_display_name(deliverable.get('completion_decided_by'), users_map)}: "
                f"{deliverable['completion_decision_note']}"
            )
        to = ", ".join(_display_name(a, users_map) for a in approvers)
        if blocking:
            st.caption(f"🔒 You can declare this deliverable finished once all its "
                       f"work is closed — {blocking}")
            st.divider()
            return
        with st.expander("✅ Declare this deliverable finished", expanded=False):
            st.caption(
                f"You cannot close a deliverable on your own. This asks "
                f"**{to or 'an admin'}** to confirm"
                + ("" if sup else " (no supervisor is set, so it goes to the admins)")
                + "."
            )
            note = st.text_area(
                "What is finished? (optional)", key=f"signoff_req_note_{d_id}",
                placeholder="Where the output is, what was verified…", height=80,
            )
            if st.button("📤 Request sign-off", key=f"signoff_req_{d_id}",
                         type="primary"):
                if not approvers:
                    st.error("No supervisor and no admin to send this to. "
                             "Set a supervisor first.")
                    return
                try:
                    ok, err = request_deliverable_completion(d_id, user_email, note)
                except MigrationMissing:
                    st.error(_SIGNOFF_MIGRATION_HINT)
                    return
                if not ok:
                    st.error(f"Could not send the request: {err}")
                    return
                sent = sum(_notify(send_deliverable_signoff_request,
                                   deliverable, a, me, note) for a in approvers)
                if sent:
                    st.success(f"Request sent to {to}.")
                else:
                    st.warning(
                        f"Request recorded for {to}, but the e-mail could not be "
                        "sent (check the SMTP settings). They will still see it in the app."
                    )
                st.rerun()
        st.divider()


def _render_deliverable_comments(deliverable: dict, can_edit: bool) -> None:
    """The deliverable's own thread (not its tasks')."""
    proj_name = ""
    try:
        rows = supabase.table("projects").select("name").eq(
            "id", deliverable.get("project_id")).execute().data or []
        proj_name = rows[0].get("name", "") if rows else ""
    except Exception:
        pass
    _render_comments(deliverable, can_edit, proj_name, task_id=None,
                     deliverable_id=deliverable.get("id"))


# Public name: the Projects review queue renders the same panel inline.
render_signoff_panel = _signoff_panel


@st.dialog("Deliverable Details", width="large")
def deliverable_details_modal(deliverable: dict, can_edit: bool = False, breadcrumb: str | None = None):
    """Show deliverable details with an optional edit form for admins."""
    from utils.md_editor import markdown_editor as _md_editor

    d_id     = deliverable.get("id")
    d_name   = deliverable.get("name", "")
    d_type   = deliverable.get("type", "")
    d_status = deliverable.get("status", "Not started")
    d_dead   = deliverable.get("deadline")
    d_desc   = deliverable.get("description") or ""
    d_owner  = deliverable.get("owner_email")
    d_sup    = deliverable.get("supervisor_email")

    users_rows = supabase.table("users").select("email, name").eq("is_approved", True).order("name").execute().data
    users_map = {u["email"]: u.get("name", u["email"]) for u in (users_rows or [])}

    _user_email = st.session_state.get("user_email")
    _is_admin = st.session_state.get("user_role") == "admin"
    may_sign = can_sign_off(deliverable, _user_email, _is_admin)
    # Only the supervisor (or an admin) may write "Completed". It stays in the
    # list when it is already the value, so an unrelated edit cannot silently
    # reopen a closed deliverable.
    STATUS_OPTS = ["Not started", "Working on", "Blocked", "Cancelled"]
    if may_sign or d_status == "Completed":
        STATUS_OPTS.insert(3, "Completed")
    cfg = get_settings()
    TYPE_OPTS = [
        s["name"].strip()
        for s in parse_deliverable_tag_styles(cfg.get("deliverable_tag_styles"), fallback_to_default=False)
        if str(s.get("name", "")).strip()
    ]
    if not TYPE_OPTS:
        raw_types = cfg.get("deliverable_types")
        if isinstance(raw_types, str):
            try:
                parsed = json.loads(raw_types)
                if isinstance(parsed, list):
                    TYPE_OPTS = [str(v).strip() for v in parsed if str(v).strip()]
            except Exception:
                TYPE_OPTS = []
    if not TYPE_OPTS:
        TYPE_OPTS = ["paper", "layout", "prototype"]
    _SC = {
        "Not started": ("#888888", "#f0f0f0"),
        "Working on":  ("#1565C0", "#E3F2FD"),
        "Blocked":     ("#E65100", "#FFF3E0"),
        "Completed":   ("#2E7D32", "#E8F5E9"),
        "Cancelled":   ("#B71C1C", "#FFEBEE"),
    }
    s_fg, s_bg = _SC.get(d_status, ("#888", "#f0f0f0"))

    # ── Read-only header ──────────────────────────────────────────────────────
    if breadcrumb:
        st.caption(breadcrumb)
    st.html(f"<span style='font-size:1.2rem;font-weight:700'>{d_name}</span>")
    m1, m2, m3, m4, m5 = st.columns(5)
    with m1:
        st.caption("Status")
        st.html(
            f"<span style='background:{s_bg};color:{s_fg};padding:3px 10px;"
            f"border-radius:4px;font-weight:600;font-size:0.88rem'>{d_status}</span>"
        )
    with m2:
        st.caption("Type")
        st.write(d_type or "—")
    with m3:
        st.caption("Deadline")
        st.write(_fmt_date(d_dead))
    with m4:
        st.caption("Owner")
        st.write(users_map.get(d_owner, d_owner) if d_owner else "—")
    with m5:
        st.caption("Supervisor")
        st.write(users_map.get(d_sup, d_sup) if d_sup else "—")

    pills = ""
    if d_owner:
        u = next((u for u in (users_rows or []) if u.get("email") == d_owner), None) or {
            "name": d_owner,
            "avatar_color": "#534AB7",
        }
        pills += person_pill_html(
            u.get("name", d_owner),
            u.get("avatar_color", "#534AB7"),
            role="owner",
            compact=False,
        )
    if d_sup and d_sup != d_owner:
        u = next((u for u in (users_rows or []) if u.get("email") == d_sup), None) or {
            "name": d_sup,
            "avatar_color": "#BA7517",
        }
        pills += person_pill_html(
            u.get("name", d_sup),
            u.get("avatar_color", "#BA7517"),
            role="sup",
            compact=False,
        )
    if pills:
        st.html(f"<div style='margin:8px 0'>{pills}</div>")

    if d_desc and not can_edit:
        st.divider()
        st.caption("Description")
        st.markdown(d_desc)
    elif not d_desc and not can_edit:
        st.caption("No description provided.")

    st.divider()
    _signoff_panel(deliverable, can_edit, users_map)

    if not can_edit:
        _render_deliverable_comments(deliverable, False)
        return

    # ── Edit form ─────────────────────────────────────────────────────────────
    with st.form("edit_deliv_form"):
        ef1, ef2 = st.columns(2)
        _numbered = K.numbering_available()
        with ef1:
            if _numbered:
                cn, cnm = st.columns([1, 3.5])
                with cn:
                    e_code_no = st.number_input(
                        "No.", min_value=1, step=1, value=int(deliverable.get("code_no") or K.next_free(
                            K.used_deliverable_nos(deliverable.get("project_id")))),
                        help="Number within the project. Any free number is accepted; the "
                             "codes of its tasks follow.")
                with cnm:
                    e_name = st.text_input("Name*", value=d_name)
            else:
                e_code_no = None
                e_name = st.text_input("Name*", value=d_name)
            e_type = st.selectbox(
                "Type", TYPE_OPTS,
                index=TYPE_OPTS.index(d_type) if d_type in TYPE_OPTS else 0
            )
        with ef2:
            e_status = st.selectbox(
                "Status", STATUS_OPTS,
                index=STATUS_OPTS.index(d_status) if d_status in STATUS_OPTS else 0
            )
            e_dead = st.date_input("Deadline", value=_parse_date(d_dead), format="DD/MM/YYYY")

        people = {f"{u.get('name', u['email'])} ({u['email']})": u["email"]
                  for u in (users_rows or [])}
        if _is_task_manager():
            owner_labels, default_owner_idx, owner_opts = _people_choice(people, d_owner)
            e_owner_label = st.selectbox("Owner", owner_labels, index=default_owner_idx)
            sup_labels, default_sup_idx, sup_opts = _people_choice(
                people, d_sup, none_label="None")
            e_sup_label = st.selectbox("Supervisor", sup_labels, index=default_sup_idx)
        else:
            # Only admins/task managers reassign (as for tasks): an owner could otherwise
            # make themselves supervisor and sign off their own deliverable.
            owner_opts, sup_opts = {"_": d_owner}, {"_": d_sup}
            e_owner_label = e_sup_label = "_"
            st.caption(f"Owner: {_find_display(people, d_owner) or d_owner or '—'} · "
                       f"Supervisor: {_find_display(people, d_sup) or d_sup or '—'}")
        e_desc = _md_editor(
            value=d_desc,
            key=f"deliv_desc_{d_id}",
            height=220,
            label="📝 Description (Markdown)",
        )
        if st.form_submit_button("💾 Save Changes", type="primary"):
            if not e_name:
                st.error("Name is required.")
                return
            closing = e_status == "Completed" and d_status != "Completed"
            if closing and not may_sign:
                # Belt and braces: the option is not offered, but never trust
                # the widget for an authorisation decision.
                st.error("Only the supervisor can close a deliverable. "
                         "Use 'Declare this deliverable finished' instead.")
                return
            if closing:
                blocking_now = open_work_message(deliverable_open_work(d_id))
                if blocking_now:
                    st.error(f"🔒 This deliverable cannot be closed yet — {blocking_now}")
                    return
            if _numbered and e_code_no is not None and int(e_code_no) != deliverable.get("code_no"):
                err = K.check_free(e_code_no, K.used_deliverable_nos(deliverable.get("project_id")),
                                   own=deliverable.get("code_no"))
                if err:
                    st.error(err)
                    return
            payload = {
                **({"code_no": int(e_code_no)} if _numbered and e_code_no is not None
                   and int(e_code_no) != deliverable.get("code_no") else {}),
                "name":        e_name,
                "type":        e_type,
                "status":      e_status,
                "deadline":    e_dead.isoformat() if e_dead else None,
                "owner_email": owner_opts[e_owner_label],
                "supervisor_email": sup_opts[e_sup_label],
                "description": e_desc or None,
            }
            if closing:
                # A supervisor picking "Completed" IS the confirmation: record
                # it as a sign-off so the audit trail has no blind spot.
                payload.update({
                    "completion_state":      "approved",
                    "completion_decided_by": _user_email,
                    "completion_decided_at": now_iso(),
                })
            elif e_status != "Completed" and d_status == "Completed":
                payload["completion_state"] = None
            # Only the fields that changed (lesson 2026-06-10): writing the
            # whole row clobbered concurrent edits, description included.
            payload = {k: v for k, v in payload.items()
                       if k.startswith("completion_") or deliverable.get(k) != v}
            if not payload:
                st.info("No changes to save.")
                return
            try:
                # update_row REPORTS failure, it does not raise: check it, or a
                # rejected write would still say "Saved!".
                ok, err, _ = update_row("deliverables", d_id, payload)
            except Exception as ex:
                ok, err = False, str(ex)
            if not ok:
                st.error(f"Error: {err}")
                return
            if "code_no" in payload:
                K.resync_project(deliverable.get("project_id"))
            if closing:
                # the countersignature covers the deliverable's closed work
                archive_deliverable_closed_work(d_id)
                owner = owner_opts[e_owner_label]
                me = st.session_state.get("user_name") or _display_name(
                    _user_email, users_map)
                if owner and owner != _user_email:
                    _notify(send_deliverable_signoff_approved,
                            {**deliverable, **payload}, owner, me, "")
            st.success("Saved!")
            st.rerun()

    _render_deliverable_comments(deliverable, True)
