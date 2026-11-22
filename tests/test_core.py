import pytest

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


class TestIsLocalHost:
    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("127.0.0.1", id="ipv4_loopback"),
            pytest.param("localhost", id="localhost"),
            pytest.param("::1", id="ipv6_loopback"),
        ],
    )
    def test_happy_path(self, host: str) -> None:
        # Arrange / Act
        actual = core.is_local_host(host)

        # Assert
        assert actual is True

    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("0.0.0.0", id="all_interfaces"),
            pytest.param("192.168.1.10", id="lan_address"),
        ],
    )
    def test_false_for_network_hosts(self, host: str) -> None:
        # Arrange / Act
        actual = core.is_local_host(host)

        # Assert
        assert actual is False
