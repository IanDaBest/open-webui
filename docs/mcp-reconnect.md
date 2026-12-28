# Recover an unavailable MCP server in chat

Chat checks selected MCP connections when preparing a request. A saved warning describes that response only. It is not a live indicator of the host's current state.

- **Unavailable before discovery** — Check that the server or tethered device is online. Confirm the connection is enabled and that your account still has permission. Reauthorize if necessary. Select the server and send a new message. Chat discovers its tools again. Other available servers can still supply tools.
- **Call failed or timed out** — Check the remote service for side effects before requesting the operation again. A timeout can occur after the service acted. Later calls to that server through the same prepared tool set are blocked. Calls already in flight cannot be recalled. A fresh request can connect again.

A missing server and a denied grant give the same warning. Seeing an identifier you requested does not confirm that the server exists. A tool's ordinary returned error is separate from a connection exception. The model may still answer without the requested tools.

## Coverage

The integration test uses a bearer-authenticated Streamable HTTP server on loopback. It checks discovery, filtered tools, revoked workspace access, connection refusal, a slow invocation, a repeated model request and recovery. With Chromium enabled it opens the saved conversation and checks the warning.

The existing [Tether transport](../backend/open_webui/utils/mcp/tether.py) checks the user's device presence, advertised service and connection revision. For local servers, reconnect the device and confirm it still advertises the service before selecting it again. No new local process launcher or inbound server is needed for this path. A real device disconnect and local stdio transport still need separate qualification. This test does not validate offline policy or a third-party deployment.
