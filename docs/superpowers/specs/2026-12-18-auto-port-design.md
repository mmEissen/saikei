# Automatic port picking (#58)

## Intent
Run several web UIs at once, one per project: `bonsai ui` picks a free port by itself.

## Design (approach A, picked by the user)
- `bonsai ui` without `--port`: bind 8765; if it is in use, bind a free port the OS picks.
- `bonsai ui --port N`: bind N; if it is in use, fail with a clear error (exit 1), as an explicit choice.
- After binding, print `http://HOST:PORT` on its own line (stdout), keep the log line.
- Skill `using-bonsai`: the `bonsai ui` line no longer hard-codes 8765; it says the command prints the URL.

## Non-goals
- Stable port per project (approach B, rejected: no project would get 8765, more code).
- Reusing a UI that already runs for the same project: a second `bonsai ui` starts a second server.

## Approaches
- A. 8765, else any free port (picked): simplest; URL can change between restarts.
- B. Port derived from the project folder: stable bookmarks; rejected.

## How (builder's call, stated)
- `web` binds with `werkzeug.serving.make_server` (already used by the test fixture) instead of `Flask.run`, so the bound port is known before serving; debug is forced off (`app.debug = False`; Flask reads `FLASK_DEBUG` on creation). Before binding, a connect check treats a port where a server already answers as in use (macOS `SO_REUSEADDR` lets 127.0.0.1 and 0.0.0.0 binds overlap).
