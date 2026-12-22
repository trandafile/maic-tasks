"""utils/effort_grid.py — editable grid people × (year → projects/proposals).

A small static Streamlit component (utils/components/effort_grid/index.html):
st.data_editor flattens two-level headers, so it cannot group the projects by
year. The browser keeps the unsaved edits, also when columns are added, and
returns them once, when «Save hours» is pressed.
"""

from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components

from utils import effort as E

_component = components.declare_component(
    "effort_grid", path=str(Path(__file__).resolve().parent / "components" / "effort_grid"))


def effort_grid(columns: list[tuple], table: list[dict], labels: dict[tuple, str],
                hours_per_pm: float, ack: dict | None, key: str) -> dict | None:
    """Show the grid of `utils.effort.allocation_grid`.

    `labels` maps (kind, item_id) to the column header. Returns the last save
    request, {"nonce", "changes": [{"email", "column", "hours"}]}, or None: it
    stays the same across reruns, so the caller handles each nonce once and
    passes the outcome back as `ack` = {"nonce", "ok"}.
    """
    return _component(
        columns=[{"id": E.column_id(c), "year": str(c[0]), "kind": c[1],
                  "label": "Free h" if c[1] == "free" else labels.get((c[1], c[2]), f"#{c[2]}")}
                 for c in columns],
        rows=[{"email": r["email"], "name": r["name"], "capacity": r["capacity"],
               "hours": {E.column_id(c): r[c] for c in columns if c[1] != "free" and r[c]}}
              for r in table],
        hours_per_pm=hours_per_pm, max_hours=E.MAX_HOURS, tight=E.FREE_TIGHT,
        partial=E.FREE_PARTIAL, ack=ack, key=key, default=None)
