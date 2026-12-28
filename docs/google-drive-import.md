# Import a Google Drive file into chat

Drive import is optional and disabled by default. It copies a selected file into the normal attachment flow. It does not sync later edits, write back to Drive or remove the uploaded copy when Google access is revoked. The workspace's attachment limits, storage and retention settings apply. File content may reach the configured model. Opening the picker contacts Google, so this is not a local-only workflow.

## Configure a test workspace

1. In one Google Cloud project, enable the Google Picker API and Google Drive API. Configure the consent screen and add an authorized test user.
2. Create a web OAuth client with the exact workspace origin (scheme, host and port). Set `GOOGLE_DRIVE_CLIENT_ID` to its client ID. The picker uses the numeric project number at the start of this ID.
3. Configure `GOOGLE_DRIVE_API_KEY` with a browser key restricted to the workspace referrer and the Picker API. Both values are visible to browsers. Never supply a client secret.
4. Set `ENABLE_GOOGLE_DRIVE_INTEGRATION=true` in the test workspace and restart. Check the effective settings if persistent configuration overrides the environment.

The browser requests `drive.file` for each selection without including previously granted scopes. This limits access to files shared with the app, including previous selections. The scope permits edits to those files. This importer only issues download and export GET requests and does not need read access to the entire Drive.

## What reaches chat

PDF, DOCX and plain text files download directly. Native Google files require export because they have no ordinary file bytes to download. Keep native Docs export in the first release so users can attach a Google Doc without manually converting it.

- Docs and Slides become plain text (`.txt`). Formatting and images are lost.
- Sheets become CSV (`.csv`). Only the first sheet is exported.

Unsupported selections, expired access and unavailable files produce errors. Other successful files in the same selection can still attach.

## Live qualification before launch

The automated browser test simulates Google consent, selection and export. It uses real attachment processing and a local model fixture with legacy function calling so the app includes file text directly in the prompt. Native tool calls and vector retrieval are outside this test. It cannot validate Google account policies, project settings or consent.

1. Use a test account and a synthetic Google Doc with a unique sentence. In chat, open Attachments and choose Google Drive, grant access and select that document. Confirm the exported text attachment finishes processing and ask the model to quote the sentence. Verify the original is unchanged.
2. Repeat with a small PDF. Check that an unsupported file cannot be imported. Deny consent, then try a file with download restrictions. Confirm each failure is clear and leaves no failed attachment in the message.
3. Confirm a new selection can authenticate again. Record the build, browser, file types and outcomes without saving tokens, keys or private content. Verify deployment policy controls before enabling the integration for users.
