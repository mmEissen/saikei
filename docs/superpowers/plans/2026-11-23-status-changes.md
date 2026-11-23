# Status Changes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CLI and UI can set a branch's status (todo / doing / done), keeping the priority rules true and confirming side effects with a plan token.

**Architecture:** `core.set_status` plans and applies in one write transaction and returns a `StatusChange`; when the change needs confirmation and the caller's token does not match, it raises `ConfirmationNeededError` and writes nothing. Row changes reuse `move_branch`'s row logic through an extracted helper. CLI (`bonsai status`) and web (`POST /branches/<id>/status`) are thin callers.

**Tech Stack:** Python, SQLAlchemy, click, Flask + htmx (Jinja templates), pytest, syrupy.

**Spec:** `docs/superpowers/specs/2026-11-23-status-changes-design.md`

## Global Constraints

- Every refusal changes nothing (rollback).
- Only visible branches (not pruned, no pruned ancestor; see `core._rows`) take part in any rule.
- Token: first 8 hex chars of `hashlib.sha256(repr((branch_id, status.value, moves, promoted, demoted)).encode()).hexdigest()`.
- `needs_confirm` is true only when `status is DOING and (moves or demoted)`.
- Same status as now → `StatusChange(id, status, False, (), ())`, nothing written, no confirm.
- Follow `rules/python.md`: import modules, strict pyright, AAA tests, `class TestX` per function.
- Run `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` before each commit.

## Review Focus

1. Doing on a branch whose only higher open rows hold its own descendants counts as top: no move, no confirm (else every click asks forever). → `test_own_descendants_above_count_as_top`, Task 1.
2. Pruned branches: a pruned doing branch is not demoted, a pruned open child does not block done. → `test_pruned_ignored`, Task 1.
3. Trunk never moves, whatever its status. → `test_trunk_never_moves`, Task 1.
4. Stale or forged token: refusal with the current plan, nothing written. → `test_stale_token` (Task 1), `test_stale_token` (Task 3).
5. Done while tied in the top open row: own row directly below the done rows, row mates keep their row. → `test_done_leaves_tie`, Task 1.

---

### Task 1: Core `set_status`

**Files:**
- Modify: `src/saikei/core.py` (errors near line 118-150; `move_branch` 202-284; new code after `step_branch`)
- Test: `tests/test_core.py` (new classes after `TestStepBranchSkipsOwnDescendants`)

**Interfaces:**
- Produces:
  - `core.StatusChange` frozen dataclass: `branch_id: int`, `status: models.Status`, `moves: bool`, `promoted: tuple[int, ...]`, `demoted: tuple[int, ...]` (ids sorted ascending); properties `needs_confirm: bool`, `token: str`, `summary: str`.
  - `core.ConfirmationNeededError(Exception)` with attribute `change: StatusChange`; `str(error) == change.summary`.
  - `core.OpenChildrenError(Exception)`: `__init__(self, branch_id: int, child_ids: list[int])`, message `f"branch {branch_id} has open sub-branches " + ", ".join(f"#{i}" ...)`.
  - `core.set_status(engine: sqlalchemy.Engine, branch_id: int, status: models.Status, *, confirmed: str | None = None) -> StatusChange`. Raises `BranchNotFoundError`, `BranchPrunedError`, `OpenChildrenError`, `BranchDoneError` (reopen under done parent, reason `"its sub-branches cannot be reopened"`), `ConfirmationNeededError`.

`summary` copy (parts joined with `"; "`, only non-empty parts):
- `moves` and status done: `"#{id} moves below the done branches"`; otherwise `"#{id} moves to top priority"`.
- promoted: `"#1, #2 now doing"`.
- demoted: `"#7, #9 back to todo"`.

Rules (from spec), "top open row" = row directly below the lowest done row (rows computed with X removed):
- → doing: X is *top* when every open row above X holds only X's descendants or X's row is the top open row (ties count). If not top: X gets a new row at the top open row, descendants lifted (move rules). `promoted` = todo ancestors; `demoted` = visible doing branches not X, not ancestors, not descendants. Trunk: never moves.
- → done: refuse if any visible child not done. If X does not already sit alone in the top open row: new row there. Not trunk-moved.
- done → todo: refuse if parent done; new row at top open row (unless already top). done → doing: same refusal, then doing rules.
- doing → todo: `demoted` = X's visible doing descendants; nothing moves.

- [ ] **Step 1: Extract the row helper from `move_branch`**

`_place(rows: list[list[models.Branch]], branch: models.Branch, row: int, *, tie: bool) -> None` — `rows` already excludes `branch`; ties into `rows[row]` or inserts a new row before index `row`, lifts descendants at or below it (current lift code), renumbers every row's `rank = index`. `move_branch` keeps its checks and clamps and calls `_place`. Run `poetry run pytest tests/test_core.py -q` → all existing tests pass. Commit `refactor: extract row placement from move_branch`.

- [ ] **Step 2: Write failing tests**

`class TestStatusChange` (pure dataclass):
- `test_token_is_stable`: two equal changes → equal `token`, `len == 8`; changing `demoted` → different token.
- `test_summary`: `StatusChange(3, DOING, True, (1, 2), (7, 9)).summary == "#3 moves to top priority; #1, #2 now doing; #7, #9 back to todo"`; `StatusChange(3, DONE, True, (), ()).summary == "#3 moves below the done branches"`.
- `test_needs_confirm` parametrized: doing+moves → True; doing+demoted → True; doing+neither → False; todo+moves → False.

`class TestSetStatus` using `_plant` / `_rows` / `_update` with `_ROWS` = `[c2],[x1],[c1],[B],[X],[Root]` (B: c1, c2; X: x1):
- `test_happy_path`: `set_status(x1, DOING)` raises `ConfirmationNeededError` with `change == StatusChange(x1, DOING, True, tuple(sorted((X, Root))), ())`, rows unchanged; then with `confirmed=error.change.token` → rows `[[x1],[c2],[c1],[B],[X],[Root]]`, x1/X/Root doing.
- `test_already_top_no_confirm`: doing c2 → returns `moves False`, `promoted` B and Root; rows unchanged.
- `test_tie_counts_as_top`: rows `[[c2,x1],[c1],[B],[X],[Root]]`, doing x1 → `moves False`.
- `test_own_descendants_above_count_as_top`: rows `[[c2],[c1],[B],[x1],[X],[Root]]`, doing B → `moves False`, no raise.
- `test_demotes_other_focus`: c2, B, Root doing; doing x1 confirmed → `demoted == sorted (B, c2)`, Root stays doing, c2/B todo.
- `test_keeps_own_subtree_doing`: c2 doing; doing B confirmed → c2 still doing, `demoted == ()`.
- `test_stale_token`: `confirmed="00000000"` → raises; rows and statuses unchanged.
- `test_done_leaves_tie`: rows `[[d],[c2,x1],[c1],[B],[X],[Root]]` (d done, child of Root); done c2 → no raise, rows `[[d],[c2],[x1],[c1],[B],[X],[Root]]`, c2 done.
- `test_done_already_in_place`: done c2 on `_ROWS` → `moves False`.
- `test_done_refuses_open_children`: done B → `OpenChildrenError`, message `f"branch {B} has open sub-branches #{c1}, #{c2}"`, nothing changed.
- `test_reopen`: rows `[[d1],[d2],[c2],...]` d1, d2 done under Root; todo d1 → rows `[[d2],[d1],[c2],[x1],[c1],[B],[X],[Root]]`, no raise.
- `test_reopen_refuses_done_parent`: d done with done child dc; todo dc → `BranchDoneError`.
- `test_doing_to_todo`: c2, B, Root doing; todo B → `demoted == (c2,)`, Root doing, rows unchanged.
- `test_trunk_never_moves`: d done under Root, Root todo; doing Root → `moves False`; done Root → `OpenChildrenError`.
- `test_pruned_ignored`: x1 doing and pruned, c1 pruned. Doing c2 → `demoted == ()`. Then done c2, done B → no raise (c1 pruned, c2 done).
- `test_same_status_noop`: todo c2 → `StatusChange(c2, TODO, False, (), ())`.
- `test_refusals`: missing id → `BranchNotFoundError`; pruned → `BranchPrunedError`.

- [ ] **Step 3: Run tests, expect failures** — `poetry run pytest tests/test_core.py -q -k "StatusChange or SetStatus"` → FAIL (`AttributeError: module 'saikei.core' has no attribute 'StatusChange'`).

- [ ] **Step 4: Implement** the interfaces above in `core.py`, using `db.write_session`, `_rows`, `_descendant_ids`, `_place`. Plan fully, compare token, then apply statuses and `_place`, then commit.

- [ ] **Step 5: Run full gate** — format, lint, pyright, `poetry run pytest` → all pass.

- [ ] **Step 6: Commit** `feat: set branch status in core`.

### Task 2: CLI `bonsai status`

**Files:**
- Modify: `src/saikei/cli.py` (new command after `move`)
- Test: `tests/test_cli.py` (new `class TestStatus` after `TestMove`, uses `move_project`: rows C(4), A(2), B(3), Root(1))

**Interfaces:**
- Consumes: `core.set_status`, `core.StatusChange`, `core.ConfirmationNeededError`, `core.OpenChildrenError`, `core.BranchDoneError`, `core.BranchNotFoundError`, `core.BranchPrunedError`.
- Produces: `bonsai status ID {todo,doing,done} [--confirm TOKEN]`.

- [ ] **Step 1: Write failing tests**
- `test_happy_path`: `["status", "4", "doing"]` → exit 0, output `""`, C doing.
- `test_needs_confirm`: `["status", "3", "doing"]` → exit 1, output `f"Error: #3 moves to top priority; #1 now doing. Run again with --confirm {token}\n"` where `token = core.StatusChange(3, models.Status.DOING, True, (1,), ()).token`; order unchanged. Then `[..., "--confirm", token]` → exit 0, `_order` top is `(0, 3)`.
- `test_refusals` parametrized: `["status", "99", "done"]` → exit 1 "branch 99 does not exist"; `["status", "2", "done"]` → exit 1 "branch 2 has open sub-branches #4".
- `test_invalid_status`: `["status", "2", "finished"]` → exit 2.

- [ ] **Step 2: Run, expect FAIL** (`No such command 'status'`).
- [ ] **Step 3: Implement** `status(branch_id: int, status: str, confirm: str | None) -> None` with `click.Choice([s.value for s in models.Status])`; catch errors → `click.ClickException`; confirm message `f"{error.change.summary}. Run again with --confirm {error.change.token}"`. Dispose engine in `finally` like `show`.
- [ ] **Step 4: Run full gate** → pass.
- [ ] **Step 5: Commit** `feat: bonsai status command`.

### Task 3: Web status buttons and confirm dialog

**Files:**
- Modify: `src/saikei/web.py` (route after `step`), `src/saikei/templates/branch.html:9` (status pill), `src/saikei/templates/index.html:7` (htmx config), `src/saikei/static/page.css:53-56`
- Test: `tests/test_web.py` (new `class TestSetStatus`, `class TestStatusButtons`); update `tests/__snapshots__/test_web.ambr` via `poetry run pytest --snapshot-update` after checking the diff.

**Interfaces:**
- Consumes: Task 1 interfaces.
- Produces: `POST /branches/<id>/status` (form: `status`, optional `confirm`).

Responses:
- 200 → `branch.html` for the branch (panel re-render; status buttons show new state).
- 409 → `branch.html` with `change=error.change`: a `<div class="status-confirm" role="alertdialog">` showing `change.summary`, a Confirm button (`hx-post` same route, `hx-vals` status + `confirm` token, `hx-target="#panel"`, `data-autofocus`) and Cancel (`hx-get="/branches/<id>"`, `hx-target="#panel"`).
- 422 → `save_status.html` with error, `HX-Retarget: #save-status`, `HX-Reswap: innerHTML` (as `create_child`). Invalid `status` value → 422 `"invalid status"`. Missing field / hidden branch → 400 / 404 via `require_shown_branch_and_field`.
- `index.html` responseHandling: add `{"code":"409","swap":true}` before the `[45]..` rule.

Status buttons replace `<p class="status ...">`: `<div class="status-buttons" role="group" aria-label="Status">`, one button per status, `aria-pressed="true"` on the current one, `hx-post="/branches/{{ id }}/status" hx-vals='{"status": "<value>"}' hx-target="#panel"`. Keep the existing `status-<value>` colour classes on the pressed button.

- [ ] **Step 1: Write failing tests** (`database` rows C(4), A(2), B(3), Root(1); `HTMX` headers)
- `TestSetStatus.test_happy_path`: post `/branches/4/status` `{"status": "doing"}` → 200, body contains `data-branch-id="4"`, C doing.
- `test_needs_confirm`: post `/branches/3/status` doing → 409, body contains `#3 moves to top priority; #1 now doing` and the token from `core.StatusChange(3, DOING, True, (1,), ())`; order unchanged. Post again with `confirm=<token>` → 200, `_order(database)[0] == 3`.
- `test_stale_token`: confirm `"00000000"` → 409, nothing changed.
- `test_refusal`: post `/branches/2/status` done → 422, body contains `"has open sub-branches #4"`, header `HX-Retarget == "#save-status"`.
- `test_invalid_status`: `{"status": "finished"}` → 422.
- `test_requires_htmx`: no headers → 403.
- `TestStatusButtons.test_happy_path`: GET `/branches/3` → three `hx-post="/branches/3/status"` buttons, `aria-pressed="true"` exactly once.

- [ ] **Step 2: Run, expect FAIL** (404/405 on the route).
- [ ] **Step 3: Implement** route, template changes, htmx config, CSS for `.status-buttons` / `.status-confirm` reusing `--todo/--doing/--done` vars.
- [ ] **Step 4: Run full gate**; review and update snapshot (`poetry run pytest --snapshot-update`), re-run → pass.
- [ ] **Step 5: Manual check** with the `run` skill: start `bonsai ui` on a scratch project, click doing on a lower branch → dialog → Confirm → tree reorders; Cancel restores panel.
- [ ] **Step 6: Commit** `feat: set status from the web UI`.
