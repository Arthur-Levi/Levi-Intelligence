"""B.5 bounded IPC and concurrent lifecycle probes using synthetic children."""

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.crawler_jobs.contracts import CrawlerJobResult, CrawlerJobView
from app.crawler_jobs.process_executor import (
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    AttemptTimedOut,
    InvalidResponseError,
    ProcessCrawler,
    encode_request,
    request_fits,
)

FIXTURE = Path(__file__).with_name("crawler_process_fixture.py")


def child(seconds: float = 2) -> ProcessCrawler:
    return ProcessCrawler(
        attempt_id=uuid4(), deadline=time.monotonic() + seconds,
        termination_seconds=0.2, executor_path=FIXTURE,
    )


def wire_request(process: ProcessCrawler, url: str) -> bytes:
    return encode_request(process.attempt_id, url)


def test_result_model_fits_exact_response_envelope() -> None:
    base = {"status": "verified", "status_code": 200,
            "checked_at": datetime(2026, 1, 1, tzinfo=UTC)}
    result = CrawlerJobResult.model_validate({**base, "emails": ["é" * 1000]})
    wire = (json.dumps({"version": 1, "attempt_id": str(uuid4()), "kind": "result",
                        "result": result.model_dump(mode="json")},
                       separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    assert len(wire) <= MAX_OUTPUT_BYTES
    with pytest.raises(ValidationError, match="response limit"):
        CrawlerJobResult.model_validate({**base, "emails": ["é" * 5000]})


def test_historical_stored_result_remains_readable() -> None:
    old_result = {"status": "verified", "status_code": 200,
                  "checked_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                  "emails": ["x" * 8100], "phones": []}
    with pytest.raises(ValidationError, match="response limit"):
        CrawlerJobResult.model_validate(old_result)
    row = SimpleNamespace(
        id=uuid4(), company_id=uuid4(), status="completed", result=old_result,
        failure_code=None, created_at=datetime(2026, 1, 1, tzinfo=UTC),
        started_at=None, finished_at=None,
    )
    assert CrawlerJobView.model_validate(row).result.emails == old_result["emails"]


@pytest.mark.asyncio
async def test_request_limit_and_unicode_expansion_fail_closed() -> None:
    process = child()
    prefix = "https://example.test/"
    # An admitted 500-character URL can expand beyond the fixed wire cap.
    expanded = prefix + "é" * (450 - len(prefix))
    assert len(expanded) == 450 and request_fits(expanded)
    assert b"\\u00e9" not in wire_request(process, expanded)
    assert json.loads(wire_request(process, expanded))["url"] == expanded
    assert json.loads(wire_request(process, expanded))["attempt_id"] == str(process.attempt_id)
    assert json.loads(wire_request(process, expanded))["version"] == 1
    assert (await process(expanded))["status"] == "verified"

    process = child()
    expanded = prefix + "😀" * (500 - len(prefix))
    assert len(expanded) == 500 and len(wire_request(process, expanded)) > MAX_INPUT_BYTES
    with pytest.raises(ValueError, match="input limit"):
        await process(expanded)
    assert process.child_pid is None

    # Find the largest Unicode path that fits, then verify the next character is rejected.
    count = 0
    while len(wire_request(process, prefix + "😀" * (count + 1))) <= MAX_INPUT_BYTES:
        count += 1
    assert len(wire_request(process, prefix + "😀" * count)) <= MAX_INPUT_BYTES
    assert len(wire_request(process, prefix + "😀" * (count + 1))) > MAX_INPUT_BYTES
    assert request_fits(prefix + "😀" * count)
    assert not request_fits(prefix + "😀" * (count + 1))

    escaped = prefix + '"\\' * 239
    assert len(escaped) <= 500 and not request_fits(escaped)
    assert request_fits(prefix + "a" * (500 - len(prefix)))


@pytest.mark.asyncio
async def test_exact_response_limit_and_one_byte_over() -> None:
    assert MAX_OUTPUT_BYTES == 8192
    result = await asyncio.wait_for(child()("https://example.test/wire-limit"), 3)
    assert len(result["emails"][0]) > 7900
    with pytest.raises(InvalidResponseError, match="output limit"):
        await asyncio.wait_for(child()("https://example.test/wire-over-limit"), 3)


@pytest.mark.asyncio
async def test_unicode_response_expansion_is_bounded() -> None:
    result = await asyncio.wait_for(child()("https://example.test/unicode-result"), 3)
    assert result["emails"] == ["é" * 1000]
    with pytest.raises(InvalidResponseError, match="output limit"):
        await asyncio.wait_for(child()("https://example.test/unicode-over-limit"), 3)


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
