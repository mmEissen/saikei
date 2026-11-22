import logging

import click.testing
import pytest

import aiprojman
from aiprojman import cli, web


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["version"])

        # Assert
        assert result.exit_code == 0
        assert result.output == f"{aiprojman.__version__}\n"


class _FakeRun:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int) -> None:
        self.calls.append((host, port))


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> _FakeRun:
    fake = _FakeRun()
    monkeypatch.setattr(web, "run", fake)
    return fake


class TestUi:
    def test_happy_path(
        self, fake_run: _FakeRun, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Arrange
        caplog.set_level(logging.INFO)
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui"])

        # Assert
        assert result.exit_code == 0
        assert fake_run.calls == [("127.0.0.1", 8765)]
        assert "http://127.0.0.1:8765" in caplog.text

    def test_custom_host_and_port(self, fake_run: _FakeRun) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(
            cli.main, ["ui", "--host", "localhost", "--port", "8123"]
        )

        # Assert
        assert result.exit_code == 0
        assert fake_run.calls == [("localhost", 8123)]

    @pytest.mark.parametrize(
        "port",
        [pytest.param("0", id="zero"), pytest.param("70000", id="above_max")],
    )
    def test_rejects_invalid_port(self, fake_run: _FakeRun, port: str) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui", "--port", port])

        # Assert
        assert result.exit_code == 2
        assert fake_run.calls == []

    def test_warns_when_reachable_from_network(
        self, fake_run: _FakeRun, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui", "--host", "0.0.0.0"])

        # Assert
        assert result.exit_code == 0
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any("no authentication" in r.getMessage() for r in warnings)

    def test_no_warning_for_local_host(
        self, fake_run: _FakeRun, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui", "--host", "localhost"])

        # Assert
        assert result.exit_code == 0
        assert not [r for r in caplog.records if r.levelno == logging.WARNING]
