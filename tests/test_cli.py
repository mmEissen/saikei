import click.testing

import aiprojman
from aiprojman import cli


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["version"])

        # Assert
        assert result.exit_code == 0
        assert result.output == f"{aiprojman.__version__}\n"
