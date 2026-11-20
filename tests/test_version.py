import aiprojman


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        expected = "0.1.0"

        # Act
        actual = aiprojman.__version__

        # Assert
        assert actual == expected
