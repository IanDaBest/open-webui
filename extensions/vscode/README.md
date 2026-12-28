# Open WebUI Chat for desktop VS Code

This development extension continues an existing text conversation using the [native session and chat APIs](../../docs/editor-chat.md). Run it only against a trusted workspace. The browser and desktop extension must share the same loopback interface.

## Try it locally

From the repository root with Node 22 and desktop VS Code 1.100 or later on PATH, run

```sh
npm ci --prefix extensions/vscode --ignore-scripts
code --new-window --extensionDevelopmentPath="$PWD/extensions/vscode"
```

In the development window, open a trusted folder. Use the Command Palette.

1. **Open WebUI: Sign In** takes the workspace origin, for example `https://chat.example.org`. HTTP is limited to loopback development. Sign in through your browser. An existing signed-in browser session can authorize immediately. Return to VS Code for confirmation.
2. **Open WebUI: Open and Continue Chat** lists recent chats. Select a title and check the ID. The Output panel shows the current branch. Escape dismisses the input without sending. Enter sends the typed prompt to the displayed model in that same chat. Run the command again to reload or continue. No selection, file, terminal, clipboard or editor context is read automatically. Paste only text you intend to send.
3. Use **Cancel** on the progress notification to request a stop. The server endpoint stops **all active runs in that chat**, including other clients. The client checks for its own active run first. If no runs remain, it can also cancel its own paused reply when it is the only unfinished assistant turn and still selected. Saved tool permissions carry over. When none are saved the client requests approval mode Ask. The server enforces its configured policy. If a reply pauses for input, respond or stop in the web app. Check web history before retrying after an interruption. The client reads saved history to reconcile missed stream events and never automatically resends a prompt.
4. **Open WebUI: Sign Out** clears the panel and local session and requests server revocation. If that fails, revoke the session in the web workspace. Sign out and back in on expiry. The access token and workspace origin are kept together in VS Code SecretStorage. Refresh credentials are discarded. Treat Output panel history and local editor logs as sensitive.

## Verification and scope

Run `node --test extensions/vscode/check-client.js` after installing dependencies. With the frontend built and Python browser prerequisites installed, run `REQUIRE_BROWSER_TESTS=1 .venv/bin/python -m pytest -q backend/tests/test_vscode_chat.py`. Chromium creates a chat and authorizes the JavaScript client. The test checks streaming, cancellation, persisted replies, branch links and revocation.

Before release, repeat the steps in installed desktop VS Code. Verify that reloading the window preserves sign-in, the web chat ID stays unchanged, Cancel preserves a partial reply and sign-out removes access. The integration test does not run the VS Code UI or OS keychain. This slice supports one stored account and ordinary text branches with a completed assistant tip. Use the web app for merges, interactive tool approvals, attachments and model changes.
