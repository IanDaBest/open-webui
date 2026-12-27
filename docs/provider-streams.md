# Qualifying two providers in one workspace

[Issue #16](https://github.com/IanDaBest/open-webui/issues/16) covers manual
selection of native Ollama and the OpenAI Chat Completions API. The cloud
path requires separate API access and may incur charges. See
[subscription eligibility](subscription-eligibility.md) and
[credential handling](credential-lifecycle.md).

## Repeatable protocol check

After the backend dependency sync, run

```sh
.venv/bin/python -m pytest -q backend/tests/test_provider_streams.py
```

The test starts a disposable SQLite workspace and two loopback HTTP servers.
It refreshes the catalog and selects each model explicitly from the same
signed-in account. Separate chats keep the first prompt out of the second
request. Each server waits until the client receives a text delta before
sending the rest of the reply. The test reads back the finished messages
and checks the requested model, prompts, route and authentication behavior.

| Fixture                    | Discovery    | Streaming                                      | Authorization           |
| -------------------------- | ------------ | ---------------------------------------------- | ----------------------- |
| Local Ollama               | `/api/tags`  | `/api/chat` with newline-delimited JSON        | No authorization header |
| External OpenAI-compatible | `/v1/models` | `/v1/chat/completions` with server-sent events | Synthetic bearer key    |

The fixtures generate fixed replies. They cannot establish that a model
is installed, a provider account is entitled, a physical device is offline
or the Local Only policy blocks all other traffic.

## Live acceptance run

Use an isolated workspace with no personal history or background integrations.
Keep real credentials out of the test suite. Use only an approved API project
with a known budget and a machine with a preloaded Ollama model.

1. Record the workspace commit and Ollama version. Check `ollama list` for
   the exact local tag. Confirm it is installed locally and runs without
   cloud offload. From the backend host, verify that the configured Ollama
   service is reachable. Loopback in a container refers to the container.
2. In Admin Settings → Connections, configure that Ollama base URL and an
   OpenAI-compatible Chat Completions connection at `https://api.openai.com/v1`.
   Use the project's API key via Bearer authentication. Verify the project
   permits a text model with streaming Chat Completions and check billing
   and rate limits. Disable automatic fallback for this check.
3. Refresh the model list. Under one signed-in account, confirm both exact
   model IDs appear. Select the local model explicitly in a new chat. Ask
   for a numbered list of twenty colors. Observe incremental text before
   completion. Reload the chat and verify the final reply and model.
4. Open a separate new chat. Explicitly select the approved cloud model
   and repeat with a list of twenty cities. Check the selected provider
   against the actual endpoint using metadata only. A single buffered
   response or a substituted model fails the check.
5. Record the date, commit, provider versions, model IDs, discovery,
   streaming and reload results, plus any compatibility gaps on #16.
   Exclude secrets, request bodies and raw logs. Remove temporary connections
   and revoke any temporary project key.

Live verification remains pending until both providers pass in the same
workspace. Internet-disconnected restart and persistence are covered by #18.
