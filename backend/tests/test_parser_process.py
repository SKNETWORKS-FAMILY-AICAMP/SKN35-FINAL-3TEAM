"""파서 프로세스가 죽어도 부른 쪽은 살아 있고, 다음 문서는 다시 읽는다."""

from __future__ import annotations

import os
import time

import pytest

from knowledge.ingestion.parser_process import ParserCrashed, ParserProcess


def _work(data: bytes, name: str) -> tuple[int, str]:
    if name == "crash":
        os._exit(3)  # 파이썬이 잡을 수 없는 종료
    if name == "hang":
        time.sleep(60)
    return os.getpid(), name


def test_crash_is_contained_and_parser_restarts():
    parser = ParserProcess(_work)
    try:
        first, _ = parser.parse(b"", "a")
        assert first != os.getpid()
        assert parser.parse(b"", "b")[0] == first  # 같은 프로세스를 계속 쓴다
        with pytest.raises(ParserCrashed):
            parser.parse(b"", "crash")
        assert parser.parse(b"", "c")[0] not in (first, os.getpid())
    finally:
        parser.close()


def test_hang_is_cut():
    parser = ParserProcess(_work, limit=8)
    try:
        parser.parse(b"", "a")
        start = time.monotonic()
        with pytest.raises(ParserCrashed):
            parser.parse(b"", "hang")
        assert time.monotonic() - start < 30
        assert parser.parse(b"", "b")[1] == "b"
    finally:
        parser.close()


def test_closed_parser_is_not_started_again():
    parser = ParserProcess(_work)
    parser.close()
    with pytest.raises(ParserCrashed):
        parser.parse(b"", "a")
