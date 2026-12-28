# Failure reports for chat and upstream sync

[Issue #72](https://github.com/IanDaBest/open-webui/issues/72) separates
delivery from recovery. The queue is a backend component. Installing it
does not enable reporting or send a GitHub request.

## Producer contract

Use a dedicated SQLite file in protected, persistent workspace storage.
All workers responsible for the same reports must share this file.
Configure one trusted GitHub repository and supply a server-side
`can_report(origin, repository)` check. It must deny unknown origins,
revoked access, Local Only and any destination or diagnostic transfer
outside the current [outbound policy](outbound-data-policy.md).

After diagnosis, call `record` with the stable UUID of the turn or sync
run, a reviewed `Finding`, and explicit recovery, privacy and sensitivity
flags. Internal attempts share the same UUID. Only a trusted verifier can
classify a defect. A failed test by itself does not prove a regression.
Classify normal prompts, expected throttling and user cancellation as
`EXPECTED`. Exclude Private content, including Private history displayed
elsewhere, and sensitive security findings before recording.

- Verified defects qualify immediately even after successful recovery.
- A blocker needs three distinct unresolved turns with the same code
  in a rolling 24 hours. An observation exactly 24 hours old is excluded.
  Use the final diagnosis promptly because the clock measures recording time.
- The repository and versioned failure code identify the report. The
  initial catalog groups timeouts by connector family and disconnects by
  transport. It cannot distinguish two accounts using the same connector.
  Add a reviewed code when failures need separate investigation.

The database contains repository names, diagnosis codes, local UUIDs,
times, queue state and linked issue numbers. Protect backups and apply
workspace deletion policy to the file. Preserve deduplication records
across restarts. No free text, transcripts, credentials or logs enter
the payload. Only the fixed summary, evidence statement and marker leave
the queue.

## Delivery and status

Run `deliver` from a separate worker with a short-lived token limited to
Issues read/write on the configured repository. Keep it out of the queue
and logs. This synchronous operation belongs off the interactive request
path. The scheduler must pace attempts and respect GitHub rate limits.
After checking access to the originating record, call
`status(origin, finding)` to obtain no status, **Report pending**, or an
issue URL. The worker and chat or sync UI still need to be connected to
their respective producers.

A worker checks open and closed issues for the marker, excluding PRs.
It rechecks the grant before each request. A committed claim prevents
two workers from creating the same issue. A failed lookup, a connection
failure before dispatch or an explicit rejection can be retried on a
later pass after another lookup. A timeout after dispatch, an ambiguous
server error or a crash after claiming requires reconciliation. Even if
the next lookup returns nothing, the worker never blindly posts again.

If GitHub never exposes the marker, leave delivery pending for operator
investigation. This includes a crash between claiming and sending.
GitHub issue creation has no transactional handshake with local SQLite.
Independent databases, manual removal of markers and concurrent external
publishers are outside the single-queue guarantee.

## Verification

Run `.venv/bin/python -m pytest -q backend/tests/test_issue_reports.py`
from the checkout root. The tests use temporary databases and a mock HTTP
transport. No live repository or credential is needed.
