"""The CI shards run a real suite completely, and their proof catches a real loss.

Drives ``tools/shard_plugin.py`` and ``tools/shard_tests.py verify`` as ``ci.yml`` does (separate
pytest processes, then the command), over a small synthetic suite with every outcome the API suite
has. The proof's own mutation cases are ``tools/test_shard_tests.py``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[2]
SHARDS = 3

SUITE = {
    "test_one.py": "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n",
    "test_two.py": (
        "import pytest\n\n\n"
        "@pytest.mark.parametrize('v', ['x', 'y/z', 'p::q'])\n"
        "def test_p(v):\n    if v == 'x':\n        pytest.skip('never here')\n\n\n"
        "@pytest.mark.xfail(strict=True)\ndef test_x():\n    assert False\n"
    ),
    "test_three.py": "def test_c():\n    pass\n",
    "test_four.py": "class TestK:\n    def test_m(self):\n        pass\n",
}
EXPECTED = {"skipped": ["test_two.py::test_p[x]"], "xfailed": ["test_two.py::test_x"]}


class World:
    """A suite directory, the records of its shards, and the two commands CI runs."""

    def __init__(self, root: Path):
        self.suite, self.records = root / "suite", root / "records"
        self.suite.mkdir()
        self.reference = root / "collection.json"
        self.expected = root / "expected.json"
        self.expected.write_text(json.dumps(EXPECTED), encoding="utf-8")
        for name, text in SUITE.items():
            (self.suite / name).write_text(text, encoding="utf-8")

    def pytest(self, *args: object) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "COV_"))}
        env["PYTHONPATH"] = str(API)
        argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        argv += ["-p", "tools.shard_plugin", *map(str, args)]
        return subprocess.run(argv, cwd=self.suite, env=env, capture_output=True, text=True)

    def collect(self) -> None:
        done = self.pytest("--collect-only", "--shard-record", self.reference)
        assert done.returncode == 0, done.stdout + done.stderr

    def shard(self, k: int) -> subprocess.CompletedProcess:
        path = self.records / f"shard-{k}" / f"shard-record-{k}.json"
        return self.pytest("--shard", f"{k}/{SHARDS}", "--shard-record", path)

    def verify(self) -> tuple[int, str]:
        argv = [sys.executable, str(API / "tools" / "shard_tests.py"), "verify"]
        argv += ["--reference", str(self.reference), "--records", str(self.records)]
        argv += ["--shards", str(SHARDS), "--expected", str(self.expected)]
        done = subprocess.run(argv, capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_the_shards_together_are_the_single_run(world: World) -> None:
    world.collect()
    for k in range(1, SHARDS + 1):
        done = world.shard(k)
        assert done.returncode == 0, done.stdout + done.stderr
    code, out = world.verify()
    assert code == 0, out
    assert "3 shards together ran 8 tests: 6 passed, 1 skipped, 1 xfailed" in out


def test_a_failing_test_fails_its_shard_and_the_proof(world: World) -> None:
    broken = "def test_c():\n    assert False\n"
    (world.suite / "test_three.py").write_text(broken, encoding="utf-8")
    world.collect()
    codes = [world.shard(k).returncode for k in range(1, SHARDS + 1)]
    assert sorted(codes) == [0, 0, 1]
    code, out = world.verify()
    assert code == 1 and "test_three.py::test_c: failed" in out, out


def test_a_file_the_shards_never_saw_is_caught(world: World) -> None:
    for k in range(1, SHARDS + 1):
        world.shard(k)
    (world.suite / "test_new.py").write_text("def test_n():\n    pass\n", encoding="utf-8")
    world.collect()
    code, out = world.verify()
    assert code == 1 and "collected but never run (1: test_new.py::test_n)" in out, out


def test_a_file_that_cannot_be_imported_fails_every_shard(world: World) -> None:
    world.collect()
    (world.suite / "test_three.py").write_text("import nothing_here\n", encoding="utf-8")
    assert {world.shard(k).returncode for k in range(1, SHARDS + 1)} == {2}
    code, out = world.verify()
    assert code == 1 and "malformed: 1 collection errors" in out, out


@pytest.mark.parametrize(
    "text",
    [
        "import pytest\n\npytest.importorskip('nothing_here')\n\n\n"
        "def test_c():\n    assert False\n",
        "import pytest\n\npytest.skip('all', allow_module_level=True)\n",
    ],
)
def test_a_file_that_skips_itself_as_a_whole_is_refused(world: World, text: str) -> None:
    # Every process skips it alike, so only the skip itself shows that its tests are gone.
    (world.suite / "test_three.py").write_text(text, encoding="utf-8")
    world.collect()
    assert {world.shard(k).returncode for k in range(1, SHARDS + 1)} == {0}
    code, out = world.verify()
    assert code == 1 and "files skipped as a whole: ['test_three.py']" in out, out


def test_a_skipped_subtest_is_not_reported_as_passed(world: World) -> None:
    text = (
        "import pytest\n\n\ndef test_c(subtests):\n"
        "    with subtests.test(n=1):\n        pytest.skip('hidden')\n"
    )
    (world.suite / "test_three.py").write_text(text, encoding="utf-8")
    world.collect()
    assert {world.shard(k).returncode for k in range(1, SHARDS + 1)} == {0}
    code, out = world.verify()
    assert code == 1 and "test_three.py::test_c: skipped" in out, out


def test_a_shard_whose_process_ends_early_with_status_zero_is_missed(world: World) -> None:
    text = "import os\n\n\ndef test_c():\n    os._exit(0)\n"
    (world.suite / "test_three.py").write_text(text, encoding="utf-8")
    world.collect()
    assert {world.shard(k).returncode for k in range(1, SHARDS + 1)} == {0}
    code, out = world.verify()
    assert code == 1 and "no record from shard(s)" in out, out


def test_the_plugin_refuses_to_run_without_a_shard_or_a_record(world: World) -> None:
    usage_error = 4
    assert world.pytest("--shard", "1/3").returncode == usage_error
    assert world.pytest("--shard-record", "r.json").returncode == usage_error
    assert world.pytest("--shard", "4/3", "--shard-record", "r.json").returncode == usage_error
