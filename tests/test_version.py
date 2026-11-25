import importlib.metadata

import saikei


class TestVersion:
    def test_happy_path(self) -> None:
        expected = "0.6.0"

        actual = saikei.__version__

        assert actual == expected

    def test_both_commands_run_the_cli(self) -> None:
        expected = {"bonsai": "saikei.cli:main", "saikei": "saikei.cli:main"}

        scripts = {
            entry_point.name: entry_point.value
            for entry_point in importlib.metadata.entry_points(group="console_scripts")
            if entry_point.dist is not None and entry_point.dist.name == "saikei"
        }

        assert scripts == expected
