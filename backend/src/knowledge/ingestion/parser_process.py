# -*- coding: utf-8 -*-
"""파서를 별도 프로세스에서 돌린다.

왜: PDF 파서의 네이티브 코드가 메모리를 망가뜨리면 (Windows 0xc0000374) 파이썬이 잡을 수 없고 프로세스가 통째로 꺼진다.
파서만 다른 프로세스에 두면 그때 파서만 죽고, 부른 쪽은 ParserCrashed 를 받는다. 다음 문서 때 파서를 새로 띄운다.
프로세스는 하나를 계속 쓴다 → 모델은 처음 한 번만 올린다. 문서는 한 번에 하나씩 파싱한다.
"""
from __future__ import annotations

import multiprocessing
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

# 파서 자체 제한으로도 안 끝나면 멈춘 것으로 본다. 첫 읽기 최대 1시간(pipeline.TIMEOUT_CAP) + 다시 읽기 3시간(× RETRY_FACTOR)
# + 여유 1시간. pipeline 을 여기서 불러오면 큰 모델 라이브러리가 부모 프로세스에도 올라가서 숫자로 적는다
HARD_LIMIT_SECONDS = 5 * 3600
RETRY_FACTOR = 3               # 시간이 모자라 일부만 읽었으면 제한 시간을 이만큼 늘려 한 번 더 읽는다

_parser = None


class ParserCrashed(RuntimeError):
    """파서 프로세스가 죽었거나 멈췄다."""


def _parse(data: bytes, file_name: str):
    """(파서 프로세스에서 실행) 다 읽는 것이 먼저다: 시간에 걸려 일부만 읽었으면 시간을 늘려 다시 읽는다."""
    global _parser
    from knowledge.ingestion.parsers import DocParser

    if _parser is None:
        _parser = DocParser()
    result = _parser.parse(data, file_name=file_name)
    if result.status == "partial" and (result.log.get("partial") or {}).get("timed_out"):
        limit = _parser.timeout_for(result.pages) * RETRY_FACTOR
        _parser.timeout = limit
        try:
            again = _parser.parse(data, file_name=file_name)
        finally:
            _parser.timeout = None
        if again.status == "ok" or (again.status == "partial" and len(again.missing_pages) <= len(result.missing_pages)):
            result = again
    result.doc = None  # DoclingDocument 는 크고 쓰지 않는다
    return result


class ParserProcess:
    def __init__(self, work=_parse, limit: float = HARD_LIMIT_SECONDS) -> None:
        self._work = work
        self._limit = limit
        self._pool: ProcessPoolExecutor | None = None
        self._busy = threading.Lock()
        self._children: set = set()
        self._closed = False

    def parse(self, data: bytes, file_name: str):
        """파싱이 끝날 때까지 기다린다 (스레드에서 부른다). ParseResult, 파서가 죽으면 ParserCrashed."""
        with self._busy:
            if self._closed:  # 차례를 기다리던 문서가 끝내는 중에 파서를 다시 띄우지 않게
                raise ParserCrashed("문서를 읽는 프로그램을 끝냈습니다.")
            if self._pool is None:
                self._pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
            before = set(multiprocessing.active_children())
            try:
                future = self._pool.submit(self._work, data, file_name)
                self._children |= set(multiprocessing.active_children()) - before
                return future.result(timeout=self._limit)
            except (BrokenProcessPool, TimeoutError) as error:
                self._reset()
                raise ParserCrashed("문서를 읽는 프로그램이 멈췄습니다.") from error

    def _reset(self) -> None:
        pool, self._pool = self._pool, None
        for child in self._children:
            child.terminate()
        self._children = set()
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        self._closed = True
        self._reset()
