# Release design

Bonsai branch #23 Release. Goal: the project can be easily installed and used in other projects.

## Intent

For me only, for now, but on any of my machines. Outside this repo I use the released version from
PyPI. Inside this repo I always use the latest, possibly unpublished, code: CLI and Claude plugin.

## Goals

- One-line system install in the README.
- `bonsai upgrade` upgrades the system install to the latest release.
- Inside the repo, `bonsai` and the bonsai Claude plugin come from the working tree.
- Outside the repo, both come from the system install.
- `saikei` published to PyPI (so far only the old name `aiprojman` 0.1.0 is there).

Non-goals: other users, Python below 3.14, cleaning up `aiprojman` on PyPI.

## Approaches

- System install tool: **uv** (picked) vs pipx. uv downloads Python 3.14 itself; pipx needs it
  installed first.
- Dev tool: **switch dev from poetry to uv** (picked) vs keep poetry. One tool for everything.
- Dev CLI in repo: **direnv `.envrc`** (picked) vs relying on VSCode venv activation, which only
  works inside VSCode.
- Dev plugin in repo: **second marketplace `saikei-dev` enabled at project scope** (picked). Only
  option found that switches the plugin per directory.

## Design

1. **poetry → uv.** `[build-system]` → `uv_build`. Delete `poetry.lock`, `poetry.toml`; add
   `uv.lock`. CI uses `astral-sh/setup-uv`, `uv sync`, `uv run ...`, `uv build`, same publish step.
   Update commands in `AGENTS.md`, `README.md`, `rules/python.md`. Old plans/specs stay as history.
2. **Package data.** Check the built wheel contains templates, static, migrations and the whole
   `claude_plugin` folder including `.claude-plugin/`. Smoke test: install the wheel into a fresh
   uv tool env, run `bonsai init`, `bonsai list`, `bonsai plugin install` in a temp folder.
3. **README install line:** `uv tool install saikei && bonsai plugin install` (with a link to
   installing uv).
4. **`bonsai upgrade`:** runs `uv tool upgrade saikei`, then runs the system install's
   `bonsai plugin install` (the executable in `uv tool dir --bin`, not the current process, so
   running it from the repo venv does not point the plugin at the working tree). Errors clearly if
   `uv` is missing.
5. **Dev CLI:** `.envrc` with `PATH_add .venv/bin` (direnv). README dev section says to
   `direnv allow`.
6. **Dev plugin:** repo-root `.claude-plugin/marketplace.json` named `saikei-dev`, plugin `bonsai`
   with source `./src/saikei/claude_plugin`. Committed `.claude/settings.json` declares that
   marketplace and sets `bonsai@saikei-dev: true`, `bonsai@saikei: false`. Settings must not hold
   absolute paths (works on any machine). Verify in a real session that only the dev skills load.
7. **Publish.** I add a pending trusted publisher for `saikei` on pypi.org (repo `mmEissen/saikei`,
   workflow `ci.yml`, environment `pypi`). Then push `main`; CI publishes `saikei` 0.1.0.
8. Re-point this machine: `uv tool install saikei`, `bonsai plugin install`, remove the pipx
   `saikei` install.

## Left to the builder

- Exact `uv_build` config for the `src/saikei` layout and including dot-folders.
- How the project-scope marketplace refers to the repo folder without an absolute path; if Claude
  Code cannot, fall back to documenting a one-time `claude plugin marketplace add --scope local .`.
- Tests for `bonsai upgrade` with a fake runner, like `plugin.install`.
