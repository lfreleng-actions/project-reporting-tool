# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""
Helpers shared by the fuzz harnesses in this directory.

This module never loads the fuzzing engine; each harness does that
itself inside its main() function, so the harnesses import (and the
unit suite replays their seeds) wherever the engine is absent.
"""

import atexit
import logging
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path


class ByteReader:
    """Deterministically turn fuzzer bytes into structured values."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def byte(self) -> int:
        """Return the next byte, or 0 once the input is exhausted."""
        if self._pos >= len(self._data):
            return 0
        value = self._data[self._pos]
        self._pos += 1
        return value

    def int_in(self, low: int, high: int) -> int:
        """Return an integer in [low, high], inclusive."""
        span = high - low + 1
        value = 0
        reach = 1
        while reach < span:
            value = (value << 8) | self.byte()
            reach <<= 8
        return low + value % span

    def choice(self, options: Sequence[str]) -> str:
        """Return one of the options."""
        return options[self.int_in(0, len(options) - 1)]

    def text(self, max_len: int, alphabet: str) -> str:
        """Return up to max_len characters drawn from the alphabet."""
        length = self.int_in(0, max_len)
        return "".join(self.choice(alphabet) for _ in range(length))


class StrictUtf8Handler(logging.Handler):
    """
    Log handler that writes each record to a strict UTF-8 byte sink.

    emit() does not catch, so a record that cannot be encoded raises
    out of the logging call and the harness fails.
    """

    def emit(self, record: logging.LogRecord) -> None:
        self.format(record).encode("utf-8", errors="strict")


def strict_logger(name: str) -> logging.Logger:
    """Return a logger whose only output is a strict UTF-8 sink."""
    logger = logging.getLogger(name)
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    if not any(isinstance(h, StrictUtf8Handler) for h in logger.handlers):
        logger.addHandler(StrictUtf8Handler())
    return logger


def fuzz_argv(argv: list[str], seeds: list[bytes]) -> list[str]:
    """
    Return the argument list for the fuzzing engine.

    When an argument names an existing file, the engine runs each named
    input once, so the list is returned unchanged. Otherwise the seeds
    are written to a new temporary directory, appended after any corpus
    directories the caller gave.
    """
    if any(not arg.startswith("-") and Path(arg).is_file() for arg in argv[1:]):
        return list(argv)
    seed_dir = Path(tempfile.mkdtemp(prefix="fuzz-seeds-"))
    atexit.register(shutil.rmtree, seed_dir, True)
    for index, seed in enumerate(seeds):
        (seed_dir / f"seed-{index:03d}").write_bytes(seed)
    return [*argv, str(seed_dir)]
