# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""
Fuzz harness for GitHub organisation names (harness contract version 1).

Targets, in lf_releng_project_reporting.util.github_org:

- _is_valid_github_org_name(org_name). GitHub organisation names must
  "Be ASCII alphanumeric with hyphens", "Not start or end with a
  hyphen" and "Be non-empty". Its caller, determine_github_org, relies
  on it: "This prevents injection of invalid org names".
- _derive_org_from_path(repos_path), which "Expects path components
  containing hostname patterns like: gerrit.ORGNAME.tld,
  git.ORGNAME.tld" and returns the "middle part" of the first one whose
  name validates, or "".

determine_github_org reads GITHUB_ORG from the environment, so the
harness drives the two helpers instead.

Contract checked:

1. The validator returns a bool, True exactly when the name fully
   matches [A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?. Non-ASCII letters
   and digits, which str.isalnum accepts, are refused.
2. _derive_org_from_path returns the second dot-separated field of the
   first path component that contains "gerrit." or "git." (compared
   after str.lower(), as the code does), has three or more fields and
   whose second field matches that pattern; otherwise "".
3. A name planted as gerrit.NAME.tld or git.NAME.tld comes back exactly
   when it matches the pattern, and "" when it does not.

Paths are built with pathlib, so the harness runs on any platform. Text
reaches the helpers decoded with surrogateescape, as command-line
arguments do on POSIX, so lone surrogates are among the inputs.

Run from the repository root:

    python tests/fuzz/fuzz_github_org.py -max_total_time=60
    python tests/fuzz/fuzz_github_org.py path/to/input
"""

import re
import sys
from pathlib import Path
from typing import NoReturn


_HERE = Path(__file__).resolve().parent
for _path in (_HERE, _HERE.parents[1] / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from _fuzz_support import ByteReader, fuzz_argv  # noqa: E402

from lf_releng_project_reporting.util.github_org import (  # noqa: E402
    _derive_org_from_path,
    _is_valid_github_org_name,
)


_ORG_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
# No path separator, drive colon or dot, so the name stays one field.
_NAME_ALPHABET = "aZ09-_ ~!\x00\t\u00e9\u00b2\uff41\u0663\u0130\u0131\u212a\udc80"
_HOST_PREFIXES = ("gerrit", "git", "GERRIT", "Git", "mygit")


def _fail(message: str) -> NoReturn:
    raise AssertionError(message)


def _valid(name: str) -> bool:
    return _ORG_NAME.fullmatch(name) is not None


def expected_org(path: Path) -> str:
    """Derive the organisation from the path's components alone."""
    for component in path.parts:
        lowered = component.lower()
        if "gerrit." not in lowered and "git." not in lowered:
            continue
        fields = component.split(".")
        if len(fields) >= 3 and _valid(fields[1]):
            return fields[1]
    return ""


def check_name(name: str, verdict: object) -> None:
    """Oracle for _is_valid_github_org_name."""
    if type(verdict) is not bool:
        _fail(f"_is_valid_github_org_name({name!r}) returned {verdict!r}, not a bool")
    if verdict is not _valid(name):
        _fail(f"_is_valid_github_org_name({name!r}) returned {verdict}")


def check_path(path: Path, result: object) -> None:
    """Oracle for _derive_org_from_path on an arbitrary path."""
    if type(result) is not str or result != expected_org(path):
        _fail(f"_derive_org_from_path({path!r}) returned {result!r}")


def check_planted(name: str, result: object) -> None:
    """Oracle for a name planted as the middle of a Gerrit hostname."""
    expected = name if _valid(name) else ""
    if type(result) is not str or result != expected:
        _fail(f"planted {name!r} derived as {result!r}, expected {expected!r}")


def check(data: bytes) -> None:
    """Run one input; raise AssertionError if the contract is broken."""
    if data[:1] == b"\x01":
        reader = ByteReader(data[1:])
        name = reader.text(48, _NAME_ALPHABET)
        prefix = reader.choice(_HOST_PREFIXES)
        tld = reader.choice(("org", "io", "co.uk"))
        path = Path(reader.choice(("repos", "a b", "work")), f"{prefix}.{name}.{tld}")
        check_name(name, _is_valid_github_org_name(name))
        check_planted(name, _derive_org_from_path(path))
        return
    text = data.decode("utf-8", errors="surrogateescape")
    check_name(text, _is_valid_github_org_name(text))
    path = Path(text)
    check_path(path, _derive_org_from_path(path))


SEEDS: list[bytes] = [
    b"my-org",
    b"-invalid",
    b"invalid-",
    b"a",
    b"a--b",
    b"my org",
    b"./gerrit.onap.org",
    b"./git.opendaylight.org",
    b"repos/gerrit.-bad.org/git.good.io",
    b"some/other/path",
    b"GERRIT.MixedCase.ORG",
    b"review.gerrit.example.org",
    # Non-ASCII letters and digits used to pass the validator.
    "my-\u00f6rg".encode(),
    "\u00b2".encode(),
    "gerrit.\uff41.org".encode(),
    b"gerrit.\xff\xfe.org",
    b"\x01" + bytes(range(256)),
    b"\x01" + b"\x30\x00" * 64,
]


def main() -> None:
    """Fuzz check() with Atheris, starting from SEEDS."""
    import atheris

    atheris.instrument_all()  # pyright: ignore[reportAttributeAccessIssue]
    atheris.Setup(fuzz_argv(sys.argv, SEEDS), check)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
