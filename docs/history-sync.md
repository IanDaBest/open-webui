# History sync contract

[Issue #20](https://github.com/IanDaBest/open-webui/issues/20) defines the
expected results for #5. The local backend stays available offline. The
two-store pilot (#22) can start with text and defer file transfer.

## Pairing and scope

Authenticate both accounts and bind their local user IDs to one owner identity
by explicit pairing. Never infer ownership from email. Bind the grant to the
specific peer, workspace and selected chats, history range, future turns and
file choices. Sync starts off. Check both ends on every push, pull and retry.
Local Only, revocation or a changed destination stops transfer before disclosing
even titles or file metadata. Keep Private data in its own encrypted scope.
Showing a chat in General gives no sync permission.

Send only committed, authorized history and selected attachments referenced
by it. Exclude credentials, caches, partial streams and unrelated files.
If required ancestors fall outside scope, hold the dependent turn and ask
before expanding selection. Show unavailable files without leaking excluded
names or bytes. Explain that text already embedded in a selected message
travels with that message.

## Identity and replay

- Within the paired owner and workspace, assign stable chat IDs and chat-scoped
  message, revision and file IDs. Allocate UUIDs once, including for legacy
  rows on first enrollment. Persist mappings to local keys on import. Never
  coalesce independently imported lookalikes. Preserve ordered parent revision
  references, including the primary parent, across stores.
- Save each local change and its outbox entry atomically. Identify it by origin
  replica UUID and durable increasing sequence. A restored replica must use a
  new UUID before generating new operations if its counter could repeat.
- On reconnect, exchange changes in both directions from the last acknowledged
  position in each authorized feed. Apply dependencies first. Validate ownership,
  scope and graph integrity. Commit the change, receipt and contiguous cursor
  together before acknowledging. A gap or failed transaction cannot advance the
  cursor. Duplicate IDs with identical operations are acknowledged again without
  reapplying. Reject different payloads under the same ID. Preserve IDs on relay.
  A new selection needs a fresh snapshot within scope, including deletion state.

## Convergence examples for #42

Start both stores with message P. Each row is an independent case. Deliver
changes in either order and repeat delivery after a lost acknowledgement.

| Case                 | Local and remote actions                                      | Expected result on both stores                                                                                                                                             |
| -------------------- | ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Concurrent additions | Append A and B to P offline                                   | Keep both heads and both parent links. Sort siblings by operation ID. Keep the active head per device while valid, otherwise select the first eligible head in that order. |
| Conflicting edit     | Replace revision P0 with P1 and P2 independently              | Retain both immutable revisions as alternatives. Flag the conflict and display the greater operation ID by default. Replies stay pinned to their source revision.          |
| Deletion             | Delete P while the other store edits P, then replay P0        | A permanent tombstone for P hides all its revisions. No edit or replay revives P. Keep descendant links but block paths through deleted content.                           |
| Attachment retry     | Upload selected file X, disconnect before receipt, then retry | Stage by scoped file ID and version. Verify size and digest before atomic publication. Retry the same version to obtain one file and one link.                             |
| Unauthorized target  | Replace the paired destination while changes are queued       | Send nothing to the new target. Leave existing progress intact and require fresh pairing and selection.                                                                    |

Compare operation IDs by canonical replica UUID then numeric sequence, never
wall time. An edit names the revision it supersedes. A resolution supersedes
all conflicting tips the user reviewed. Unseen concurrent edits remain tips.
A chat deletion covers its entire graph and files. Retain tombstones even
after payload removal. Treat tombstones as sufficient references for blocked
paths so a missing payload cannot stall replay. Recheck deletion and authorization before publishing
a staged file and discard stale uploads. Track file completion separately
so a history acknowledgement cannot mark a missing file available.

## Run the local replay pilot

The SQLite pilot for #22 takes synthetic text through the command line. Use
two new database paths in a scratch directory. Give both stores the same chat
UUID and reverse their replica and peer UUIDs. Generate each UUID once.

```sh
python scripts/history-sync-pilot.py first.db init "$chat" "$first_replica" "$second_replica"
python scripts/history-sync-pilot.py second.db init "$chat" "$second_replica" "$first_replica"
python scripts/history-sync-pilot.py first.db append "$message" "Fixture text"
python scripts/history-sync-pilot.py first.db pull > first-feed.json
python scripts/history-sync-pilot.py second.db apply < first-feed.json
python scripts/history-sync-pilot.py second.db messages
```

For later exchanges, read the receiving store's `cursor` and pass it to
the sender as `pull --after CURSOR`. The same process works in reverse.
Use `append --parent MESSAGE_UUID` to link replies and `delete MESSAGE_UUID`
to record a tombstone. A failed apply rolls back the entire batch. Reapplying
an identical feed yields the same cursor without adding duplicate operations.

This pilot uses dedicated scratch files and a manually configured pairing.
The pairing identifiers check feed scope and do not authenticate a sender.
The pilot has no network access or connection to the Open WebUI chat store.
Use only trusted synthetic inputs. Account authorization, outbox capture,
transfer policy and push and pull endpoints are still required. The message
listing preserves links to deleted parents without navigating through them.
