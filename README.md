# saikei

My project management tool for working with coding agents.

## Install

```sh
pip install saikei
```

This installs the `bonsai` command (`saikei` works too).

To teach Claude Code how to use bonsai, install the bundled plugin and restart Claude Code:

```sh
bonsai plugin install
```

In a bonsai project, every session then starts with the `bonsai:using-bonsai` skill loaded.
Start work with `/bonsai:next-task`.

## Development

```sh
uv sync
uv run pytest
```

Run `direnv allow` once, so `bonsai` inside this repo is the working-tree version.

See [AGENTS.md](AGENTS.md) for all commands and rules.
