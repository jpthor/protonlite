# VultiMail fork changes

This branch tracks [upstream 0.4.0](https://github.com/Maytrella007/protonlite/tree/bf2857acd046fb389efe6c76533b73a589808c01). It is unofficial. Keep upstream attribution and [third-party notices](THIRD-PARTY-NOTICES.md) when redistributing.

- Contact updates edit the existing signed and private cards. They retain UIDs and unmodified properties and reject ambiguous or unreadable layouts. Calendar edits retain existing calendar components, recurrence rules, attendee parameters and nested alarms. Changing the timing of recurring or all-day events is deliberately refused.
- For protected session storage, pass `--session /private/path/session.FINGERPRINT.gpg` **before** the CLI command. Substitute the full fingerprint of an owner-controlled GnuPG encryption key. The owner needs a working local keyring and agent for unattended decryption. Login and refresh write the encrypted result atomically. No plaintext fallback is attempted. Other paths retain upstream JSON compatibility. Protect files, keys and backup copies.
- Non-GET requests do not replay automatically after rate limits or expired authorization. Inspect state after errors. Drafts can carry attachments. Attachment reads can enforce a label and size cap. File listings include provider link and revision IDs. Downloads support an expected revision and bound decrypted bytes. Block transfers reject redirects and unknown storage hosts.
- Whole-folder deletion is disabled. Provider revision identifiers are useful for reviewing downloads but do not supply atomic write preconditions. Use the original provider for conditional changes. This SDK has write APIs and is not an agent permission boundary.

Run `python -m pytest -q` with dependencies installed. The offline GPG test uses its own temporary keyring and skips when GnuPG is absent. The tests exercise generated requests, not live provider behavior.

## Read-write testing

Version 0.4.0+jpthor.2 adds review snapshots for contact and calendar changes. Pass the returned snapshot to update or delete the reviewed record. Drive rename and trash can pin the link and active revision at resolution. These checks catch changes visible on the final read. Concurrent edits after that read remain possible. VultiMail keeps its original conditional operations available in hybrid mode.

## Native management

The downstream client supports paginated cleanup scans and targeted Trash and Spam batches with CurrentLabelID. It never calls a whole-folder deletion endpoint. RSVP uses an exact attendee token from the invitation and reads back the provider response. Busy schedules require all four result types and complete accessible pages. Contact merge preserves the source and imports selected fields into the corresponding signed or private card. Contact groups use Proton labels. Drive moves, renames and targeted child deletion validate the chosen link and revision before submitting.

Wire formats follow Proton's open-source WebClients declarations for [messages](https://github.com/ProtonMail/WebClients/blob/main/packages/shared/lib/api/messages.ts), [calendar](https://github.com/ProtonMail/WebClients/blob/main/packages/shared/lib/api/calendars.ts), [contacts](https://github.com/ProtonMail/WebClients/blob/main/packages/shared/lib/api/contacts.ts) and [Drive](https://github.com/ProtonMail/WebClients/blob/main/packages/shared/lib/api/drive/link.ts). Test with disposable records. The declarations alone cannot verify live server behavior.

## Scoped provider API

Version 0.4.0+jpthor.11 includes the standalone Python package `protonlite_provider`. It runs without VultiMail or MCP. Use an existing private session and the stable user ID from trusted setup. The application supplies an allowlist of services, folders, addresses and grants. Keep it separate from untrusted request arguments.

```python
from protonlite_provider.provider import ProtonProvider

policy = {
    "user_id": approved_user_id,
    "folders": ["INBOX"],
    "blocked_senders": [],
    "services": [],
    "grants": [],
}
account = ProtonProvider.from_session(session_path, policy)
summaries = account.dispatch("mail", {"folder": "INBOX", "unread": True, "limit": 5})
```

Use one instance per account and serialize requests. Handles and cleanup previews belong to that instance. The constructor accepting a client is for trusted callers that already established transport and identity checks. Use `from_session` for the checked path. The application handles owner approvals, process isolation, timeouts and error redaction. A trusted host must authorize every write. Never pass an agent a client, token or session path.

The operation map in `protonlite_provider/scope.py` defines grants. Calendar requires a selected calendar ID, Drive requires an approved root and outgoing mail requires approved senders. Storage uses the existing VultiMail Versions and VultiMail Recovery folder names for compatibility.

For independent alias management install the `simplelogin` extra and use `protonlite_provider.simplelogin.API` with a separate owner-provided SimpleLogin API key. A Proton session does not authorize alias access.

Set the trusted policy's `drive_root` to `/` to select the account's Drive root. A nonempty relative path restricts access to a folder. The tree grant controls descent in either case. Tool paths must remain relative.
