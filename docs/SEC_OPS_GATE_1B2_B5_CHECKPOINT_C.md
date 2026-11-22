# B.5 checkpoint C: bounded IPC and child lifecycle

The process boundary retains its 1,024-byte request and 8,192-byte response limits. The B.5 synthetic process tests, existing process regressions and execution-boundary tests passed together: **43 passed** (the Unicode response addition passed separately after the original 42-test run). Ruff passed for both changed test files; Mypy passed for `process_executor.py` and `executor.py`.

The process tests exercised a 500-character ASCII URL and a ten-email/ten-phone response. A new fixture emits a schema-valid response of exactly 8,192 bytes; the parent accepted it. The same fixture emits a response one byte larger; the parent rejected it. A Unicode response whose escaped JSON stays below the cap succeeds; a larger Unicode response is rejected. A 500-character Unicode URL expands beyond the 1,024-byte JSON request limit and is rejected before spawning a child. The largest tested Unicode prefix fitting the cap and the next character crossing it establish the boundary. This is a **fail-closed compatibility limitation** for some valid admitted URLs, not a truncation or identity escape. A later compatibility change would need an explicit IPC contract revision; this checkpoint keeps the accepted caps.

Existing tests cover duplicate keys, malformed or partial JSON, non-finite values, wrong protocol version, unknown error code, extra fields, invalid result schema, attempt-ID mismatch, child nonzero exit, child environment and descriptor isolation, immediate cancellation after spawn, and descendant process-group cleanup. The new mixed-concurrency test ran normal, blocking, CPU-bound, crashing, malformed and delayed children together. Normal and delayed results completed; the two noncooperative children timed out on independent deadlines; crash and malformed responses failed closed. All six direct child PIDs were reaped. The existing cancellation-after-spawn and stale-write PostgreSQL tests remain part of the acceptance suite.

The test fixture is synthetic and makes no HTTP request. Real HTTP crawler regression evidence is tracked separately at final acceptance. No production process code changed.

## Compatibility correction after the original checkpoint

The original evidence above is retained as the pre-correction observation. Compact
UTF-8 JSON (with `ensure_ascii=False`) reduces but does not eliminate expansion:
the 500-character ASCII URL is 575 wire bytes; 450 characters with `é` are 954;
500 characters with `é` are 1,054; 500 with emoji are 2,012; and a 499-character
URL with quote/backslash escaping is 1,052. Each count includes v1, a full UUID,
and the newline. The parent and admission now share the exact encoder. The API
rechecks tenant and idempotency first, then rejects a newly submitted URL that
cannot fit with HTTP 422. Existing duplicate and conflict semantics remain 202
and 409 respectively; tenant mismatch remains 404. No URL is truncated or
rewritten. The parent still checks size before spawning the child. The response
model now rejects values whose compact UTF-8 v1 result envelope exceeds 8,192
bytes; the child uses the same serialization. Both caps and version remain fixed.
The focused process, boundary and API checks passed: 44 process/boundary tests
and one isolated PostgreSQL API admission test. Ruff and affected-module Mypy
passed. Previously admitted oversized jobs remain fail-closed at execution; no
data migration or automatic job alteration is claimed.
