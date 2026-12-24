# API dependency locks (P6-PLAT-4)

`pyproject.toml` declares the API's dependencies with open-ended ranges. The two files
beside it are the **locked** resolution of those ranges, compiled by pip-tools with
artifact hashes:

| File | Compiled from | Consumed by |
|---|---|---|
| `requirements-runtime.txt` | `[project.dependencies]` + the `full` extra | `Dockerfile` builder stage (`pip install --require-hashes`) — exactly what reaches the production image |
| `requirements-dev.txt` | the same, plus the `dev` extra, constrained to the runtime pins | CI (`.github/workflows/ci.yml`) and local test environments |
| `requirements-bootstrap.txt` (2026-10-20) | `requirements-bootstrap.in`: pip and the setuptools build backend, at the reader tooling lock's pins | the four CI jobs that create `apps/api/.venv`, installed first with `--require-hashes --no-deps` |
| `requirements-locktools.txt` (2026-10-20) | `requirements-locktools.in`: the documented lock toolchain (~~pip 25.1.1, pip-tools 7.5.2~~ pip 26.2.2, pip-tools 7.6.2 since CERT-2, 2026-10-21) and every transitive distribution | CI job *Backend quality*, the `.locktools` venv that runs `tools/verify_locks.py` |

Rules:

- The image and CI install every **application dependency** from these files with
  `--require-hashes`; the project itself is then installed with `--no-deps`, so no
  application dependency can be pulled in outside the lock. Two installs remain unpinned,
  exactly as before this change: the `pip` self-upgrade (`pip install --upgrade pip`) in the
  image and CI, and the build-isolation fetch of `setuptools>=68` that `pip install .`
  performs for the project's own metadata. Neither is application code; pinning them is a
  separate decision. *(2026-10-20, P6-CI-6 coverage gaps: in CI both are gone — pip and setuptools
  come from `requirements-bootstrap.txt` and the editable install runs with
  `--no-build-isolation`, and every hash-locked install carries `--isolated --only-binary :all:` from locks that
  may hold only pins, hashes and comments (`security/test_tooling_locks.py`), so no locked dependency is built
  from source with unpinned build requirements; each job scans its venv as installed and reconciles it against these
  locks (`security/README.md`). They remain in the Dockerfile's builder stage, whose tooling does
  not ship; the builder stages are an open operator decision.)*
- Never edit a lock by hand — a manual edit breaks the hashes. Change `pyproject.toml`
  (or just re-resolve) and regenerate both files.
- Dependabot watches `apps/api` and updates these files alongside `pyproject.toml`.

Regenerate with the documented toolchain — Python 3.12 (the image's `python:3.12-slim`),
~~`pip==25.1.1`, `pip-tools==7.5.2` (pip-tools 7.5.2 imports a pip-internal symbol that pip 26
removed, so pip must stay on 25.x)~~ *(CERT-2, operator order 2026-10-21: `pip==26.2.2`,
`pip-tools==7.6.2` — pip 26.2.2 is the first pip whose vendored certifi is 2026.10.19
(GHSA-6q48-6c7w-9gw2); pip-tools 7.5.2 cannot run under pip 26 (`ImportError: stdlib_pkgs`),
7.6.2 can; the runtime and dev locks verify unchanged under 7.6.2 — 46 pins / 973 hashes and
~~55 pins / 1007 hashes~~ *(2026-10-27, P6-CI-8: the dev lock is 57 pins / 1213 hashes since `coverage` and `pytest-cov` entered it; `tools/verify_locks.py` under pip 26.2.2 / pip-tools 7.6.2 reported both locks verified on that date)*, every hash recomputed from the index)*, package source: the default index, PyPI
(`https://pypi.org/simple`). Run in place, these commands keep every existing pin that
still satisfies `pyproject.toml` (pip-tools' default when the output file exists and
`--upgrade` is not given):

```bash
cd apps/api
pip-compile --generate-hashes --strip-extras --extra full \
  --output-file requirements-runtime.txt pyproject.toml
pip-compile --generate-hashes --strip-extras --extra full --extra dev \
  --constraint requirements-runtime.txt \
  --output-file requirements-dev.txt pyproject.toml
# the bootstrap and lock-toolchain locks (2026-10-20); --allow-unsafe keeps pip and setuptools
pip-compile --allow-unsafe --generate-hashes --strip-extras \
  --output-file requirements-bootstrap.txt requirements-bootstrap.in
pip-compile --allow-unsafe --generate-hashes --strip-extras \
  --output-file requirements-locktools.txt requirements-locktools.in
```

**Upgrading is an explicit maintenance action.** A newer release on PyPI never changes the
locks by itself. To move a dependency, add `--upgrade-package NAME` (or `--upgrade` for
everything) to both commands above, review the diff and commit both files together.

## Verification in CI

Job *Backend checks* (until 2026-12-15 *Backend quality*, which now joins it), step "Lock reproducibility (linux/amd64)", runs
`tools/verify_locks.py` with the toolchain above in a separate venv (from `apps/api`:
`../../.locktools/bin/python tools/verify_locks.py`). For each lock it checks that:

- every entry is an exact `name==version` pin (no pre-release or development version, no
  environment marker) followed only by its sha256 hash lines, read the way pip joins them;
- re-resolving `pyproject.toml` with the committed pins given to pip-tools as its existing
  pins yields exactly the committed pins. A pin that no longer satisfies a declared
  requirement, a dependency missing from the lock and a pin that nothing requires any more
  each fail the check;
- every hash, recomputed from the index for the pinned version, equals the committed set.
  The pin list handed to pip-tools carries no hashes and `--no-reuse-hashes` is set, so the
  committed hashes never reach the recomputed output.

A newer compatible release of a dependency does not fail the check. pip-compile runs in
Python's isolated mode (`-I`), with `--no-config`, with every inherited `PIP_*` variable
removed and `PIP_CONFIG_FILE` set to `/dev/null` (pip then reads no configuration file), so a
pip-tools config file, pip configuration or a Python startup hook cannot turn the check into
an upgrade or add a package source. The script's `--compile-arg` accepts only the offline
options its tests need, and `--find-links` only as an absolute local directory together with
`--no-index`. pip-compile then reads a private copy of that directory holding only its `*.whl`
and `*.tar.gz` files, so no page in it can add a source and a later change to it is not seen;
such a run reports its hashes as coming from that directory, not the index. The pip and
pip-tools versions are checked in the same isolated mode. The verifier's own process is not
isolated; the CI step sets no `PYTHON*` variable that CPython reads (the workflow's
`PYTHON_VERSION` is not one).
By design it also accepts a lock hand-edited to an older version that still satisfies
`pyproject.toml`, with that version's correct hashes; adding an environment marker to a
dependency needs a change to the verifier. Its regression tests,
`tools/test_verify_locks.py`, run first in the same step, offline against generated local
wheels. They cover a newer compatible release, incompatible and unsatisfiable requirements
for both locks, a dev lock diverging from the runtime lock, a missing dependency, a corrupted
or missing hash, a removed dependency, configuration and environment isolation, and the
refused options and lock forms. Separately, the job's fresh `--require-hashes` install
checks the bytes of every artifact it installs on that runner against the committed hashes,
and `pip check` and the entry-point imports run on the result.

What the check does not establish: it needs PyPI to be reachable and still serving every
pinned artifact. Recomputed hashes come from the index's published digests (the PyPI JSON
API), so a file added to or removed from an already-pinned release changes the expected set
and fails the check until the locks are regenerated. Resolution reads the index's current
metadata. pip-tools reads the project's static `[project]` metadata, so no build backend runs;
~~dynamic dependencies would bring an unpinned `setuptools>=68` fetch into the check. Only pip
and pip-tools are pinned in the tool venv; their own dependencies are not.~~ *(Since 2026-10-20
the tool venv is installed from the hash lock `requirements-locktools.txt` — pip, pip-tools and
every transitive distribution — and pip-compile runs with `--no-build-isolation`, so dynamic
dependencies would be built with that lock's setuptools, not an unpinned fetch.)* The check runs on
linux/amd64 with Python 3.12 only; it is not an offline or universal reproducibility
guarantee.

**Header caveat.** ~~The autogenerated comment inside each lock shows `--no-index`.~~ *(Since
CERT-2 the compiler is pip-tools 7.6.2, whose header is correct: `requirements-bootstrap.txt` and
`requirements-locktools.txt`, recompiled on 2026-10-21, show no `--no-index`; the runtime, dev,
reader, Semgrep and Gate 4N locks keep their 7.5.2-era header until they are next regenerated —
the caveat below still applies to those.)* That text
is wrong and is a defect in pip-tools 7.5.2's header reconstruction (`piptools/utils.py`,
`get_compile_command`, handling of the negative-only `--no-index` flag): it prints the flag
for its *default* value. Reproduction: `printf 'six\n' > req.in && pip-compile req.in`
prints `--no-index` in the header while resolving from PyPI, and a real
`pip-compile --no-index req.in` fails with "No matching distribution found". Use the
commands above, never the header line. *(2026-10-20: the same caveat applies to
`requirements-bootstrap.txt` and `requirements-locktools.txt`, compiled against PyPI with the commands
above. `tools/verify_locks.py` re-resolves only the runtime and dev locks; the bootstrap and
lock-toolchain locks are checked by their hash-checked installs, `pip check`, the scanned-as-installed
reconciliation against them and the pin-agreement tests in `security/test_tooling_locks.py`, not by a
resolution check.)*

Hashes cover every published artifact of each pinned version, so one lock is intended to
serve the linux/amd64 image, CI and macOS development; that equivalence is established by
the CI reproducibility step on linux/amd64 (the locks carry no environment markers), not
by the image build alone, and not by a macOS install.
