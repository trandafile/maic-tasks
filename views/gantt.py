"""views/gantt.py — project Gantt linked to the tasks (admins; superusers on
their projects).

The Gantt is the plan (WPs, tasks, deliverables, milestones in dates or
project months M1..Mn); the app's tasks are the execution. Import the Gantt
(Excel, CSV, rows pasted from Excel, MS Project XML), turn its items into
tasks/deliverables, or link the existing ones, then follow the real progress.
Same feature as the ANTECNICA app (pages/H_Gantt.py).
"""

from __future__ import annotations

import datetime as _dt
import io

import altair as alt
import pandas as pd
import streamlit as st

from db import GANTT_MIGRATION_SQL, get_projects, get_settings, get_users
from utils import gantt_db as G
from utils.gantt import KIND_LABEL, parse_file, parse_text, progress, resolve

_COLOUR = {"WP": "#1A3E8B", "Task": "#4F7CAC", "Deliverable": "#E07A1F", "Milestone": "#C0392B"}

_TEMPLATE = [
    ["Code", "Name", "Type", "Start month", "End month", "Start", "End", "Lead", "Parent"],
    ["WP1", "Project management", "WP", 1, 36, None, None, "UNICAL", None],
    ["T1.1", "Technical coordination", "Task", 1, 36, None, None, "Luigi Boccia", "WP1"],
    ["D1.1", "Data management plan", "Deliverable", None, 6, None, None, None, "WP1"],
    ["MS1", "Kick-off", "Milestone", None, 1, None, None, None, None],
]

_PROMPT = """Convert the project timeline (Gantt) pasted below into a table with these TAB-separated columns and a header row:
Code	Name	Type	Start month	End month	Start	End	Lead	Parent
Rules:
- Code: WP1, T1.1, D1.1, MS1… as in the document (unique).
- Type: WP | Task | Deliverable | Milestone.
- Start month / End month: project months (1 = first month) when the Gantt is in months; otherwise leave them empty and fill Start/End as YYYY-MM-DD.
- Deliverables and milestones: the delivery month (or date) in End month (or End) is enough.
- Parent: the code of the WP the item belongs to (empty for WPs).
- Lead: partner or person in charge, when given.
Answer with the table only, no text before or after.

GANTT:
<paste here the Gantt, the work-plan table of the proposal or the list of WPs/tasks>"""


def _level(it: dict, by_id: dict) -> int:
    n, p = 0, it.get("parent_id")
    while p and n < 6:
        n += 1
        p = by_id.get(p, {}).get("parent_id")
    return n


def _label(it: dict, by_id: dict) -> str:
    return (" " * _level(it, by_id)) + f"{it['code']} {it['name']}"


def _d(v) -> _dt.date | None:
    if not v:
        return None
    if isinstance(v, _dt.date):
        return v
    try:
        return _dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def show_gantt():
    from utils.permissions import can_open, filter_projects, scoped_project_ids
    if not can_open("Project Gantt"):
        st.error("⛔ Restricted area — administrators and superusers only.")
        return
    st.title("🗓 Project Gantt")
    st.caption("The project timeline (WPs, tasks, deliverables, milestones) linked to the "
               "tasks of the app: import it, turn its items into tasks or link the existing "
               "ones, and follow the real progress.")
    if not G.available():
        st.warning("The Gantt tables are missing: run this in the Supabase SQL Editor, then reload.")
        st.code(GANTT_MIGRATION_SQL, language="sql")
        return

    projects = [p for p in (get_projects() or []) if not p.get("is_archived")]
    # superusers: projects they are enabled on or involved in
    projects = filter_projects(projects, scoped_project_ids(include_involved=True))
    if not projects:
        st.info("No active project available to you.")
        return
    counts = G.projects_with_gantt()
    projects.sort(key=lambda p: (p["id"] not in counts, (p.get("acronym") or p.get("name") or "")))
    proj = st.selectbox(
        "Project", projects,
        format_func=lambda p: (f"{p.get('code_letter') + ' · ' if p.get('code_letter') else ''}"
                               f"{p.get('acronym') or p.get('name')}"
                               + (f"  · 🗓 {counts[p['id']]} items" if p["id"] in counts else "")),
    )
    pstart = _d(proj.get("start_date"))
    items = G.list_items(proj["id"])
    users = get_users() or []
    names = {u["email"]: u.get("name") or u["email"] for u in users}

    t_chart, t_imp, t_tr, t_link = st.tabs(
        ["📊 Timeline", "📥 Import", "🔁 Turn into tasks", "🔗 Link tasks"])

    # ── Timeline ─────────────────────────────────────────────────────────────
    with t_chart:
        if not items:
            st.info("No Gantt for this project yet: import it from the «📥 Import» tab.")
        else:
            by_id = {i["id"]: i for i in items}
            linked = G.linked_tasks(proj["id"])
            prog = progress(
                [{"id": i["id"], "parent_id": i.get("parent_id"), "end": i.get("end_date")}
                 for i in items],
                [{"gantt_id": t["gantt_item_id"], "status": t.get("status"),
                  "due": t.get("deadline")} for t in linked])
            only_wp = st.toggle("WPs and milestones only", value=False)
            bars, points = [], []
            order = [_label(i, by_id) for i in items]
            for i in items:
                if only_wp and i["kind"] not in ("wp", "milestone"):
                    continue
                p = prog.get(i["id"]) or {}
                state = ""
                if p.get("n"):
                    state = f"{p['done']}/{p['n']} tasks"
                    state += " · ⚠️ late" if p.get("late") else (
                        " · ↗ deadlines past the end" if p.get("slip") else "")
                s, e = i.get("start_date"), i.get("end_date")
                if not s or not e:
                    continue
                row = {"Item": _label(i, by_id), "Type": KIND_LABEL[i["kind"]],
                       "Start": pd.Timestamp(s), "End": pd.Timestamp(e + _dt.timedelta(days=1)),
                       "Months": (f"M{i['start_month']}–M{i['end_month']}"
                                  if i.get("start_month") else ""),
                       "Progress": f"{p['pct'] * 100:.0f}%" if p.get("pct") is not None else "",
                       "State": state or "no linked task", "Lead": i.get("lead") or "—"}
                (points if (i["kind"] == "milestone" or s == e) else bars).append(row)
            shown = [o for o in order if o in {r["Item"] for r in bars + points}]
            if not shown:
                st.info("The items have no dates: check the project start date or the file.")
            else:
                colour = alt.Color("Type:N", scale=alt.Scale(domain=list(_COLOUR),
                                                             range=list(_COLOUR.values())),
                                   legend=alt.Legend(orient="top", title=None))
                y = alt.Y("Item:N", sort=shown, title=None,
                          axis=alt.Axis(labelLimit=380, labelFontSize=12))
                tip = ["Item", "Type", "Months", "Progress", "State", "Lead"]
                layers = []
                if bars:
                    db = pd.DataFrame(bars)
                    layers.append(alt.Chart(db).mark_bar(cornerRadius=3, height=16).encode(
                        x=alt.X("Start:T", title=None), x2="End:T", y=y, color=colour,
                        tooltip=tip))
                    layers.append(alt.Chart(db).mark_text(align="left", dx=4, color="white",
                                                          fontSize=11).encode(
                        x="Start:T", y=y, text="Progress:N"))
                if points:
                    dp = pd.DataFrame(points)
                    layers.append(alt.Chart(dp).mark_point(shape="diamond", size=160, filled=True)
                                  .encode(x="Start:T", y=y, color=colour, tooltip=tip))
                today = pd.DataFrame({"t": [pd.Timestamp(_dt.date.today())]})
                layers.append(alt.Chart(today).mark_rule(strokeDash=[4, 4], color="#888")
                              .encode(x="t:T"))
                st.altair_chart(alt.layer(*layers).properties(height=max(240, 26 * len(shown))),
                                use_container_width=True)
            with_deliv = {d["gantt_item_id"] for d in G.linked_deliverables(proj["id"])}
            table = []
            for i in items:
                p = prog.get(i["id"]) or {}
                flag = ("⚠️ late" if p.get("late") else "↗ slipping" if p.get("slip")
                        else "✅" if p.get("pct") == 1 else "")
                if i["id"] in with_deliv:
                    flag = (flag + " 📦 linked").strip()
                table.append({
                    "Code": i["code"], "Item": ("  " * _level(i, by_id)) + i["name"],
                    "Type": KIND_LABEL[i["kind"]], "Start": i.get("start_date"),
                    "End": i.get("end_date"),
                    "Months": (f"M{i['start_month']}–M{i['end_month']}"
                               if i.get("start_month") else ""),
                    "Linked tasks": f"{p.get('done', 0)}/{p['n']}" if p.get("n") else "",
                    "State": flag, "Lead": i.get("lead") or ""})
            st.dataframe(pd.DataFrame(table), hide_index=True, use_container_width=True,
                         column_config={"Start": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                        "End": st.column_config.DateColumn(format="DD/MM/YYYY")})

    # ── Import ───────────────────────────────────────────────────────────────
    with t_imp:
        if pstart:
            st.markdown(f"Formats: **Excel** (.xlsx), **CSV**, rows **copied from Excel** (paste "
                        f"below), **MS Project XML**. Headers in English or Italian. Project "
                        f"months M1…Mn become dates from the project start "
                        f"({pstart:%d/%m/%Y}).")
        else:
            st.warning("This project has no start date: project months (M1…) cannot become "
                       "dates. Set it in Admin Panel → Projects.")
        buf = io.BytesIO()
        pd.DataFrame(_TEMPLATE[1:], columns=_TEMPLATE[0]).to_excel(buf, index=False)
        c1, c2 = st.columns(2)
        c1.download_button("⬇️ Excel template", buf.getvalue(), "gantt_template.xlsx")
        with c2.popover("🤖 Prompt to convert a Gantt with an LLM"):
            st.code(_PROMPT, language="markdown")
        up = st.file_uploader("Gantt file", type=["xlsx", "xlsm", "csv", "txt", "xml"])
        text = st.text_area("…or paste the rows (with the header)", height=160)
        res = parse_file(up.name, up.getvalue()) if up is not None else (
            parse_text(text) if text.strip() else None)
        if res is not None:
            resolve(res, pstart)
            for e in res.errors:
                st.error(e)
            for w in res.warnings:
                st.warning(w)
            if res.rows:
                st.dataframe(pd.DataFrame([{
                    "Code": r.code, "Name": r.title, "Type": KIND_LABEL[r.kind],
                    "Parent": r.parent_code or "", "Start": r.start, "End": r.end,
                    "Months": f"M{r.start_month}–M{r.end_month}" if r.start_month else "",
                    "Lead": r.lead or ""} for r in res.rows]),
                    hide_index=True, use_container_width=True)
            if res.ok:
                have = {i["code"] for i in items}
                missing = have - {r.code for r in res.rows}
                new = sum(1 for r in res.rows if r.code not in have)
                st.info(f"{new} new item(s), {len(res.rows) - new} updated"
                        + (f", {len(missing)} existing item(s) not in the file" if missing else "")
                        + ".")
                remove = bool(missing) and st.checkbox(
                    f"Remove the {len(missing)} item(s) that are not in the file "
                    "(linked tasks stay, they only lose the link)")
                if st.button("📥 Import the Gantt", type="primary"):
                    try:
                        c = G.import_items(proj["id"], res.rows, remove_missing=remove)
                    except Exception as exc:
                        st.error(f"Import failed: {exc}")
                    else:
                        st.success(f"Gantt imported: {c['inserted']} new, {c['updated']} updated, "
                                   f"{c['removed']} removed.")
                        st.rerun()
        if items:
            with st.expander("🗑 Delete this project's Gantt"):
                ok = st.checkbox("I confirm: delete every item (tasks stay)")
                if st.button("Delete Gantt", disabled=not ok):
                    G.delete_gantt(proj["id"])
                    st.rerun()

    # ── Turn into tasks ──────────────────────────────────────────────────────
    with t_tr:
        if not items:
            st.info("Import the Gantt first.")
        else:
            linked = G.linked_tasks(proj["id"])
            done_ids = ({t["gantt_item_id"] for t in linked}
                        | {d["gantt_item_id"] for d in G.linked_deliverables(proj["id"])})
            show_all = st.toggle("Show items that already have linked work", value=False)
            cands = [i for i in items if i["kind"] in ("task", "deliverable")
                     and (show_all or i["id"] not in done_ids)]
            st.caption("Gantt task → task (deadline = end of the item, numbered automatically) · "
                       "Gantt deliverable → deliverable. WPs and milestones stay in the plan. "
                       "Everything created stays linked to its item.")
            if not cands:
                st.success("Every task and deliverable of the Gantt already has linked work.")
            else:
                from utils.task_import import People
                people = People(users)
                opts = ["—"] + sorted(names.values())
                by_name = {v: k for k, v in names.items()}

                def _owner(i):
                    if i.get("lead"):
                        em, err, _ = people.resolve(i["lead"])
                        if em and not err:
                            return names.get(em, "—")
                    return "—"

                df = pd.DataFrame([{
                    "Create": i["id"] not in done_ids, "Code": i["code"], "Name": i["name"],
                    "Type": KIND_LABEL[i["kind"]], "End": i.get("end_date"),
                    "Owner": _owner(i), "_id": i["id"]} for i in cands])
                ed = st.data_editor(
                    df, hide_index=True, use_container_width=True,
                    disabled=["Code", "Name", "Type", "End"],
                    column_order=["Create", "Code", "Name", "Type", "End", "Owner"],
                    column_config={"Owner": st.column_config.SelectboxColumn(options=opts),
                                   "End": st.column_config.DateColumn(format="DD/MM/YYYY")},
                    key=f"gantt_tr_{proj['id']}")
                from db import get_deliverables
                delivs = [d for d in (get_deliverables() or []) if d.get("project_id") == proj["id"]]
                o1, o2, o3 = st.columns(3)
                d_sel = o1.selectbox("Deliverable of the new tasks", [None] + delivs,
                                     format_func=lambda d: "— none (E.0) —" if d is None
                                     else d.get("name") or "")
                sup = o2.selectbox("Supervisor", ["—"] + sorted(names.values()))
                pref = o3.checkbox("Put the code before the name (e.g. «T2.1 …»)", value=True)
                try:
                    raw = get_settings().get("deliverable_types") or []
                    if isinstance(raw, str):
                        import json
                        raw = json.loads(raw)
                    types = [t for t in raw if t]
                except Exception:
                    types = []
                chosen = ed[ed["Create"]]
                if st.button(f"🔁 Create {len(chosen)} item(s)", type="primary",
                             disabled=chosen.empty):
                    by_id = {i["id"]: i for i in items}
                    sel = [by_id[int(i)] for i in chosen["_id"]]
                    owners = {int(r["_id"]): by_name.get(r["Owner"]) for _, r in chosen.iterrows()}
                    c = G.transfer(proj, sel, owners,
                                   deliverable_id=d_sel["id"] if d_sel else None,
                                   supervisor=by_name.get(sup), prefix_code=pref,
                                   me=st.session_state.get("user_email"),
                                   deliverable_type=(types[0] if types else None))
                    st.success(f"Created {c['tasks']} task(s) and {c['deliverables']} "
                               "deliverable(s), linked to the Gantt.")
                    st.rerun()

    # ── Link existing tasks ──────────────────────────────────────────────────
    with t_link:
        if not items:
            st.info("Import the Gantt first.")
        else:
            from db import get_deliverables, get_tasks
            lab = {i["id"]: f"{i['code']} {i['name']}" for i in items}
            by_lab = {v: k for k, v in lab.items()}
            opts = ["—"] + list(lab.values())
            what = st.radio("Link", ["Tasks", "Deliverables"], horizontal=True)
            if what == "Tasks":
                src = [t for t in (get_tasks() or []) if t.get("project_id") == proj["id"]]
                rows = [{"Item": f"{t.get('sequence_id') or ''} {t.get('name')}".strip(),
                         "Owner": names.get(t.get("owner_email"), "—"),
                         "Deadline": _d(t.get("deadline")),
                         "Gantt item": lab.get(t.get("gantt_item_id"), "—"), "_id": t["id"]}
                        for t in src]
            else:
                src = [d for d in (get_deliverables() or []) if d.get("project_id") == proj["id"]]
                rows = [{"Item": d.get("name"), "Owner": names.get(d.get("owner_email"), "—"),
                         "Deadline": _d(d.get("deadline")),
                         "Gantt item": lab.get(d.get("gantt_item_id"), "—"), "_id": d["id"]}
                        for d in src]
            if not rows:
                st.info(f"No {what.lower()} in this project.")
            else:
                df = pd.DataFrame(rows)
                ed = st.data_editor(
                    df, hide_index=True, use_container_width=True,
                    disabled=["Item", "Owner", "Deadline"],
                    column_order=["Item", "Owner", "Deadline", "Gantt item"],
                    column_config={"Gantt item": st.column_config.SelectboxColumn(options=opts),
                                   "Deadline": st.column_config.DateColumn(format="DD/MM/YYYY")},
                    key=f"gantt_link_{what}_{proj['id']}")
                changes = [(int(r["_id"]), by_lab.get(r["Gantt item"]))
                           for (_, r), (_, o) in zip(ed.iterrows(), df.iterrows())
                           if r["Gantt item"] != o["Gantt item"]]
                if st.button(f"💾 Save {len(changes)} link(s)", type="primary",
                             disabled=not changes):
                    n = G.link_many("tasks" if what == "Tasks" else "deliverables", changes)
                    st.success(f"{n} link(s) saved.")
                    st.rerun()

    if pstart is None and items:
        st.caption("Tip: set the project start date to see project months on the timeline.")
