"""Project timeline slide in the review deck (no database needed)."""

import datetime as dt

from pptx import Presentation

from utils.gantt import deck_rows
from utils.pptx_export import build_review_deck


def test_review_deck_has_project_timeline():
    items = [
        {"id": 1, "parent_id": None, "code": "WP1", "name": "Management", "kind": "wp",
         "start": dt.date(2026, 1, 1), "end": dt.date(2027, 12, 31),
         "start_month": 1, "end_month": 24},
        {"id": 2, "parent_id": 1, "code": "T1.1", "name": "Coordination", "kind": "task",
         "start": dt.date(2026, 1, 1), "end": dt.date(2026, 6, 30),
         "start_month": 1, "end_month": 6},
        {"id": 3, "parent_id": 1, "code": "MS1", "name": "Kick-off", "kind": "milestone",
         "start": dt.date(2026, 1, 31), "end": dt.date(2026, 1, 31),
         "start_month": 1, "end_month": 1},
    ]
    rows = deck_rows(items, [{"gantt_id": 2, "status": "Completed", "due": None}],
                     today=dt.date(2026, 9, 1))
    assert [r["state"] for r in rows] == ["done", "done", "none"]
    review = {"project": {"name": "Satellite Hub", "acronym": "SHIFT"},
              "totals": {"completed": 1, "total": 1}, "gantt": rows}
    prs = Presentation(build_review_deck(review))
    texts = [sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame]
    assert "Project timeline" in texts
    assert any(t.strip().startswith("T1.1") for t in texts)


def test_review_deck_without_gantt_is_unchanged():
    prs = Presentation(build_review_deck({"project": {"name": "X"}, "totals": {}}))
    texts = [sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame]
    assert "Project timeline" not in texts
