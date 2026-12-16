"""The pytest half of ``shard_tests.py``: keep one shard's tests and record what really happened.

Loaded only by name (``-p tools.shard_plugin``, from ``apps/api``); an ordinary pytest run never
sees it. The record is written when the session finishes, so a shard that is killed leaves none.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

import pytest

from tools.shard_tests import SCHEMA, ShardError, assign, file_of, load_durations, parse_shard


def outcome_of(report) -> str | None:
    """The outcome this phase gives its test, or None when the phase decides nothing."""
    if report.failed:
        return "failed"
    if report.skipped:
        return "xfailed" if hasattr(report, "wasxfail") else "skipped"
    if report.when == "call":
        return "xpassed" if hasattr(report, "wasxfail") else "passed"
    return None


class ShardRecorder:
    def __init__(self, path: Path, shard: tuple[int, int] | None):
        self.path, self.shard = path, shard
        self.durations = load_durations()
        self.collected: list[str] = []
        self.runs: list[list[str]] = []
        self.seconds: Counter = Counter()
        self.collect_errors = 0
        self.collect_skips: list[str] = []

    def pytest_collectreport(self, report):
        self.collect_errors += bool(report.failed)
        if report.skipped:  # a module-level skip: its tests never become items, in any process
            self.collect_skips.append(report.nodeid)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        self.collected = [item.nodeid for item in items]
        if self.shard is None:
            return
        shard, shards = self.shard
        shard_of = assign(map(file_of, self.collected), self.durations, shards)
        others = [item for item in items if shard_of[file_of(item.nodeid)] != shard]
        items[:] = [item for item in items if shard_of[file_of(item.nodeid)] == shard]
        config.hook.pytest_deselected(items=others)

    def pytest_runtest_logreport(self, report):
        if report.when == "setup":
            self.runs.append([report.nodeid, "unfinished"])
        outcome = outcome_of(report)
        # "passed" replaces nothing but "unfinished": a skipped or xfailed subtest stays visible
        if outcome == "failed" or (outcome and self.runs[-1][1] in ("unfinished", "passed")):
            self.runs[-1][1] = outcome
        self.seconds[file_of(report.nodeid)] += report.duration

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session):
        shard, shards = self.shard or (None, None)
        record = {
            "schema": SCHEMA,
            "shard": shard,
            "shards": shards,
            "commit": os.environ.get("GITHUB_SHA"),
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "exit_status": int(session.exitstatus),
            "collect_errors": self.collect_errors,
            "collect_skips": self.collect_skips,
            "collected": self.collected,
            "runs": self.runs,
            "seconds": {f: round(s, 3) for f, s in sorted(self.seconds.items())},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(record), encoding="utf-8")


def pytest_addoption(parser):
    group = parser.getgroup("shards", "parallel CI shards (tools/shard_tests.py)")
    group.addoption("--shard", metavar="K/N", help="run only the tests of shard K of N")
    group.addoption("--shard-record", metavar="PATH", help="write what was collected and run here")


def pytest_configure(config):
    shard, path = config.getoption("--shard"), config.getoption("--shard-record")
    try:
        if not path:
            raise ShardError("tools.shard_plugin needs --shard-record PATH")
        if not shard and not config.option.collectonly:
            raise ShardError("without --shard, tools.shard_plugin only records a --collect-only")
        recorder = ShardRecorder(
            Path(config.invocation_params.dir, path), parse_shard(shard) if shard else None
        )
    except ShardError as exc:
        raise pytest.UsageError(str(exc)) from exc
    config.pluginmanager.register(recorder, "shard-recorder")
