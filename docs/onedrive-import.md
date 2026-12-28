# Import a Word document from OneDrive

Use **Attachments → Microsoft OneDrive** in chat. Choose the account type, sign in, approve read access and select a DOCX file. Wait for attachment processing to finish before sending the message. If the picker is blocked, allow pop-ups for the workspace. If access expires, reopen the picker and check the selected account.

## Test workspace configuration

1. Register a Microsoft identity platform single-page application for the supported account type. Add the workspace origin as its redirect URI. Use HTTPS for deployment. The client ID is public browser configuration. Do not supply a client secret.
2. Set `ENABLE_ONEDRIVE_INTEGRATION=true` in the test workspace. For personal accounts set `ONEDRIVE_CLIENT_ID_PERSONAL` and enable `ENABLE_ONEDRIVE_PERSONAL`. For work or school accounts set `ONEDRIVE_CLIENT_ID_BUSINESS`, `ENABLE_ONEDRIVE_BUSINESS`, `ONEDRIVE_SHAREPOINT_URL` and `ONEDRIVE_SHAREPOINT_TENANT_ID`. Use the trusted HTTPS OneDrive for Business site for the intended tenant. Disable unused account types and check effective settings after restart.
3. Test with delegated read permissions. Personal sign-in requests `OneDrive.ReadOnly`. Work or school sign-in requests `MyFiles.Read` on the configured SharePoint origin. These grants can cover more than one selected file. Review existing app grants separately. The importer does not require write operations.
4. The picker and file metadata use a browser token for the chosen account. Personal metadata uses `api.onedrive.com`. Business metadata must match the configured origin. Cross-site libraries, including another SharePoint hostname in the same tenant, are outside this test. The temporary download link is itself sensitive. Do not log it.

The browser copies the selected document to ordinary workspace attachment storage. Revoking Microsoft access does not remove copies already uploaded. Workspace retention, file limits and model routing apply. Import contacts Microsoft and file text may reach the model. Keep the integration disabled until deployment policy checks are complete.

## Qualification

The automated test replaces the Microsoft authentication library and external HTTP responses. It uses a real Chromium popup and message channel, a generated DOCX, the application's attachment processing, and a loopback model with direct text context. It cannot verify Microsoft consent, tenant policies, live endpoint formats or popup rules on user devices.

Before enabling a deployment, use an authorized test account and a synthetic DOCX with a unique sentence. Verify the consent screen and destination, attach the file, ask the model to quote the sentence and confirm the source is unchanged. Repeat for each enabled account type. Deny consent, select a restricted file, cancel and retry with a different account. Check for clear feedback, no unintended attachment and no reuse of another account's authorization. Record only non-sensitive outcomes, browser and build. Linked refresh, write-back and Office add-ins remain out of scope.
