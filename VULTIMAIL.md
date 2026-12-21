# VultiMail fork changes

This branch tracks [upstream 0.4.0](https://github.com/Maytrella007/protonlite/tree/bf2857acd046fb389efe6c76533b73a589808c01). It is unofficial. Keep upstream attribution and [third-party notices](THIRD-PARTY-NOTICES.md) when redistributing.

- Contact updates edit the existing signed and private cards. They retain UIDs and unmodified properties and reject ambiguous or unreadable layouts. Calendar edits retain existing calendar components, recurrence rules, attendee parameters and nested alarms. Changing the timing of recurring or all-day events is deliberately refused.
- For protected session storage, pass `--session /private/path/session.FINGERPRINT.gpg` **before** the CLI command. Substitute the full fingerprint of an owner-controlled GnuPG encryption key. The owner needs a working local keyring and agent for unattended decryption. Login and refresh write the encrypted result atomically. No plaintext fallback is attempted. Other paths retain upstream JSON compatibility. Protect files, keys and backup copies.
- Non-GET requests do not replay automatically after rate limits or expired authorization. Inspect state after errors. Drafts can carry attachments. Attachment reads can enforce a label and size cap. File listings include provider link and revision IDs. Downloads support an expected revision and bound decrypted bytes. Block transfers reject redirects and unknown storage hosts.
- Whole-folder deletion is disabled. Provider revision identifiers are useful for reviewing downloads but do not supply atomic write preconditions. Use the original provider for conditional changes. This SDK has write APIs and is not an agent permission boundary.

Run `python -m pytest -q` with dependencies installed. The offline GPG test uses its own temporary keyring and skips when GnuPG is absent. The tests exercise generated requests, not live provider behavior.

## Read-write testing

Version 0.4.0+jpthor.2 adds review snapshots for contact and calendar changes. Pass the returned snapshot to update or delete the reviewed record. Drive rename and trash can pin the link and active revision at resolution. These checks catch changes visible on the final read. Concurrent edits after that read remain possible. VultiMail keeps its original conditional operations available in hybrid mode.
