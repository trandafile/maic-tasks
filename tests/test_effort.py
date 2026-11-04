"""Effort planning (utils/effort.py) — pure logic, no database."""

from datetime import date

from utils.effort import (
    actual_hours_by_year,
    item_matrix,
    matrix_to_rows,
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


def test_matrix_roundtrip_drops_zero_and_nan():
    rows = [{"user_email": "a@unical.it", "project_id": 7, "year": 2027, "hours": 10}]
    m = item_matrix(rows, "project_id", 7, [2027])
    assert m == {"a@unical.it": {2027: 10.0}}
    m["b@unical.it"] = {2027: float("nan"), 2028: 0, 2029: 12.25}
    back = matrix_to_rows(m, "project_id", 7, by="x@unical.it")
    assert {(r["user_email"], r["year"], r["hours"]) for r in back} == {
        ("a@unical.it", 2027, 10.0), ("b@unical.it", 2029, 12.2)}


def test_pm_and_actuals():
    assert pm(143.33, 143.33) == 1.0
    ts = [{"user_email": "a@unical.it", "project_id": 7, "year": 2026,
           "grid": {"1": {"3": 4, "4": 4}, "2": {"3": 2}}}]
    acts = [{"id": 1, "counts_to_project": True}, {"id": 2, "counts_to_project": False}]
    assert actual_hours_by_year(ts, acts) == {("a@unical.it", 7, 2026): 8.0}
