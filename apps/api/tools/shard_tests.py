#!/usr/bin/env python3
"""Split the API test suite into parallel CI shards, and prove that the shards ran all of it.

``.github/workflows/ci.yml`` runs the suite in N jobs, "Backend tests (shard K of N)". The required
check "Backend quality" accepts them only through ``results`` and ``verify`` below. Standard library
only; ``shard_plugin.py`` beside it is the pytest half::

    cd apps/api
    python -m pytest -p tools.shard_plugin --shard 2/4 --shard-record shard-record-2.json
    python -m pytest -p tools.shard_plugin --collect-only -q --shard-record collection.json
    python tools/shard_tests.py verify --reference collection.json --records DIR --shards 4
    python tools/shard_tests.py plan --shards 4           # the split, with estimated minutes
    python tools/shard_tests.py durations --records DIR   # fresh shard-durations.json, to commit

HOW A TEST GETS ITS SHARD. Every shard collects the WHOLE suite, as a single run does (so every
module is imported, with the same import-time registrations), then keeps the tests of its own files
in the single run's order. ``assign`` splits the COLLECTED files: longest first, each to the least
loaded shard. ``shard-durations.json`` only balances. A file it does not know gets the mean duration
and is assigned like any other, so a new test file cannot be left out.

WHAT ``verify`` REFUSES. The reference is one full ``--collect-only`` made by the required check
itself. Refused: a missing, extra or repeated shard; a record of another commit or run, or of
another split; a pytest exit status other than 0; a shard that collected a different suite; a shard
that ran a test assigned elsewhere; a test that ran twice, not at all, or did not finish; zero
tests; a file that skips itself as a whole, so that its tests are never collected; and any outcome
other than passed, except exactly what ``shard-expected-outcomes.json`` names. That file holds what
a single run reports (first read from the serial CI run 49580198158): a test that starts or stops
being skipped fails here until the file says so.

WHAT IT CANNOT SHOW. Tests of different shards share no process, SQLite file or PostgreSQL service.
A test whose result depends on what another file's tests did before it can change when the split
does, and one that is broken only by such a neighbour can stay hidden. Tests that pytest's own
configuration leaves out of every collection (``collect_ignore``, ``addopts``) are not in the
reference either. After "Re-run failed jobs" the records can come from different attempts of the
same run and commit; ``verify`` prints each one's attempt.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DURATIONS = HERE / "shard-durations.json"
EXPECTED = HERE / "shard-expected-outcomes.json"
SCHEMA = "signalnest-api-test-shard/1"
EXPECTED_KINDS = ("skipped", "xfailed")
SHOWN = 10


class ShardError(Exception):
    """An input that cannot be read as what it must be. Never treated as a pass."""


# --------------------------------------------------------------------------------- the split
def file_of(node_id: str) -> str:
    return node_id.split("::", 1)[0]


def assign(files, durations: dict[str, float], shards: int) -> dict[str, int]:
    """file -> shard (1-based), from the SET of files, the durations and the shard count alone."""
    if shards < 1:
        raise ShardError(f"cannot split into {shards} shards")
    default = sum(durations.values()) / len(durations) if durations else 1.0
    weight = {f: float(durations.get(f, default)) for f in set(files)}
    load = [0.0] * shards
    out = {}
    for f in sorted(weight, key=lambda f: (-weight[f], f)):
        k = min(range(shards), key=lambda i: (load[i], i))
        load[k] += weight[f]
        out[f] = k + 1
    return out


def parse_shard(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"([1-9][0-9]*)/([1-9][0-9]*)", text)
    if not m or int(m.group(1)) > int(m.group(2)):
        raise ShardError(f"--shard {text!r} is not K/N with 1 <= K <= N")
    return int(m.group(1)), int(m.group(2))


def load_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ShardError(f"{path}: {exc}") from exc


def load_durations(path: Path = DURATIONS) -> dict[str, float]:
    doc = load_json(path)
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict) or not all(
        isinstance(v, int | float) and v >= 0 for v in files.values()
    ):
        raise ShardError(f"{path}: no `files` map of seconds")
    return files


def load_expected(path: Path = EXPECTED) -> dict[str, str]:
    """node id -> the outcome other than passed that a single run reports for it."""
    doc = load_json(path)
    out: dict[str, str] = {}
    for kind in EXPECTED_KINDS:
        ids = doc.get(kind) if isinstance(doc, dict) else None
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ShardError(f"{path}: no `{kind}` list of node ids")
        for node_id in ids:
            if node_id in out:
                raise ShardError(f"{path}: {node_id} is listed twice")
            out[node_id] = kind
    return out


# --------------------------------------------------------------------------------- the proof
def job_problems(results: dict[str, str]) -> list[str]:
    """GitHub counts a SKIPPED required job as a success, so only the word `success` passes."""
    if not results:
        return ["no job result was given"]
    return [f"{job}: result {r!r}, not 'success'" for job, r in results.items() if r != "success"]


def _sample(ids) -> str:
    ids = sorted(ids)
    more = f" ... and {len(ids) - SHOWN} more" if len(ids) > SHOWN else ""
    return f"{len(ids)}: " + ", ".join(ids[:SHOWN]) + more


def _origin(record: dict) -> tuple:
    return record.get("commit"), record.get("run_id")


def _malformed(record) -> str | None:
    if not isinstance(record, dict) or record.get("schema") != SCHEMA:
        return f"not a {SCHEMA} record"
    if not isinstance(record.get("exit_status"), int):
        return "no pytest exit status"
    if record.get("collect_errors") != 0:
        return f"{record.get('collect_errors')!r} collection errors"
    if record.get("collect_skips") != []:
        return f"files skipped as a whole: {record.get('collect_skips')!r}"
    ids, runs = record.get("collected"), record.get("runs")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        return "no list of collected node ids"
    if not isinstance(runs, list) or not all(isinstance(r, list) and len(r) == 2 for r in runs):
        return "no list of [node id, outcome]"
    return None


def verify(
    reference: dict,
    records: list[dict],
    shards: int,
    durations: dict[str, float],
    expected: dict[str, str],
) -> tuple[list[str], Counter]:
    """(every reason the shards do not stand for one full run, the outcome totals)."""
    bad = _malformed(reference)
    if bad is None and (reference.get("shard") is not None or reference["exit_status"] != 0):
        bad = f"shard {reference.get('shard')!r}, pytest exit status {reference['exit_status']}"
    if bad is None and not reference["collected"]:
        bad = "zero tests"
    if bad:
        return [f"the reference collection is unusable: {bad}"], Counter()
    suite = Counter(reference["collected"])
    shard_of = assign(map(file_of, suite), durations, shards)
    problems: list[str] = []
    if repeats := [i for i in suite if suite[i] > 1]:
        problems.append(f"the suite repeats node ids ({_sample(repeats)})")

    seen: Counter = Counter()
    ran: Counter = Counter()
    totals: Counter = Counter()
    outcomes: dict[str, str] = {}
    for record in records:
        if bad := _malformed(record):
            problems.append(f"a shard record is malformed: {bad}")
            continue
        k = record.get("shard")
        seen[k] += 1
        if record.get("shards") != shards:
            problems.append(f"shard {k}: of a split into {record.get('shards')!r}, not {shards}")
        if _origin(record) != _origin(reference):
            problems.append(f"shard {k}: from {_origin(record)}, not {_origin(reference)}")
        if record["exit_status"] != 0:
            problems.append(f"shard {k}: pytest exit status {record['exit_status']}")
        if Counter(record["collected"]) != suite:
            differ = set(record["collected"]) ^ set(suite)
            problems.append(f"shard {k}: collected a different suite ({_sample(differ)})")
        mine = Counter(node_id for node_id, _ in record["runs"])
        if not mine:
            problems.append(f"shard {k}: ran zero tests")
        if stray := [i for i in mine if shard_of.get(file_of(i)) != k]:
            problems.append(f"shard {k}: ran tests assigned elsewhere ({_sample(stray)})")
        ran += mine
        totals.update(outcome for _, outcome in record["runs"])
        outcomes.update(record["runs"])

    wanted = set(range(1, shards + 1))
    if missing := sorted(wanted - set(seen)):
        problems.append(f"no record from shard(s) {missing}")
    if extra := [k for k in seen if k not in wanted]:
        problems.append(f"records from shard(s) that do not exist: {extra}")
    if repeated := sorted(k for k in wanted if seen[k] > 1):
        problems.append(f"more than one record from shard(s) {repeated}")

    if lost := suite - ran:
        problems.append(f"collected but never run ({_sample(lost)})")
    if unknown := set(ran) - set(suite):
        problems.append(f"run but not in the suite ({_sample(unknown)})")
    if twice := [i for i in ran if ran[i] > 1]:
        problems.append(f"run more than once ({_sample(twice)})")

    differing = {i for i in outcomes if outcomes[i] != expected.get(i, "passed")}
    differing |= set(expected) - set(outcomes)
    for node_id in sorted(differing):
        got, want = outcomes.get(node_id, "not run"), expected.get(node_id, "passed")
        problems.append(f"{node_id}: {got}; {EXPECTED.name} expects {want}")
    return problems, totals


# --------------------------------------------------------------------------------- CLI
def read_records(directory: Path) -> list:
    return [load_json(p) for p in sorted(Path(directory).rglob("shard-record-*.json"))]


def _report(problems: list[str], passed: str) -> int:
    for problem in problems:
        print(f"  REFUSED {problem}")
    print("RESULT: FAIL" if problems else f"RESULT: PASS, {passed}")
    return 1 if problems else 0


def _results_command(args) -> int:
    results = dict(pair.partition("=")[::2] for pair in args.results)
    if len(results) != len(args.results):
        raise ShardError(f"a job is named twice: {args.results}")
    return _report(job_problems(results), f"{', '.join(results)}: success")


def _verify_command(args) -> int:
    records = read_records(args.records)
    problems, totals = verify(
        load_json(args.reference),
        records,
        args.shards,
        load_durations(args.durations),
        load_expected(args.expected),
    )
    counts = ", ".join(f"{n} {outcome}" for outcome, n in sorted(totals.items())) or "none"
    print(f"{args.shards} shards together ran {sum(totals.values())} tests: {counts}")
    attempts = [(r.get("shard"), r.get("run_attempt")) for r in records if isinstance(r, dict)]
    print("run attempts: " + (", ".join(f"shard {k}: {a}" for k, a in attempts) or "none"))
    return _report(problems, "the shards ran exactly the collected suite, each test once")


def _plan_command(args) -> int:
    durations = load_durations(args.durations)
    shard_of = assign(durations, durations, args.shards)
    for k in range(1, args.shards + 1):
        files = [f for f in shard_of if shard_of[f] == k]
        print(f"shard {k}: {len(files)} files, {sum(durations[f] for f in files) / 60:.1f} min")
    return 0


def _durations_command(args) -> int:
    files: Counter = Counter()
    for record in read_records(args.records):
        files.update(record["seconds"])
    if not files:
        raise ShardError(f"{args.records}: no shard record")
    doc = {
        "_comment": load_json(DURATIONS)["_comment"],
        "files": {f: round(s, 1) for f, s in sorted(files.items())},
    }
    print(json.dumps(doc, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    r = commands.add_parser("results", help="fail unless every named job result is `success`")
    r.add_argument("results", nargs="+", metavar="JOB=RESULT")
    r.set_defaults(run=_results_command)
    v = commands.add_parser("verify", help="fail unless the shards ran exactly the suite, once")
    v.add_argument("--reference", type=Path, required=True)
    v.add_argument("--records", type=Path, required=True)
    v.add_argument("--shards", type=int, required=True)
    v.add_argument("--durations", type=Path, default=DURATIONS)
    v.add_argument("--expected", type=Path, default=EXPECTED)
    v.set_defaults(run=_verify_command)
    p = commands.add_parser("plan", help="print the split of the recorded files")
    p.add_argument("--shards", type=int, required=True)
    p.add_argument("--durations", type=Path, default=DURATIONS)
    p.set_defaults(run=_plan_command)
    d = commands.add_parser("durations", help="print fresh durations from shard records")
    d.add_argument("--records", type=Path, required=True)
    d.set_defaults(run=_durations_command)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except ShardError as exc:
        print(f"RESULT: FAIL, {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
