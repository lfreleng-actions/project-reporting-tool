# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""
Fuzz harness for Gerrit API responses (harness contract version 1).

Targets, in lf_releng_project_reporting.api.gerrit_client:

- client.GerritAPIClient._parse_json_response(response_text): "Gerrit
  prepends ")]}'" to JSON responses as a security measure to prevent
  XSSI attacks. This method strips it before parsing." It returns
  "Parsed JSON as dictionary".
- discovery.GerritAPIDiscovery._validate_projects_response(response_text):
  "Returns: True if response is valid Gerrit projects data".

Contract checked:

1. _parse_json_response always returns a dict and never raises. When
   the text, less the prefix and any whitespace after it, is a JSON
   object, the dict holds exactly that object; otherwise it is empty.
2. _validate_projects_response always returns a bool: True exactly when
   the text, less the prefix, is a JSON object.
3. A JSON value planted and rendered with or without the prefix comes
   back whole and in order (keys, escapes, lone surrogates, integers up
   to Python's 4300-digit limit), and only an object validates. Planted
   text never puts a lone high surrogate just before a lone low one:
   JSON defines that escaped pair as one character.

The two strip the prefix differently: the client calls str.lstrip(),
which also removes whitespace JSON does not allow (form feed, U+00A0
and others), while discovery does not. The oracle models each as
written. Nesting at or past Python's default recursion limit (1000) may
raise RecursionError inside the json module, so for such inputs an
empty dict, or False, is also accepted.

The reference decoder is json.loads, the decoder production uses; the
code under test is the prefix handling, error handling and type filter
around it.

Run from the repository root:

    python tests/fuzz/fuzz_gerrit_json.py -max_total_time=60
    python tests/fuzz/fuzz_gerrit_json.py path/to/input
"""

import json
import sys
from pathlib import Path
from typing import Any, NoReturn


_HERE = Path(__file__).resolve().parent
for _path in (_HERE, _HERE.parents[1] / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from _fuzz_support import ByteReader, fuzz_argv, strict_logger  # noqa: E402

from lf_releng_project_reporting.api.gerrit_client.client import GerritAPIClient  # noqa: E402
from lf_releng_project_reporting.api.gerrit_client.discovery import (  # noqa: E402
    GerritAPIDiscovery,
)


_PREFIX = ")]}'"
_DEEP = 1000
_KEY_ALPHABET = 'aZ09 "\\/\x00\x1f\x7f\u00e9\u2028\ud800\udc80\U0001f600'
_PREFIXES = ("", _PREFIX, _PREFIX + "\n", _PREFIX + "\r\n", _PREFIX + " \t\n")
_targets: dict[str, Any] = {}


class _Invalid:
    """The text is not JSON the decoder accepts."""


class _TooDeep:
    """The decoder ran out of recursion depth."""


class _Key:
    def __init__(self, key: str) -> None:
        self.key = key


def _fail(message: str) -> NoReturn:
    raise AssertionError(message)


def _client() -> GerritAPIClient:
    if "client" not in _targets:
        client = GerritAPIClient("gerrit.example.org", base_url="https://gerrit.example.org/r")
        client.logger = strict_logger("fuzz.gerrit_json")
        _targets["client"] = client
    return _targets["client"]


def _discovery() -> GerritAPIDiscovery:
    if "discovery" not in _targets:
        _targets["discovery"] = GerritAPIDiscovery(timeout=1.0)
    return _targets["discovery"]


def close_targets() -> None:
    """Close the HTTP clients the targets hold; none ever connects."""
    for target in _targets.values():
        target.close()
    _targets.clear()


def canonical(value: object) -> tuple[list[tuple[Any, ...]], int]:
    """
    Flatten a decoded JSON value into typed tokens, and its depth.

    Iterative, so it handles any depth the decoder does. Types are part
    of each token, so True never equals 1 and 1.0 never equals 1; floats
    compare by repr, so NaN equals NaN.
    """
    tokens: list[tuple[Any, ...]] = []
    depth = 0
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        item, level = stack.pop()
        depth = max(depth, level)
        kind = type(item)
        if kind is _Key:
            assert isinstance(item, _Key)
            tokens.append(("key", item.key))
        elif kind is dict:
            assert isinstance(item, dict)
            tokens.append(("dict", len(item)))
            for key, child in reversed(list(item.items())):
                stack.append((child, level + 1))
                stack.append((_Key(key), level))
        elif kind is list:
            assert isinstance(item, list)
            tokens.append(("list", len(item)))
            stack.extend((child, level + 1) for child in reversed(item))
        elif kind is float:
            tokens.append(("float", repr(item)))
        elif kind in (str, int, bool) or item is None:
            tokens.append((kind.__name__, item))
        else:
            tokens.append(("unexpected", repr(item)))
    return tokens, depth


def _decode(text: str) -> object:
    try:
        return json.loads(text)
    except RecursionError:
        return _TooDeep()
    except ValueError:
        return _Invalid()


def check_parse(text: str, result: object) -> None:
    """Oracle for _parse_json_response on arbitrary text."""
    if type(result) is not dict:
        _fail(f"_parse_json_response returned {type(result).__name__}, not dict")
    body = text[len(_PREFIX) :].lstrip() if text.startswith(_PREFIX) else text
    reference = _decode(body)
    if isinstance(reference, _TooDeep):
        return
    got, _ = canonical(result)
    if type(reference) is dict:
        want, depth = canonical(reference)
        if got != want and not (depth >= _DEEP and result == {}):
            _fail(f"_parse_json_response({text[:80]!r}) lost or changed the object")
    elif result != {}:
        _fail(f"_parse_json_response({text[:80]!r}) returned {result!r} for a non-object")


def check_validate(text: str, verdict: object) -> None:
    """Oracle for _validate_projects_response on arbitrary text."""
    if type(verdict) is not bool:
        _fail(f"_validate_projects_response returned {verdict!r}, not a bool")
    body = text[len(_PREFIX) :] if text.startswith(_PREFIX) else text
    reference = _decode(body)
    if isinstance(reference, _TooDeep):
        return
    expected = type(reference) is dict
    deep = not isinstance(reference, _Invalid) and canonical(reference)[1] >= _DEEP
    if verdict != expected and not (deep and verdict is False):
        _fail(f"_validate_projects_response({text[:80]!r}) returned {verdict}")


def check_planted(planted: object, result: object, verdict: object) -> None:
    """Oracle for a planted value: whole, in order, and typed."""
    is_object = type(planted) is dict
    if type(result) is not dict:
        _fail(f"_parse_json_response returned {type(result).__name__}, not dict")
    want = canonical(planted)[0] if is_object else canonical({})[0]
    if canonical(result)[0] != want:
        _fail(f"planted {planted!r} parsed to {result!r}")
    if type(verdict) is not bool or verdict is not is_object:
        _fail(f"planted {planted!r} validated as {verdict!r}")


def _planted_text(reader: ByteReader, max_len: int) -> str:
    # JSON reads an escaped high surrogate followed by an escaped low one
    # as a single pair, so keep planted lone surrogates apart.
    text: str = reader.text(max_len, _KEY_ALPHABET)
    return text.replace("\ud800\udc80", "\ud800a\udc80")


def _planted_value(reader: ByteReader, depth: int) -> object:
    kind = reader.int_in(0, 8 if depth < 4 else 6)
    if kind == 0:
        return None
    if kind == 1:
        return reader.int_in(0, 1) == 1
    if kind == 2:
        return reader.int_in(-(2**63), 2**63)
    if kind == 3:
        # Up to Python's default int_max_str_digits, which json.dumps also needs
        return int("9" * reader.int_in(1, 4300)) * (1 if reader.int_in(0, 1) else -1)
    if kind == 4:
        return reader.int_in(-(10**9), 10**9) / reader.int_in(1, 1000)
    if kind in (5, 6):
        return _planted_text(reader, 12)
    if kind == 7:
        return [_planted_value(reader, depth + 1) for _ in range(reader.int_in(0, 4))]
    return _planted_object(reader, depth + 1)


def _planted_object(reader: ByteReader, depth: int) -> dict[str, object]:
    return {
        _planted_text(reader, 8): _planted_value(reader, depth) for _ in range(reader.int_in(0, 4))
    }


def planted_response(reader: ByteReader) -> tuple[object, str]:
    """Build a JSON value, mostly an object, and render it as Gerrit might."""
    value = _planted_object(reader, 0) if reader.int_in(0, 3) else _planted_value(reader, 0)
    prefix = reader.choice(_PREFIXES)
    indent = (None, 0, 2)[reader.int_in(0, 2)]
    ascii_only = reader.int_in(0, 1) == 1
    return value, prefix + json.dumps(value, ensure_ascii=ascii_only, indent=indent)


def check(data: bytes) -> None:
    """Run one input; raise AssertionError if the contract is broken."""
    if data[:1] == b"\x01":
        planted, text = planted_response(ByteReader(data[1:]))
        check_planted(
            planted,
            _client()._parse_json_response(text),
            _discovery()._validate_projects_response(text),
        )
        return
    # httpx decodes response bodies with errors="replace"
    text = data.decode("utf-8", errors="replace")
    check_parse(text, _client()._parse_json_response(text))
    check_validate(text, _discovery()._validate_projects_response(text))


SEEDS: list[bytes] = [
    b')]}\'\n{"All-Projects": {"id": "All-Projects", "state": "ACTIVE"}}',
    b'{"a": [1, 2.5, true, null, "\\ud800\\u00e9"], "a2": {"b": -0.0}}',
    b")]}'[1, 2, 3]",
    b')]}\'"just a string"',
    b")]}'",
    b")]}'\x0c{}",
    b')]}\'\xc2\xa0{"nbsp": 1}',
    b'{"dup": 1, "dup": 2}',
    b"[NaN, Infinity, -Infinity]",
    b"\xff\xfe{}",
    # An integer over the 4300-digit limit raised ValueError out of the parser.
    b")]}'\n" + b"1" * 5000,
    b'{"a": ' + b"9" * 4300 + b"}",
    # Nesting this deep raised RecursionError out of the parser on Python 3.13.
    b"[" * 100_000,
    b'{"a":' * 2000 + b"1" + b"}" * 2000,
    b"\x01" + bytes(range(256)) * 4,
    b"\x01" + b"\x08\xff" * 512,
    # Planted a lone high surrogate just before a lone low one (oracle fix).
    b"\x01\x01\x83#\x1d]\x1e]\xdd\x01\x00,\x00\x00\x00\x01",
]


def main() -> None:
    """Fuzz check() with Atheris, starting from SEEDS."""
    import atexit

    import atheris

    atexit.register(close_targets)
    atheris.instrument_all()  # pyright: ignore[reportAttributeAccessIssue]
    atheris.Setup(fuzz_argv(sys.argv, SEEDS), check)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
