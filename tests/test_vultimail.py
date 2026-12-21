import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from protonlite import ProtonMail, api, calendar, contacts, ProtonError


def test_preserve_contact():
    original = ("BEGIN:VCARD\r\nVERSION:4.0\r\nUID:stable-id\r\nFN:Alex\r\n"
                "item1.EMAIL;TYPE=work:test@example.invalid\r\nitem1.X-ABLabel:Office\r\n"
                "BDAY:20000101\r\nADR:;;1 Main St;Town;;;\r\nEND:VCARD\r\n")
    client = ProtonMail(Mock())
    client.api.get.return_value = {"Contact": {"Cards": [{"Type": 2, "Data": original}]}}
    with (patch.object(client, "_user_keys", return_value=[object()]),
          patch.object(contacts, "make_cards", return_value=[]) as pack):
        client.update_contact("person", note="Fixture")
    public, private = pack.call_args.args[:2]
    assert public == original
    assert "UID:stable-id" in private and "NOTE:Fixture" in private
    assert "NOTE" not in public
    client.api.put.assert_called_once()


def test_unreadable_contact_is_not_overwritten():
    client = ProtonMail(Mock())
    client.api.get.return_value = {"Contact": {"Cards": [{"Type": 3, "Data": "private"}]}}
    with (patch.object(client, "_user_keys", return_value=[object()]),
          patch.object(contacts.crypto, "decrypt_text", side_effect=ProtonError("unavailable")),
          pytest.raises(ProtonError)):
        client.update_contact("person", name="Alex")
    client.api.put.assert_not_called()


def test_calendar_summary_preserves_series():
    clear = calendar.vevent("series", [
        ("SEQUENCE", "3"), ("DTSTART;VALUE=DATE", "20260101"), ("DTEND;VALUE=DATE", "20260102"),
        ("RRULE", "FREQ=WEEKLY"), ("ATTENDEE;CN=\"a:b\"", "mailto:other@example.invalid"),
        ("ORGANIZER", "mailto:original@example.invalid"),
    ])
    private = calendar.vevent("series", [("SUMMARY", "Old"), ("X-CUSTOM", "keep")])
    private = private.replace("END:VEVENT", "BEGIN:VALARM\r\nDESCRIPTION:Reminder\r\nEND:VALARM\r\nEND:VEVENT")
    raw = {"SharedKeyPacket": "AAAA", "FullDay": True, "Color": "#ffffff",
           "SharedEvents": [{"Type": 2, "Data": clear}, {"Type": 3, "Data": "AAAA"}]}
    client = ProtonMail(Mock())
    client.api.put.return_value = {"Responses": [{"Response": {"Code": 1000}}]}
    member = {"ID": "member", "AddressID": "mine"}
    with (patch.object(client, "_raw_event", return_value=raw),
          patch.object(client, "_calendar_keyring", return_value=SimpleNamespace(armored="fixture")),
          patch.object(client, "list_calendars", return_value=[{"ID":"cal","Members":[{"ID":"other"},member]}]),
          patch.object(client, "addresses", return_value=[{"ID":"mine"}]),
          patch.object(client, "_keys_for_address", return_value=[object()]),
          patch.object(calendar.crypto, "decrypt_attachment", return_value=private.encode()),
          patch.object(calendar, "recover_session_key", return_value=object()),
          patch.object(calendar, "detached_signature", return_value="fixture"),
          patch.object(calendar, "encrypt_card", return_value=("fixture", "fixture")) as pack):
        client.update_event("cal", "id", summary="Changed")
    body = client.api.put.call_args.kwargs["json_body"]
    assert body["MemberID"] == "member"
    event = body["Events"][0]["Event"]
    assert event["Color"] == raw["Color"]
    edited = event["SharedEventContent"][0]["Data"]
    for line in clear.splitlines():
        assert line in edited
    assert pack.call_args.args[0].strip() == private.replace("SUMMARY:Old", "SUMMARY:Changed")


def test_encrypted_storage_and_refresh(tmp_path):
    target = tmp_path / ("session." + "A"*40 + ".gpg")
    session = api.Session(uid="test", access_token="private-token", salted_key_pass="private-pass")
    store = {}

    def fake_gpg(args, input, **kwargs):
        if "--encrypt" in args:
            assert args[args.index("--recipient")+1] == "A"*40
            store[b"ciphertext"] = input
            return SimpleNamespace(stdout=b"ciphertext")
        return SimpleNamespace(stdout=store[input])

    with patch("subprocess.run", side_effect=fake_gpg):
        api.write_session(session, target)
        assert target.read_bytes() == b"ciphertext"
        assert api.read_session(target) == session
        session.access_token = "new"
        api.write_session(session, target)
        assert api.read_session(target).access_token == "new"
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("gpg", 1)), pytest.raises(subprocess.TimeoutExpired):
        api.write_session(session, target)
    assert target.read_bytes() == b"ciphertext"
    assert list(tmp_path.iterdir()) == [target]


def test_no_replay_of_writes():
    client = api.ProtonAPI(session=api.Session(uid="test", access_token="a", refresh_token="r"))
    with patch.object(client._http, "request") as request:
        request.return_value.status_code = 429
        request.return_value.headers = {"Retry-After": "0"}
        with pytest.raises(ProtonError):
            client.post("/fixture", json_body={})
        request.assert_called_once()


def test_reviewed_revision_and_no_bulk_delete():
    client = ProtonMail(Mock())
    reader = client.drive()
    link = {"Type": 2, "FileProperties": {"ContentKeyPacket": "AAAA", "ActiveRevision": {"ID": "v2"}}}
    with patch.object(reader, "_resolve", return_value=("s", link, None)), pytest.raises(ProtonError):
        reader.download("file", expected_revision="v1")
    with pytest.raises(ProtonError):
        client.empty_folder("trash")
    assert not client.api.mock_calls


def test_attachment_checks_current_folder_and_size():
    client = ProtonMail(Mock())
    client.api.get.return_value = {"Message": {"LabelIDs": ["0"], "Attachments": [{"ID": "a", "Size": 11}]}}
    with pytest.raises(ProtonError):
        client.get_attachment("m", index=1, required_label="3")
    with pytest.raises(ProtonError):
        client.get_attachment("m", index=1, required_label="0", size_limit=10)
    client.api.get_bytes.assert_not_called()


def test_gpg_roundtrip(tmp_path):
    import os
    import shutil
    if not shutil.which("gpg"):
        pytest.skip("No GnuPG")
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    with patch.dict(os.environ, GNUPGHOME=str(home)):
        subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-generate-key",
                        "Offline fixture <fixture@example.invalid>", "rsa2048", "encrypt", "1d"],
                       check=True, capture_output=True)
        listing = subprocess.check_output(["gpg", "--with-colons", "--list-keys"], text=True)
        fingerprint = next(row.split(":")[9] for row in listing.splitlines() if row.startswith("fpr:"))
        path = tmp_path / f"session.{fingerprint}.gpg"
        fixture = api.Session(uid="test", access_token="private-fixture")
        api.write_session(fixture, path)
        assert b"private-fixture" not in path.read_bytes()
        assert api.read_session(path) == fixture


def test_stale_records_do_not_write():
    client = ProtonMail(Mock())
    client.api.get.return_value = {"Contact": {"ID": "c", "Cards": []}}
    with patch.object(client, "_user_keys", return_value=[]):
        _, snapshot = client.review_contact("c")
        client.api.get.return_value["Contact"]["Name"] = "changed"
        with pytest.raises(ProtonError):
            client.update_contact("c", name="update", expected_snapshot=snapshot)
        with pytest.raises(ProtonError):
            client.remove_contact("c", expected_snapshot=snapshot)
    with (patch.object(client, "_raw_event", return_value={"ID":"e"}),
          patch.object(client, "_calendar_keyring", return_value=None),
          patch.object(client, "list_calendars", return_value=[{"ID": "cal"}])):
        with pytest.raises(ProtonError):
            client.update_event("cal", "e", summary="changed", expected_snapshot="stale")
        with pytest.raises(ProtonError):
            client.delete_event("cal", "e", expected_snapshot="stale")
    drive = client.drive()
    with patch.object(drive, "_resolve_parent_child", return_value=("s", {}, None, {"Type": 2, "LinkID":"new"})):
        with pytest.raises(ProtonError):
            drive.rename("file", "other", expected_link="old", expected_revision="rev")
        with pytest.raises(ProtonError):
            drive.trash("file", expected_link="old", expected_revision="rev")
    client.api.put.assert_not_called()
    client.api.post.assert_not_called()
