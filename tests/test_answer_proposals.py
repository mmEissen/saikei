import collections.abc
import pathlib
import subprocess
import sys

import pytest
import sqlalchemy.orm
from conftest import make_project, wait_for

from saikei import core, db, models, proposals

SCRIPT = pathlib.Path(__file__).parent.parent / "evals" / "answer_proposals.py"


def _proposal(database: pathlib.Path, proposal_id: int) -> models.Proposal:
    engine = db.open_database(database)
    try:
        with sqlalchemy.orm.Session(engine) as session:
            proposal = session.get(models.Proposal, proposal_id)
            assert proposal is not None
            session.expunge(proposal)
            return proposal
    finally:
        engine.dispose()


def _draft_rename(database: pathlib.Path) -> int:
    engine = db.open_database(database)
    try:
        drafted = proposals.draft_if_needed(
            engine, proposals.Step("edit_title", {"branch_id": 2, "title": "X"})
        )
        assert isinstance(drafted, proposals.Drafted)
        return drafted.proposal_id
    finally:
        engine.dispose()


def _commit(database: pathlib.Path) -> None:
    engine = db.open_database(database)
    try:
        proposals.commit(engine)
    finally:
        engine.dispose()


@pytest.fixture
def answerer(
    tmp_path: pathlib.Path,
) -> collections.abc.Generator[collections.abc.Callable[[str], None]]:
    started: list[subprocess.Popen[bytes]] = []

    def start(answer: str) -> None:
        started.append(
            subprocess.Popen(
                [sys.executable, str(SCRIPT)],
                cwd=tmp_path,
                env={"EVAL_PROPOSAL_ANSWER": answer},
            )
        )

    yield start
    for process in started:
        process.terminate()
        process.wait()


def test_accepts(
    tmp_path: pathlib.Path, answerer: collections.abc.Callable[[str], None]
) -> None:
    database = make_project(tmp_path, (1, "A"))
    proposal_id = _draft_rename(database)
    _commit(database)

    answerer("accept")

    assert wait_for(
        lambda: (
            _proposal(database, proposal_id).status is models.ProposalStatus.ACCEPTED
        )
    )


def test_rejects_with_reason(
    tmp_path: pathlib.Path, answerer: collections.abc.Callable[[str], None]
) -> None:
    database = make_project(tmp_path, (1, "A"))
    proposal_id = _draft_rename(database)
    _commit(database)

    answerer("reject:still needed")

    assert wait_for(
        lambda: (
            _proposal(database, proposal_id).status is models.ProposalStatus.REJECTED
        )
    )
    assert _proposal(database, proposal_id).reason == "still needed"


def test_waits_for_project(
    tmp_path: pathlib.Path, answerer: collections.abc.Callable[[str], None]
) -> None:
    answerer("accept")
    database = make_project(tmp_path, (1, "A"))
    proposal_id = _draft_rename(database)
    _commit(database)

    assert wait_for(
        lambda: (
            _proposal(database, proposal_id).status is models.ProposalStatus.ACCEPTED
        )
    )


def test_leaves_drafts(
    tmp_path: pathlib.Path, answerer: collections.abc.Callable[[str], None]
) -> None:
    database = make_project(tmp_path, (1, "A"))
    proposal_id = _draft_rename(database)

    answerer("accept")

    assert not wait_for(
        lambda: (
            _proposal(database, proposal_id).status is not models.ProposalStatus.DRAFT
        ),
        seconds=1,
    )


def test_seed_accepts_the_draft(tmp_path: pathlib.Path) -> None:
    database = make_project(tmp_path, (1, "A"))
    proposal_id = _draft_rename(database)

    subprocess.run([sys.executable, str(SCRIPT), "--seed"], cwd=tmp_path, check=True)

    assert _proposal(database, proposal_id).status is models.ProposalStatus.ACCEPTED


def test_seed_without_draft(tmp_path: pathlib.Path) -> None:
    make_project(tmp_path, (1, "A"))

    subprocess.run([sys.executable, str(SCRIPT), "--seed"], cwd=tmp_path, check=True)


def test_seed_fails_when_draft_breaks(tmp_path: pathlib.Path) -> None:
    database = make_project(tmp_path, (1, "A"))
    _draft_rename(database)
    engine = db.open_database(database, actor=models.Actor.USER)
    with pytest.raises(core.PruneConfirmationNeededError) as needed:
        core.prune_branch(engine, 2)
    core.prune_branch(engine, 2, confirmed=needed.value.change.token)
    engine.dispose()

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--seed"], check=False, cwd=tmp_path
    )

    assert result.returncode != 0
