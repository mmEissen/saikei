# saikei

My project management tool for working with coding agents. 100% vibe coded because 🤷‍♀️

## Install

Needs [uv](https://docs.astral.sh/uv/getting-started/installation/). Then:

```sh
uv tool install saikei && bonsai plugin install
```

This installs the `bonsai` command (`saikei` works too) and the bundled Claude Code plugin that
teaches agents to use it. Restart Claude Code afterwards.

Upgrade to the latest release with `bonsai upgrade`.

In a bonsai project, every session then starts with the `bonsai:using-bonsai` skill loaded.
Start work with `/bonsai:start-branch`.

## Development

```sh
uv sync
uv run pytest
```

Run `direnv allow` once, so `bonsai` inside this repo is the working-tree version.

See [AGENTS.md](AGENTS.md) for all commands and rules.
