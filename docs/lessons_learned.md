# Lessons Learned

## 2026-06-10 — Note edits silently lost in task/subtask modals (and paper drafts)

**Symptom.** Some users reported that edits to task and subtask notes were not
saved, even though the app showed "Saved!". Other fields (status, deadline)
saved correctly. Creation modals never lost notes.

**Why we were wrong.** `utils/md_editor.py` renders EasyMDE in an iframe and
mirrors its content into a hidden `st.text_area` ("sink") by dispatching
synthetic `input` events. Streamlit only *commits* a text_area value to the
backend on blur / Ctrl+Enter / **form submit** — and a hidden sink never
receives a blur. Wherever the editor sat inside `st.form` (creation modals,
admin project edit) the form submit committed the pending value and saving
worked; wherever Save was a plain `st.button` (task/subtask edit modals,
paper drafts) the backend read a stale value and silently saved the old notes.

**Rule.** Any `markdown_editor(...)` usage MUST be inside `st.form` with the
save action as `st.form_submit_button`. Never pair the markdown editor with a
plain `st.button` save.

**Bonus rules added in the same fix:**
- Task/subtask updates now send only the fields that actually changed
  (diff vs the snapshot loaded when the modal opened). This prevents two
  users with the same modal open from clobbering each other's notes
  (last-write-wins on the whole row).
- After an `update(...)`, check `res.data`: Supabase/PostgREST returns an
  empty list (no exception) when zero rows are updated, so success messages
  must not be shown unconditionally.

## 2026-10-29 — Body placeholders of the 2026 template carry bullets

**What went wrong.** The per-task slides (layout *Sottotitolo*) were filled
with `_ph_paragraphs` like the per-person pages, and every line — project
name, status, supervisor — rendered with the layout's `▪` bullet and hanging
indent, because the body placeholder inherits a bulleted list style from the
master.

**Rule.** When a template placeholder holds styled lines rather than a list,
call `_ph_paragraphs(..., bullets=False)` (it writes `<a:buNone/>` and zeroes
`marL`/`indent`). Always render a new layout to PNG and look at it before
calling a deck change done.

## 2026-10-29 — Table indentation in the decks never rendered

**What went wrong.** `_cell` indented tree rows (deliverable → task → subtask)
by setting `cell.text_frame.margin_left`. Inside a table PowerPoint ignores the
text frame's insets and reads only the cell's own `tcPr marL/marR/marT/marB`,
so every level started at the same x and the tree read as a flat list.

**Rule.** In python-pptx tables set margins on the cell (`cell.margin_left`
etc.), never on `cell.text_frame`. Change only the margin you mean to: setting
all four on the cell replaces PowerPoint's defaults and shifts the whole table.

## 2026-11-04 — Review: silent reassignment, stale editor state, 1000-row cap

**What went wrong.**
- Owner/supervisor selectboxes fell back to index 0 when the current person
  was missing (NULL or no longer approved): saving any other field moved the
  item to the first user in the list and e-mailed them.
- `markdown_editor` kept its `__mde_*` state after a dialog was closed without
  saving; when the notes changed meanwhile (My Week), reopening showed the old
  text and a save wrote it back over the new notes.
- Clearing a widget's session key after the widget exists in the same run
  raises `StreamlitWidgetAlreadyInstantiatedError` (My Week note).
- PostgREST returns at most 1000 rows: engagement, trend and the Sheets backup
  were silently truncated.
- Renaming a user by insert-new/delete-old lost the contracts (ON DELETE
  CASCADE) and orphaned the time sheets.

**Rules.**
- A selectbox for a person must offer the current value even when it is not
  in the list (`_people_choice` in utils/modals.py). Never default to index 0.
- Editor state is reset when the stored value differs from the one it was
  filled with (`__mde_src_*`).
- Clear widget state only in an `on_click` callback.
- Any read that can grow past 1000 rows goes through `db._all_rows`.
- A user's e-mail is renamed with an UPDATE of the key (FKs cascade).
- Anything sent by e-mail on a schedule is claimed first with a conditional
  update; only the run that gets the row back sends.

## 2026-11-04 — Read cache with invalidation at every write

**Context.** Nothing was cached: each click reran every query in sequence.

**Rule.** All reads and writes go through `core.supabase_client.supabase`:
inside Streamlit it caches SELECTs and starts a new data epoch at every
write, so a page never shows stale data after a change made in the app. Do
not create other clients for app data and do not put your own
`st.cache_data` around DB reads (it would not be invalidated). For a costly
file built from DB data use `utils.cache.cached_file`.

## 2026-12-17 — Effort Planning: a save rewrote the plan without the hidden years

**What went wrong.** `save_item_plan` replaces the whole plan of a project or
proposal, but the Allocations editor and «Spread» showed only the years of
the period: hours stored in other years (period changed later) were deleted
at the next save. The Person list also offered every user, not the staff.

**Rules.**
- An editor whose save replaces a whole set must show (or carry over) every
  stored row of that set: the year columns always cover the years that
  already have hours.
- Lists of people for planning are the staff (`users.is_staff`) plus whoever
  already has hours on the item; everybody only while nobody is flagged.

## 2026-12-22 — Editable effort grid: component reloaded by a message above it

**What went wrong.** The «saved» message was drawn above the grid only when
there was one. Every time it appeared or went away the grid changed position
in the page tree, Streamlit reloaded its iframe, and unsaved edits (at times
the next save too) were lost. A `select_slider` without `value` is also not a
range, even when the session state holds a tuple.

**Rules.**
- Above a custom component keep the number of elements constant: put optional
  messages in an `st.container()` that is always created.
- Test a component with several saves in a row in a real browser, not only
  with AppTest (which does not run it).
- `st.data_editor` flattens two-level headers: grouped columns that must be
  editable need a component.
- To change a range slider from code, pass `value` and a new `key`.
