import aiprojman
from aiprojman import core


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        expected = aiprojman.__version__

        # Act
        actual = core.version()

        # Assert
        assert actual == expected
