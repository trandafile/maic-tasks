# MAIC LAB Task Manager — Project specifications

> Source of truth for what the app does and how its data is organised.
> Read it before changing code (AGENTS.md). The Minimum Publishable
> Contribution template that used to sit in this file lives in
> `MPC_Template.md` (used by *My Paper Drafts*).

## 1. Purpose

Internal tool of MAIC LAB (DIMES, University of Calabria) to plan and follow
the lab's research work: projects → deliverables → tasks → subtasks, papers
and conferences, contractors' monthly time sheets, multi-year effort planning
of the staff, reports (PDF/PPTX/Markdown) and e-mail notifications.

The ANTECNICA management app (repo `agest`) follows the same model for tasks,
deliverables, the Gantt and the effort planning: keep the two aligned
(see §9).

## 2. Stack

- **UI**: Streamlit (`app.py` routes to `views/*`, sidebar buttons).
- **Data**: Supabase (PostgreSQL via PostgREST, `supabase-py`), client in
  `core/supabase_client.py`; queries mostly in `db.py`, feature modules in
  `utils/*_db.py`. RLS is disabled on the app tables: authorisation is done in
  Python from `st.session_state["user_role"]`.
- **Auth**: Google sign-in (`core/auth.py`), native `st.login` when `[auth]` is
  configured, legacy manual OAuth otherwise. Only users present and approved
  in `users` get in. Mock login only with `MOCK_LOGIN=1` (local development).
- **Schema changes**: SQL strings `*_MIGRATION_SQL` in `db.py`, run once in
  the Supabase SQL Editor. *Admin Panel → Settings* probes every expected
  column and shows only the SQL that is missing (`_SCHEMA_CHECKS` in
  `views/admin.py`). `core/supabase_schema.sql` is the original base schema.
- **Cron**: GitHub Actions (`.github/workflows/`) — keep-alive and the weekly
  briefing / overdue alerts (`scripts/send_reminders.py`).
- **Tests**: `pytest` on the pure modules (`tests/`).

## 3. Roles

| Role | Can |
|---|---|
| `admin` | everything: users, projects, contracts, people, Effort Planning, Project Gantt, Master Status Report, reassignment of any item, archive/delete |
| task manager (`users.is_task_manager`, any role) | sees every project; creates, edits, reassigns, archives and deletes any deliverable/task/subtask; imports from YAML/JSON; no admin pages; sign-off stays with the supervisor |
| `superuser` | a `user` who also opens **People**, **Project Gantt** and **Master Status Report**, limited to the projects enabled in Admin → Users (`users.superuser_project_ids`) or to all of them (`users.superuser_all_projects`); the Gantt also lists the projects they are involved in; no Admin Panel, Contracts, Effort Planning; the Master Status Report is not e-mailed |
| `user` | sees the projects they are involved in; edits and archives the items they own or supervise; creates tasks; fills their own time sheets |

Only admins and task managers reassign owner/supervisor of tasks, subtasks
and deliverables (`utils/permissions.py`).

**Archive first.** The row action in Projects archives a task (with its
subtasks) or a subtask; admins and task managers may delete permanently from
the same prompt. With «Show Archived» the action restores. Projects are
archived from Admin → Projects and restored from the Archive tab.

## 4. Data model (main tables)

| Table | Key columns | Notes |
|---|---|---|
| `users` | `email` (PK), `name`, `role` (`user`/`superuser`/`admin`), `superuser_all_projects`, `superuser_project_ids`, `is_approved`, `is_phd_student`, `scopus_id`, `fiscal_code`, `is_staff`, `annual_capacity_hours` | e-mail is the key: rename it with an UPDATE (FKs are ON UPDATE CASCADE) |
| `projects` | `id`, `name`, `acronym`, `identifier`, `funding_agency`, `start_date`, `end_date`, `code_letter`, `cup`, `is_archived` | one letter per active project |
| `deliverables` | `project_id`, `name`, `type`, `status`, `deadline`, `owner_email`, `supervisor_email`, `code_no`, `completion_*`, `gantt_item_id`, `is_archived` | closed only by the supervisor's sign-off |
| `tasks` | `project_id`, `deliverable_id` (NULL = E.0), `name`, `status`, `priority`, `deadline`, `owner_email`, `supervisor_email`, `notes`, `estimate_hours`, `code_no`, `sequence_id`, `code_history`, `gantt_item_id`, `updated_at`, `is_archived` | |
| `subtasks` | `task_id`, `name`, `status`, `deadline`, `owner_email`, `supervisor_email`, `notes`, `code_no`, `sequence_id`, `is_archived` | two levels only |
| `comments` | `task_id` / `subtask_id` / `deliverable_id`, `author_email`, `body`, `is_system_event` | |
| `status_history` | `item_type`, `item_id`, `project_id`, `old_status`, `new_status`, `changed_by_email`, `changed_at` | trend, engagement, meeting deck |
| `conferences`, `deliverable_drafts` | | paper workflow |
| `contracts` | `user_email`, `contract_type` (`phd`/`contract`), `project_id`, `start_date`, `end_date`, `annual_hours`, `daily_hours`, `hourly_cost`, `is_active` | contractors fill time sheets |
| `project_activities` | `project_id`, `name`, `counts_to_project`, `default_share_pct` | rows of the time sheet |
| `timesheets` | `user_email`, `project_id`, `year`, `month`, `grid` (`{activity_id: {day: hours}}`), `status` | |
| `gantt_items` | `project_id`, `parent_id`, `code`, `name`, `kind` (`wp`/`task`/`deliverable`/`milestone`), `start_date`, `end_date`, `start_month`, `end_month`, `lead` | unique `(project_id, code)` |
| `proposals` | `name`, `acronym`, `programme`, `role`, `status`, `success_probability`, `expected_start`, `duration_months`, `budget_eur`, `project_id` | |
| `effort_plan` | `user_email`, `project_id` XOR `proposal_id`, `year`, `hours` | one row per person/item/year |
| `effort_reported` | `user_email`, `project_id`, `year`, `hours` (PK user/project/year) | yearly hours reported by hand for the staff (no time sheet); «Planned vs reported» = time sheets + these |
| `settings` | thresholds, deliverable types/tags, SMTP, `hours_per_pm` | single row `id = 1` |
| `login_events` | `email`, `at` | engagement report |

Statuses: `Not started`, `Working on`, `Blocked`, `Completed`, `Cancelled`.
Priorities: `none`, `low`, `medium`, `high`, `urgent`.

## 5. Readable codes

`E` project letter · `E.1` deliverable · `E.1.2` task (`E.0.n` without
deliverable) · `E.1.2.1` subtask. Numbers are identity, never recomputed; a
moved task keeps its old code in `code_history`. A database trigger fills
`code_no` when an insert omits it; `utils/codes.resync_project` rewrites
`sequence_id`. Rules in `utils/codes.py`.

## 6. Main flows

- **Projects** (`views/projects.py`): tree project → deliverable → task →
  subtask, dialogs in `utils/modals.py`, review queue for supervisors,
  YAML/JSON import (`utils/task_import.py`, schema `maic-tasks-import/v1`).
- **Deliverable sign-off**: the owner declares it finished, the supervisor
  countersigns; refused while any task/subtask is open; the closed work is
  archived at sign-off.
- **My Week**: one-line status/note updates of the user's own items.
- **Time sheets**: contractors fill a monthly grid per project (autofill from
  the contract), exported to the MIUR Excel template.
- **Notifications**: assignment e-mails, weekly briefing (once per ISO week,
  claimed before sending), overdue alert the day after a deadline.
- **Reports**: PDF/PPTX packs, Master Status Report, engagement and trend.
- **Project Gantt** (admin, `views/gantt.py`): import a Gantt (Excel, CSV,
  rows pasted from Excel, MS Project XML); project months M1..Mn become dates
  from the project start; Gantt tasks/deliverables become numbered
  tasks/deliverables linked to their item (`gantt_item_id`), existing work can
  be linked; the timeline shows the progress computed from the linked tasks
  (done/total, late, deadlines past the planned end). Logic in
  `utils/gantt.py`, data in `utils/gantt_db.py`. The project review deck
  (Reports) opens with a «Project timeline» slide drawn from the same rows
  (`gantt.deck_rows`, `pptx_export._gantt_slides`).
- **Effort Planning** (admin, `views/effort.py`): proposals with status and
  success probability; hours per person and YEAR on each project/proposal;
  overview of committed (projects, granted proposals) and planned (open
  proposals, raw or weighted) load against each person's capacity, in hours
  and person-months; a granted proposal hands its plan to the project;
  planned vs hours reported in the time sheets. *Allocations* is one editable
  grid, people × (year → items with hours) with the free hours of each year
  (component `utils/effort_grid.py` + `utils/components/effort_grid/`, no
  build step); a save writes only the edited cells. Below it, a project or a
  proposal is added for the chosen years, a proposal is created and the
  period (official project dates, or proposal start + months) is changed.
  Logic in `utils/effort.py`, data in `utils/effort_db.py`.

## 7. Rules that must hold (see docs/lessons_learned.md)

- `markdown_editor(...)` only inside `st.form`, saved with
  `form_submit_button`.
- Updates send only the changed fields; check `res.data` (zero rows updated
  is not an exception in PostgREST).
- Reads that can exceed 1000 rows are paginated (`db._all_rows`).
- Never reassign silently: a missing owner/supervisor stays as it is.
- Do not delete rows in normal use: archive (`is_archived`). Hard deletes are
  admin/task-manager actions with confirmation.

## 8. Cache and performance

- **Reads** go through the client in `core/supabase_client.py`, which inside
  Streamlit wraps supabase-py: every SELECT is cached (`st.cache_data`, key =
  data epoch + table + exact query chain, TTL 120 s); every insert / update /
  upsert / delete / rpc made through it starts a new epoch, so after a change
  all pages read fresh data (FK cascades and triggers included). The TTL only
  bounds writes made outside the app (cron, SQL Editor); «🔄 Refresh data» in
  the sidebar forces a re-read. Outside Streamlit (cron) the raw client is used.
- **Generated files** (projects PDF, my-status / meeting / review decks) are
  built once per data epoch and inputs (`utils/cache.cached_file`), not on
  every rerun.
- Rule: never create another Supabase client for app reads/writes (it would
  bypass the invalidation); never wrap DB reads in your own `st.cache_data`.
- Measured locally on the same navigation path (Projects, Dashboard, My Week,
  Deliverables, Reports, back and forth): 165 → 69 database requests; pages
  already visited cost none until something changes. Other hotspots are in
  `docs/review_2026-11.md`.

## 9. Alignment with the ANTECNICA app (`agest`)

| Concept | MAIC LAB | ANTECNICA |
|---|---|---|
| Hierarchy | project → deliverable → task → subtask | iniziativa → deliverable → task → subtask |
| Task import | `maic-tasks-import/v1` (refs E.1.2) | `agest-import/v1` (refs `#id`), accepts the MAIC keys and values |
| Gantt | `gantt_items`, `tasks.gantt_item_id` | `gantt_voce`, `task.gantt_voce_id` — same `gantt.py` logic |
| Effort planning | `effort_plan` per year, `proposals` | `assegnazione` + `piano_ore_anno` per year; proposals are `iniziativa` with `tipo='proposta'` |
| Intermediate role | `users.is_task_manager` | `persona.gestore_task` |
| Gantt in decks | review deck «Project timeline» | project deck «Gantt di progetto» |
