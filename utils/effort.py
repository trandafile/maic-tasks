"""utils/effort.py — multi-year effort planning of the lab staff (pure logic).

How many person-hours are really COMMITTED (running projects) or PLANNED
(proposals, raw or weighted by their success probability) for each person and
year, against what the person can give (annual capacity). Same model as the
ANTECNICA app (allocation person × project/proposal, hours per YEAR), so the
two systems read the same way.

    rows      effort_plan rows {user_email, project_id|None, proposal_id|None,
              year, hours}
    proposals {id, status, success_probability, ...}

Rules
* Running project → committed. Proposal "Granted" → committed (it is just
  waiting to become a project). "In preparation"/"Submitted" → planned.
  "Rejected"/"Withdrawn" → ignored.
* Weighted planned = hours × probability; the load can be read raw (worst
  case: every proposal wins) or weighted (expected value).
* Person-months: hours / hours_per_pm (EU standard 1720 h/year ÷ 12 = 143.33).
"""

from __future__ import annotations

import datetime as _dt
from collections import defaultdict

PROPOSAL_STATUSES = ["In preparation", "Submitted", "Granted", "Rejected", "Withdrawn"]
OPEN = ("In preparation", "Submitted")
DEAD = ("Rejected", "Withdrawn")
DEFAULT_CAPACITY = 1500          # hours/year available for projects (editable per person)
DEFAULT_HOURS_PER_PM = 1720 / 12  # EU standard productive hours


def _date(v) -> _dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    try:
        return _dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def add_months(d: _dt.date, n: int) -> _dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 or y % 400 == 0)) else 28, 31, 30, 31,
            30, 31, 31, 30, 31, 30, 31][m - 1]
    return _dt.date(y, m, min(d.day, last))


def proposal_period(p: dict) -> tuple[_dt.date | None, _dt.date | None]:
    start = _date(p.get("expected_start"))
    dur = p.get("duration_months")
    if start and dur:
        return start, add_months(start, int(dur)) - _dt.timedelta(days=1)
    return start, None


def project_period(p: dict) -> tuple[_dt.date | None, _dt.date | None]:
    return _date(p.get("start_date")), _date(p.get("end_date"))


def years_between(start, end) -> list[int]:
    s, e = _date(start), _date(end)
    if not s and not e:
        return []
    s = s or e
    e = e or s
    if e < s:
        s, e = e, s
    return list(range(s.year, e.year + 1))


def spread(total: float, start, end) -> dict[int, float]:
    """Spread `total` hours over the calendar years of [start, end] pro-rata by
    days (like the ANTECNICA portfolio). Rounded to 0.5 h, the last year takes
    the rounding remainder so the sum is exact."""
    s, e = _date(start), _date(end)
    if not total or not s or not e or e < s:
        return {}
    days = (e - s).days + 1
    out: dict[int, float] = {}
    for y in range(s.year, e.year + 1):
        a = max(s, _dt.date(y, 1, 1))
        b = min(e, _dt.date(y, 12, 31))
        out[y] = round(total * ((b - a).days + 1) / days * 2) / 2
    last = max(out)
    out[last] = round(total - sum(v for k, v in out.items() if k != last), 1)
    return out


def capacity_of(user: dict) -> float:
    c = user.get("annual_capacity_hours")
    try:
        return float(c) if c not in (None, "") else float(DEFAULT_CAPACITY)
    except (TypeError, ValueError):
        return float(DEFAULT_CAPACITY)


def kind_of(row: dict, proposals: dict) -> str | None:
    """'committed' | 'planned' | None (ignored) for one effort_plan row."""
    if row.get("project_id"):
        return "committed"
    p = proposals.get(row.get("proposal_id"))
    if not p:
        return None
    st = p.get("status") or "In preparation"
    if st == "Granted":
        return "committed"
    if st in OPEN:
        return "planned"
    return None


def probability(p: dict | None) -> float:
    if not p:
        return 0.0
    if (p.get("status") or "") == "Granted":
        return 1.0
    try:
        return max(0.0, min(1.0, float(p.get("success_probability") or 0) / 100))
    except (TypeError, ValueError):
        return 0.0


def summary(rows: list[dict], users: list[dict], proposals: list[dict],
            years: list[int]) -> list[dict]:
    """One dict per (person, year): committed, planned (raw), planned_weighted,
    capacity, load_raw, load_weighted (fractions of capacity), free_weighted."""
    pmap = {p["id"]: p for p in proposals}
    acc: dict = defaultdict(lambda: {"committed": 0.0, "planned": 0.0, "planned_w": 0.0})
    for r in rows:
        k = kind_of(r, pmap)
        if k is None or r.get("year") not in years:
            continue
        h = float(r.get("hours") or 0)
        a = acc[(r["user_email"], r["year"])]
        if k == "committed":
            a["committed"] += h
        else:
            a["planned"] += h
            a["planned_w"] += h * probability(pmap.get(r.get("proposal_id")))
    out = []
    for u in users:
        cap = capacity_of(u)
        for y in years:
            a = acc.get((u["email"], y), {"committed": 0.0, "planned": 0.0, "planned_w": 0.0})
            tot_raw = a["committed"] + a["planned"]
            tot_w = a["committed"] + a["planned_w"]
            out.append({
                "user_email": u["email"], "name": u.get("name") or u["email"], "year": y,
                "committed": round(a["committed"], 1),
                "planned": round(a["planned"], 1),
                "planned_weighted": round(a["planned_w"], 1),
                "capacity": cap,
                "load_raw": (tot_raw / cap) if cap else None,
                "load_weighted": (tot_w / cap) if cap else None,
                "free_weighted": round(cap - tot_w, 1),
            })
    return out


def item_matrix(rows: list[dict], key: str, item_id, years: list[int]) -> dict[str, dict[int, float]]:
    """{user_email: {year: hours}} of one project (key='project_id') or
    proposal (key='proposal_id')."""
    out: dict[str, dict[int, float]] = defaultdict(dict)
    for r in rows:
        if r.get(key) == item_id and r.get("year") in years:
            out[r["user_email"]][r["year"]] = float(r.get("hours") or 0)
    return dict(out)


def matrix_to_rows(matrix: dict[str, dict[int, float]], key: str, item_id,
                   by: str | None = None) -> list[dict]:
    """Back to effort_plan rows (zero hours are dropped)."""
    rows = []
    for email, per_year in matrix.items():
        for y, h in per_year.items():
            try:
                h = float(h or 0)
            except (TypeError, ValueError):
                h = 0.0
            if h != h or h <= 0:  # NaN or empty
                continue
            rows.append({"user_email": email, key: item_id, "year": int(y),
                         "hours": round(h, 1), "updated_by_email": by})
    return rows


def pm(hours: float | None, hours_per_pm: float | None = None) -> float:
    hp = float(hours_per_pm or DEFAULT_HOURS_PER_PM)
    return round(float(hours or 0) / hp, 2) if hp else 0.0


def actual_hours_by_year(timesheets: list[dict], activities: list[dict]) -> dict:
    """{(user_email, project_id, year): hours} reported in the monthly
    timesheets, counting only the activities imputable to the project."""
    imput = {str(a["id"]) for a in activities if a.get("counts_to_project", True)}
    out: dict = defaultdict(float)
    for t in timesheets:
        grid = t.get("grid") or {}
        tot = 0.0
        for act_id, days in grid.items():
            if str(act_id) not in imput or not isinstance(days, dict):
                continue
            for v in days.values():
                try:
                    tot += float(v or 0)
                except (TypeError, ValueError):
                    pass
        out[(t["user_email"], t["project_id"], int(t["year"]))] += tot
    return dict(out)


def free_level(free: float, capacity: float) -> str:
    """'over' (< 0) | 'tight' (< 15 % of capacity) | 'partial' (< 50 %) | 'free'."""
    if free < 0:
        return "over"
    if not capacity or free < 0.15 * capacity:
        return "tight"
    if free < 0.5 * capacity:
        return "partial"
    return "free"


def allocation_grid(rows: list[dict], users: list[dict], projects: list[dict],
                    proposals: list[dict], years: list[int],
                    include_proposals: bool = False) -> tuple[list[tuple], list[dict]]:
    """Load per person, grouped by year and by the items active that year.

    Returns (columns, table):
      columns  [(year, kind, item_id)] in display order, kind 'project' |
               'proposal' | 'free'; one 'free' column closes every year
      table    one dict per user: {"email", "name", "capacity",
               (year, kind, id): hours, (year, 'free', None): free hours}

    A project is active in a year when its period covers it or it has hours
    that year. Granted proposals are committed: always shown. Open proposals
    only with `include_proposals`, at their RAW hours (an allocation, not an
    expectation). Free = capacity − everything shown that year.
    """
    pmap = {p["id"]: p for p in proposals}
    hours: dict = defaultdict(float)      # (email, year, kind, id) -> h
    used: set = set()                     # (year, kind, id) with hours
    for r in rows:
        y = r.get("year")
        if y not in years:
            continue
        k = kind_of(r, pmap)
        if k is None or (k == "planned" and not include_proposals):
            continue
        kind, iid = (("project", r["project_id"]) if r.get("project_id")
                     else ("proposal", r.get("proposal_id")))
        hours[(r["user_email"], y, kind, iid)] += float(r.get("hours") or 0)
        used.add((y, kind, iid))

    def _active(y: int, kind: str, item: dict) -> bool:
        if (y, kind, item["id"]) in used:
            return True
        if kind == "project":
            s, e = project_period(item)
        else:
            if kind_of({"proposal_id": item["id"]}, pmap) is None:
                return False
            if (item.get("status") or "") in OPEN and not include_proposals:
                return False
            s, e = proposal_period(item)
        return y in years_between(s, e)

    columns: list[tuple] = []
    for y in years:
        columns += [(y, "project", p["id"]) for p in projects if _active(y, "project", p)]
        columns += [(y, "proposal", p["id"]) for p in proposals if _active(y, "proposal", p)]
        columns.append((y, "free", None))

    table = []
    for u in users:
        cap = capacity_of(u)
        row = {"email": u["email"], "name": u.get("name") or u["email"], "capacity": cap}
        for y, kind, iid in columns:
            if kind != "free":
                row[(y, kind, iid)] = round(hours.get((u["email"], y, kind, iid), 0.0), 1)
        for y in years:
            tot = sum(row[c] for c in columns if c[0] == y and c[1] != "free")
            row[(y, "free", None)] = round(cap - tot, 1)
        table.append(row)
    return columns, table
