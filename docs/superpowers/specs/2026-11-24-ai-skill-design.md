# AI Skill

Goal: a skill that helps agents understand how to use this tool.

## Why
- Agents in any project using saikei should know the bonsai concepts, the CLI, and momo's workflow without being told each session.
- Release (later goal) ships saikei as a system-installable tool with an install script; that script also installs the skills. This goal provides the skills and the command the script will call.

## Goals
- Claude Code plugin `bonsai` with opinionated, workflow-shaped skills, split like superpowers: `/bonsai:using-bonsai` is the entry point.
- Skills ship inside the `saikei` wheel, so they always describe the installed CLI version.
- `bonsai plugin install` installs or upgrades the plugin for the current user.
- Agent sees `using-bonsai` at session start, but only inside a bonsai project.

## Non-goals
- Install script, PyPI/system packaging (Release goal).
- Other agents (Codex, Cursor, ...). Claude Code only.
- New tree operations. Skills only use existing CLI commands.

## Anti-goals
- Agent changes the tree shape or priorities on its own. Everything except reading and status changes asks momo first.
- Skill text that drifts from the CLI (commands or flags that don't exist).

## Approaches
- **Plugin inside the package + `bonsai plugin install` (picked):** plugin dir ships in the wheel; command registers it as a local marketplace and installs it. Version-locked to CLI; hook logic testable in Python.
- Plugin served from the GitHub repo as a marketplace: no install command, but plugin follows `main` while CLI follows PyPI, so skills can describe commands the installed CLI lacks. Rejected.
- Loose skills in `~/.claude/skills/`: no `bonsai:` namespace, no bundled hook. Rejected.

## Agent autonomy (momo's call)
- Free: `list`, `show`, `status ID doing|done`.
- Ask momo first: `branch`, `move`, `prune`, `edit title|goal` (edit is Claude's addition: goal text is momo's).
- Confirmation prompts (`--confirm TOKEN` from `status` or `prune`): show momo the printed change, apply only after OK.

## Design

### Layout
```
src/saikei/claude_plugin/
  .claude-plugin/marketplace.json   # marketplace "saikei", one plugin "bonsai", source "./"
  .claude-plugin/plugin.json        # name "bonsai", version = package version
  hooks/hooks.json                  # SessionStart → `bonsai hook session-start`
  skills/<name>/SKILL.md
```

### Skills
Each SKILL.md: frontmatter `name` + `description` (description says when to use it, superpowers style), body short and imperative.
- `using-bonsai`: concepts (trunk, branch, statuses, priority rules from Notes.md: child above parent, one doing focus, done never moves, ties = undecided, refine just in time), CLI cheat sheet, autonomy rules above, which bonsai skill to use when.
- `next-task`: `bonsai list` → continue the doing branch, else propose the rank-0 to-do branch and confirm with momo → `bonsai status ID doing` → `bonsai show ID` → hand the goal to `superpowers:brainstorming` (if installed) → after the work is merged, `bonsai status ID done`; if all siblings are done, suggest marking the parent done.
- `split`: refine a goal into sub-branches just in time; each child is one deliverable toward the parent; propose titles + goals to momo, create only after OK.
- `prioritise`: `bonsai move ID --above|--below|--tie OTHER`; ties mean undecided; done never moves; propose, then apply after OK; relay any placement note the CLI prints.
- `capture`: a new idea mid-task → propose a branch under the right parent, create after OK, don't switch to it.
- `prune`: when a branch is no longer relevant; propose, run, show the confirm output, confirm after OK.

### `bonsai plugin install`
- Runs `claude plugin marketplace add <plugin dir>` then `claude plugin install bonsai@saikei` (user scope). Re-run after upgrading saikei: re-adds/updates the marketplace and updates the plugin.
- `claude` not on PATH or a step fails → `ClickException` with the failing command and its output. Fail loudly.
- Prints that Claude Code needs a restart.

### `bonsai hook session-start`
- `db.find_database(cwd)`: found → print SessionStart JSON with `hookSpecificOutput.additionalContext` = `using-bonsai` SKILL.md body; not found → print nothing, exit 0.
- Does not open or migrate the database (hook must be fast and side-effect free).

### Tests
- Hook: project vs no project output; JSON shape.
- Plugin install: subprocess calls mocked; success, missing `claude`, failing step.
- Package data: every skill has frontmatter with `name` matching its dir; `plugin.json` version equals package version; every `bonsai <cmd>` mentioned in skills is a real CLI command (guards against drift).

## Left to the builder
- Exact skill wording.
- Whether `plugin install` must remove a stale marketplace first or `marketplace add`/`update` suffices: verify against the real `claude` CLI.
- Confirm `poetry build` includes the dot-dir `.claude-plugin/` in the wheel; add an `include` if not.
- PATH at SessionStart can be incomplete (known Claude Code issue); if `bonsai` isn't found in the hook, note it for the Release goal rather than working around it now.
