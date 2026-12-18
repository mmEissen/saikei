"""Simulated user for the bench: answers every committed proposal in the project below
the working folder, as the person at the web UI would.

EVAL_PROPOSAL_ANSWER: ``accept`` (default) or ``reject:REASON``. Started in the
background by ``setup.sh``; stops after an hour.

``--seed``: accept the draft the scaffold left (its ask-first commands) and exit.
"""

import os
import pathlib
import sys
import time

from saikei import db, models, proposals

POLL_SECONDS = 0.2
LIFETIME_SECONDS = 3600


def _database() -> pathlib.Path | None:
    try:
        return db.find_database(pathlib.Path.cwd())
    except db.ProjectNotFoundError:
        return None


def seed() -> None:
    database = _database()
    if database is None:
        return
    engine = db.open_database(database, actor=models.Actor.USER)
    try:
        proposal_id = proposals.commit(engine)
    except proposals.NoDraftError:
        return
    status = proposals.accept(engine, proposal_id)
    if status is not models.ProposalStatus.ACCEPTED:
        raise SystemExit(f"seed proposal #{proposal_id} not accepted: {status.value}")


def main() -> None:
    if "--seed" in sys.argv[1:]:
        seed()
        return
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
