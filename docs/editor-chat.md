# Continuing a browser chat from an editor

The [#27](https://github.com/IanDaBest/open-webui/issues/27) client in
[test_editor_chat.py](../backend/tests/test_editor_chat.py) exercises an
owner's saved chat on a single server. The fixture uses a loopback model.
For the VS Code extension (#29), use the same workspace URL throughout.

1. Use [native sessions](credential-lifecycle.md) with a fresh PKCE challenge
   and state. The test approves via the signed-in browser's request context
   and reads the returned redirect. An installed editor needs a real loopback
   listener and browser approval. Verify state before exchanging the code.
2. With the bearer token, list `GET /api/v1/chats/list` and load the selected
   `GET /api/v1/chats/{id}`. Read `chat.history.currentId` and the messages
   map. Preserve the selected branch.
3. Connect Socket.IO at `/ws/socket.io` with token auth. Subscribe to
   `events` before posting. Send `POST /api/chat/completions` with the
   existing chat ID, Socket.IO session ID, model, streaming flag, user
   message and a fresh assistant ID. Match `parent_id` and the user
   message's `parentId` to the selected tip. The server inserts the turn.
4. Check the returned chat and run IDs. Filter events by chat and assistant
   message ID. Read text deltas from `response:completion` and reconcile
   final output with saved history. Other events may arrive concurrently.
5. After disconnect, authenticate a new socket and reload the chat and
   `GET /api/v1/chats/{id}/runs`. Do not resend an accepted turn. The
   chat-scoped `POST /api/v1/chats/{id}/runs/cancel` can stop multiple
   runs. Use it only for a chat-wide stop. Recheck runs and history after
   cancellation. The fixture covers one active run and a reconnect before
   cancellation. It does not establish replay of missed stream events.

After building the frontend and installing Playwright with Chromium, run

```sh
REQUIRE_BROWSER_TESTS=1 .venv/bin/python -m pytest -q backend/tests/test_editor_chat.py
```
