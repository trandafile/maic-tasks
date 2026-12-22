"""Effort planning (utils/effort.py) — pure logic, no database."""

from datetime import date

import pytest

from utils.effort import (
    actual_hours_by_year,
    allocation_grid,
    cell_operations,
    column_id,
    free_level,
    parse_changes,
    pm,
    proposal_period,
    spread,
    summary,
    years_between,
)

USERS = [
    {"email": "a@unical.it", "name": "Anna", "annual_capacity_hours": 1000},
    {"email": "b@unical.it", "name": "Bruno"},
]
PROPOSALS = [
    {"id": 1, "status": "Submitted", "success_probability": 25},
    {"id": 2, "status": "Rejected", "success_probability": 50},
    {"id": 3, "status": "Granted", "success_probability": 40},
]


def test_spread_pro_rata_exact_sum():
    s = spread(1000, date(2026, 7, 1), date(2028, 6, 30))
    assert set(s) == {2026, 2027, 2028}
    assert abs(sum(s.values()) - 1000) < 1e-9
    assert s[2027] > s[2026]
    assert spread(0, date(2026, 1, 1), date(2026, 12, 31)) == {}


def test_proposal_period_and_years():
    assert proposal_period({"expected_start": "2027-03-01", "duration_months": 36}) == (
        date(2027, 3, 1), date(2030, 2, 28))
    assert years_between("2027-03-01", "2030-02-28") == [2027, 2028, 2029, 2030]
    assert years_between(None, None) == []


def test_summary_committed_planned_weighted():
    rows = [
        {"user_email": "a@unical.it", "project_id": 7, "proposal_id": None, "year": 2027, "hours": 400},
        {"user_email": "a@unical.it", "project_id": None, "proposal_id": 1, "year": 2027, "hours": 400},
        {"user_email": "a@unical.it", "project_id": None, "proposal_id": 2, "year": 2027, "hours": 300},
        {"user_email": "a@unical.it", "project_id": None, "proposal_id": 3, "year": 2027, "hours": 100},
        {"user_email": "b@unical.it", "project_id": 7, "proposal_id": None, "year": 2030, "hours": 50},
    ]
    out = {(r["user_email"], r["year"]): r for r in summary(rows, USERS, PROPOSALS, [2027, 2028])}
    a = out[("a@unical.it", 2027)]
    assert a["committed"] == 500          # project + granted proposal
    assert a["planned"] == 400            # submitted only; rejected ignored
    assert a["planned_weighted"] == 100   # 400 x 25%
    assert a["capacity"] == 1000
    assert abs(a["load_raw"] - 0.9) < 1e-9 and abs(a["load_weighted"] - 0.6) < 1e-9
    assert out[("b@unical.it", 2027)]["capacity"] == 1500
    assert ("b@unical.it", 2030) not in out   # outside the window


def test_cell_operations_touch_only_the_given_cells():
    rows = [
        {"id": 1, "user_email": "a@unical.it", "project_id": 7, "proposal_id": None, "year": 2027, "hours": 10},
        {"id": 2, "user_email": "a@unical.it", "project_id": 7, "proposal_id": None, "year": 2028, "hours": 20},
        {"id": 3, "user_email": "a@unical.it", "project_id": None, "proposal_id": 7, "year": 2027, "hours": 30},
    ]
    delete, update, insert = cell_operations(rows, [
        ("a@unical.it", "project", 7, 2027, 0),        # removed
        ("a@unical.it", "proposal", 7, 2027, 35.5),    # same id, other kind
        ("a@unical.it", "project", 7, 2029, 40),       # new
        ("a@unical.it", "project", 7, 2028, 20),       # unchanged
        ("b@unical.it", "project", 7, 2027, 0),        # nothing to remove
    ])
    assert delete == [1] and update == [(3, 35.5)]
    assert insert == [{"user_email": "a@unical.it", "project_id": 7, "proposal_id": None,
                       "year": 2029, "hours": 40}]


def test_parse_changes_roundtrip_and_refusals():
    emails, items = {"a@unical.it"}, {("project", 7)}
    ok = {"email": "a@unical.it", "column": column_id((2027, "project", 7)), "hours": 12.25}
    assert parse_changes([ok], emails, items) == [("a@unical.it", "project", 7, 2027, 12.2)]
    for bad in ({"hours": -1}, {"hours": float("nan")}, {"hours": 9000}, {"hours": None},
                {"email": "x@unical.it"}, {"column": "2027:project:8"}, {"column": "2027:free:"}):
        with pytest.raises(ValueError):
            parse_changes([{**ok, **bad}], emails, items)


def test_opened_items_get_a_column_without_hours():
    projects, years = [{"id": 10}], [2026, 2027, 2028]
    opened = {("project", 10): (2027, 2030), ("proposal", 1): (2026, 2026),
              ("proposal", 2): (2026, 2026)}
    cols, table = allocation_grid([], USERS, projects, PROPOSALS, years, opened=opened)
    assert [c for c in cols if c[1] != "free"] == [(2027, "project", 10), (2028, "project", 10)]
    assert table[0][(2027, "project", 10)] == 0 and table[0][(2027, "free", None)] == 1000
    cols, _ = allocation_grid([], USERS, projects, PROPOSALS, years, include_proposals=True,
                              opened=opened)
    assert (2026, "proposal", 1) in cols and (2026, "proposal", 2) not in cols   # rejected


def test_pm_and_actuals():
    assert pm(143.33, 143.33) == 1.0
    ts = [{"user_email": "a@unical.it", "project_id": 7, "year": 2026,
           "grid": {"1": {"3": 4, "4": 4}, "2": {"3": 2}}}]
    acts = [{"id": 1, "counts_to_project": True}, {"id": 2, "counts_to_project": False}]
    assert actual_hours_by_year(ts, acts) == {("a@unical.it", 7, 2026): 8.0}


def test_allocation_grid_groups_projects_by_year_and_free_hours():
    projects = [
        {"id": 10, "start_date": "2026-01-01", "end_date": "2026-12-31"},
        {"id": 11, "start_date": "2027-01-01", "end_date": "2028-12-31"},
    ]
    rows = [
        {"user_email": "a@unical.it", "project_id": 10, "proposal_id": None, "year": 2026, "hours": 400},
        {"user_email": "a@unical.it", "project_id": 11, "proposal_id": None, "year": 2027, "hours": 900},
        {"user_email": "a@unical.it", "project_id": None, "proposal_id": 1, "year": 2027, "hours": 300},
        {"user_email": "b@unical.it", "project_id": None, "proposal_id": 3, "year": 2026, "hours": 100},
    ]
    props = [dict(p, expected_start="2027-01-01", duration_months=12) for p in PROPOSALS]
    cols, table = allocation_grid(rows, USERS, projects, props, [2026, 2027])
    # only items with planned hours that year
    assert cols == [(2026, "project", 10), (2026, "proposal", 3), (2026, "free", None),
                    (2027, "project", 11), (2027, "free", None)]
    anna = table[0]
    assert anna[(2026, "free", None)] == 600 and anna[(2027, "free", None)] == 100
    assert table[1][(2026, "free", None)] == 1400        # granted proposal counts
    cols, table = allocation_grid(rows, USERS, projects, props, [2026, 2027],
                                  include_proposals=True)
    assert (2027, "proposal", 1) in cols and (2027, "proposal", 2) not in cols
    # a project active by period but with no hours gets no column
    cols, _ = allocation_grid(rows, USERS, projects + [{"id": 12, "start_date": "2026-01-01",
                              "end_date": "2027-12-31"}], props, [2026, 2027])
    assert all(c[2] != 12 for c in cols)
    # hours of people not shown (non-staff) do not open a column
    cols, _ = allocation_grid(rows, USERS[1:], projects, props, [2026, 2027])
    assert cols == [(2026, "proposal", 3), (2026, "free", None), (2027, "free", None)]
    assert table[0][(2027, "free", None)] == -200
    assert free_level(-1, 1000) == "over" and free_level(100, 1000) == "tight"
    assert free_level(400, 1000) == "partial" and free_level(600, 1000) == "free"
