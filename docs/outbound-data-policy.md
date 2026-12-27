# Outbound data policy

This is the decision for [#34](https://github.com/IanDaBest/open-webui/issues/34)
under #10. Enforcement and network tests belong to #35.

## Chat controls

Choose **Local Only** before sending a turn or adding a file. Save the choice on
the chat across devices and reloads. Local processing means the owner's local
workspace, local storage and verified local inference and tools. A remote host,
even one the owner operates, is outside that boundary. If the client cannot
keep the chat local, block the action before upload and offer the local workspace.

**Allow once** previews the operation, destination and exact data
to be sent. Approving it leaves the chat setting unchanged. **Enable sync**
separately selects a target, chats, history range, whether future turns are
included and which attachments to copy. Sync starts off. Local Only suspends
sync and clears prior outbound approvals. Leaving Local Only requires a new
sync opt-in.

## Decisions at dispatch

| Chat or grant                              | Remote inference                                                   | Fallback                                     | Sync                                                              | External tools                                   |
| ------------------------------------------ | ------------------------------------------------------------------ | -------------------------------------------- | ----------------------------------------------------------------- | ------------------------------------------------ |
| Local Only                                 | Block                                                              | Local candidates only                        | Block, including queued copies                                    | Block                                            |
| Chat with Allow once, including Local Only | Only the named inference request if approved                       | No transfer of approval to another model     | No sync grant                                                     | Only the named call if approved                  |
| General without Local Only                 | Selected or Auto-eligible configured provider within user settings | Only eligible routes within settings         | Only opted-in scope and target                                    | Only authorized calls within tool permissions    |
| Full Private                               | Self-hosted within policy or approve each third-party request      | Fresh approval for each third-party fallback | Only opted-in encrypted Private data to an authorized owner store | Approve each third-party call                    |
| Private shown in General                   | General routing with Private transfer checks                       | Same Private fallback checks                 | No General copy or sync grant                                     | General permissions with Private transfer checks |

Apply all relevant restrictions together. **Allow once** is the sole exception
to Local Only for a single explicitly requested inference or tool call. It
cannot override access controls or approve a chain of actions. In Private,
require the same destination and payload preview for every third-party
transfer. Showing a chat grants visibility only, following #73 pending a
decision in #46/#52. Use only approved branch revisions and current exposure
turns, with read-only General memory and no Private project or memory context.

## What can leave

- For inference, include only the prompt, relevant authorized history, recalled
  context and file excerpts or bytes covered by the decision. For tools, send
  only authorized arguments and files. Treat filenames, embeddings, summaries,
  partial replies and tool results as content too.
- Keep Auto classification local. A late outage requires a retry, never a
  silent switch to cloud. A handoff timer cannot grant consent. Require
  confirmation before continuing with a weaker local model after cloud exhaustion.
- Check current access, chat policy, destination and payload on the server
  immediately before every dispatch, including retries, file processing,
  background jobs and diagnostics. Deny unknown routes. Consume one-time
  approval atomically. Changed data or destinations require new approval.
- On denial or revocation, stop pending transfers and suppress unauthorized
  late results. Disabling sync stops future copies, including queued retries.
  It cannot recall data already delivered. A Private lock stops interactive
  work. Only separately approved self-hosted jobs may continue while locked
  under #50, with results kept in Private.
