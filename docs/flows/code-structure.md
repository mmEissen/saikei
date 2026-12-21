# Code structure: simplification candidates

Branch #187. Each item checked with `rg` over `src/saikei/` and `tests/`, then by an independent review against `momo-style:python-style`, `AGENTS.md`, `rules/` (at `0dc993c`). Ranked by payoff against risk: changes that only move code rank low (`rules/general.md`: no tech debt for its own sake).

## Suggested order

1+2 (CLI, one branch) → 3 (drafting applies) → 4 (token helper) → 5+6 → Low cleanups 8–13 (one branch) → 14 (decision) → the rest when nearby code changes anyway.

## High

1. **CLI and web error tuples.** 23 CLI sites `except (core.BranchNotFoundError, core.BranchPrunedError, …): raise click.ClickException(str(error))` (`cli.py:221-226`); web routes repeat the lists (`web.py:478-484`), even after `require_shown_branch` already ran (`web.py:356,548,565`).
   - CLI: one base class (e.g. `core.RefusedError`) for user-facing refusals in `core`, `ownership`, `proposals`; one `click.Group` subclass maps it in `invoke`. Keep `InvalidTitleError` as `BadParameter` with `param_hint="TITLE"` (exit 2, `cli.py:199,219`). Confirmation errors do not inherit from the base.
   - Web: no single `app.errorhandler`; routes have two response shapes (panel: `status_line_error` with `HX-Retarget: #save-status`, `web.py:575-583`; tree: plain 422 into move status, `web.py:456,596`). Keep per-route handlers, catch the base class.
2. **`_open_project` / `try … finally: engine.dispose()` in 20 commands.** In `_open_project` (`cli.py:85-89`) call `click.get_current_context().call_on_close(engine.dispose)`. One line removes every `try/finally`; no decorator.

## Medium

3. **Drafting plus a second direct call.** When `draft_if_needed` returns `None`, 4 commands call core again by hand with converted arguments (`cli.py:339-342`, `599-602`, `617-624`, `672-678`; `edit_details` hard-codes `append=True`). Let `draft_if_needed` apply through `OPERATIONS[op].run` and return `Applied`. Removes `_draft`'s `bool` and the 4 copies; CLI and proposals can no longer drift.
4. **Confirmation tokens and errors.** The token hash is written 4 times (`core.py:507,889,975`, `history.py:198`). Add one `_token(*fields)` and one base `ConfirmationNeededError` with `.change`; that collapses `proposals._CONFIRMATIONS` / `_confirmation` (`proposals.py:314-328`). Not one generic type: each confirmation renders differently on the web (`web.py:430,469,499`), and `StatusChange.summary` has no verb (`proposals.py:324`).
5. **Branch lookup repeated in `move_branches` and `reparent_branches`** (`core.py:318-334`, `1050-1063`). Write `_visible_branches(session, ids) -> (branches, rows)` for those two. Not `_editable_branch` per id: it reorders the errors (not-found, then `SameBranchMoveError`, then pruned) and calls `_rows` N times. `restore_branch` needs the opposite check; `set_status` needs `own_row`.
6. **Inline `_without` copies** in `reparent_branches` and `restore_branch` (`core.py:1121,1175`). Use `_without`; give `_put` (`core.py:821-838`) a `with_descendants` keyword instead of a new `_place_above`.

## Low

7. **`core.request_changes`, `DocumentState.CHANGES`: dead.** Tracked as #189. Leftovers: `models.py:73`, `notes.py:383`, `templates/branch.html:104`, 8 test hits. Removing the enum value needs a migration (`native_enum=False`: old `"changes"` rows fail to load).
8. **`proposals._move_summary`: dead `"tie"` key** (`proposals.py:70`). `core.Placement` has only `ABOVE`/`BELOW`.
9. **`core.move_branch`, `core.reparent_branch`: one-line wrappers** (`core.py:273,998`). Point `proposals._move` at `move_branches(engine, [branch_id], …)`, add a twin `_reparent`, delete both. Keep the operation names: stored in proposal JSON. Type the adapters: `typing.Any` at `proposals.py:41,46` breaks the style rule.
10. **`core.Prune.summary`: inner `listed()`** is identical to `core._listed` (`core.py:896-897` vs `419`).
11. **Capitalise-first twice**: `web.stepped` (`web.py:536`) and `proposals._summary_text` (`proposals.py:80`, guards empty). One helper.
12. **`core.version`, `is_dev_install`, `is_local_host`** (`core.py:21-41`): delete `version()`, use `saikei.__version__`; move `is_local_host` into `web.py` next to `_is_local_or_ip` (`web.py:703`, a second "is this host local" rule); `is_dev_install` into `cli.py`.
13. **SIGTERM install/restore block** three times (`cli.py:161-165`, `727-735`, `752-758`). One context manager `_sigterm_exits()`.
14. **Agent undo with confirmation has no production caller.** `core.undo(confirmed=)`, `core.redo(confirmed=)` (`core.py:1183-1192`), `history.StepConfirmationNeededError` (`history.py:256,284-289`) fire only for `Actor.AGENT`; no CLI undo, the web runs as the user. Only `tests/test_history.py:329,340` reach it. Decide: delete, or capture an "agent undo" branch.
15. **Claim block twice in `set_status`** (`core.py:622-626`, `712-716`); `link_session` has a partial third copy without `spans.claim` (`core.py:857-858`): check whether intended. One `_claim(session, branch, claim)`. No `_apply_statuses`: it would hide 4 writes.
16. **`subagent-stop` runs `end_agent` and `record_agent` in two transactions** (`cli.py:914-916`). Merge those two into one core function; leave the other session wrappers (`core.py:1958-2005`) alone. No generic `core.in_session(fn, *args)`: hides the call, loses typing.
17. **`spans.output_tokens` and `cost`** each recompute the subtree (`spans.py:387-408`, `core.py:1488-1490`). One `select(sum, sum)`; `worked` stays separate. Saves 2 tree reads per panel load.
18. **Same "branch of this session" query** in `notes._session_branch` (`notes.py:215`) and `core.session_branch` (`core.py:1433`, also returns the title for `plugin.py:86`). Merge. `spans._target` differs (doing path first, `spans.py:28-37`).
19. **Descendant BFS three times** (`core._descendant_ids`, `ownership._subtree`, `spans._subtree`) with three meanings: excludes root / visible only; includes root, excludes pruned; includes pruned on purpose (`spans.py:353`). Share only a pure `descendants(children, root)`; each caller keeps its query. No shared module over plain rows: ownership and spans read through core on purpose (`models.py:231,316`).
20. **Paired `design_*` / `plan_*` columns.** Not symmetric (only plan has `plan_build`; a plan needs an approved design, `core.py:1663-1667`). After #189 about 6 branch points remain; an accessor would have as many cases. A `document` table is a migration plus history rewrite. Not now.
21. **`core.py` 2041 lines; `web.create_app` ~600-line closure.** Splitting only moves code and breaks every `core.x` reference in `docs/flows/` and tests; a Blueprint swaps captured `engine`, `project_root`, `media_root` for `current_app` lookups. If at all, move only `format_*` and `local_time` with item 12.

## Dropped

- **`history.Step` vs `proposals.Step` naming clash**: no clash, modules are imported, not names (`rules/python.md`). The proposed `proposals.Change` would collide with `models.Change`.
- **`plugin._run` / `upgrade._run` shared helper** (`plugin.py:29-32`, `upgrade.py:16-19`): two 4-line functions with different errors and hints; a shared helper adds more than it removes.
