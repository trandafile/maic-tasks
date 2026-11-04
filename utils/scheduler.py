"""utils/scheduler.py — Weekly briefing and overdue alert scheduler.

Two entry points, same code:

* app.py calls check_and_send_deadline_reminders() once per session — a
  best-effort fallback;
* scripts/send_weekly_briefing.py runs it from a GitHub Actions cron, so the
  mail goes out even when nobody opens the app.

Cadence: **once per ISO week, per user**. The old rule was "today is Monday",
which silently skipped the whole week if no session happened on a Monday (and a
Streamlit Cloud app sleeps when idle). Anchoring to the ISO week means the
briefing is sent on Monday when the cron fires, and otherwise on the first day
of the week somebody shows up — never twice in the same week, never drifting.
"""

import datetime

from db import get_settings
from utils.notifications import send_overdue_alert, send_weekly_briefing


_CLOSED = {"Completed", "Cancelled"}


def _iso_week(d: datetime.date) -> tuple[int, int]:
    y, w, _ = d.isocalendar()
    return (y, w)


def _should_send_weekly(last_sent: str | None, today: datetime.date) -> bool:
    """True when no briefing was sent to this user in the current ISO week."""
    if not last_sent:
        return True
    try:
        last = datetime.date.fromisoformat(str(last_sent)[:10])
    except (TypeError, ValueError):
        return True  # unreadable value → treat as never sent
    return _iso_week(last) < _iso_week(today)


def check_and_send_deadline_reminders() -> dict:
    """Send due briefings and overdue alerts. Returns a summary for the cron."""
    summary = {"briefings_sent": 0, "alerts_sent": 0, "skipped": None, "error": None}
    try:
        from core.supabase_client import supabase

        today = datetime.date.today()
        today_str = today.isoformat()
        cfg = get_settings()

        if not cfg.get("notifications_enabled"):
            summary["skipped"] = "notifications_enabled is off"
            return summary
        if not cfg.get("smtp_password"):
            summary["skipped"] = "smtp_password is not configured"
            return summary

        threshold = int(cfg.get("expiring_threshold_days", 14))
        yesterday = (today - datetime.timedelta(days=1)).isoformat()

        users = (
            supabase.table("users")
            .select("email, name, last_reminder_sent, avatar_color")
            .eq("is_approved", True)
            .execute()
            .data
            or []
        )
        tasks = supabase.table("tasks").select("*").eq("is_archived", False).execute().data or []
        subtasks = supabase.table("subtasks").select("*").eq("is_archived", False).execute().data or []
        projects = supabase.table("projects").select("id, name, acronym, is_archived").execute().data or []
        # no reminders for work in archived (closed) projects, as on the Dashboard
        archived_projects = {p["id"] for p in projects if p.get("is_archived")}
        tasks = [t for t in tasks if t.get("project_id") not in archived_projects]
        live_task_ids = {t["id"] for t in tasks}
        subtasks = [s for s in subtasks if s.get("task_id") in live_task_ids]
        deliverables = supabase.table("deliverables").select("id, name").execute().data or []

        proj_map = {project["id"]: project for project in projects}
        deliv_map = {deliverable["id"]: deliverable for deliverable in deliverables}
        task_map = {task["id"]: task for task in tasks}
        user_map = {user.get("email"): user for user in users}
        approved_emails = {user.get("email") for user in users if user.get("email")}

        def enrich(item: dict, is_subtask: bool = False) -> dict:
            enriched = dict(item)
            if is_subtask:
                parent = task_map.get(enriched.get("task_id"), {})
                proj = proj_map.get(parent.get("project_id"), {})
                deliv = deliv_map.get(parent.get("deliverable_id"), {})
                enriched["project_id"] = parent.get("project_id")
                enriched["deliverable_id"] = parent.get("deliverable_id")
                enriched["sequence_id"] = enriched.get("sequence_id") or f"SUB-{enriched['id']}"
            else:
                proj = proj_map.get(enriched.get("project_id"), {})
                deliv = deliv_map.get(enriched.get("deliverable_id"), {})
                enriched["sequence_id"] = enriched.get("sequence_id") or f"T-{enriched['id']}"

            enriched["project_name"] = proj.get("name", "")
            enriched["project_acronym"] = proj.get("acronym") or proj.get("name", "")
            enriched["deliverable_name"] = deliv.get("name", "")

            owner = user_map.get(enriched.get("owner_email"), {})
            enriched["owner_name"] = owner.get("name") or enriched.get("owner_email") or ""
            return enriched

        all_active = [
            enrich(task)
            for task in tasks
            if task.get("status") not in _CLOSED
        ] + [
            enrich(subtask, is_subtask=True)
            for subtask in subtasks
            if subtask.get("status") not in _CLOSED
        ]

        # ── Weekly briefing: once per ISO week, per user ──────────────────────
        for user in users:
            email = user.get("email")
            if not email or not _should_send_weekly(user.get("last_reminder_sent"), today):
                continue

            owned_items = [item for item in all_active if item.get("owner_email") == email]
            overdue = [item for item in owned_items if _deadline_before(item.get("deadline"), today)]
            upcoming = [
                item for item in owned_items
                if _deadline_within(item.get("deadline"), today, threshold)
            ]
            overdue_keys = {_item_key(item) for item in overdue}
            upcoming_keys = {_item_key(item) for item in upcoming}
            active = [
                item for item in owned_items
                if _item_key(item) not in overdue_keys and _item_key(item) not in upcoming_keys
            ]
            supervised_blocked = [
                item for item in all_active
                if item.get("supervisor_email") == email
                and item.get("status") == "Blocked"
                and item.get("owner_email") != email
            ]

            # Claim the week BEFORE sending: the cron and a first session (or two
            # sessions on Monday morning) both saw last week's date and both
            # sent. Only the run whose conditional update returns the row sends.
            if not _claim_weekly(supabase, email, user.get("last_reminder_sent"), today_str):
                continue
            if send_weekly_briefing(
                to_email=email,
                name=user.get("name") or email,
                overdue=overdue,
                upcoming=upcoming,
                active=active,
                supervised_blocked=supervised_blocked,
                threshold=threshold,
            ):
                summary["briefings_sent"] += 1
            else:  # not sent: give the claim back so a later run retries
                _update_user_last_reminder(supabase, email, user.get("last_reminder_sent"))

        # ── One-shot alert the day after a deadline passed ────────────────────
        for table_name, records, is_subtask in (
            ("tasks", tasks, False),
            ("subtasks", subtasks, True),
        ):
            for record in records:
                if record.get("status") in _CLOSED:
                    continue
                if record.get("deadline") != yesterday:
                    continue
                if record.get("last_reminder_sent") == today_str:
                    continue

                if not _claim_item(supabase, table_name, record["id"],
                                   record.get("last_reminder_sent"), today_str):
                    continue          # another run is sending this alert
                enriched = enrich(record, is_subtask=is_subtask)
                recipients = [
                    email
                    for email in {record.get("owner_email"), record.get("supervisor_email")}
                    if email and email in approved_emails
                ]
                if not recipients:
                    continue

                sent_any = False
                for email in recipients:
                    if send_overdue_alert(enriched, email):
                        sent_any = True
                        summary["alerts_sent"] += 1

                if not sent_any:   # give the claim back
                    _update_item_last_reminder(supabase, table_name, record["id"],
                                               record.get("last_reminder_sent"))

        return summary

    except Exception as e:
        print(f"[scheduler] Errore durante il check scadenze: {e}")
        summary["error"] = str(e)
        return summary


def _claim(q, previous):
    """Conditional update: matches only while last_reminder_sent is still the
    value this run read. Returns True when this run won the row."""
    q = q.is_("last_reminder_sent", "null") if not previous else q.eq(
        "last_reminder_sent", str(previous)[:10])
    try:
        return bool(q.execute().data)
    except Exception as e:
        print(f"[scheduler] claim failed: {e}")
        return False


def _claim_weekly(supabase, email: str, previous, today_str: str) -> bool:
    return _claim(supabase.table("users").update({"last_reminder_sent": today_str})
                  .eq("email", email), previous)


def _claim_item(supabase, table: str, item_id: int, previous, today_str: str) -> bool:
    return _claim(supabase.table(table).update({"last_reminder_sent": today_str})
                  .eq("id", item_id), previous)


def _item_key(item: dict) -> tuple:
    return (item.get("id"), item.get("task_id"), item.get("sequence_id"), item.get("name"))


def _deadline_before(deadline_str: str | None, today: datetime.date) -> bool:
    if not deadline_str:
        return False
    try:
        return datetime.date.fromisoformat(deadline_str) < today
    except Exception:
        return False


def _deadline_within(deadline_str: str | None, today: datetime.date, threshold: int) -> bool:
    if not deadline_str:
        return False
    try:
        delta = (datetime.date.fromisoformat(deadline_str) - today).days
    except Exception:
        return False
    return 0 <= delta <= threshold


def _update_user_last_reminder(supabase, email: str, date_str: str):
    try:
        supabase.table("users").update({"last_reminder_sent": date_str}).eq("email", email).execute()
    except Exception as e:
        print(f"[scheduler] Impossibile aggiornare last_reminder_sent per user {email}: {e}")


def _update_item_last_reminder(supabase, table: str, record_id: int, date_str: str):
    try:
        supabase.table(table).update({"last_reminder_sent": date_str}).eq("id", record_id).execute()
    except Exception as e:
        print(f"[scheduler] Impossibile aggiornare last_reminder_sent ({table} #{record_id}): {e}")