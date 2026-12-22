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


_FREE_BG = {"over": "#F5B7B1", "tight": "#FAD7A0", "partial": "#FCF3CF", "free": "#D5F5E3"}


def _allocation_overview(users, projects, proposals, plan, this_year) -> None:
    """People in rows; per year, the active projects (and proposals) as
    columns, then the free hours of that year coloured by how much is left."""
    c1, c2, c3 = st.columns([2, 1, 1])
    y0, y1 = c1.select_slider("Years", options=list(range(this_year - 3, this_year + 9)),
                              value=(this_year - 1, this_year + 3), key="eff_ov_years")
    with_props = c2.toggle("Show proposals", value=False, key="eff_ov_props",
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
    years = list(range(y0, y1 + 1))
    columns, table = E.allocation_grid(plan, people, projects, proposals, years,
                                       include_proposals=with_props)
    plabel = {p["id"]: _proj_label(p) for p in projects}
    rlabel = {p["id"]: "📝 " + (p.get("acronym") or p.get("name") or str(p["id"]))
              for p in proposals}

    def _head(c):
        y, kind, iid = c
        if kind == "free":
            return (str(y), "Free h")
        return (str(y), (plabel if kind == "project" else rlabel).get(iid, f"#{iid}"))

    df = pd.DataFrame([[r[c] for c in columns] for r in table],
                      index=pd.Index([r["name"] for r in table]),
                      columns=pd.MultiIndex.from_tuples([_head(c) for c in columns],
                                                        names=["", "Person"]))
    colours = pd.DataFrame("", index=df.index, columns=df.columns)
    for i, r in enumerate(table):
        for j, c in enumerate(columns):
            if c[1] == "free":
                colours.iat[i, j] = (f"background-color:{_FREE_BG[E.free_level(r[c], r['capacity'])]};"
                                     "font-weight:600;border-left:2px solid #1F2A36")
    styler = (df.style
              .format(lambda v: "" if not v else f"{v:,.0f}".replace(",", "."))
              .apply(lambda _: colours, axis=None)
              .set_table_styles([
                  {"selector": "", "props": "border-collapse:collapse;font-size:0.85rem"},
                  {"selector": "th, td", "props": "border:1px solid #E1E4E8;padding:4px 8px"},
                  {"selector": "thead tr:first-child th",
                   "props": "text-align:center;background:#1A3E8B;color:white;font-size:0.95rem"},
                  {"selector": "thead tr:nth-child(2) th",
                   "props": "background:#F4F6F8;font-weight:600;white-space:nowrap"},
                  {"selector": "td", "props": "text-align:right"},
                  {"selector": "tbody th", "props": "text-align:left;white-space:nowrap"}]))
    st.markdown(f"<div style='overflow-x:auto'>{styler.to_html()}</div>",
                unsafe_allow_html=True)
    st.caption("Hours per year. Free h = capacity − hours shown that year: "
               "🟩 50% or more free · 🟨 15–50% · 🟧 under 15% · 🟥 over-booked.")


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
        with st.expander("📊 Overview — load per person, year and project", expanded=True):
            _allocation_overview(users, projects, proposals, plan, this_year)
        kind = st.radio("Plan", ["Project", "Proposal"], horizontal=True)
        if kind == "Project":
            items, key, label = projects, "project_id", _proj_label
        else:
            items = [p for p in proposals if p.get("status") not in E.DEAD]
            key, label = "proposal_id", _prop_label
        if not items:
            st.info("No project." if kind == "Project" else
                    "No open proposal: add one in «📝 Proposals».")
        else:
            it = st.selectbox(kind, items, format_func=label, key=f"eff_item_{kind}")
            start, end = (E.project_period(it) if kind == "Project" else E.proposal_period(it))
            # Columns: the period plus one year before (or the next three years),
            # widened to every year that already has hours — the save rewrites
            # the whole plan of the item, so no stored year may stay hidden.
            period = E.years_between(start, end) or list(range(this_year, this_year + 3))
            stored = [r["year"] for r in plan if r.get(key) == it["id"] and r.get("year")]
            yk = f"eff_years_{kind}_{it['id']}"
            if yk not in st.session_state:
                st.session_state[yk] = (min(period) - 1, max(period))
            y0, y1 = st.session_state[yk]
            y0, y1 = min([y0] + stored), max([y1] + stored)
            years = list(range(y0, y1 + 1))
            b1, b2, b3, _ = st.columns([1.2, 1.2, 1, 4])
            if b1.button(f"➕ {y0 - 1}", key=f"{yk}_prev", help="Add the year before",
                         use_container_width=True):
                st.session_state[yk] = (y0 - 1, y1)
                st.rerun()
            if b2.button(f"➕ {y1 + 1}", key=f"{yk}_next", help="Add the year after",
                         use_container_width=True):
                st.session_state[yk] = (y0, y1 + 1)
                st.rerun()
            if b3.button("↺ Reset", key=f"{yk}_reset", use_container_width=True,
                         help="Back to the period plus one year before (years with hours stay)."):
                st.session_state.pop(yk, None)
                st.rerun()
            st.caption((f"Period {start:%d/%m/%Y} → {end:%d/%m/%Y}. " if start and end else
                        "No period set: next three years. ")
                       + f"1 PM = {hpm:.2f} h. Add the columns before typing: "
                         "adding one clears the unsaved edits.")
            mx = E.item_matrix(plan, key, it["id"], years)
            # People: the staff («👥 Staff & capacity») plus whoever already has
            # hours here; everybody when nobody is flagged as staff yet.
            staff = [u for u in users if u.get("is_staff")]
            pool = (staff + [u for u in users if u["email"] in mx and not u.get("is_staff")]
                    if staff else users)
            if not staff:
                st.info("Nobody is flagged as staff yet: everybody is listed. Tick the staff "
                        "in «👥 Staff & capacity».")
            names = {u["email"]: u.get("name") or u["email"] for u in pool}
            for e in mx:
                names.setdefault(e, e)
            by_name = {v: k for k, v in names.items()}
            df = pd.DataFrame([{"Person": names.get(e, e), **{str(y): v.get(y, 0.0) for y in years}}
                               for e, v in sorted(mx.items(), key=lambda kv: names.get(kv[0], kv[0]))]
                              or [], columns=["Person"] + [str(y) for y in years])
            ed = st.data_editor(
                df, num_rows="dynamic", hide_index=True, use_container_width=True,
                column_config={"Person": st.column_config.SelectboxColumn(
                    options=sorted(names.values()), required=True),
                    **{str(y): st.column_config.NumberColumn(f"{y} (h)", min_value=0, step=10)
                       for y in years}},
                key=f"eff_ed_{kind}_{it['id']}_{y0}_{y1}")
            tot_h = float(ed[[str(y) for y in years]].fillna(0).to_numpy().sum()) if len(ed) else 0.0
            st.caption(f"Total: **{tot_h:,.0f} h** = **{E.pm(tot_h, hpm):.1f} PM**")
            dup = ed["Person"].dropna().duplicated().any() if len(ed) else False
            if dup:
                st.error("A person appears twice: merge the rows.")
            if st.button("💾 Save plan", type="primary", disabled=bool(dup)):
                matrix = {}
                for _, r in ed.iterrows():
                    em = by_name.get(r.get("Person"))
                    if em:
                        matrix[em] = {y: r.get(str(y)) for y in years}
                rows = E.matrix_to_rows(matrix, key, it["id"], by=st.session_state.get("user_email"))
                ok, msg = D.save_item_plan(key, it["id"], rows)
                (st.success if ok else st.error)(msg)
                if ok:
                    st.rerun()
            with st.expander("➗ Spread a total over the period (pro-rata by days)"):
                if not (start and end):
                    st.caption("Needs the start and end of the period.")
                else:
                    with st.form(f"eff_spread_{kind}_{it['id']}"):
                        f1, f2, f3 = st.columns([2, 1, 1])
                        who = f1.selectbox("Person", sorted(names.values()))
                        unit = f3.radio("Unit", ["PM", "hours"], horizontal=True)
                        amount = f2.number_input("Total", min_value=0.0, step=1.0)
                        if st.form_submit_button("Spread and save"):
                            hours = amount * hpm if unit == "PM" else amount
                            per_year = E.spread(hours, start, end)
                            em = by_name[who]
                            matrix = {e: {y: h for y, h in v.items()} for e, v in
                                      E.item_matrix(plan, key, it["id"], years).items()}
                            matrix[em] = per_year
                            ok, msg = D.save_item_plan(key, it["id"], E.matrix_to_rows(
                                matrix, key, it["id"], by=st.session_state.get("user_email")))
                            (st.success if ok else st.error)(msg)
                            if ok:
                                st.rerun()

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
                SelectboxColumn("Role", options=["Coordinator", "Partner", "Third party"]),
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
