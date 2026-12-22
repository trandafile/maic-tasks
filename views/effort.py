"""views/effort.py — multi-year effort planning of the staff (admin only).

How many person-hours are committed on running projects and planned on
proposals, per person and year, against each person's annual capacity.
Same model as the ANTECNICA app (allocation person × project/proposal, hours
per year). Logic in utils/effort.py, data in utils/effort_db.py.
"""

from __future__ import annotations

import datetime as _dt

import altair as alt
import pandas as pd
import streamlit as st

from db import EFFORT_MIGRATION_SQL, get_projects, get_settings, get_users
from utils import effort as E
from utils import effort_db as D
from utils.effort_grid import effort_grid


def _d(v):
    return E._date(v)


def _hours_per_pm() -> float:
    try:
        return float(get_settings().get("hours_per_pm") or E.DEFAULT_HOURS_PER_PM)
    except (TypeError, ValueError):
        return E.DEFAULT_HOURS_PER_PM


def _proj_label(p: dict) -> str:
    return (f"{p.get('code_letter') + ' · ' if p.get('code_letter') else ''}"
            f"{p.get('acronym') or p.get('name')}")


def _prop_label(p: dict) -> str:
    return f"📝 {p.get('acronym') or p.get('name')} ({p.get('status')}, {p.get('success_probability') or 0}%)"


_PROPOSAL_ROLES = ["Coordinator", "Partner", "Third party"]


# ── Allocations tab ───────────────────────────────────────────────────────────

def _item_label(kind: str, item: dict) -> str:
    return _proj_label(item) if kind == "project" else _prop_label(item)


def _open_columns(kind: str, item_id: int, y0: int, y1: int) -> None:
    """Show the columns of an item from the next run on, when the widgets it
    changes (years, «Show proposals», item) can still be set."""
    st.session_state["_eff_open_next"] = (kind, item_id, y0, y1)


def _apply_open_columns() -> None:
    req = st.session_state.pop("_eff_open_next", None)
    if not req:
        return
    kind, item_id, y0, y1 = req
    st.session_state.setdefault("_eff_opened", {})[(kind, item_id)] = (y0, y1)
    s0, s1 = st.session_state["_eff_years"]
    if y0 < s0 or y1 > s1:
        st.session_state["_eff_years"] = (min(s0, y0), max(s1, y1))
        st.session_state["_eff_years_start"] = st.session_state["_eff_years"]
        st.session_state["_eff_years_n"] = st.session_state.get("_eff_years_n", 0) + 1
    if kind == "proposal":
        st.session_state["eff_ov_props"] = True
    st.session_state["eff_pick"] = (kind, item_id)


def _allocation_grid(users, projects, proposals, plan, hpm, this_year) -> None:
    """People in rows; per year, the projects (and proposals) with hours or
    just opened as editable columns, then the free hours of that year."""
    st.session_state.setdefault("_eff_years_start", (this_year - 1, this_year + 3))
    st.session_state.setdefault("_eff_years", st.session_state["_eff_years_start"])
    st.session_state.setdefault("eff_ov_props", False)
    _apply_open_columns()
    # Always there, even empty: an element appearing above the grid moves it in
    # the page tree and Streamlit reloads it, losing the unsaved edits.
    flash_slot = st.container()
    flash = st.session_state.pop("_eff_flash", None)
    if flash:
        (flash_slot.success if flash[0] else flash_slot.error)(flash[1])

    # A range slider needs `value`, which must not be mixed with a widget state
    # set by code: to widen the range, a new key redraws it from _eff_years_start.
    s0, s1 = st.session_state["_eff_years_start"]
    c1, c2, c3 = st.columns([2, 1, 1])
    y0, y1 = c1.select_slider(
        "Years", options=list(range(min(this_year - 3, s0), max(this_year + 8, s1) + 1)),
        value=(s0, s1), key=f"eff_ov_years_{st.session_state.get('_eff_years_n', 0)}")
    st.session_state["_eff_years"] = (y0, y1)
    with_props = c2.toggle("Show proposals", key="eff_ov_props",
                           help="Open proposals as columns, at their full planned hours, "
                                "and subtracted from the free hours. Granted proposals "
                                "are always shown.")
    staff_only = c3.toggle("Staff only", value=True, key="eff_ov_staff")
    people = [u for u in users if u.get("is_staff")] if staff_only else users
    if not people:
        st.info("Nobody is flagged as staff yet: tick them in «👥 Staff & capacity», "
                "or turn off «Staff only».")
        return
    people = sorted(people, key=lambda u: (u.get("name") or u["email"]).lower())
    columns, table = E.allocation_grid(
        plan, people, projects, proposals, list(range(y0, y1 + 1)),
        include_proposals=with_props, opened=st.session_state.get("_eff_opened"))
    labels = {("project", p["id"]): _proj_label(p) for p in projects}
    labels |= {("proposal", p["id"]): "📝 " + (p.get("acronym") or p.get("name") or str(p["id"]))
               for p in proposals}
    req = effort_grid(columns, table, labels, hpm, ack=st.session_state.get("_eff_ack"),
                      key="eff_grid")
    st.caption("Click a cell to type the hours; Enter or the arrows move up and down. "
               "Free h = capacity − hours shown that year: 🟩 50% or more free · 🟨 15–50% · "
               f"🟧 under 15% · 🟥 over-booked. 1 PM = {hpm:.2f} h (hover a total to read it in PM).")

    if req and req.get("nonce") != (st.session_state.get("_eff_ack") or {}).get("nonce"):
        try:
            cells = E.parse_changes(req.get("changes") or [], {u["email"] for u in users},
                                    set(labels))
            ok, msg = D.save_cells(cells, by=st.session_state.get("user_email"))
        except ValueError as exc:
            ok, msg = False, str(exc)
        st.session_state["_eff_ack"] = {"nonce": req["nonce"], "ok": ok}
        st.session_state["_eff_flash"] = (ok, msg)
        st.rerun()


@st.dialog("New proposal", width="large")
def _new_proposal_dialog(this_year: int) -> None:
    with st.form("eff_new_prop", border=False):
        a, b = st.columns([2, 1])
        name = a.text_input("Name *")
        acronym = b.text_input("Acronym", help="Title of the column in the grid.")
        a, b = st.columns(2)
        programme = a.text_input("Call / programme")
        role = b.selectbox("Role", _PROPOSAL_ROLES, index=None, placeholder="—")
        a, b, c = st.columns(3)
        status = a.selectbox("Status", E.OPEN)
        prob = b.number_input("Success probability %", 0, 100, 30, step=5)
        submission = c.date_input("Submission date", value=None, format="DD/MM/YYYY")
        a, b, c = st.columns(3)
        start = a.date_input("Expected start *", value=_dt.date(this_year + 1, 1, 1),
                             format="DD/MM/YYYY")
        months = b.number_input("Duration (months) *", 1, 120, 36)
        budget = c.number_input("Budget €", min_value=0, value=None, step=1000)
        notes = st.text_area("Notes", height=80)
        if not st.form_submit_button("Create and add to the grid", type="primary"):
            return
    if not name.strip() or not start:
        st.error("Name and expected start are required.")
        return
    data = {"name": name.strip(), "acronym": acronym.strip() or None,
            "programme": programme.strip() or None, "role": role, "status": status,
            "success_probability": int(prob), "expected_start": start.isoformat(),
            "submission_date": submission.isoformat() if submission else None,
            "duration_months": int(months), "budget_eur": budget, "notes": notes.strip() or None}
    ok, msg, row = D.save_proposal(data)
    if not ok:
        st.error(msg)
        return
    years = E.years_between(*E.proposal_period(data))
    _open_columns("proposal", row["id"], years[0], years[-1])
    st.session_state["_eff_flash"] = (True, f"Proposal «{name.strip()}» created: type its hours below.")
    st.rerun()


@st.dialog("Change the period")
def _period_dialog(kind: str, item: dict, plan: list[dict], this_year: int) -> None:
    st.markdown(f"**{_item_label(kind, item)}**")
    c1, c2 = st.columns(2)
    if kind == "project":
        s, e = E.project_period(item)
        start = c1.date_input("Start", value=s or _dt.date(this_year, 1, 1), format="DD/MM/YYYY",
                              min_value=_dt.date(2000, 1, 1), max_value=_dt.date(2100, 12, 31))
        end = c2.date_input("End", value=e or _dt.date(this_year + 2, 12, 31), format="DD/MM/YYYY",
                            min_value=_dt.date(2000, 1, 1), max_value=_dt.date(2100, 12, 31))
        st.caption("These are the official dates of the project, used in the whole app "
                   "(Projects, reports, new Gantt imports).")
    else:
        s, _ = E.proposal_period(item)
        start = c1.date_input("Expected start", value=s or _dt.date(this_year + 1, 1, 1),
                              format="DD/MM/YYYY", min_value=_dt.date(2000, 1, 1),
                              max_value=_dt.date(2090, 12, 31))
        months = c2.number_input("Duration (months)", 1, 120, int(item.get("duration_months") or 36))
        end = E.add_months(start, int(months)) - _dt.timedelta(days=1) if start else None
    if not start or not end or end < start:
        st.error("The end must follow the start.")
        return
    outside = sorted({r["year"] for r in plan if r.get(f"{kind}_id") == item["id"]
                      and float(r.get("hours") or 0) and not start.year <= r["year"] <= end.year})
    if outside:
        st.warning(f"Hours are planned outside this period ({', '.join(map(str, outside))}): "
                   "they stay in the grid, move or clear them there.")
    if st.button("💾 Save period", type="primary"):
        if kind == "project":
            ok, msg = D.save_project_period(item["id"], start, end)
        else:
            ok, msg, _ = D.save_proposal({"expected_start": start.isoformat(),
                                          "duration_months": int(months)}, item["id"])
        if not ok:
            st.error(msg)
            return
        _open_columns(kind, item["id"], start.year, end.year)
        st.session_state["_eff_flash"] = (True, "Period saved.")
        st.rerun()


def _allocation_add(users, projects, proposals, plan, hpm, this_year) -> None:
    """Below the grid: pick a project or a proposal and the years to plan."""
    st.markdown("##### ➕ Add a project or a proposal")
    items = {("project", p["id"]): p for p in projects}
    items |= {("proposal", p["id"]): p for p in proposals if p.get("status") not in E.DEAD}
    if st.session_state.get("eff_pick") not in items:
        st.session_state.pop("eff_pick", None)      # archived or closed meanwhile
    c1, c2, c3, c4 = st.columns([4, 1, 1, 1.6], vertical_alignment="bottom")
    pick = c1.selectbox("Project or proposal (📝)", list(items), key="eff_pick", index=None,
                        format_func=lambda k: _item_label(k[0], items[k]),
                        placeholder="Choose…") if items else None
    period = []
    if pick:
        kind, item = pick[0], items[pick]
        start, end = (E.project_period if kind == "project" else E.proposal_period)(item)
        period = E.years_between(start, end)
    first, last = (period[0], period[-1]) if period else (this_year, this_year + 2)
    options = list(range(min(first, this_year - 5), max(last, this_year + 10) + 1))
    sfx = f"{pick}_{first}_{last}"                  # new item or period → its own defaults
    y0 = c2.selectbox("From", options, index=options.index(first), key=f"eff_from_{sfx}",
                      disabled=not pick)
    y1 = c3.selectbox("To", options, index=options.index(last), key=f"eff_to_{sfx}",
                      disabled=not pick)
    if c4.button("Add to the grid", type="primary", use_container_width=True,
                 disabled=not pick or y1 < y0):
        _open_columns(*pick, y0, y1)
        st.rerun()
    if y1 < y0:
        st.error("«To» comes before «From».")

    b1, b2, b3, _ = st.columns([1.3, 1.3, 1.5, 2.5])
    if b1.button("📝 New proposal…", use_container_width=True):
        _new_proposal_dialog(this_year)
    if b2.button("📅 Change period…", use_container_width=True, disabled=not pick,
                 help="Start and end of the chosen project or proposal."):
        _period_dialog(kind, item, plan, this_year)
    if b3.button("Hide empty columns", use_container_width=True,
                 disabled=not st.session_state.get("_eff_opened"),
                 help="Removes the added columns that have no saved hours."):
        st.session_state.pop("_eff_opened", None)
        st.rerun()
    if pick:
        st.caption((f"Period {start:%d/%m/%Y} → {end:%d/%m/%Y}. " if start and end
                    else "No period set. ")
                   + "An added column without saved hours is there until you leave the session.")

    if pick:
        with st.expander("➗ Spread a total over the period (pro-rata by days)"):
            if not (start and end):
                st.caption("Set the period first («📅 Change period…»).")
                return
            staff = [u for u in users if u.get("is_staff")] or users
            names = {u["email"]: u.get("name") or u["email"] for u in staff}
            with st.form(f"eff_spread_{pick}"):
                f1, f2, f3 = st.columns([2, 1, 1])
                who = f1.selectbox("Person", sorted(names, key=lambda e: names[e].lower()),
                                   format_func=names.get)
                amount = f2.number_input("Total", min_value=0.0, step=1.0)
                unit = f3.radio("Unit", ["PM", "hours"], horizontal=True)
                st.caption("Replaces the person's hours in the years of the period and saves "
                           "at once.")
                if st.form_submit_button("Spread and save"):
                    per_year = E.spread(amount * hpm if unit == "PM" else amount, start, end)
                    ok, msg = D.save_cells([(who, *pick, y, h) for y, h in per_year.items()],
                                           by=st.session_state.get("user_email"))
                    st.session_state["_eff_flash"] = (ok, msg)
                    _open_columns(*pick, start.year, end.year)
                    st.rerun()


def show_effort():
    if st.session_state.get("user_role") != "admin":
        st.error("⛔ Restricted area — administrators only.")
        return
    st.title("⏳ Effort Planning")
    st.caption("Person-hours committed on running projects and planned on proposals, per "
               "person and year, against each person's capacity — for multi-year planning.")
    if not D.available():
        st.warning("The planning tables are missing: run this in the Supabase SQL Editor, "
                   "then reload.")
        st.code(EFFORT_MIGRATION_SQL, language="sql")
        return

    users = get_users() or []
    projects = [p for p in (get_projects() or []) if not p.get("is_archived")]
    proposals = D.get_proposals()
    plan = D.get_plan()
    hpm = _hours_per_pm()
    this_year = _dt.date.today().year

    t_over, t_alloc, t_prop, t_staff, t_actual = st.tabs(
        ["📊 Overview", "✏️ Allocations", "📝 Proposals", "👥 Staff & capacity",
         "⏱ Planned vs reported"])

    # ── Overview ─────────────────────────────────────────────────────────────
    with t_over:
        c1, c2, c3 = st.columns([2, 1, 1])
        y0, y1 = c1.select_slider("Years", options=list(range(this_year - 2, this_year + 9)),
                                  value=(this_year, this_year + 4))
        weighted = c2.toggle("Weight proposals by probability", value=True,
                             help="Off: worst case, every open proposal is won.")
        staff_only = c3.toggle("Staff only", value=True,
                               help="People flagged as staff in «👥 Staff & capacity».")
        years = list(range(y0, y1 + 1))
        people = [u for u in users if u.get("is_staff")] if staff_only else users
        if staff_only and not people:
            st.info("Nobody is flagged as staff yet: tick them in «👥 Staff & capacity», "
                    "or turn off «Staff only».")
        else:
            s = pd.DataFrame(E.summary(plan, people, proposals, years))
            load_col = "load_weighted" if weighted else "load_raw"
            plan_col = "planned_weighted" if weighted else "planned"
            s["Load"] = s[load_col]
            s["label"] = s["Load"].map(lambda x: "" if x is None or x != x else f"{x * 100:.0f}%")
            year_axis = alt.X("year:O", title=None,
                              axis=alt.Axis(orient="top", labelAngle=0, labelFontSize=13,
                                            labelFontWeight="bold", ticks=False, domain=False))
            heat = alt.Chart(s).mark_rect(stroke="white").encode(
                x=year_axis,
                y=alt.Y("name:N", title=None, sort=sorted(s["name"].unique())),
                color=alt.Color("Load:Q", title="Load",
                                scale=alt.Scale(domain=[0, 0.5, 0.85, 1.0, 1.3],
                                                range=["#F4F6F8", "#BFD7EA", "#4F7CAC",
                                                       "#E07A1F", "#C0392B"], clamp=True),
                                legend=alt.Legend(format="%")),
                tooltip=[alt.Tooltip("name:N", title="Person"), alt.Tooltip("year:O"),
                         alt.Tooltip("committed:Q", title="Committed h"),
                         alt.Tooltip(f"{plan_col}:Q", title="Proposals h"),
                         alt.Tooltip("capacity:Q", title="Capacity h"),
                         alt.Tooltip("Load:Q", format=".0%")])
            text = alt.Chart(s).mark_text(fontSize=12).encode(
                x=year_axis, y=alt.Y("name:N", sort=sorted(s["name"].unique())), text="label:N",
                color=alt.condition("datum.Load > 0.85", alt.value("white"), alt.value("#1F2A36")))
            st.altair_chart((heat + text).properties(height=max(160, 34 * len(people))),
                            use_container_width=True)
            st.caption("Load = (committed + proposals) / capacity. 🟧 above 85%, 🟥 above "
                       "100%: the person is over-booked that year.")

            tot = s.groupby("year")[["committed", "planned", "planned_weighted", "capacity"]].sum()
            m = st.columns(len(years))
            for col, y in zip(m, years):
                r = tot.loc[y]
                used = r["committed"] + (r["planned_weighted"] if weighted else r["planned"])
                col.metric(str(y), f"{E.pm(used, hpm):.1f} PM",
                           help=f"Committed {r['committed']:.0f} h + proposals "
                                f"{(r['planned_weighted'] if weighted else r['planned']):.0f} h "
                                f"of {r['capacity']:.0f} h available "
                                f"({E.pm(r['capacity'], hpm):.1f} PM).")

            long = s.melt(id_vars=["name", "year", "capacity"],
                          value_vars=["committed", plan_col], var_name="kind", value_name="hours")
            long["kind"] = long["kind"].map({"committed": "Committed (projects)",
                                             plan_col: "Proposals"})
            base = alt.Chart(long)
            bars = base.mark_bar().encode(
                x=alt.X("year:O", title=None), y=alt.Y("hours:Q", title="Hours"),
                color=alt.Color("kind:N", title=None,
                                scale=alt.Scale(range=["#1A3E8B", "#E07A1F"]),
                                legend=alt.Legend(orient="top")),
                tooltip=["name", "year", "kind", "hours"])
            cap = base.mark_tick(color="#C0392B", thickness=2, size=28).encode(
                x="year:O", y="capacity:Q", tooltip=["name", "year", "capacity"])
            st.altair_chart(alt.layer(bars, cap).properties(width=180, height=150).facet(
                facet=alt.Facet("name:N", title=None), columns=4),
                use_container_width=False)
            st.caption("Bars: committed and proposal hours; red tick: capacity.")

            table = s.pivot_table(index="name", columns="year",
                                  values=["committed", plan_col], aggfunc="sum").fillna(0)
            table.columns = [f"{y} · {'committed' if k == 'committed' else 'proposals'}"
                             for k, y in table.columns]
            table = table[sorted(table.columns)]
            table.index.name = "Person"
            st.dataframe(table.round(0), use_container_width=True)

    # ── Allocations ──────────────────────────────────────────────────────────
    with t_alloc:
        _allocation_grid(users, projects, proposals, plan, hpm, this_year)
        st.divider()
        _allocation_add(users, projects, proposals, plan, hpm, this_year)

    # ── Proposals ────────────────────────────────────────────────────────────
    with t_prop:
        st.caption("Proposals in preparation or submitted count as PLANNED effort (weighted "
                   "by their success probability); granted ones as COMMITTED until they are "
                   "moved to their project.")
        all_props = D.get_proposals(include_archived=True)
        show_arch = st.toggle("Show archived / closed", value=False)
        vis = [p for p in all_props if show_arch or (not p.get("is_archived")
                                                    and p.get("status") not in E.DEAD)]
        cols = ["name", "acronym", "programme", "role", "status", "success_probability",
                "submission_date", "expected_start", "duration_months", "budget_eur", "notes",
                "is_archived"]
        df = pd.DataFrame([{**{c: p.get(c) for c in cols}, "_id": p["id"]} for p in vis],
                          columns=cols + ["_id"])
        for c in ("submission_date", "expected_start"):
            df[c] = df[c].map(_d)
        ed = st.data_editor(
            df, num_rows="dynamic", hide_index=True, use_container_width=True,
            column_order=cols,
            column_config={
                "name": st.column_config.TextColumn("Name", required=True),
                "acronym": "Acronym", "programme": "Call / programme", "role": st.column_config.
                SelectboxColumn("Role", options=_PROPOSAL_ROLES),
                "status": st.column_config.SelectboxColumn("Status", options=E.PROPOSAL_STATUSES,
                                                           default="In preparation"),
                "success_probability": st.column_config.NumberColumn(
                    "Prob. %", min_value=0, max_value=100, step=5, default=30),
                "submission_date": st.column_config.DateColumn("Submission", format="DD/MM/YYYY"),
                "expected_start": st.column_config.DateColumn("Expected start",
                                                              format="DD/MM/YYYY"),
                "duration_months": st.column_config.NumberColumn("Months", min_value=1, step=1),
                "budget_eur": st.column_config.NumberColumn("Budget €", min_value=0, step=1000,
                                                            format="%.0f"),
                "notes": "Notes",
                "is_archived": st.column_config.CheckboxColumn("Archived", default=False),
            },
            key=f"eff_props_{show_arch}")
        if st.button("💾 Save proposals", type="primary"):
            before = {p["id"]: p for p in all_props}
            n_ok, errs = 0, []
            for _, r in ed.iterrows():
                if not str(r.get("name") or "").strip():
                    continue
                data = {}
                for c in cols:
                    v = r.get(c)
                    if isinstance(v, float) and v != v:
                        v = None
                    if isinstance(v, (_dt.date, pd.Timestamp)):
                        v = pd.Timestamp(v).date().isoformat()
                    if c in ("success_probability", "duration_months") and v is not None:
                        v = int(v)
                    data[c] = v
                data["status"] = data.get("status") or "In preparation"
                data["is_archived"] = bool(data.get("is_archived"))
                pid = r.get("_id")
                pid = None if pid is None or (isinstance(pid, float) and pid != pid) else int(pid)
                if pid and all(str(before[pid].get(c) or "")[:10] == str(data.get(c) or "")[:10]
                               for c in cols):
                    continue
                ok, msg, _ = D.save_proposal(data, pid)
                n_ok += ok
                if not ok:
                    errs.append(f"{data.get('name')}: {msg}")
            for e in errs:
                st.error(e)
            if n_ok:
                st.success(f"{n_ok} proposal(s) saved.")
                st.rerun()
            elif not errs:
                st.info("Nothing changed.")

        granted = [p for p in all_props if p.get("status") in ("Granted", "Submitted",
                                                                "In preparation")
                   and not p.get("project_id")]
        if granted and projects:
            with st.expander("✅ Proposal granted → move its plan to the project"):
                g1, g2 = st.columns(2)
                gp = g1.selectbox("Proposal", granted, format_func=_prop_label)
                pj = g2.selectbox("Project (create it first in Admin Panel → Projects)",
                                  projects, format_func=_proj_label)
                if st.button("Move the allocations and mark the proposal Granted"):
                    ok, msg = D.move_proposal_plan_to_project(gp["id"], pj["id"])
                    (st.success if ok else st.error)(msg)
                    if ok:
                        st.rerun()

    # ── Staff & capacity ─────────────────────────────────────────────────────
    with t_staff:
        st.caption("Tick the people to include in the planning and set the hours per year "
                   f"they can give to projects (empty = {E.DEFAULT_CAPACITY} h). "
                   f"1 PM = {hpm:.2f} h (setting «hours_per_pm»).")
        df = pd.DataFrame([{"Name": u.get("name") or u["email"], "E-mail": u["email"],
                            "Staff": bool(u.get("is_staff")),
                            "Capacity h/year": u.get("annual_capacity_hours"),
                            "PhD": "🎓" if u.get("is_phd_student") else ""} for u in users])
        ed = st.data_editor(
            df, hide_index=True, use_container_width=True, disabled=["Name", "E-mail", "PhD"],
            column_config={"Capacity h/year": st.column_config.NumberColumn(min_value=0,
                                                                            step=50)},
            key="eff_staff")
        if st.button("💾 Save staff", type="primary"):
            changes = []
            for (_, r), (_, o) in zip(ed.iterrows(), df.iterrows()):
                cap = r["Capacity h/year"]
                cap = None if cap is None or (isinstance(cap, float) and cap != cap) else int(cap)
                ocap = o["Capacity h/year"]
                ocap = None if ocap is None or (isinstance(ocap, float) and ocap != ocap) else int(ocap)
                if bool(r["Staff"]) != bool(o["Staff"]) or cap != ocap:
                    changes.append((r["E-mail"], {"is_staff": bool(r["Staff"]),
                                                  "annual_capacity_hours": cap}))
            n = D.update_people(changes) if changes else 0
            if n:
                st.success(f"{n} person(s) updated.")
                st.rerun()
            else:
                st.info("Nothing changed.")

    # ── Planned vs reported ──────────────────────────────────────────────────
    with t_actual:
        st.caption("Hours planned on each running project against the hours reported: the "
                   "monthly time sheets (activities imputable to the project) plus the yearly "
                   "totals typed in «Manual h» — for the staff, who fill no time sheet here.")
        yr = st.selectbox("Year", list(range(this_year - 3, this_year + 1))[::-1])
        ts, acts = D.get_timesheets_for_projects([p["id"] for p in projects])
        actual = E.actual_hours_by_year(ts, acts)
        names = {u["email"]: u.get("name") or u["email"] for u in users}
        plabel = {p["id"]: _proj_label(p) for p in projects}
        keys = {(r["user_email"], r["project_id"]) for r in plan
                if r.get("project_id") and r.get("year") == yr}
        keys |= {(u, p) for (u, p, y) in actual if y == yr}
        manual_rows = D.get_reported_manual()
        manual = {(r["user_email"], r["project_id"]): float(r.get("hours") or 0)
                  for r in (manual_rows or []) if r.get("year") == yr}
        keys |= set(manual)
        rows, row_keys = [], []
        for u, p in sorted(keys, key=lambda k: (plabel.get(k[1], ""), names.get(k[0], k[0]))):
            if p not in plabel:
                continue
            planned = sum(float(r["hours"] or 0) for r in plan if r.get("project_id") == p
                          and r["user_email"] == u and r.get("year") == yr)
            sheet = actual.get((u, p, yr), 0.0)
            man = manual.get((u, p))
            done = sheet + (man or 0.0)
            rows.append({"Project": plabel[p], "Person": names.get(u, u),
                         "Planned h": round(planned, 1), "Time sheets h": round(sheet, 1),
                         "Manual h": man, "Reported h": round(done, 1),
                         "Reported / planned": (done / planned) if planned else None})
            row_keys.append((u, p))
        if manual_rows is None:
            st.warning("Hours typed by hand need a new table: run the «Reported hours by hand "
                       "(staff)» migration (Admin Panel → Settings → Database schema).")
        if not rows:
            st.info("Nothing planned or reported on running projects in this year: "
                    "plan the hours in «✏️ Allocations» first.")
        else:
            df = pd.DataFrame(rows)
            ed = st.data_editor(
                df, hide_index=True, use_container_width=True,
                disabled=[c for c in df.columns if c != "Manual h"] if manual_rows is not None
                else list(df.columns),
                column_config={
                    "Manual h": st.column_config.NumberColumn(
                        "Manual h ✏️", min_value=0, step=10,
                        help="Yearly total reported for this person on this project "
                             "(staff without time sheets). Empty = none."),
                    "Reported h": st.column_config.NumberColumn(
                        help="Time sheets + manual (updated after saving)."),
                    "Reported / planned": st.column_config.ProgressColumn(
                        format="percent", min_value=0, max_value=1.5)},
                key=f"eff_actual_{yr}")
            if manual_rows is not None and st.button("💾 Save reported hours", type="primary",
                                                     key=f"eff_actual_save_{yr}"):
                changes = []
                for (u, p), new, old in zip(row_keys, ed["Manual h"], df["Manual h"]):
                    new = None if new is None or new != new else float(new)
                    old = None if old is None or old != old else float(old)
                    if new != old:
                        changes.append((u, p, new))
                if not changes:
                    st.info("Nothing changed.")
                else:
                    ok, msg = D.save_reported_manual(yr, changes,
                                                     by=st.session_state.get("user_email"))
                    (st.success if ok else st.error)(msg)
                    if ok:
                        st.rerun()
