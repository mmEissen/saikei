"""Simulated user for the bench: answers every committed proposal in the project below
the working folder, as the person at the web UI would.

EVAL_PROPOSAL_ANSWER: ``accept`` (default) or ``reject:REASON``. Started in the
background by ``setup.sh``, before the project exists; stops after an hour.
"""

import os
import pathlib
import time

from saikei import db, models, proposals

POLL_SECONDS = 0.2
LIFETIME_SECONDS = 3600


def _database() -> pathlib.Path | None:
    try:
        return db.find_database(pathlib.Path.cwd())
    except db.ProjectNotFoundError:
        return None


def main() -> None:
    answer = os.environ.get("EVAL_PROPOSAL_ANSWER", "accept")
    deadline = time.monotonic() + LIFETIME_SECONDS
    database = None
    while database is None:
        if time.monotonic() > deadline:
            return
        time.sleep(POLL_SECONDS)
        database = _database()
    engine = db.open_database(database, actor=models.Actor.USER)
    while time.monotonic() < deadline:
        for proposal in proposals.pending(engine):
            if answer.startswith("reject:"):
                proposals.reject(engine, proposal.id, answer.removeprefix("reject:"))
            else:
                proposals.accept(engine, proposal.id)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
