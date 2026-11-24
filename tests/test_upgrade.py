import subprocess

import pytest

from saikei import upgrade

_BIN_DIR = "/home/x/.local/bin"


class _FakeRun:
    def __init__(self, failing_step: int | None = None) -> None:
        self.calls: list[list[str]] = []
        self.failing_step = failing_step

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        code = 1 if len(self.calls) == self.failing_step else 0
        self.calls.append(argv)
        stdout = f"{_BIN_DIR}\n" if argv[1:] == ["tool", "dir", "--bin"] else "boom"
        return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr="")


class TestUpgrade:
    def test_happy_path(self) -> None:
        # Arrange
        run = _FakeRun()

        # Act
        upgrade.upgrade(run)

        # Assert
        assert run.calls == [
            ["uv", "tool", "upgrade", "saikei"],
            ["uv", "tool", "dir", "--bin"],
            [f"{_BIN_DIR}/bonsai", "plugin", "install"],
        ]

    def test_upgrade_fails(self) -> None:
        # Arrange
        run = _FakeRun(failing_step=0)

        # Act
        with pytest.raises(upgrade.UpgradeError) as error:
            upgrade.upgrade(run)

        # Assert
        assert "uv tool upgrade saikei" in str(error.value)
        assert "boom" in str(error.value)
        assert len(run.calls) == 1

    def test_plugin_install_fails(self) -> None:
        # Arrange
        run = _FakeRun(failing_step=2)

        # Act
        with pytest.raises(upgrade.UpgradeError) as error:
            upgrade.upgrade(run)

        # Assert
        assert "plugin install" in str(error.value)

    def test_uv_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Arrange
        def which(_: str) -> None:
            return None

        monkeypatch.setattr(upgrade.shutil, "which", which)

        # Act / Assert
        with pytest.raises(upgrade.UpgradeError, match="uv"):
            upgrade.upgrade()
