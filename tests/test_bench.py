import json
import pathlib

import bench
import pytest


def _result_line(cost: float = 0.1993, turns: int = 4) -> dict[str, object]:
    return {
        "type": "result",
        "total_cost_usd": cost,
        "num_turns": turns,
        "usage": {
            "input_tokens": 8,
            "cache_creation_input_tokens": 20849,
            "cache_read_input_tokens": 59102,
            "output_tokens": 1033,
        },
        "modelUsage": {"claude-opus-5-5": {"costUSD": cost}},
    }


def _trace(
    tmp_path: pathlib.Path, name: str, *lines: dict[str, object]
) -> pathlib.Path:
    path = tmp_path / f"{name}.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def _run(
    passed: bool, trace: pathlib.Path | None, graders: dict[str, bool]
) -> dict[str, object]:
    return {
        "passed": passed,
        "error": None if trace else "scaffold failed",
        "tracePath": str(trace) if trace else "",
        "graders": [{"name": n, "passed": p} for n, p in graders.items()],
    }


class TestStat:
    def test_happy_path(self) -> None:
        stat = bench.Stat.of([1, 3])

        assert stat == bench.Stat(2, 1)

    def test_single_value_has_zero_stdev(self) -> None:
        stat = bench.Stat.of([5])

        assert stat == bench.Stat(5, 0)

    def test_empty(self) -> None:
        stat = bench.Stat.of([])

        assert stat == bench.Stat(0, 0)


class TestTraceUsage:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        path = _trace(tmp_path, "t", {"type": "system"}, _result_line())

        usage = bench.trace_usage(path)

        assert usage == bench.RunUsage(0.1993, 79959, 1033, 4, "claude-opus-5-5")

    def test_none_without_result_line(self, tmp_path: pathlib.Path) -> None:
        path = _trace(tmp_path, "t", {"type": "system"})

        usage = bench.trace_usage(path)

        assert usage is None


class TestSummarise:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        a = _trace(tmp_path, "a", _result_line(cost=0.1, turns=2))
        b = _trace(tmp_path, "b", _result_line(cost=0.3, turns=4))
        result = {
            "cases": [
                {
                    "name": "next-task-waits",
                    "arms": {
                        "with": [
                            _run(True, a, {"picks": True, "guard": True}),
                            _run(False, b, {"picks": False, "guard": True}),
                        ]
                    },
                }
            ]
        }

        stats = bench.summarise(result)

        case = stats["next-task-waits"]
        assert (case.runs, case.errored, case.pass_rate) == (2, 0, 0.5)
        assert case.grader_pass_rates == {"picks": 0.5, "guard": 1.0}
        assert (case.cost_usd.mean, case.cost_usd.stdev) == pytest.approx((0.2, 0.1))
        assert case.turns == bench.Stat(3, 1)

    def test_errored_run_counts_as_fail_without_tokens(
        self, tmp_path: pathlib.Path
    ) -> None:
        a = _trace(tmp_path, "a", _result_line(cost=0.1))
        result = {
            "cases": [
                {
                    "name": "x",
                    "arms": {
                        "with": [_run(True, a, {"g": True}), _run(False, None, {})]
                    },
                }
            ]
        }

        case = bench.summarise(result)["x"]

        assert (case.runs, case.errored, case.pass_rate) == (2, 1, 0.5)
        assert case.cost_usd == bench.Stat(0.1, 0)
        assert case.grader_pass_rates == {"g": 1.0}


class TestCaseStats:
    def test_json_round_trip(self) -> None:
        stats = bench.CaseStats(
            runs=2,
            errored=0,
            pass_rate=0.5,
            grader_pass_rates={"g": 0.5},
            cost_usd=bench.Stat(0.2, 0.1),
            input_tokens=bench.Stat(80000, 10),
            output_tokens=bench.Stat(1000, 5),
            turns=bench.Stat(3, 1),
        )

        restored = bench.CaseStats.from_json(json.loads(json.dumps(stats.to_json())))

        assert restored == stats
