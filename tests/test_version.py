import importlib.metadata

import saikei


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        expected = "0.1.0"

        # Act
        actual = saikei.__version__

        # Assert
        assert actual == expected

    def test_both_commands_run_the_cli(self) -> None:
        # Arrange
        expected = {"bonsai": "saikei.cli:main", "saikei": "saikei.cli:main"}

        # Act
        scripts = {
            entry_point.name: entry_point.value
            for entry_point in importlib.metadata.entry_points(group="console_scripts")
            if entry_point.dist is not None and entry_point.dist.name == "saikei"
        }

        # Assert
        assert scripts == expected
