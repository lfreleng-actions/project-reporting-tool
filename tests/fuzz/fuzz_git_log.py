# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""
Fuzz harness for git log parsing (harness contract version 1).

Targets, in lf_releng_project_reporting.collectors.git:

- commands.parse_git_iso_date(date_str). Its docstring reads:
  'Git ISO format: "2013-03-25 16:50:06 +0100"' and
  'Raises: ValueError: If the date string cannot be parsed'.
- commits._CommitMetricsMixin._parse_git_log_output(git_output, repo_name),
  documented as 'Expected format from git log --numstat --date=iso
  --pretty=format:%H|%ad|%an|%ae|%s'.

Contract checked:

1. parse_git_iso_date raises nothing but ValueError and returns a
   datetime. For text in git's --date=iso layout
   (YYYY-MM-DD HH:MM:SS +HHMM, ASCII digits) it returns exactly those
   fields and that offset, or raises ValueError when they name no valid
   date, time or offset under 24 hours. An offset minute field over 59
   may raise or be carried into the hours, as Python 3.13 does. Every
   aware datetime with a whole-minute offset, so rendered, round-trips.
2. _parse_git_log_output never raises; every commit it returns is a
   distinct dict whose date is timezone-aware.
3. For commits rendered in the documented format it returns, in order,
   exactly the planted hash, date, author name, email, subject and the
   non-binary numstat entries; a header whose date git prints outside
   that range (a five-digit year) is skipped with its numstat lines.

Outside the contract, since the format cannot carry them: "|" or a
newline in an author name or email (shifts the fields), four or more
"|" in a file name (the line reads as a header), a tab or newline in a
file name (git quotes those), and leading or trailing whitespace on a
subject or file name (each line is stripped). Numstat counts are taken
as git prints them; the parser does not reject a negative count.

Run from the repository root:

    python tests/fuzz/fuzz_git_log.py -max_total_time=60
    python tests/fuzz/fuzz_git_log.py path/to/input
"""

import calendar
import datetime
import re
import sys
from pathlib import Path
from typing import Any, NoReturn


_HERE = Path(__file__).resolve().parent
for _path in (_HERE, _HERE.parents[1] / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from _fuzz_support import ByteReader, fuzz_argv, strict_logger  # noqa: E402

from lf_releng_project_reporting.collectors.git.commands import parse_git_iso_date  # noqa: E402
from lf_releng_project_reporting.collectors.git.commits import _CommitMetricsMixin  # noqa: E402


_GIT_ISO = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) ([+-])([0-9]{2})([0-9]{2})"
)
_MAX_OFFSET_MINUTES = 23 * 60 + 59
_COMMIT_KEYS = {"hash", "date", "author_name", "author_email", "subject", "files_changed"}
_FILE_KEYS = {"filename", "added", "removed"}

# Characters an author field may hold: no "|" and no newline.
_FIELD_ALPHABET = "aZ09 .-_@+<>'\"\\\t\r\x0b\x1c\x85\u00e9\u2028\u4e2d\U0001f600"
_SUBJECT_ALPHABET = _FIELD_ALPHABET + "|"
_FILE_ALPHABET = _FIELD_ALPHABET.replace("\t", "") + "|/"

_UNCONSTRAINED = object()
_collector: list[_CommitMetricsMixin] = []


def _fail(message: str) -> NoReturn:
    raise AssertionError(message)


def _parser() -> _CommitMetricsMixin:
    if not _collector:
        collector = _CommitMetricsMixin()
        collector.config = {}
        collector.logger = strict_logger("fuzz.git_log")
        _collector.append(collector)
    return _collector[0]


def _run_date(text: str) -> datetime.datetime | ValueError:
    try:
        moment: datetime.datetime = parse_git_iso_date(text)
    except ValueError as error:
        return error
    return moment


def _run_log(text: str) -> list[dict[str, Any]]:
    commits: list[dict[str, Any]] = _parser()._parse_git_log_output(text, "fuzz")
    return commits


def format_git_iso(moment: datetime.datetime) -> str:
    """Render an aware datetime as git --date=iso does."""
    offset = moment.utcoffset()
    assert offset is not None
    minutes = int(offset.total_seconds()) // 60
    sign = "-" if minutes < 0 else "+"
    hours, mins = divmod(abs(minutes), 60)
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d} "
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d} {sign}{hours:02d}{mins:02d}"
    )


def expected_git_iso_date(text: str) -> Any:
    """
    Derive parse_git_iso_date's answer from the raw text alone.

    Returns the datetime the text names, None when it is in git's layout
    but names no valid moment, or _UNCONSTRAINED outside that layout.
    An offset minute field over 59 returns a pair: Python 3.13 reads
    "+00:60" as one hour while later releases refuse it, so either the
    normalised datetime or ValueError is correct.
    """
    match = _GIT_ISO.fullmatch(text)
    if match is None:
        return _UNCONSTRAINED
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    off_hours, off_minutes = int(match.group(8)), int(match.group(9))
    offset_minutes = off_hours * 60 + off_minutes
    if off_hours > 23 or offset_minutes > _MAX_OFFSET_MINUTES:
        return None
    sign = -1 if match.group(7) == "-" else 1
    zone = datetime.timezone(sign * datetime.timedelta(minutes=offset_minutes))
    try:
        moment = datetime.datetime(year, month, day, hour, minute, second, tzinfo=zone)
    except ValueError:
        return None
    return (moment,) if off_minutes > 59 else moment


def _same_moment(expected: datetime.datetime, actual: object) -> bool:
    if type(actual) is not datetime.datetime or actual.utcoffset() is None:
        return False
    fields = ("year", "month", "day", "hour", "minute", "second", "microsecond")
    return all(getattr(actual, f) == getattr(expected, f) for f in fields) and (
        actual.utcoffset() == expected.utcoffset()
    )


def check_date_result(text: str, outcome: object) -> None:
    """Oracle for parse_git_iso_date on arbitrary text."""
    expected = expected_git_iso_date(text)
    if expected is _UNCONSTRAINED:
        if not isinstance(outcome, datetime.datetime | ValueError):
            _fail(f"parse_git_iso_date({text!r}) gave {outcome!r}")
    elif expected is None:
        if not isinstance(outcome, ValueError):
            _fail(f"parse_git_iso_date({text!r}) accepted an invalid moment: {outcome!r}")
    elif isinstance(expected, tuple):
        if not isinstance(outcome, ValueError) and not _same_moment(expected[0], outcome):
            _fail(f"parse_git_iso_date({text!r}) gave {outcome!r}, expected {expected[0]!r}")
    elif not _same_moment(expected, outcome):
        _fail(f"parse_git_iso_date({text!r}) gave {outcome!r}, expected {expected!r}")


def check_planted_date(planted: datetime.datetime, outcome: object) -> None:
    """Oracle for the round trip of a planted aware datetime."""
    if not _same_moment(planted, outcome):
        _fail(f"{format_git_iso(planted)!r} parsed to {outcome!r}, expected {planted!r}")


def check_log_shape(commits: object) -> None:
    """Oracle for _parse_git_log_output on arbitrary text."""
    if type(commits) is not list:
        _fail(f"expected a list, got {type(commits).__name__}")
    seen: set[int] = set()
    for commit in commits:
        if type(commit) is not dict or set(commit) != _COMMIT_KEYS:
            _fail(f"malformed commit {commit!r}")
        if id(commit) in seen:
            _fail(f"commit {commit['hash']!r} appears twice")
        seen.add(id(commit))
        date = commit["date"]
        if type(date) is not datetime.datetime or date.utcoffset() is None:
            _fail(f"commit {commit['hash']!r} has a naive or missing date {date!r}")
        for key in ("hash", "author_name", "author_email", "subject"):
            if type(commit[key]) is not str:
                _fail(f"commit field {key} is {commit[key]!r}")
        if type(commit["files_changed"]) is not list:
            _fail(f"files_changed is {commit['files_changed']!r}")
        for entry in commit["files_changed"]:
            if (
                type(entry) is not dict
                or set(entry) != _FILE_KEYS
                or type(entry["filename"]) is not str
                or type(entry["added"]) is not int
                or type(entry["removed"]) is not int
            ):
                _fail(f"malformed numstat entry {entry!r}")


def check_planted_log(expected: list[dict[str, Any]], commits: list[dict[str, Any]]) -> None:
    """Oracle for planted commits: whole values, in order."""
    if len(commits) != len(expected):
        _fail(f"expected {len(expected)} commits, got {len(commits)}: {commits!r}")
    for want, got in zip(expected, commits, strict=True):
        if not _same_moment(want["date"], got["date"]):
            _fail(f"date {got['date']!r} != planted {want['date']!r}")
        for key in ("hash", "author_name", "author_email", "subject"):
            if type(got[key]) is not str or got[key] != want[key]:
                _fail(f"{key} {got[key]!r} != planted {want[key]!r}")
        got_files = [
            (type(f["added"]), type(f["removed"]), f["filename"], f["added"], f["removed"])
            for f in got["files_changed"]
        ]
        want_files = [
            (int, int, f["filename"], f["added"], f["removed"]) for f in want["files_changed"]
        ]
        if got_files != want_files:
            _fail(f"numstat {got['files_changed']!r} != planted {want['files_changed']!r}")


def planted_date(reader: ByteReader) -> datetime.datetime:
    """Build an aware datetime with a whole-minute offset."""
    year = reader.int_in(1, 9999)
    month = reader.int_in(1, 12)
    day = reader.int_in(1, calendar.monthrange(year, month)[1])
    offset = reader.int_in(-_MAX_OFFSET_MINUTES, _MAX_OFFSET_MINUTES)
    return datetime.datetime(
        year,
        month,
        day,
        reader.int_in(0, 23),
        reader.int_in(0, 59),
        reader.int_in(0, 59),
        tzinfo=datetime.timezone(datetime.timedelta(minutes=offset)),
    )


def planted_log(reader: ByteReader) -> tuple[str, list[dict[str, Any]]]:
    """Render commits in the documented format; return text and answer."""
    lines: list[str] = []
    expected: list[dict[str, Any]] = []
    for _ in range(reader.int_in(0, 4)):
        commit_hash = "".join(reader.choice("0123456789abcdef") for _ in range(40))
        unparsable = reader.int_in(0, 7) == 0
        moment = planted_date(reader)
        date_text = (
            f"{reader.int_in(10000, 99999)}-01-01 00:00:00 +0000"
            if unparsable
            else format_git_iso(moment)
        )
        name = reader.text(12, _FIELD_ALPHABET)
        email = reader.text(12, _FIELD_ALPHABET)
        subject = reader.text(16, _SUBJECT_ALPHABET).rstrip()
        lines.append(f"{commit_hash}|{date_text}|{name}|{email}|{subject}")
        files: list[dict[str, Any]] = []
        for _ in range(reader.int_in(0, 3)):
            filename = reader.text(12, _FILE_ALPHABET).strip() or "f"
            if filename.count("|") >= 4:
                filename = filename.replace("|", "_")
            if reader.int_in(0, 5) == 0:
                lines.append(f"-\t-\t{filename}")
                continue
            added = reader.int_in(0, 10**6)
            removed = reader.int_in(0, 10**6)
            lines.append(f"{added}\t{removed}\t{filename}")
            files.append({"filename": filename, "added": added, "removed": removed})
        lines.append("")
        if not unparsable:
            expected.append(
                {
                    "hash": commit_hash,
                    "date": moment,
                    "author_name": name,
                    "author_email": email,
                    "subject": subject,
                    "files_changed": files,
                }
            )
    return "\n".join(lines), expected


def check(data: bytes) -> None:
    """Run one input; raise AssertionError if the contract is broken."""
    mode, payload = (data[0] % 3, data[1:]) if data else (0, b"")
    if mode == 0:
        # subprocess text mode hands the parser decoded text, never bytes
        text = payload.decode("utf-8", errors="replace")
        check_date_result(text, _run_date(text))
        check_log_shape(_run_log(text))
    elif mode == 1:
        moment = planted_date(ByteReader(payload))
        check_planted_date(moment, _run_date(format_git_iso(moment)))
    else:
        text, expected = planted_log(ByteReader(payload))
        commits = _run_log(text)
        check_log_shape(commits)
        check_planted_log(expected, commits)


_SAMPLE_LOG = (
    "0123456789abcdef0123456789abcdef01234567|2013-03-25 16:50:06 +0100|"
    "Ann Example|ann@example.org|Fix: Parse dates | keep pipes\n"
    "10\t2\tsrc/a.py\n"
    "-\t-\timage.png\n"
    "\n"
    "89abcdef0123456789abcdef0123456789abcdef|2013-03-24 08:00:00 -0430|"
    "B\u00f6b|bob@example.org|Docs: Update\n"
    "0\t7\tREADME.md\n"
)

SEEDS: list[bytes] = [
    b"\x00" + b"2013-03-25 16:50:06 +0100",
    b"\x00" + b"2013-03-25 16:50:06 -0130",
    b"\x00" + b"0001-01-01 00:00:00 -2359",
    b"\x00" + b"9999-12-31 23:59:59 +2359",
    b"\x00" + b"2013-02-29 16:50:06 +0000",
    b"\x00" + b"2013-03-25 16:50:06 +2400",
    b"\x00" + b"2013-03-25 16:50:06 +0060",
    b"\x00" + b"2013-03-25 16:50:06",
    b"\x00" + b"12345-01-01 00:00:00 +0000",
    b"\x00" + _SAMPLE_LOG.encode(),
    # A header with an unparsable date used to duplicate the commit before it.
    b"\x00"
    + _SAMPLE_LOG.replace("2013-03-24 08:00:00 -0430", "12345-01-01 00:00:00 +0000").encode()
    + b"\n"
    + ("f" * 40).encode()
    + b"|2013-03-26 00:00:00 +0000|C|c@x|Third\n",
    b"\x00" + b"h|d|n|e|s\n-5\t3\tf\n1\t\xff\xfe\tbad\n\t\t\n|||||\n",
    b"\x01" + bytes(range(256)),
    b"\x01" + b"\xff" * 64,
    b"\x02" + bytes(range(256)) * 8,
    b"\x02" + bytes(range(255, -1, -1)) * 8,
]


def main() -> None:
    """Fuzz check() with Atheris, starting from SEEDS."""
    import atheris

    atheris.instrument_all()  # pyright: ignore[reportAttributeAccessIssue]
    atheris.Setup(fuzz_argv(sys.argv, SEEDS), check)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
