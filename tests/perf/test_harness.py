"""The performance harness itself (task T126): percentiles, reports, RSS. Not a perf test, so it
runs with the ordinary suite."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.perf.harness import Measurement, percentile, rss_bytes, run_trials, stopwatch

pytestmark = [pytest.mark.unit]


def test_nearest_rank_percentiles() -> None:
    values = [float(v) for v in range(1, 21)]  # 1 .. 20
    assert (percentile(values, 50), percentile(values, 95), percentile(values, 100)) == (
        10.0,
        19.0,
        20.0,
    )
    assert percentile([3.0], 95) == 3.0
    with pytest.raises(ValueError, match="no values"):
        percentile([], 50)


def test_a_report_holds_every_trial_and_the_summary(tmp_path: Path) -> None:
    measurement = run_trials(
        Measurement("sample", unit="s", clock="virtual", limit=60.0), 4, lambda i: float(i * 10)
    )
    path = measurement.write(tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    assert path.name == "sample.json"
    assert [t["value"] for t in report["trials"]] == [0.0, 10.0, 20.0, 30.0]
    assert report["summary"] == {
        "n": 4,
        "min": 0.0,
        "p50": 10.0,
        "p95": 30.0,
        "max": 30.0,
        "limit": 60.0,
    }
    assert report["clock"] == "virtual"


def test_stopwatch_and_rss_read_real_values() -> None:
    with stopwatch() as elapsed:
        inside = elapsed()
    assert 0 <= inside <= elapsed()
    assert rss_bytes() > 1024 * 1024
