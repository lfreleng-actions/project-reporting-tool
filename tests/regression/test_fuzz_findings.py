# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""
Regression tests for defects found by fuzzing the parsers of git log
output, Gerrit JSON responses and GitHub organisation names.

Each failing input is also a seed of the harness that found it.
"""

import datetime
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from lf_releng_project_reporting.api.gerrit_client import client as gerrit_client_module
from lf_releng_project_reporting.api.gerrit_client.client import GerritAPIClient
from lf_releng_project_reporting.collectors.git.commits import _CommitMetricsMixin
from lf_releng_project_reporting.util.github_org import (
    _derive_org_from_path,
    _is_valid_github_org_name,
)


pytestmark = pytest.mark.regression


def _collector() -> _CommitMetricsMixin:
    collector = _CommitMetricsMixin()
    collector.config = {}
    collector.logger = logging.getLogger("test_fuzz_findings")
    return collector


class TestGitLogUnparseableDate:
    """A header whose date cannot be parsed is skipped, not merged."""

    @pytest.mark.xfail(strict=True, reason="header with a bad date duplicates the commit before it")
    def test_bad_date_header_does_not_duplicate_previous_commit(self):
        output = "\n".join(
            [
                f"{'a' * 40}|2013-03-25 16:50:06 +0100|Ann|ann@example.org|First",
                "1\t2\tone.txt",
                "",
                f"{'b' * 40}|12345-01-01 00:00:00 +0000|Bob|bob@example.org|Bad date",
                "3\t4\ttwo.txt",
                "",
                f"{'c' * 40}|2013-03-26 16:50:06 -0130|Cy|cy@example.org|Third",
                "5\t6\tthree.txt",
            ]
        )

        commits = _collector()._parse_git_log_output(output, "repo")

        assert [c["hash"] for c in commits] == ["a" * 40, "c" * 40]
        assert commits[0]["files_changed"] == [{"filename": "one.txt", "added": 1, "removed": 2}]
        assert commits[1]["files_changed"] == [{"filename": "three.txt", "added": 5, "removed": 6}]
        assert commits[1]["date"] == datetime.datetime(
            2013, 3, 26, 16, 50, 6, tzinfo=datetime.timezone(datetime.timedelta(minutes=-90))
        )

    def test_bad_date_first_header_drops_its_numstat_lines(self):
        output = "\n".join(
            [
                f"{'b' * 40}|not a date|Bob|bob@example.org|Bad date",
                "3\t4\ttwo.txt",
                "",
                f"{'c' * 40}|2013-03-26 16:50:06 +0000|Cy|cy@example.org|Third",
            ]
        )

        commits = _collector()._parse_git_log_output(output, "repo")

        assert [(c["hash"], c["files_changed"]) for c in commits] == [("c" * 40, [])]


class TestGerritJsonResponseNeverRaises:
    """_parse_json_response returns a dict for any text, as documented."""

    @pytest.fixture
    def client(self) -> Iterator[GerritAPIClient]:
        gerrit = GerritAPIClient("gerrit.example.org", base_url="https://gerrit.example.org/r")
        yield gerrit
        gerrit.close()

    @pytest.mark.xfail(strict=True, reason="int digit limit raises ValueError out of the parser")
    def test_integer_over_digit_limit_returns_empty_dict(self, client):
        assert client._parse_json_response(")]}'\n" + "1" * 5000) == {}

    @pytest.mark.xfail(strict=True, reason="int digit limit raises ValueError out of the parser")
    def test_object_holding_integer_over_digit_limit_returns_empty_dict(self, client):
        assert client._parse_json_response('{"a": ' + "9" * 5000 + "}") == {}

    @pytest.mark.xfail(strict=True, reason="RecursionError escapes the parser")
    def test_recursion_error_returns_empty_dict(self, client, monkeypatch):
        # Python 3.13 raises RecursionError for "[" * 100_000; later
        # releases parse deeper, so force the error to test the handler.
        def deep(_text: str) -> object:
            raise RecursionError("maximum recursion depth exceeded")

        monkeypatch.setattr(gerrit_client_module.json, "loads", deep)
        assert client._parse_json_response("[" * 100_000) == {}

    def test_integer_at_digit_limit_still_parses(self, client):
        assert client._parse_json_response('{"a": ' + "9" * 4300 + "}") == {"a": int("9" * 4300)}


class TestGithubOrgNameAsciiOnly:
    """GitHub organisation names are ASCII letters, digits and hyphens."""

    @pytest.mark.xfail(strict=True, reason="str.isalnum accepts non-ASCII letters and digits")
    @pytest.mark.parametrize("name", ["\u00e9", "my-\u00f6rg", "\u00b2", "\uff41", "\u0663"])
    def test_non_ascii_alphanumerics_are_rejected(self, name):
        assert _is_valid_github_org_name(name) is False

    @pytest.mark.xfail(strict=True, reason="str.isalnum accepts non-ASCII letters and digits")
    def test_non_ascii_org_is_not_derived_from_path(self):
        assert _derive_org_from_path(Path("gerrit.\u00f6rg.org")) == ""

    @pytest.mark.parametrize("name", ["a", "Z9", "my-org", "a--b", "0"])
    def test_ascii_names_still_accepted(self, name):
        assert _is_valid_github_org_name(name) is True
