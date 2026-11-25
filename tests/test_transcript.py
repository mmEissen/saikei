import datetime
import json
import pathlib

import pytest

from saikei import transcript


def _line(
    message_id: str, timestamp: str, model: object = "claude-opus-5-5", **usage: object
) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "timestamp": timestamp,
            "message": {
                "id": message_id,
                "model": model,
                "usage": {"output_tokens": 1, **usage},
            },
        }
    )


def _write(tmp_path: pathlib.Path, *lines: str) -> pathlib.Path:
    path = tmp_path / "session.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines))
    return path


_SINCE = datetime.datetime(2026, 11, 25, 0, 0)


class TestReadMessages:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        path = _write(
            tmp_path,
            _line(
                "m1",
                "2026-11-25T13:00:00.500Z",
                input_tokens=2,
                cache_creation_input_tokens=20,
                cache_read_input_tokens=30,
                output_tokens=7,
            ),
        )

        messages = transcript.read_messages(path, _SINCE)

        assert messages == [
            transcript.Message(
                "m1",
                datetime.datetime(2026, 11, 25, 13, 0, 0, 500000),
                transcript.Usage(input=2, cache_creation=20, cache_read=30, output=7),
                "claude-opus-5-5",
            )
        ]
        assert messages[0].speed == "standard"

    def test_missing_model_is_empty(self, tmp_path: pathlib.Path) -> None:
        line = json.loads(_line("m1", "2026-11-25T13:00:00Z"))
        del line["message"]["model"]
        path = _write(tmp_path, json.dumps(line))

        [message] = transcript.read_messages(path, _SINCE)

        assert message.model == ""

    def test_reads_fast_and_one_hour_split(self, tmp_path: pathlib.Path) -> None:
        path = _write(
            tmp_path,
            _line(
                "m1",
                "2026-11-25T13:00:00Z",
                cache_creation_input_tokens=20,
                cache_creation={
                    "ephemeral_1h_input_tokens": 15,
                    "ephemeral_5m_input_tokens": 5,
                },
                speed="fast",
            ),
        )

        [message] = transcript.read_messages(path, _SINCE)

        assert message.speed == "fast"
        assert message.usage.cache_creation_1h == 15

    def test_dedupes_by_message_id(self, tmp_path: pathlib.Path) -> None:
        path = _write(
            tmp_path,
            _line("m1", "2026-11-25T13:00:00Z", output_tokens=5),
            _line("m1", "2026-11-25T13:00:01Z", output_tokens=5),
            _line("m2", "2026-11-25T13:00:02Z"),
        )

        messages = transcript.read_messages(path, _SINCE)

        assert [m.id for m in messages] == ["m1", "m2"]
        assert messages[0].usage.output == 5

    def test_skips_other_types(self, tmp_path: pathlib.Path) -> None:
        user = json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-25T13:00:00Z",
                "message": {"id": "u", "usage": {"output_tokens": 9}},
            }
        )
        path = _write(tmp_path, user)

        assert transcript.read_messages(path, _SINCE) == []

    def test_since_filter(self, tmp_path: pathlib.Path) -> None:
        path = _write(
            tmp_path,
            _line("early", "2026-11-25T12:59:00Z"),
            _line("late", "2026-11-25T13:01:00Z"),
        )

        messages = transcript.read_messages(
            path, datetime.datetime(2026, 11, 25, 13, 0)
        )

        assert [m.id for m in messages] == ["late"]

    @pytest.mark.parametrize(
        "bad",
        [
            pytest.param("not json", id="not_json"),
            pytest.param('"assistant"', id="not_object"),
            pytest.param(
                json.dumps({"type": "assistant", "timestamp": "2026-11-25T13:00:00Z"}),
                id="no_message",
            ),
            pytest.param(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": "2026-11-25T13:00:00Z",
                        "message": {"id": "x"},
                    }
                ),
                id="no_usage",
            ),
            pytest.param(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": "2026-11-25T13:00:00Z",
                        "message": {"usage": {"output_tokens": 1}},
                    }
                ),
                id="no_id",
            ),
            pytest.param(
                json.dumps({"type": "assistant", "message": {"id": "x", "usage": {}}}),
                id="no_timestamp",
            ),
            pytest.param(_line("x", "yesterday"), id="bad_timestamp"),
            pytest.param(
                _line("x", "2026-11-25T13:00:00Z", output_tokens="7"), id="str_count"
            ),
            pytest.param(
                _line("x", "2026-11-25T13:00:00Z", output_tokens=True), id="bool_count"
            ),
            pytest.param(
                _line("x", "2026-11-25T13:00:00Z", output_tokens=2**63),
                id="count_too_big",
            ),
            pytest.param(
                _line("x", "2026-11-25T13:00:00Z", output_tokens=-1),
                id="negative_count",
            ),
            pytest.param(
                _line("x", "0001-01-01T00:30:00+01:00"), id="timestamp_out_of_range"
            ),
            pytest.param(_line("x", "2026-11-25T13:00:00Z", model=7), id="int_model"),
        ],
    )
    def test_skips_malformed_assistant_lines(
        self, tmp_path: pathlib.Path, bad: str
    ) -> None:
        path = _write(tmp_path, bad, _line("ok", "2026-11-25T13:00:00Z"))

        messages = transcript.read_messages(path, _SINCE)

        assert [m.id for m in messages] == ["ok"]

    @pytest.mark.parametrize(
        "extra",
        [
            pytest.param({"speed": None}, id="null_speed"),
            pytest.param({"speed": 1}, id="int_speed"),
            pytest.param({"cache_creation": None}, id="null_split"),
            pytest.param(
                {"cache_creation": {"ephemeral_1h_input_tokens": "1"}}, id="str_1h"
            ),
            pytest.param(
                {"cache_creation": {"ephemeral_1h_input_tokens": 21}},
                id="1h_above_total",
            ),
        ],
    )
    def test_odd_speed_or_split_keeps_tokens(
        self, tmp_path: pathlib.Path, extra: dict[str, object]
    ) -> None:
        path = _write(
            tmp_path,
            _line(
                "m1",
                "2026-11-25T13:00:00Z",
                cache_creation_input_tokens=20,
                output_tokens=7,
                **extra,
            ),
        )

        [message] = transcript.read_messages(path, _SINCE)

        assert message.usage == transcript.Usage(cache_creation=20, output=7)
        assert message.speed == "standard"

    def test_timestamp_to_naive_utc(self, tmp_path: pathlib.Path) -> None:
        path = _write(tmp_path, _line("m1", "2026-11-25T14:00:00+01:00"))

        [message] = transcript.read_messages(path, _SINCE)

        assert message.timestamp == datetime.datetime(2026, 11, 25, 13, 0)

    def test_missing_file_raises(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(OSError):
            transcript.read_messages(tmp_path / "missing.jsonl", _SINCE)


class TestUsage:
    def test_add(self) -> None:
        total = transcript.Usage(1, 2, 3, 4, 1) + transcript.Usage(1, 1, 1, 1, 1)

        assert total == transcript.Usage(2, 3, 4, 5, 2)


class TestStartedAt:
    def test_first_timestamped_line(self, tmp_path: pathlib.Path) -> None:
        path = _write(
            tmp_path,
            "not json",
            json.dumps({"type": "user"}),
            json.dumps({"type": "user", "timestamp": "nope"}),
            json.dumps({"type": "user", "timestamp": "2026-11-25T14:46:55.233Z"}),
            _line("m1", "2026-11-25T14:46:57.000Z"),
        )

        assert transcript.started_at(path) == datetime.datetime(
            2026, 11, 25, 14, 46, 55, 233000
        )

    def test_no_timestamp(self, tmp_path: pathlib.Path) -> None:
        assert transcript.started_at(_write(tmp_path, "[]")) is None
