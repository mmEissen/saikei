# Redundant tests

Branch #191. Scope: `tests/` (pytest), not `evals/`. I read both tests and the code for each claim. No coverage tool is installed, so the dead code comes from a search of `src/saikei/` (py, html, js, json) for callers outside tests. Counts are test functions. A parametrized function counts as one.

## Dead behaviour

### `core.request_changes` (no CLI command, no web route since #161; see `code-structure.md` item 4)

`models.DocumentState.CHANGES` is set only by this function. Delete these tests when the function is deleted:

- `tests/test_core.py::TestRequestChanges::test_happy_path`, `test_undo_keeps_thread`, `test_refuses_empty_reason`, `test_refuses_not_waiting`, `test_refuses_pruned`: delete (5).
- `tests/test_core.py::TestAttachDocument::test_again_after_changes_sets_waiting`: delete. If old `changes` rows must still work, write the state with `_update` and keep it.
- `tests/test_notes.py::TestNoteDocuments::test_changes_requested_with_thread`: delete. If `notes._decisions` keeps its `CHANGES` branch for old rows, rewrite with a direct row write.
- `tests/test_notes.py::TestDecisionUndo::test_agent_reattach_after_changes_not_reported`: delete (same condition).
- Keep `tests/test_web.py::TestDocuments::test_changes_requested_old_row`. It covers old rows and does not call the function.

### Tests that only check that a removed feature is gone

The code is not there any more, and git history records the removal. Delete:

- `tests/test_web.py::TestDocuments::test_request_changes_route_gone`
- `tests/test_web.py::TestNoPriorityButtons::test_happy_path` (no `/step`, no `move-buttons`)
- `tests/test_web.py::TestNoPriorityButtons::test_step_route_gone`
- `tests/test_web.py::TestIndex::test_no_priority_explanation`
- `tests/test_cli.py::test_no_tie_option`
- `tests/test_cli.py::TestStatus::test_no_confirm_option`
- `tests/test_cli.py::test_no_undo_redo`: delete, unless "agents cannot undo" is a rule to guard. If it is, keep it and give it a name that says the rule.

Not dead: `tests/test_proposals.py::test_accept_stored_tie_move_is_stale` covers old pending rows with `placement: tie`. Keep it while `_move_summary` reads `"tie"`.

## Duplicates

### Same code path, several routes or commands

- **htmx/Origin guard.** One `before_request` (`web._guard_request`) covers every POST. `tests/test_web.py::TestSaveTitle::test_refuses_requests_not_from_htmx` and `test_refuses_foreign_origin` already test it. These 10 tests repeat it for one route each: `TestCreateChild::test_refuses_requests_not_from_htmx`, `TestComments::test_routes_need_htmx`, `TestMove::test_requires_htmx_header`, `TestSetStatus::test_requires_htmx`, `TestPrune::test_requires_htmx`, `TestUndoRedo::test_needs_htmx`, `TestCompost::test_restore_needs_htmx`, `TestUploadMedia::test_needs_htmx_header`, `TestOpen::test_needs_htmx`, `TestProposals::test_accept_without_htmx_header_forbidden`. Action: delete the 10. Optional: in their place, one test parametrized over `app.url_map` POST rules.
- **Outside a project.** Every command goes through `cli._open_project`. `tests/test_cli.py::TestBranch::test_fails_outside_project`, `TestList::test_fails_outside_project`, `TestEditTitle::test_fails_outside_project` and `TestMove::test_no_project` give the same input and the same output. Action: keep one and delete 3. Keep `TestUi::test_fails_outside_project`, because it also checks that no server starts.
- **Missing branch vs branch hidden below a pruned one.** For `web.require_shown_branch`, both inputs fail the same check (`id not in tree_nodes`). Action: parametrize each pair into one test.
  - `tests/test_web.py::TestSaveTitle::test_missing_branch` + `test_hidden_below_pruned`
  - `tests/test_web.py::TestCreateChild::test_missing_parent` + `test_hidden_below_pruned`
  - `tests/test_web.py::TestBranchPanel::test_missing` (already parametrized) + `test_hidden_below_pruned`
- **Title refusal in `bonsai branch`.** `tests/test_cli.py::TestBranchTitle::test_rejects_multiline_title` and `TestBranch::test_rejects_empty_title` go through the same `except core.InvalidTitleError` (`EmptyTitleError` is a subclass). Action: parametrize in `TestBranch` and delete the `TestBranchTitle` class.

### CLI drafts (`cli._draft` has 4 outcomes: direct, opened, joined, refused)

- `tests/test_cli.py::TestProposals::test_status_doing_is_direct` is the same as `TestDrafts::test_doing_without_side_effects_applies` (same command, same tree, fewer asserts). Delete.
- `tests/test_cli.py::TestProposalWaiting::test_second_change_refused` and `TestDrafts::test_free_command_refused_while_waiting` both reach `proposals._refuse_while_waiting` before the operation type matters. Delete the first.
- `tests/test_cli.py::TestDrafts::test_second_command_no_hint` and `test_free_command_joins_draft` both take the "draft open, joined" branch. Merge into one.
- `tests/test_cli.py::TestProposals::test_rejected_without_reason` + `TestDrafts::test_commit_rejected_prints_reason` differ only in the reason ("" vs "later"). Parametrize.

### Proposals

- `tests/test_proposals.py::test_second_proposal_refused_while_one_waits` duplicates `TestDraft::test_waiting_refuses_draft_and_free` (same check). Merge: add the `#id` message assert to the second and delete the first.
- `tests/test_proposals.py::TestDraft::test_second_change_joins` + `test_free_change_joins_open_draft`: same "draft open, add" branch of `draft_if_needed`. Parametrize over the second change.

### Core

- `tests/test_core.py::TestListGoals::test_hides_pruned` is a subset of `test_hides_pruned_subtree` (same call, same expected list). Delete.
- `tests/test_core.py::TestSpanOnClaimedBranch::test_start_opens_span_on_claimed_branch` is the same as `TestTurns::test_start_opens_span_on_claimed`. The only extra is an unclaimed doing branch, and `test_unclaimed_session_records_nothing` covers that. Delete.
- `tests/test_core.py::TestTurns::test_start_without_focus_records_nothing` + `test_unclaimed_session_records_nothing`: `spans._target` returns `None` in both. Parametrize, or delete the first.
- `tests/test_core.py::TestProgress::test_records_running_turn` + `test_totals_include_running_turn`: same setup and same single call, with different asserts. Merge.
- `tests/test_core.py::TestWorked::test_branch_cost` is a subset of `test_cost_sums_descendants`. Delete.
- `tests/test_core.py::TestRestoreBranch::test_not_in_compost_message` is the `in-tree` case of `test_refusals` with a message check. Add `match=` to that param and delete.
- `tests/test_core.py::TestVersion::test_happy_path`: `core.version()` only returns `saikei.__version__`, and `tests/test_cli.py::TestVersion::test_happy_path` covers it end to end. Delete.

### Browser (slow, so duplicates cost the most here)

- `tests/test_browser.py::test_proposal_accept` is a subset of `test_two_change_proposal_accept` (same Accept click, same end state). The one-change summary text is already in `tests/test_web.py::TestProposals::test_panel_lists_pending`. Delete.
- `tests/test_browser.py::test_drag_sub_branch_from_compost`: the JS path (`page.js` compost drag → `POST /compost/<id>/restore`) is the same as `test_drag_from_compost_restores`. The sub-branch handling is server-side and `tests/test_core.py::TestRestoreBranch::test_restores_sub_branch` covers it. Delete.

### Eval scripts

- `tests/test_micro.py::TestRun::test_run_stops_at_the_cap` + `test_capped_run_keeps_arms_balanced`: same fake, same case, same command, different asserts. Merge.

## Totals

- Dead behaviour: 15 tests to delete (8 for `request_changes`, 7 for removed features).
- Duplicates: 33 tests to delete or fold into another test (10 htmx, 3 outside-project, 3 missing/hidden, 17 single items).
- Total: 48 of about 1159 test functions.
