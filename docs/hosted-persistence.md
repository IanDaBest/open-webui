# Hosted history and attachment recovery

## Single-instance baseline

For a small hosted pilot that can tolerate a maintenance window, run one Open WebUI instance with SQLite and local uploads on a durable, encrypted block volume. Use the [Compose mount](../docker-compose.yaml) at `/app/backend/data` and pin the application image by digest. Keep the volume across container replacement. Require the expected volume identity and existing database before restarting an established deployment. An empty mount can look like a successful new installation.

This is a proposed configuration for [#39](https://github.com/IanDaBest/open-webui/issues/39). Confirm the hosting target, maintenance window, retention and recovery objectives with the owner before provisioning. The procedure assumes one writer host and local storage. External PostgreSQL, object storage or vector services need coordinated snapshots, version identifiers and separate restore tests.

| State                                   | Recovery requirement                                                                                                                                                                                                                                                             |
| --------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DATA_DIR/webui.db` and SQLite sidecars | Keep accounts, grants, chats, messages, attachment records, configuration and schema version together. Preserve the whole stopped volume, including any journal or WAL files.                                                                                                    |
| `DATA_DIR/uploads`                      | Keep original bytes and filenames. The local provider saves absolute paths. Use the same path inside the recovery container.                                                                                                                                                     |
| Other volume contents                   | Include local vector indexes, generated assets, caches, audit data and hidden files. Treat the entire copy as sensitive. Verify any redirected paths and separate mounts explicitly.                                                                                             |
| Deployment and identity                 | Record the image digest, configuration, volume mapping, ownership, permissions, identity provider settings and secret version references. Protect the [workspace and OAuth keys](credential-lifecycle.md) and backup decryption keys in a separately recoverable secret manager. |
| External dependencies                   | Inventory separately mounted assets, model versions and any external queues or stores. The Compose Ollama volume is separate. A chat backup alone cannot recover those dependencies.                                                                                             |

## Backup and retention

Take a cold snapshot nightly and immediately before upgrades. Keep 14 daily and four weekly recovery points, including an encrypted copy in a separate failure domain with restricted deletion rights. Count pre-upgrade copies toward the same expiry policy. A daily schedule allows up to 24 hours of lost writes when backups succeed. Alert on failed or stale backups and test a restore monthly. Confirm deletion and privacy obligations before adopting this retention period.

1. Drain requests and uploads, stop the service and all other writers, then confirm shutdown. Record the UTC time, build, schema revision, volume ID and key versions in an access-controlled manifest.
2. Snapshot the whole volume while stopped. If snapshots are unavailable, copy the complete stopped directory to a fresh protected destination outside the source, preserving ownership and permissions. Keep the database and file tree from the same point in time.
3. Confirm capture succeeded before restarting on the original volume. Verify sign-in, an existing conversation and a known attachment. Replicate the snapshot off-host and verify the copy against its manifest and checksums. Record failures without printing chat contents or credentials.
4. Restore a copy into a fresh isolated volume with the original in-container path. Keep production storage disconnected. Block external traffic and scheduled side effects. Use the pinned build and matching secret versions. Check SQLite integrity and schema revision before starting. Authenticate without bootstrapping another account, open a known chat, compare the referenced file's checksum and confirm unauthorized access is denied.
5. Record recovery duration, snapshot age and results. Keep the original volume intact until recovery is verified. Apply outstanding deletions and revocations before returning restored data to users.

## Scratch restore drill

Run `python -m pytest -q backend/tests/test_hosted_persistence.py` in the backend test environment. The drill creates disposable accounts and random file bytes on a loopback server. A regular account uploads the attachment and saves a private chat. The test copies the stopped volume, restarts the service and writes another chat after the recovery point.

The drill detaches the original directory and restores the backup to the same path. Before server startup, it opens the restored database read-only, runs SQLite integrity checks and compares the recorded revisions with every Alembic head in the current build. Migration discovery runs against a separate scratch directory so importing migration modules cannot upgrade the recovered database. This checks a same-build restore. Stop on a mismatch and confirm the backup and build belong together before attempting an upgrade.

The restored service starts without administrator bootstrap credentials. The original account must recover the same chat and attachment bytes. The later chat must stay absent, including from export. A second signed-in user must be denied both the chat and the file.

With the frontend built and Playwright Chromium installed, run `REQUIRE_BROWSER_TESTS=1 python -m pytest -q backend/tests/test_hosted_persistence.py`. CI uses this mode. A fresh touch-enabled Chromium session at 390 × 844 signs in, opens the restored chat and checks the message and filename. An authenticated request in that browser context compares the downloaded bytes with the original upload.

## Hosted acceptance still required

The scratch drill does not provision a host, configure a backup schedule or prove encryption, off-host replication or recovery time. After the target and policy are confirmed under [#28](https://github.com/IanDaBest/open-webui/issues/28) and [#39](https://github.com/IanDaBest/open-webui/issues/39), record the following evidence in [#43](https://github.com/IanDaBest/open-webui/issues/43).

- Restore an approved recovery point into an isolated hosted deployment using the matching build, paths and secret versions. Record the snapshot age, elapsed restore time, schema and integrity results.
- Power off the local computer. From a physical phone on an independent network, sign in over HTTPS, open the expected chat and download its attachment. Verify the bytes against the protected manifest and repeat the denial checks with a separate account.
- Record device and browser versions, access outcomes and any gaps. Keep credentials, private content and file identifiers out of the issue.
