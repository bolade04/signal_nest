"""Mutation tests for tools/shard_tests.py, run by CI with the lock toolchain interpreter::

    cd apps/api && ../../.locktools/bin/python -m unittest discover -s tools -p "test_*.py" -v

Each case starts from records that pass and breaks ONE thing. Standard library only; the pytest half
(``shard_plugin.py``) is driven end to end by ``app/tests/test_ci_shards.py``.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shard_tests as st  # noqa: E402

N = 3
FILES = {f"app/tests/test_{c}.py": i + 1 for i, c in enumerate("abcdefg")}
SUITE = [f"{f}::test_{i}" for f, count in FILES.items() for i in range(count)]
DURATIONS = {f: 10.0 * count for f, count in FILES.items()}
SKIPPED, XFAILED = "app/tests/test_c.py::test_1", "app/tests/test_d.py::test_0"
EXPECTED = {SKIPPED: "skipped", XFAILED: "xfailed"}


def record(shard: int | None, runs: list, shards: int | None = N) -> dict:
    return {
        "schema": st.SCHEMA,
        "shard": shard,
        "shards": shards,
        "commit": "c0ffee",
        "run_id": "7",
        "exit_status": 0,
        "collect_errors": 0,
        "collect_skips": [],
        "collected": list(SUITE),
        "runs": runs,
        "seconds": {},
    }


def good() -> tuple[dict, list[dict]]:
    shard_of = st.assign(FILES, DURATIONS, N)
    outcome = {i: EXPECTED.get(i, "passed") for i in SUITE}
    shards = [
        record(k, [[i, outcome[i]] for i in SUITE if shard_of[st.file_of(i)] == k])
        for k in range(1, N + 1)
    ]
    return record(None, [], None), shards


def problems(reference, shards, expected=EXPECTED) -> list[str]:
    return st.verify(reference, shards, N, DURATIONS, expected)[0]


class Split(unittest.TestCase):
    def test_every_file_gets_exactly_one_shard_whatever_the_durations_say(self):
        known = dict(list(DURATIONS.items())[:2], **{"app/tests/test_deleted.py": 900.0})
        for durations in (DURATIONS, known, {}):
            for shards in range(1, 12):
                with self.subTest(known=len(durations), shards=shards):
                    got = st.assign(FILES, durations, shards)
                    self.assertEqual(set(got), set(FILES))
                    self.assertTrue(set(got.values()) <= set(range(1, shards + 1)))

    def test_the_split_does_not_depend_on_the_order_the_files_arrive_in(self):
        base = st.assign(FILES, DURATIONS, N)
        for seed in range(20):
            files = [f for f in FILES for _ in range(2)]
            random.Random(seed).shuffle(files)
            self.assertEqual(st.assign(files, DURATIONS, N), base)

    def test_a_shard_argument_must_be_k_of_n(self):
        self.assertEqual(st.parse_shard("2/4"), (2, 4))
        for text in ("0/4", "5/4", "1/0", "1", "", "a/b", "1/4/4", "-1/4", " 1/4"):
            with self.subTest(text), self.assertRaises(st.ShardError):
                st.parse_shard(text)
        with self.assertRaises(st.ShardError):
            st.assign(FILES, DURATIONS, 0)


class Proof(unittest.TestCase):
    def test_three_complete_shards_pass_with_the_totals_of_one_run(self):
        reference, shards = good()
        found, totals = st.verify(reference, shards, N, DURATIONS, EXPECTED)
        self.assertEqual(found, [])
        self.assertEqual(dict(totals), {"passed": len(SUITE) - 2, "skipped": 1, "xfailed": 1})

    def test_each_way_to_lose_or_repeat_a_test_is_refused(self):
        def drop_file(ref, s):  # a whole file nobody ran
            victim = st.file_of(s[0]["runs"][0][0])
            s[0]["runs"] = [r for r in s[0]["runs"] if st.file_of(r[0]) != victim]

        def unseen_file(ref, s):  # a new file the shards did not even collect
            ref["collected"].append("app/tests/test_new.py::test_0")

        def swap_shard(ref, s):  # the right count, from the wrong shard
            s[0]["runs"], s[1]["runs"] = s[1]["runs"], s[0]["runs"]

        def zero_everywhere(ref, s):
            for r in s:
                r["runs"] = []

        cases = {
            "a dropped file": (drop_file, "collected but never run"),
            "a dropped test": (lambda ref, s: s[1]["runs"].pop(), "collected but never run"),
            "a file only the reference saw": (unseen_file, "collected but never run"),
            "a test run twice by its shard": (
                lambda ref, s: s[0]["runs"].append(list(s[0]["runs"][0])),
                "run more than once",
            ),
            "a test run by two shards": (
                lambda ref, s: s[0]["runs"].append(list(s[1]["runs"][0])),
                "run more than once",
            ),
            "two shards swapped": (swap_shard, "ran tests assigned elsewhere"),
            "a test outside the suite": (
                lambda ref, s: s[0]["runs"].append(["app/tests/test_z.py::test_0", "passed"]),
                "run but not in the suite",
            ),
            "a missing shard": (lambda ref, s: s.pop(), "no record from shard(s) [3]"),
            "no shard at all": (lambda ref, s: s.clear(), "no record from shard(s) [1, 2, 3]"),
            "a shard uploaded twice": (
                lambda ref, s: s.append(copy.deepcopy(s[0])),
                "more than one record from shard(s) [1]",
            ),
            "a shard that does not exist": (
                lambda ref, s: s.append(dict(copy.deepcopy(s[0]), shard=4)),
                "do not exist: [4]",
            ),
            "a failed shard": (
                lambda ref, s: s[0].update(exit_status=1),
                "shard 1: pytest exit status 1",
            ),
            "a shard interrupted before its end": (
                lambda ref, s: s[0].update(exit_status=2, runs=s[0]["runs"][:1]),
                "shard 1: pytest exit status 2",
            ),
            "a shard that ran zero tests": (
                lambda ref, s: s[2].update(runs=[]),
                "shard 3: ran zero tests",
            ),
            "zero tests everywhere": (zero_everywhere, "ran zero tests"),
            "a reference of zero tests": (
                lambda ref, s: ref.update(collected=[]),
                "unusable: zero tests",
            ),
            "a reference with a collection error": (
                lambda ref, s: ref.update(collect_errors=1),
                "unusable: 1 collection errors",
            ),
            "a file the reference skipped as a whole": (
                lambda ref, s: ref.update(collect_skips=["test_gone.py"]),
                "unusable: files skipped as a whole: ['test_gone.py']",
            ),
            "a file a shard skipped as a whole": (
                lambda ref, s: s[0].update(collect_skips=["test_gone.py"]),
                "malformed: files skipped as a whole",
            ),
            "a failed reference": (lambda ref, s: ref.update(exit_status=2), "unusable"),
            "a shard passed off as the reference": (
                lambda ref, s: ref.update(shard=1),
                "unusable: shard 1",
            ),
            "a repeated node id": (
                lambda ref, s: ref["collected"].append(SUITE[0]),
                "the suite repeats node ids",
            ),
            "a shard that collected less": (
                lambda ref, s: s[1]["collected"].pop(),
                "shard 2: collected a different suite",
            ),
            "a record of another commit": (
                lambda ref, s: s[0].update(commit="0ld"),
                "shard 1: from ('0ld', '7')",
            ),
            "a record of another run": (
                lambda ref, s: s[0].update(run_id="6"),
                "shard 1: from ('c0ffee', '6')",
            ),
            "a record of another split": (
                lambda ref, s: s[0].update(shards=4),
                "of a split into 4",
            ),
            "a record of another schema": (lambda ref, s: s[0].update(schema="x"), "malformed"),
            "a truncated record": (lambda ref, s: s[0].pop("runs"), "malformed"),
        }
        for label, (mutate, reason) in cases.items():
            with self.subTest(label):
                reference, shards = good()
                mutate(reference, shards)
                found = problems(reference, shards)
                self.assertTrue(any(reason in p for p in found), found)

    def test_any_outcome_a_single_run_would_not_report_is_refused(self):
        for outcome in ("failed", "skipped", "xfailed", "xpassed", "unfinished"):
            with self.subTest(outcome):
                reference, shards = good()
                shards[0]["runs"][0][1] = outcome
                self.assertTrue(
                    any("expects passed" in p for p in problems(reference, shards)),
                )
        for node_id, wanted in EXPECTED.items():
            with self.subTest(f"{node_id} no longer {wanted}"):
                reference, shards = good()
                for r in (r for s in shards for r in s["runs"] if r[0] == node_id):
                    r[1] = "passed"
                self.assertTrue(
                    any(f"expects {wanted}" in p for p in problems(reference, shards)),
                )
        stale = dict(EXPECTED, **{"app/tests/test_gone.py::test_0": "skipped"})
        self.assertTrue(any("not run" in p for p in problems(*good(), stale)))

    def test_only_the_word_success_counts_as_a_job_result(self):
        self.assertEqual(st.job_problems({"a": "success", "b": "success"}), [])
        self.assertTrue(st.job_problems({}))
        for result in ("failure", "cancelled", "skipped", "", "Success", "success "):
            with self.subTest(result):
                self.assertEqual(len(st.job_problems({"a": "success", "b": result})), 1)


class Command(unittest.TestCase):
    def run_main(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = st.main([str(a) for a in argv])
        return code, out.getvalue()

    def test_results(self):
        self.assertEqual(self.run_main("results", "checks=success", "tests=success")[0], 0)
        for argv in (["checks=skipped"], ["checks=cancelled"], ["checks="], ["checks"]):
            with self.subTest(argv):
                self.assertEqual(self.run_main("results", "tests=success", *argv)[0], 1)
        self.assertEqual(self.run_main("results", "a=failure", "a=success")[0], 2)

    def test_verify_reads_what_the_shards_wrote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reference, shards = good()
            (root / "ref.json").write_text(json.dumps(reference), encoding="utf-8")
            (root / "dur.json").write_text(json.dumps({"files": DURATIONS}), encoding="utf-8")
            expected = {"skipped": [SKIPPED], "xfailed": [XFAILED]}
            (root / "exp.json").write_text(json.dumps(expected), encoding="utf-8")
            paths = []
            for k, r in enumerate(shards, 1):
                paths.append(root / "in" / f"artifact-{k}" / f"shard-record-{k}.json")
                paths[-1].parent.mkdir(parents=True)
                paths[-1].write_text(json.dumps(r), encoding="utf-8")
            argv = ["verify", "--reference", root / "ref.json", "--records", root / "in"]
            argv += ["--shards", N, "--durations", root / "dur.json"]
            argv += ["--expected", root / "exp.json"]
            code, out = self.run_main(*argv)
            self.assertEqual(code, 0, out)
            self.assertIn(f"3 shards together ran {len(SUITE)} tests: {len(SUITE) - 2} passed", out)
            paths[0].write_text("{", encoding="utf-8")
            self.assertEqual(self.run_main(*argv)[0], 2)
            paths[0].unlink()
            code, out = self.run_main(*argv)
            self.assertEqual(code, 1)
            self.assertIn("no record from shard(s) [1]", out)
            (root / "ref.json").unlink()
            self.assertEqual(self.run_main(*argv)[0], 2)


class CommittedData(unittest.TestCase):
    def test_the_expected_outcomes_are_the_serial_runs(self):
        counts = {kind: 0 for kind in st.EXPECTED_KINDS}
        for node_id, kind in st.load_expected().items():
            counts[kind] += 1
            self.assertTrue((HERE.parent / st.file_of(node_id)).is_file(), node_id)
        self.assertTrue(all(counts.values()), counts)

    def test_the_durations_are_readable(self):
        self.assertTrue(st.load_durations())

    def test_malformed_data_is_refused(self):
        bad = [
            (st.load_durations, {"files": {"a": -1}}),
            (st.load_durations, {}),
            (st.load_durations, []),
            (st.load_expected, {"skipped": ["a"]}),
            (st.load_expected, {"skipped": ["a"], "xfailed": ["a"]}),
            (st.load_expected, {"skipped": "a", "xfailed": []}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            for load, doc in bad:
                with self.subTest(doc=doc):
                    path.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaises(st.ShardError):
                        load(path)


if __name__ == "__main__":
    unittest.main()
