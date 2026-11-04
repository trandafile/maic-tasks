"""utils/notifications.py — Email notification helpers.

All functions:
- Read SMTP config from DB settings before every send.
- If notifications_enabled=False or smtp_password is empty: log to console only.
- Handle SMTP exceptions gracefully without raising.
"""

import smtplib
import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


def _get_settings() -> dict:
    try:
        from db import get_settings
        return get_settings()
    except Exception:
        return {}


def _send(subject: str, body: str, to_email: str, html_body: str | None = None) -> bool:
    """Low-level send via STARTTLS. Returns True on success.

    Sends multipart/alternative: the plain-text part stays the fallback for
    clients that refuse HTML, the HTML part is what people actually see. Order
    matters — the last part attached is the preferred one.
    """
    cfg = _get_settings()

    if not cfg.get("notifications_enabled"):
        print(f"[notifications] Notifiche disabilitate — salto invio a {to_email}: {subject}")
        return False

    password = cfg.get("smtp_password", "")
    if not password:
        print(f"[notifications] smtp_password non configurata — salto invio a {to_email}: {subject}")
        return False

    host      = cfg.get("smtp_host", "smtp.gmail.com")
    port      = int(cfg.get("smtp_port", 587))
    user      = cfg.get("smtp_user", "")
    from_name = cfg.get("smtp_from_name", "MAIC LAB")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = f"{from_name} <{user}>"
    msg["To"]      = to_email
    msg.attach(MIMEText(body, "plain", "utf-8"))
    if html_body:
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(user, password)
            server.sendmail(user, [to_email], msg.as_string())
        print(f"[notifications] Email inviata a {to_email}: {subject}")
        return True
    except Exception as e:
        print(f"[notifications] Errore invio a {to_email}: {e}")
        return False


def _fmt_date(d: str | None) -> str:
    if not d:
        return "—"
    try:
        return datetime.date.fromisoformat(d).strftime("%d/%m/%Y")
    except Exception:
        return d



def _first_name(name: str | None, email: str | None = None) -> str:
    """First word of the name, never an IndexError: a blank name used to make
    the save look failed (the row was written, the e-mail step crashed)."""
    for v in (name, (email or "").split("@")[0], "there"):
        parts = str(v or "").split()
        if parts:
            return parts[0]
    return "there"

def _get_name_from_email(email: str) -> str:
    """Try to resolve display name from users table."""
    try:
        from core.supabase_client import supabase
        rows = supabase.table("users").select("name").eq("email", email).execute().data
        if rows:
            return rows[0].get("name", email)
    except Exception:
        pass
    return email


def send_task_assigned(task: dict, assignee_email: str, assigner_name: str) -> bool:
    """Notify assignee that a task has been assigned to them."""
    if not assignee_email:
        return False

    cfg       = _get_settings()
    app_url   = cfg.get("app_url", "http://localhost:8501")
    recipient_name = _first_name(_get_name_from_email(assignee_email), assignee_email)

    seq_id    = task.get("sequence_id") or f"T-{task.get('id', '?')}"
    task_name = task.get("name", "")
    deadline  = _fmt_date(task.get("deadline"))
    priority  = (task.get("priority") or "none").capitalize()
    project   = task.get("project_name", "")
    deliv     = task.get("deliverable_name", "")

    deliv_line = f"Deliverable: {deliv}\n" if deliv else ""

    subject = f"[MAIC LAB] Nuovo task assegnato: {seq_id} — {task_name}"
    body = (
        f"Ciao {recipient_name},\n\n"
        f"Ti è stato assegnato un nuovo task nel progetto {project}.\n\n"
        f"Task: {seq_id} — {task_name}\n"
        f"{deliv_line}"
        f"Scadenza: {deadline}\n"
        f"Priorità: {priority}\n"
        f"Assegnato da: {assigner_name}\n\n"
        f"Accedi all'app per i dettagli: {app_url}\n\n"
        f"— MAIC LAB Task Manager"
    )

    from utils import email_templates as T
    html = T.shell(
        preheader=f"{seq_id} — {task_name}",
        heading="Ti è stato assegnato un task",
        body_html="".join([
            T.paragraph(f"Ciao <b>{T.esc(recipient_name)}</b>,"),
            T.paragraph(
                f"<b>{T.esc(assigner_name)}</b> ti ha assegnato un nuovo task"
                + (f" nel progetto <b>{T.esc(project)}</b>." if project else ".")
            ),
            T.section("📌 NUOVO TASK", "normal", [task]),
            T.paragraph(
                f"Priorità: <b>{T.esc(priority)}</b>"
                + (f" · Deliverable: <b>{T.esc(deliv)}</b>" if deliv else ""),
                size=13, color=T.MUTED,
            ),
        ]),
        app_url=app_url,
        cta_label="Apri il task",
    )
    return _send(subject, body, assignee_email, html_body=html)


def send_task_comment(task: dict, recipient_email: str, author_name: str, body_text: str,
                      kind: str = "task") -> bool:
    """Notify an owner/supervisor that a new comment was posted on a task or,
    with ``kind="subtask"``, on a subtask."""
    if not recipient_email:
        return False

    cfg     = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    recipient_name = _first_name(_get_name_from_email(recipient_email), recipient_email)

    seq_id    = task.get("sequence_id") or f"{ {'subtask': 'S', 'deliverable': 'D'}.get(kind, 'T') }-{task.get('id', '?')}"
    task_name = task.get("name", "")
    project   = task.get("project_name", "")

    snippet = (body_text or "").strip()
    if len(snippet) > 500:
        snippet = snippet[:500].rstrip() + "…"

    project_line = f"Progetto: {project}\n" if project else ""
    subject = f"[MAIC LAB] Nuovo commento: {seq_id} — {task_name}"
    body = (
        f"Ciao {recipient_name},\n\n"
        f"{author_name} ha scritto un commento sul {kind} seguente.\n\n"
        f"{kind.capitalize()}: {seq_id} — {task_name}\n"
        f"{project_line}\n"
        f"Commento:\n{snippet}\n\n"
        f"Rispondi dall'app: {app_url}\n\n"
        f"— MAIC LAB Task Manager"
    )

    from utils import email_templates as T
    quote = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:12px 0;"><tr>'
        f'<td style="background:#F5F7FA;border-left:4px solid {T.BRAND};border-radius:5px;'
        f'padding:12px 14px;font-family:{T.FONT};font-size:14px;line-height:1.6;'
        f'color:{T.TEXT};white-space:pre-wrap;">{T.esc(snippet)}</td>'
        f"</tr></table>"
    )
    html = T.shell(
        preheader=f"{author_name}: {snippet[:80]}",
        heading=f"Nuovo commento su un tuo {kind}",
        body_html="".join([
            T.paragraph(f"Ciao <b>{T.esc(recipient_name)}</b>,"),
            T.paragraph(f"<b>{T.esc(author_name)}</b> ha commentato:"),
            quote,
            T.section(f"💬 {kind.upper()}", "normal", [task]),
        ]),
        app_url=app_url,
        cta_label="Rispondi",
    )
    return _send(subject, body, recipient_email, html_body=html)


# -- Deliverable completion sign-off -------------------------------------------

def _deliv_lines(deliverable: dict) -> tuple[str, str]:
    """(name, 'Progetto: X' line) for the plain-text bodies."""
    name = deliverable.get("name", "")
    proj = deliverable.get("project_name") or deliverable.get("_project") or ""
    return name, (f"Progetto: {proj}\n" if proj else "")


def _deliv_card(deliverable: dict, T) -> str:
    """The deliverable as one branded row, in the style of the task sections."""
    proj = deliverable.get("_project") or deliverable.get("project_name") or ""
    chips = (T.project_chip(proj) if proj else "") + T.deadline_chip(deliverable.get("deadline"))
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0" style="margin:12px 0;"><tr>'
        f'<td bgcolor="#F5F7FA" style="background-color:#F5F7FA;'
        f'border-left:4px solid {T.BRAND};border-radius:5px;padding:12px 14px;'
        f'font-family:{T.FONT};">'
        f'<div style="font-size:15px;font-weight:700;color:{T.TEXT};margin-bottom:6px;">'
        f'{T.esc(deliverable.get("name", ""))}</div>{chips}</td>'
        f'</tr></table>'
    )


def _quote_box(text: str, T, colour: str | None = None) -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0" style="margin:12px 0;"><tr>'
        f'<td bgcolor="#F5F7FA" style="background-color:#F5F7FA;border-left:4px solid '
        f'{colour or T.BRAND};border-radius:5px;padding:12px 14px;font-family:{T.FONT};'
        f'font-size:14px;line-height:1.6;color:{T.TEXT};white-space:pre-wrap;">'
        f'{T.esc(text)}</td></tr></table>'
    )


def send_deliverable_signoff_request(deliverable: dict, to_email: str,
                                     requester_name: str, note: str = "") -> bool:
    """Ask the supervisor to countersign a deliverable declared finished."""
    if not to_email:
        return False
    cfg = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    who = _first_name(_get_name_from_email(to_email), to_email)
    name, proj_line = _deliv_lines(deliverable)
    note = (note or "").strip()

    subject = f"[MAIC LAB] Da approvare: {name}"
    body = (
        f"Ciao {who},\n\n"
        f"{requester_name} dichiara concluso un deliverable di cui sei supervisor "
        f"e chiede la tua conferma.\n\n"
        f"Deliverable: {name}\n{proj_line}"
        f"Scadenza: {_fmt_date(deliverable.get('deadline'))}\n"
        + (f"\nNota di {requester_name}:\n{note}\n" if note else "")
        + f"\nIl deliverable NON risulta chiuso finché non lo approvi.\n"
        f"Apri l'app per approvarlo o rimandarlo indietro: {app_url}\n\n"
        f"— MAIC LAB Task Manager"
    )
    from utils import email_templates as T
    html = T.shell(
        preheader=f"{requester_name} chiede la tua conferma su {name}",
        heading="Un deliverable attende la tua conferma",
        body_html="".join([
            T.paragraph(f"Ciao <b>{T.esc(who)}</b>,"),
            T.paragraph(f"<b>{T.esc(requester_name)}</b> dichiara concluso questo "
                        f"deliverable e chiede la tua conferma."),
            _deliv_card(deliverable, T),
            (T.paragraph(f"Nota di <b>{T.esc(requester_name)}</b>:")
             + _quote_box(note, T)) if note else "",
            T.paragraph("Finché non lo approvi, il deliverable <b>non risulta chiuso</b>.",
                        size=13, color=T.MUTED),
        ]),
        app_url=app_url,
        cta_label="Approva o rimanda indietro",
    )
    return _send(subject, body, to_email, html_body=html)


def send_deliverable_signoff_approved(deliverable: dict, to_email: str,
                                      approver_name: str, note: str = "") -> bool:
    """Tell whoever asked that the deliverable is now closed."""
    if not to_email:
        return False
    cfg = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    who = _first_name(_get_name_from_email(to_email), to_email)
    name, proj_line = _deliv_lines(deliverable)
    note = (note or "").strip()

    subject = f"[MAIC LAB] Approvato: {name}"
    body = (
        f"Ciao {who},\n\n"
        f"{approver_name} ha confermato la conclusione del deliverable: "
        f"ora risulta chiuso.\n\n"
        f"Deliverable: {name}\n{proj_line}"
        + (f"\nNota di {approver_name}:\n{note}\n" if note else "")
        + f"\n{app_url}\n\n— MAIC LAB Task Manager"
    )
    from utils import email_templates as T
    html = T.shell(
        preheader=f"{approver_name} ha approvato {name}",
        heading="Deliverable approvato e chiuso",
        body_html="".join([
            T.paragraph(f"Ciao <b>{T.esc(who)}</b>,"),
            T.paragraph(f"<b>{T.esc(approver_name)}</b> ha confermato la conclusione: "
                        f"il deliverable risulta <b>chiuso</b>."),
            _deliv_card(deliverable, T),
            (T.paragraph(f"Nota di <b>{T.esc(approver_name)}</b>:")
             + _quote_box(note, T, "#2E8B6E")) if note else "",
        ]),
        app_url=app_url,
        cta_label="Apri il Task Manager",
    )
    return _send(subject, body, to_email, html_body=html)


def send_deliverable_signoff_rejected(deliverable: dict, to_email: str,
                                      approver_name: str, reason: str = "") -> bool:
    """Send it back to the owner, with the reason."""
    if not to_email:
        return False
    cfg = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    who = _first_name(_get_name_from_email(to_email), to_email)
    name, proj_line = _deliv_lines(deliverable)
    reason = (reason or "").strip()

    subject = f"[MAIC LAB] Da rivedere: {name}"
    body = (
        f"Ciao {who},\n\n"
        f"{approver_name} ha riesaminato il deliverable e chiede altro lavoro "
        f"prima di poterlo chiudere.\n\n"
        f"Deliverable: {name}\n{proj_line}"
        + (f"\nMotivo:\n{reason}\n" if reason else "")
        + f"\nQuando è pronto puoi richiedere di nuovo l'approvazione: {app_url}\n\n"
        f"— MAIC LAB Task Manager"
    )
    from utils import email_templates as T
    html = T.shell(
        preheader=f"{approver_name} chiede una revisione su {name}",
        heading="Deliverable rimandato indietro",
        body_html="".join([
            T.paragraph(f"Ciao <b>{T.esc(who)}</b>,"),
            T.paragraph(f"<b>{T.esc(approver_name)}</b> chiede altro lavoro prima "
                        f"di poter chiudere questo deliverable."),
            _deliv_card(deliverable, T),
            (T.paragraph("Motivo:") + _quote_box(reason, T, "#B4472E")) if reason else "",
            T.paragraph("Quando è pronto, richiedi di nuovo l'approvazione dall'app.",
                        size=13, color=T.MUTED),
        ]),
        app_url=app_url,
        cta_label="Apri il deliverable",
    )
    return _send(subject, body, to_email, html_body=html)


def send_item_reopened(item: dict, to_email: str, actor_name: str,
                       reason: str = "") -> bool:
    """A supervisor reviewed a task/subtask declared closed and reopened it."""
    if not to_email:
        return False
    cfg = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    who = _first_name(_get_name_from_email(to_email), to_email)
    kind = "subtask" if item.get("_kind") == "subtask" else "task"
    name = item.get("name", "")
    seq = item.get("sequence_id")
    label = f"{seq} — {name}" if seq else name
    reason = (reason or "").strip()

    subject = f"[MAIC LAB] Riaperto: {label}"
    body = (
        f"Ciao {who},\n\n"
        f"{actor_name} ha verificato il {kind} che avevi chiuso e lo ha riaperto: "
        f"ora risulta di nuovo 'Working on'.\n\n"
        f"{kind.capitalize()}: {label}\n"
        + (f"\nMotivo:\n{reason}\n" if reason else "")
        + f"\n{app_url}\n\n— MAIC LAB Task Manager"
    )
    from utils import email_templates as T
    html = T.shell(
        preheader=f"{actor_name} ha riaperto {name}",
        heading=f"Un tuo {kind} è stato riaperto",
        body_html="".join([
            T.paragraph(f"Ciao <b>{T.esc(who)}</b>,"),
            T.paragraph(f"<b>{T.esc(actor_name)}</b> ha verificato il {kind} che avevi "
                        f"chiuso e lo ha riaperto: ora risulta di nuovo "
                        f"<b>Working on</b>."),
            T.section("↩ RIAPERTO", "normal", [item]),
            (T.paragraph("Motivo:") + _quote_box(reason, T, "#B4472E")) if reason else "",
        ]),
        app_url=app_url,
        cta_label="Apri il Task Manager",
    )
    return _send(subject, body, to_email, html_body=html)


def send_deadline_reminder(task: dict, assignee_email: str, days_left: int) -> bool:
    """Notify assignee that deadline is approaching."""
    if not assignee_email:
        return False

    cfg       = _get_settings()
    app_url   = cfg.get("app_url", "http://localhost:8501")
    recipient_name = _first_name(_get_name_from_email(assignee_email), assignee_email)

    seq_id    = task.get("sequence_id") or f"T-{task.get('id', '?')}"
    task_name = task.get("name", "")
    deadline  = _fmt_date(task.get("deadline"))
    priority  = (task.get("priority") or "none").capitalize()
    project   = task.get("project_name", "")

    subject = f"[MAIC LAB] Scadenza imminente: {seq_id} — {task_name} ({days_left}gg)"
    body = (
        f"Ciao {recipient_name},\n\n"
        f"Il task seguente scade tra {days_left} giorno/i.\n\n"
        f"Task: {seq_id} — {task_name}\n"
        f"Progetto: {project}\n"
        f"⚠️  Scadenza: {deadline} (tra {days_left} gg)\n"
        f"Priorità: {priority}\n\n"
        f"Accedi all'app per aggiornare lo stato: {app_url}\n\n"
        f"— MAIC LAB Task Manager"
    )
    return _send(subject, body, assignee_email)


def send_task_overdue(task: dict, assignee_email: str) -> bool:
    """Notify assignee that task deadline has passed."""
    if not assignee_email:
        return False

    cfg       = _get_settings()
    app_url   = cfg.get("app_url", "http://localhost:8501")
    recipient_name = _first_name(_get_name_from_email(assignee_email), assignee_email)

    seq_id    = task.get("sequence_id") or f"T-{task.get('id', '?')}"
    task_name = task.get("name", "")
    deadline  = _fmt_date(task.get("deadline"))
    project   = task.get("project_name", "")

    subject = f"[MAIC LAB] Task scaduto: {seq_id} — {task_name}"
    body = (
        f"Ciao {recipient_name},\n\n"
        f"Il task seguente ha superato la scadenza senza essere completato.\n\n"
        f"Task: {seq_id} — {task_name}\n"
        f"Progetto: {project}\n"
        f"❌ Scadenza: {deadline} (scaduto)\n\n"
        f"Accedi all'app per aggiornare lo stato: {app_url}\n\n"
        f"— MAIC LAB Task Manager"
    )
    return _send(subject, body, assignee_email)


def send_test_email(to_email: str) -> tuple[bool, str]:
    """Send a test email. Returns (success, message)."""
    subject = "[MAIC LAB] Test configurazione email"
    body = (
        "Questa è un'email di test inviata dal pannello Admin di MAIC LAB Task Manager.\n\n"
        "Se hai ricevuto questo messaggio, la configurazione SMTP è corretta.\n\n"
        "— MAIC LAB Task Manager"
    )
    ok = _send(subject, body, to_email)
    if ok:
        return True, "Email di test inviata con successo."
    else:
        cfg = _get_settings()
        if not cfg.get("notifications_enabled"):
            return False, "Le notifiche sono disabilitate. Attivale prima di inviare il test."
        if not cfg.get("smtp_password"):
            return False, "Password SMTP non configurata."
        return False, "Invio fallito. Controlla la console per i dettagli."


def send_master_status_report_to_admins(subject: str, body: str) -> tuple[bool, int, int]:
    """Send the Master Status Report to all approved admins.

    Returns:
        (all_sent_ok, sent_count, total_admins)
    """
    try:
        from core.supabase_client import supabase
        admins = (
            supabase.table("users")
            .select("email")
            .eq("role", "admin")
            .eq("is_approved", True)
            .execute()
            .data
            or []
        )
        emails = [a.get("email") for a in admins if a.get("email")]
    except Exception as e:
        print(f"[notifications] Error fetching admins: {e}")
        return False, 0, 0

    sent = 0
    ok_all = True
    for em in emails:
        ok = _send(subject=subject, body=body, to_email=em)
        sent += 1 if ok else 0
        ok_all = ok_all and ok
    return ok_all, sent, len(emails)


_MONTHS_IT = {
    1: "gennaio",
    2: "febbraio",
    3: "marzo",
    4: "aprile",
    5: "maggio",
    6: "giugno",
    7: "luglio",
    8: "agosto",
    9: "settembre",
    10: "ottobre",
    11: "novembre",
    12: "dicembre",
}


def _fmt_date_slash(d: str | None) -> str:
    if not d:
        return "—"
    try:
        return datetime.date.fromisoformat(d).strftime("%d/%m/%Y")
    except Exception:
        return d


def _fmt_date_it_long(value: datetime.date) -> str:
    return f"{value.day:02d} {_MONTHS_IT[value.month]} {value.year}"


def _delta_label(dl_str: str | None) -> str:
    if not dl_str:
        return "senza scadenza"
    try:
        delta = (datetime.date.fromisoformat(dl_str) - datetime.date.today()).days
    except Exception:
        return "scadenza non valida"
    if delta < 0:
        return f"scaduto da {abs(delta)} giorni"
    if delta == 0:
        return "scade oggi"
    return f"tra {delta} giorni"


def _task_sort_key(item: dict) -> tuple[int, str, str]:
    deadline = item.get("deadline") or "9999-12-31"
    return (0 if item.get("deadline") else 1, deadline, str(item.get("sequence_id") or ""))


def _sequence_label(item: dict) -> str:
    if item.get("sequence_id"):
        return str(item["sequence_id"])
    return f"T-{item.get('id', '?')}"


def send_weekly_briefing(
    to_email: str,
    name: str,
    overdue: list[dict],
    upcoming: list[dict],
    active: list[dict],
    supervised_blocked: list[dict],
    threshold: int = 14,
) -> bool:
    """Build and send the weekly plain-text digest."""
    if not to_email:
        return False

    cfg = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    today = datetime.date.today()
    monday = today - datetime.timedelta(days=today.weekday())
    friday = monday + datetime.timedelta(days=4)
    first_name = _first_name(name, to_email)

    overdue_sorted = sorted(overdue, key=_task_sort_key)
    upcoming_sorted = sorted(upcoming, key=_task_sort_key)
    active_sorted = sorted(active, key=_task_sort_key)
    supervised_sorted = sorted(supervised_blocked, key=_task_sort_key)

    combined = []
    seen = set()
    for item in overdue_sorted + upcoming_sorted + active_sorted:
        key = (item.get("id"), item.get("task_id"), item.get("sequence_id"), item.get("name"))
        if key in seen:
            continue
        seen.add(key)
        combined.append(item)
    combined.sort(key=_task_sort_key)

    if overdue_sorted or upcoming_sorted:
        intro = f"Hai {len(overdue_sorted)} task scaduti e {len(upcoming_sorted)} in scadenza da gestire."
    else:
        intro = (
            "Non hai scadenze imminenti questa settimana. "
            "Di seguito trovi tutti i tuoi task attivi."
        )

    lines = [
        f"Ciao {first_name},",
        "",
        f"Ecco il tuo riepilogo per la settimana del {_fmt_date_it_long(monday)} - {_fmt_date_it_long(friday)}.",
        intro,
        "",
    ]

    if overdue_sorted:
        lines.append(f"-- SCADUTI ({len(overdue_sorted)}) --")
        for item in overdue_sorted:
            lines.append(f"• {_sequence_label(item)} — {item.get('name', '')}")
            lines.append(
                f"  {_delta_label(item.get('deadline'))} · Status: {item.get('status') or '—'} · Progetto: {item.get('project_acronym') or '—'}"
            )
        lines.append("")

    if upcoming_sorted:
        lines.append(f"-- IN SCADENZA ENTRO {threshold} GIORNI ({len(upcoming_sorted)}) --")
        for item in upcoming_sorted:
            lines.append(f"• {_sequence_label(item)} — {item.get('name', '')}")
            lines.append(
                f"  Scadenza: {_fmt_date_slash(item.get('deadline'))} · {_delta_label(item.get('deadline'))} · Status: {item.get('status') or '—'}"
            )
            lines.append(f"  Progetto: {item.get('project_acronym') or '—'}")
        lines.append("")

    if supervised_sorted:
        lines.append(f"-- DA SBLOCCARE - IN SUPERVISIONE ({len(supervised_sorted)}) --")
        for item in supervised_sorted:
            owner_label = item.get("owner_name") or item.get("owner_email") or "—"
            lines.append(f"• {_sequence_label(item)} — {item.get('name', '')}")
            lines.append(
                f"  Progetto: {item.get('project_acronym') or '—'} · Assegnato a: {owner_label}"
            )
        lines.append("")

    lines.append(f"-- TUTTI I TUOI TASK ATTIVI ({len(combined)}) --")
    for item in combined:
        lines.append(f"• {_sequence_label(item)} — {item.get('name', '')}")
        lines.append(
            f"  [{item.get('status') or '—'}] scadenza {_fmt_date_slash(item.get('deadline'))} · {item.get('project_acronym') or '—'}"
        )

    lines.extend([
        "",
        "----------------------------------------",
        f"Accedi all'app: {app_url}",
        "----------------------------------------",
        "",
        "— MAIC LAB Task Manager",
        "Università della Calabria",
    ])

    subject = f"[MAIC LAB] Riepilogo settimanale — {today.strftime('%d/%m/%Y')}"
    body = "\n".join(lines)

    # ── HTML version ─────────────────────────────────────────────────────────
    from utils import email_templates as T

    # Open with what the person achieved, not with what they owe: a digest that
    # only ever lists debts trains people to stop opening it.
    completed_recent = []
    try:
        from db import get_activity_stats
        _st = get_activity_stats(user_email=to_email, weeks=1)
        completed_recent = list(_st.get("completed_by_week", {}).values())
    except Exception:
        pass
    done_week = sum(completed_recent)

    opening = (
        f"nell'ultima settimana hai <b>completato {done_week} "
        f"{'task' if done_week == 1 else 'task'}</b>. "
        if done_week
        else ""
    )

    blocks = [
        T.paragraph(f"Ciao <b>{T.esc(first_name)}</b>,"),
        T.paragraph(
            f"{opening}Ecco il riepilogo per la settimana del "
            f"<b>{T._fmt(monday.isoformat())} – {T._fmt(friday.isoformat())}</b>.",
        ),
        T.stat_tiles([
            ("completati", done_week, "normal"),
            ("scaduti", len(overdue_sorted), "overdue"),
            (f"entro {threshold}g", len(upcoming_sorted), "due_soon"),
            ("da sbloccare", len(supervised_sorted), "blocked"),
        ]),
        T.section("🔴 SCADUTI", "overdue", overdue_sorted, threshold),
        T.section(f"🟠 IN SCADENZA ENTRO {threshold} GIORNI", "due_soon", upcoming_sorted, threshold),
        T.section("🚫 DA SBLOCCARE — IN SUPERVISIONE", "blocked", supervised_sorted, threshold),
        T.section("📋 TUTTI I TUOI TASK ATTIVI", "normal", combined, threshold),
    ]
    if not combined and not overdue_sorted and not upcoming_sorted:
        blocks.append(T.paragraph(
            "✅ Non hai task attivi in questo momento. Buona settimana!",
            color=T.URGENCY["normal"][0],
        ))

    html = T.shell(
        preheader=intro,
        heading="Il tuo riepilogo settimanale",
        body_html="".join(blocks),
        app_url=app_url,
        cta_label="Apri il Task Manager",
    )
    return _send(subject, body, to_email, html_body=html)


def send_overdue_alert(task: dict, to_email: str) -> bool:
    """Send the one-shot alert when a task becomes overdue."""
    if not to_email:
        return False

    cfg = _get_settings()
    app_url = cfg.get("app_url", "http://localhost:8501")
    seq_id = _sequence_label(task)
    task_name = task.get("name", "")
    project_name = task.get("project_name") or task.get("project_acronym") or ""
    deadline = _fmt_date_slash(task.get("deadline"))
    status = task.get("status") or "—"

    subject = f"[MAIC LAB] Task scaduto: {seq_id} — {task_name}"
    body = (
        "Il task seguente è scaduto ieri e non risulta completato.\n\n"
        f"Task: {seq_id} — {task_name}\n"
        f"Progetto: {project_name}\n"
        f"Scadenza: {deadline}\n"
        f"Status attuale: {status}\n\n"
        f"Aggiorna lo status sull'app: {app_url}\n\n"
        "— MAIC LAB Task Manager"
    )

    from utils import email_templates as T
    html = T.shell(
        preheader=f"{seq_id} — {task_name} è scaduto",
        heading="Un task è scaduto",
        body_html="".join([
            T.paragraph("Il task seguente è <b>scaduto ieri</b> e non risulta completato."),
            T.section("🔴 SCADUTO", "overdue", [task]),
            T.paragraph(
                "Se il lavoro è concluso, aggiorna lo stato. Se sei bloccato, "
                "segnalalo mettendo il task su <b>Blocked</b>: il supervisore lo vedrà "
                "subito in dashboard.",
                size=13, color=T.MUTED,
            ),
        ]),
        app_url=app_url,
        cta_label="Aggiorna lo stato",
    )
    return _send(subject, body, to_email, html_body=html)
