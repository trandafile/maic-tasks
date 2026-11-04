"""utils/gantt.py — same logic as the ANTECNICA app (agest/src/domain/gantt.py)."""

from datetime import date

from utils.gantt import parse_text, progress, resolve


def test_paste_months_and_progress_with_maic_statuses():
    r = parse_text(
        "Code\tName\tStart month\tEnd month\n"
        "WP1\tManagement\tM1\tM12\n"
        "T1.1\tCoordination\t1\t12\n"
        "D1.1\tData management plan\t\tM6\n"
    )
    assert r.ok, r.errors
    resolve(r, date(2026, 1, 1))
    by = {x.code: x for x in r.rows}
    assert by["T1.1"].parent_code == "WP1"
    assert by["D1.1"].start == by["D1.1"].end == date(2026, 6, 30)
    items = [{"id": 1, "parent_id": None, "end": date(2026, 12, 31)},
             {"id": 2, "parent_id": 1, "end": date(2026, 3, 31)}]
    linked = [{"gantt_id": 2, "status": "Completed", "due": None},
              {"gantt_id": 2, "status": "Working on", "due": date(2026, 5, 1)},
              {"gantt_id": 2, "status": "Cancelled", "due": None}]
    p = progress(items, linked, today=date(2026, 4, 15))
    assert p[2]["n"] == 2 and p[2]["done"] == 1 and p[2]["late"] and p[2]["slip"]
    assert p[1]["n"] == 2
