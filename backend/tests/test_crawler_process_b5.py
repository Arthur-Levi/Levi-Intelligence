"""B.5 bounded IPC and concurrent lifecycle probes using synthetic children."""

import asyncio
import json
import time
from pathlib import Path
from uuid import uuid4

import pytest

from app.crawler_jobs.process_executor import (
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    AttemptTimedOut,
    InvalidResponseError,
    ProcessCrawler,
)

FIXTURE = Path(__file__).with_name("crawler_process_fixture.py")


def child(seconds: float = 2) -> ProcessCrawler:
    return ProcessCrawler(
        attempt_id=uuid4(), deadline=time.monotonic() + seconds,
        termination_seconds=0.2, executor_path=FIXTURE,
    )


def wire_request(process: ProcessCrawler, url: str) -> bytes:
    return (json.dumps({
        "version": 1, "attempt_id": str(process.attempt_id), "url": url,
    }, separators=(",", ":")) + "\n").encode()


@pytest.mark.asyncio
async def test_request_limit_and_unicode_expansion_fail_closed() -> None:
    process = child()
    prefix = "https://example.test/"
    # An admitted 500-character URL can expand beyond the fixed wire cap.
    expanded = prefix + "é" * (500 - len(prefix))
    assert len(expanded) == 500 and len(wire_request(process, expanded)) > MAX_INPUT_BYTES
    with pytest.raises(ValueError, match="input limit"):
        await process(expanded)
    assert process.child_pid is None

    # Find the largest Unicode path that fits, then verify the next character is rejected.
    count = 0
    while len(wire_request(process, prefix + "é" * (count + 1))) <= MAX_INPUT_BYTES:
        count += 1
    assert len(wire_request(process, prefix + "é" * count)) <= MAX_INPUT_BYTES
    assert len(wire_request(process, prefix + "é" * (count + 1))) > MAX_INPUT_BYTES


@pytest.mark.asyncio
async def test_exact_response_limit_and_one_byte_over() -> None:
    assert MAX_OUTPUT_BYTES == 8192
    result = await asyncio.wait_for(child()("https://example.test/wire-limit"), 3)
    assert len(result["emails"][0]) > 7900
    with pytest.raises(InvalidResponseError, match="output limit"):
        await asyncio.wait_for(child()("https://example.test/wire-over-limit"), 3)


@pytest.mark.asyncio
async def test_mixed_children_have_independent_deadlines_and_cleanup() -> None:
    processes = {mode: child(0.45 if mode in {"block", "cpu"} else 3)
                 for mode in ("normal", "block", "cpu", "crash", "malformed", "late")}
    tasks = {mode: asyncio.create_task(process(f"https://example.test/{mode}"))
             for mode, process in processes.items()}
    results = await asyncio.wait_for(
        asyncio.gather(*tasks.values(), return_exceptions=True), 5,
    )
    observed = dict(zip(tasks, results, strict=True))
    assert observed["normal"]["status"] == "verified"
    assert isinstance(observed["block"], AttemptTimedOut)
    assert isinstance(observed["cpu"], AttemptTimedOut)
    assert isinstance(observed["crash"], RuntimeError)
    assert isinstance(observed["malformed"], InvalidResponseError)
    assert observed["late"]["status"] == "verified"
    assert all(process.child_pid is not None for process in processes.values())
    assert all(not Path(f"/proc/{process.child_pid}").exists()
               for process in processes.values())
