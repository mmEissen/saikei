# Naming

## Intent
Give the project a more interesting name, and make the vocabulary unambiguous. Today "goal" means both a tree node and its text field, and "root goal" means both the parentless node and that text field.

## Decisions
- Package (PyPI, Python import, repo docs): **saikei**, a bonsai landscape holding many trees, i.e. the tool.
- CLI command: **bonsai**, one tree, i.e. the project in this folder. Also register **saikei** as a second command name, so either guess works.
- Data folder: `.bonsai/bonsai.db` (named after the command, since it holds this folder's tree).
- Node: **branch**. The parentless branch is the **trunk**.
- Text field of a branch: **goal** (stays). It matches the "Goal:" lines in `goals.md`.
- Unchanged: `title`, `status`, `rank`, `pruned_at`, `parent_id`, the verbs `branch`, `prune` and `edit`.

## Approaches
- Node term: A, branch/trunk/goal (picked), keeps the gardening theme and the existing verbs, and frees "goal" for the text. B, goal/project/outcome, is plainer but drops the theme and breaks the `goals.md` wording. C, shoot/twig, is less clear.
- Command: `bonsai` with a `saikei` alias (picked) rather than `saikei` alone. The mismatch with the install name is covered by the alias and the README.

## Scope
- `src/aiprojman` → `src/saikei`, plus `pyproject.toml` name and scripts, CI, README, AGENTS.md commands.
- Model `Goal` → `Branch`, table `goal` → `branch`, plus an Alembic migration that renames the table (data kept).
- Code identifiers: `GoalView` → `BranchView`, `goal_id` → `branch_id`, etc. Web routes `/goals/...` → `/branches/...`. Templates, JS and CSS names follow.
- UI: the "Root goal" label becomes "Goal". Wherever the root is named it is called the trunk.
- CLI help and messages use branch, trunk and goal. Error messages say "bonsai project".
- `goals.md`: the top item is renamed to Saikei, and the Naming goal is marked Done.

## Non-goals
- No migration or fallback for existing `.aiprojman/` folders (only one user). Re-run `bonsai init`, or move the folder by hand.
- The old `aiprojman` PyPI project is left as is.
- Past specs and plans in `docs/superpowers/` are not rewritten. They are history.

## Release
- `saikei` is not on PyPI yet, so the first push to `main` publishes `saikei 0.1.0`.
- Trusted publishing needs a pending publisher for `saikei` added on PyPI first, or the publish step fails. This is a manual step for the user.
