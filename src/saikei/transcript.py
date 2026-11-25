"""Token usage from Claude Code session transcripts.

A transcript is a JSONL file, one event per line. Each ``assistant`` line carries the API
message's ``id``, ``model``, a ``timestamp`` and the message's ``usage``. One API message is written as
several lines (one per content block) that repeat the same usage, so messages are deduplicated
by id.
"""

import dataclasses
import datetime
import json
import pathlib
import typing


@dataclasses.dataclass(frozen=True)
class Usage:
    """Token counts of one or more API messages."""

    input: int = 0
    cache_creation: int = 0
    cache_read: int = 0
    output: int = 0
    """Output tokens, thinking included."""
    cache_creation_1h: int = 0
    """The part of ``cache_creation`` written with the 1-hour TTL; the rest is 5-minute."""

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input + other.input,
            self.cache_creation + other.cache_creation,
            self.cache_read + other.cache_read,
            self.output + other.output,
            self.cache_creation_1h + other.cache_creation_1h,
        )


@dataclasses.dataclass(frozen=True)
class Message:
    id: str
    timestamp: datetime.datetime
    """Naive UTC, like the database's timestamps."""
    usage: Usage
    model: str
    """Model id as the API reports it, e.g. ``claude-opus-5-5``; empty when not given."""
    speed: str = "standard"
    """``fast`` for fast mode."""


_MAX_COUNT = 2**63 - 1
"""Largest count SQLite stores as an integer."""

_USAGE_KEYS = {
    "input": "input_tokens",
    "cache_creation": "cache_creation_input_tokens",
    "cache_read": "cache_read_input_tokens",
    "output": "output_tokens",
}


def read_messages(path: pathlib.Path, since: datetime.datetime) -> list[Message]:
    """The assistant messages in the transcript at ``path`` from ``since`` on, in file order,
    one per message id (its first line). Lines that are not well-formed are skipped.

    Raises
    ------
    OSError
        If the file cannot be read.
    """
    messages: dict[str, Message] = {}
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"assistant"' not in line:
                continue  # cheap pre-filter: most lines are not assistant messages
            message = _parse(line)
            if message is not None and message.timestamp >= since:
                messages.setdefault(message.id, message)
    return list(messages.values())


def started_at(path: pathlib.Path) -> datetime.datetime | None:
    """The timestamp of the transcript's first line that has one: when its agent was given
    its prompt. ``None`` if no line has one.

    Raises
    ------
    OSError
        If the file cannot be read.
    """
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                loaded: object = json.loads(line)
            except ValueError:
                continue
            if isinstance(loaded, dict):
                stamp = typing.cast("dict[str, object]", loaded).get("timestamp")
                if isinstance(stamp, str) and (parsed := _naive_utc(stamp)) is not None:
                    return parsed
    return None


def _parse(line: str) -> Message | None:
    try:
        loaded: object = json.loads(line)
    except ValueError:
        return None
    if not isinstance(loaded, dict):
        return None
    event = typing.cast("dict[str, object]", loaded)
    body = event.get("message")
    stamp = event.get("timestamp")
    if event.get("type") != "assistant" or not isinstance(body, dict):
        return None
    message = typing.cast("dict[str, object]", body)
    message_id = message.get("id")
    model = message.get("model", "")  # missing: tokens still count, the cost is unknown
    usage = message.get("usage")
    if not isinstance(message_id, str) or not isinstance(stamp, str):
        return None
    if not isinstance(model, str) or not isinstance(usage, dict):
        return None
    usage = typing.cast("dict[str, object]", usage)
    speed = usage.get("speed")
    if not isinstance(speed, str):
        speed = "standard"  # extra, like the 1h split: never drop the tokens over it
    counts = _counts(usage)
    timestamp = _naive_utc(stamp)
    if counts is None or timestamp is None:
        return None
    return Message(message_id, timestamp, counts, model, speed)


def _counts(usage: dict[str, object]) -> Usage | None:
    counts: dict[str, int] = {}
    for field, key in _USAGE_KEYS.items():
        value = usage.get(key, 0)
        if type(value) is not int:  # bool is an int subclass, not a count
            return None
        if not 0 <= value <= _MAX_COUNT:
            return None
        counts[field] = value
    return Usage(**counts, cache_creation_1h=_one_hour(usage, counts["cache_creation"]))


def _one_hour(usage: dict[str, object], cache_creation: int) -> int:
    """The 1-hour part of the cache writes; 0 (all 5-minute) if the split is not usable."""
    split = usage.get("cache_creation")
    if not isinstance(split, dict):
        return 0
    one_hour = typing.cast("dict[str, object]", split).get("ephemeral_1h_input_tokens")
    if type(one_hour) is not int or not 0 <= one_hour <= cache_creation:
        return 0
    return one_hour


def _naive_utc(stamp: str) -> datetime.datetime | None:
    try:
        parsed = datetime.datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed  # already UTC by Claude Code's convention
    try:
        return parsed.astimezone(datetime.UTC).replace(tzinfo=None)
    except OverflowError:  # outside datetime's range once converted to UTC
        return None
