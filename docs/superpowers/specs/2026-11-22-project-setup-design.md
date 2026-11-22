# Project setup design

Goal (from `goals.md`): provide a way to start a new project.

## Intent

Starting a project creates the in-project database (data framework design) together with its root goal, since the root goal is the project. This is the one action the web UI does not mirror: `aiprojman init` is CLI-only, and `aiprojman ui` outside a project tells the user to run it.

## Approaches

- **Keeping the database out of git (picked):** init writes `.aiprojman/.gitignore` containing `*` (as `.pytest_cache` and `.venv` do). Never touches the user's own `.gitignore`; works in folders that are not git repos yet.
- Rejected: appending `.aiprojman/` to the repo's `.gitignore` (edits a user-owned file).
- Rejected: committing the database (binary file, unmergeable across branches the agent works on).
- Later, separate goal: a committed, readable text export of the goals.

## Design

- `core.ProjectExistsError(Exception)`.
- `core.init_project(folder: pathlib.Path, title: str, description: str = "") -> pathlib.Path`: creates `folder/.aiprojman/` with `.gitignore` (`*`) and the database, inserts the root goal (no parent, rank 0, status to do), returns the database path. If `folder/.aiprojman/aiprojman.db` exists: raises `ProjectExistsError`, changes nothing. A project inside another project's folder is allowed; the nearest one wins.
- `core.open_project(folder: pathlib.Path) -> sqlalchemy.Engine`: finds the nearest project at or above `folder` (`db.find_database`), opens and upgrades it (`db.open_database`).
- `aiprojman init TITLE [--goal TEXT]`: runs in the current folder, prints the created database path. Existing project → clear error, exit code 1.
- `aiprojman ui`: opens the project from the current folder before starting the server. No project → `no aiprojman project found in … or any parent folder — run \`aiprojman init\` first`, exit code 1. Page stays the placeholder.

## Goals, non-goals, anti-goals

- Goal: `aiprojman init` starts a project the CLI and UI can open.
- Non-goals: UI project setup, showing goals in the UI (Goal lifecycle), text export.
- Anti-goal: init overwriting or modifying an existing project.

## Tests

- Init creates the database, `.aiprojman/.gitignore`, and the root goal with title and text.
- Init refuses an existing project and leaves its database untouched.
- `open_project` works from a subfolder and fails outside a project.
- `aiprojman init` and the `ui` error, via `CliRunner`.
