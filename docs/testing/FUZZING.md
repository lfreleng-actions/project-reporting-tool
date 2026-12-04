<!--
SPDX-License-Identifier: Apache-2.0
SPDX-FileCopyrightText: 2026 The Linux Foundation
-->

# Fuzzing

The harnesses in `tests/fuzz/` feed generated input to three parsers
that read data from outside the tool. Each harness follows the
Atheris harness contract: one `check(data)` function raises
`AssertionError` when an oracle finds a broken contract, and any
other exception that escapes is a defect too.

| Harness | Code under test | Contract |
| ------- | --------------- | -------- |
| `fuzz_git_log.py` | `parse_git_iso_date`, `_CommitMetricsMixin._parse_git_log_output` | Dates in git's ISO layout parse to the aware datetime they name, or raise `ValueError`; the log parser returns well-formed commits, each once, with aware dates, and planted logs come back whole and in order |
| `fuzz_gerrit_json.py` | `GerritAPIClient._parse_json_response`, `GerritAPIDiscovery._validate_projects_response` | The parser returns the decoded object when the body (after the `)]}'` prefix) is a JSON object, and `{}` otherwise; validation returns a bool that says whether the body is an object |
| `fuzz_github_org.py` | `_is_valid_github_org_name`, `_derive_org_from_path` | A valid name is ASCII letters, digits and inner hyphens; a path yields the middle field of its first `gerrit.`/`git.` host component when that field is valid, else `""` |

Each harness mixes raw input with a planted mode that builds a
known value, renders it as the parser's input and checks that the
parser returns that value.

## Seeds and regression tests

Every harness carries its seeds in `SEEDS`. The unit test
`tests/unit/test_fuzz_harnesses.py` replays every seed on each
`pytest` run and checks that each oracle rejects a wrong answer, so
the harnesses keep working without the fuzzing engine installed.
Defects the harnesses found have regression tests in
`tests/regression/test_fuzz_findings.py`; the input that found each
one is also a seed.

## Running a harness

Atheris supports CPython up to 3.13, so create a separate environment
for it:

```bash
UV_PROJECT_ENVIRONMENT=.venv-fuzz uv sync --frozen --python 3.13
uv pip install --python .venv-fuzz/bin/python atheris
```

Fuzz for a fixed time; the harness adds its seeds to the corpus:

```bash
.venv-fuzz/bin/python tests/fuzz/fuzz_git_log.py -max_total_time=60
```

Replay a crash file, or any input, once:

```bash
.venv-fuzz/bin/python tests/fuzz/fuzz_git_log.py crash-<hash>
```

When a harness reports a failure, add the input as a seed and a
regression test before fixing the code.
