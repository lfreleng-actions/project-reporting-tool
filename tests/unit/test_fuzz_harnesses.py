# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""
Replay the seeds of the fuzz harnesses in tests/fuzz and check that
each oracle rejects a wrong answer.

The harnesses load the fuzzing engine only inside main(), so this
module runs without it.
"""

import datetime
import importlib.util
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest


pytestmark = pytest.mark.unit

_FUZZ_DIR = Path(__file__).resolve().parent.parent / "fuzz"
_HARNESSES = ("fuzz_git_log", "fuzz_gerrit_json", "fuzz_github_org")


def _load(name: str) -> ModuleType:
    module_name = f"_harness_{name}"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, _FUZZ_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def git_log() -> ModuleType:
    return _load("fuzz_git_log")


@pytest.fixture(scope="module")
def gerrit_json() -> Iterator[ModuleType]:
    module = _load("fuzz_gerrit_json")
    yield module
    module.close_targets()


@pytest.fixture(scope="module")
def github_org() -> ModuleType:
    return _load("fuzz_github_org")


def _seed_cases() -> list[tuple[str, int]]:
    return [(name, index) for name in _HARNESSES for index in range(len(_load(name).SEEDS))]


@pytest.mark.parametrize(("name", "index"), _seed_cases())
def test_seed_replays_clean(name: str, index: int) -> None:
    harness = _load(name)
    try:
        harness.check(harness.SEEDS[index])
    finally:
        if name == "fuzz_gerrit_json":
            harness.close_targets()


def test_git_date_oracle_rejects_wrong_answers(git_log: ModuleType) -> None:
    text = "2024-02-29 12:00:00 +0530"
    zone = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    right = datetime.datetime(2024, 2, 29, 12, tzinfo=zone)
    git_log.check_date_result(text, right)
    with pytest.raises(AssertionError):
        git_log.check_date_result(text, right.replace(tzinfo=datetime.UTC))
    with pytest.raises(AssertionError):
        git_log.check_date_result(text, ValueError("no"))
    with pytest.raises(AssertionError):
        git_log.check_date_result("2023-02-29 12:00:00 +0000", right)
    with pytest.raises(AssertionError):
        git_log.check_planted_date(right, right.replace(tzinfo=None))


def test_git_log_oracles_reject_wrong_answers(git_log: ModuleType) -> None:
    moment = datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC)
    commit = {
        "hash": "abc",
        "date": moment,
        "author_name": "A",
        "author_email": "a@example.org",
        "subject": "s",
        "files_changed": [{"filename": "f", "added": 1, "removed": 0}],
    }
    git_log.check_log_shape([commit])
    git_log.check_planted_log([commit], [dict(commit)])
    with pytest.raises(AssertionError):
        git_log.check_log_shape([commit, commit])
    with pytest.raises(AssertionError):
        git_log.check_log_shape([{**commit, "date": moment.replace(tzinfo=None)}])
    with pytest.raises(AssertionError):
        git_log.check_planted_log([commit], [])
    with pytest.raises(AssertionError):
        git_log.check_planted_log([commit], [{**commit, "subject": "t"}])
    with pytest.raises(AssertionError):
        changed = [{"filename": "f", "added": True, "removed": 0}]
        git_log.check_planted_log([commit], [{**commit, "files_changed": changed}])


def test_gerrit_oracles_reject_wrong_answers(gerrit_json: ModuleType) -> None:
    gerrit_json.check_parse(')]}\'\n{"a": 1}', {"a": 1})
    with pytest.raises(AssertionError):
        gerrit_json.check_parse(')]}\'\n{"a": 1}', {"a": True})
    with pytest.raises(AssertionError):
        gerrit_json.check_parse('{"a": 1}', {})
    with pytest.raises(AssertionError):
        gerrit_json.check_parse("[1]", [1])
    with pytest.raises(AssertionError):
        gerrit_json.check_parse("[1]", {"0": 1})
    gerrit_json.check_validate("{}", True)
    with pytest.raises(AssertionError):
        gerrit_json.check_validate("[]", True)
    with pytest.raises(AssertionError):
        gerrit_json.check_validate("{}", 1)
    gerrit_json.check_planted({"a": [1]}, {"a": [1]}, True)
    with pytest.raises(AssertionError):
        gerrit_json.check_planted({"a": [1]}, {"a": [1.0]}, True)
    with pytest.raises(AssertionError):
        gerrit_json.check_planted([1], {}, True)


def test_org_oracles_reject_wrong_answers(github_org: ModuleType) -> None:
    github_org.check_name("my-org", True)
    with pytest.raises(AssertionError):
        github_org.check_name("caf\u00e9", True)
    with pytest.raises(AssertionError):
        github_org.check_name("-org", True)
    with pytest.raises(AssertionError):
        github_org.check_name("org", 1)
    path = Path("repos", "gerrit.example.org")
    github_org.check_path(path, "example")
    with pytest.raises(AssertionError):
        github_org.check_path(path, "")
    github_org.check_planted("\uff41", "")
    with pytest.raises(AssertionError):
        github_org.check_planted("\uff41", "\uff41")


def test_fuzz_argv_appends_seed_dir(git_log: ModuleType, tmp_path: Path) -> None:
    argv = git_log.fuzz_argv(["harness", "-runs=0", str(tmp_path)], [b"x", b"y"])
    assert argv[:3] == ["harness", "-runs=0", str(tmp_path)]
    seed_dir = Path(argv[3])
    assert sorted(p.read_bytes() for p in seed_dir.iterdir()) == [b"x", b"y"]
    crash = tmp_path / "crash-1"
    crash.write_bytes(b"z")
    replay = ["harness", str(crash)]
    assert git_log.fuzz_argv(replay, [b"x"]) == replay


def test_only_harnesses_import_the_engine() -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not available")
    # pytest.skip never returns; say so for type checkers that run without pytest
    assert git is not None
    root = _FUZZ_DIR.parent.parent
    listed = subprocess.run(  # noqa: S603
        [git, "ls-files", "-z", "*.py"], cwd=root, capture_output=True, check=False
    )
    if listed.returncode != 0:
        pytest.skip("not a git work tree")
    needle = "import " + "atheris"
    importers = {
        Path(name).as_posix()
        for name in listed.stdout.decode().split("\0")
        if name and needle in (root / name).read_text(encoding="utf-8")
    }
    assert importers <= {f"tests/fuzz/{name}.py" for name in _HARNESSES}
