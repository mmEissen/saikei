import aiprojman
from aiprojman import web


class TestCreateApp:
    def test_happy_path(self) -> None:
        # Arrange
        client = web.create_app().test_client()

        # Act
        response = client.get("/")

        # Assert
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "aiprojman" in body
        assert aiprojman.__version__ in body
