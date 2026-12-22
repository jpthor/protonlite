"""Exercise the standalone provider without MCP, VultiMail or a real account."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from protonlite_provider import provider, simplelogin


def test_scoped_mail_and_rejected_writes():
    client = Mock()
    client.list_messages.return_value = [
        SimpleNamespace(
            id="raw",
            labels=["0"],
            unread=True,
            time=12,
            sender=SimpleNamespace(address="a@example.org"),
            subject="News",
        )
    ]
    policy = {"folders": ["INBOX"], "blocked_senders": [], "services": []}
    account = provider.ProtonProvider(client, policy)
    result = account.dispatch("mail", {"folder": "INBOX", "limit": 1, "unread": True})
    assert result["messages"][0]["Subject"] == "News"
    assert "raw" not in str(result)
    with pytest.raises(PermissionError):
        account.dispatch("empty_trash", {})
    with pytest.raises(PermissionError):
        account.dispatch("rsvp_event", {})
    with pytest.raises(ValueError):
        account.dispatch("probe", {"service": "calendar"})
    client.delete_reviewed.assert_not_called()
    client.rsvp_event.assert_not_called()


def test_identity_and_aliases():
    client = Mock()
    client.api.get.return_value = {"User": {"ID": "approved"}}
    client.addresses.return_value = [
        {"Email": "a@example.org", "Status": 1, "Send": 1, "Keys": [{}]},
        {"Email": "b@example.org", "Status": 0, "Send": 1, "Keys": [{}]},
    ]
    assert provider.identity(client) == {
        "user_id": "approved",
        "senders": ["a@example.org"],
        "calendars": [],
    }
    with pytest.raises(PermissionError):
        provider.check_account(client, {"user_id": "different"})
    api = simplelogin.API("dummy")
    api.request = Mock(return_value={"email": "different@example.org"})
    with pytest.raises(ValueError):
        api.delete_alias(1, "owner@example.org")
    api.request.assert_called_once_with("GET", "aliases/1")


def test_protect_refuses_plaintext_destination(tmp_path):
    old = tmp_path / "old.json"
    old.write_text("dummy")
    with pytest.raises(PermissionError):
        provider.protect(old, tmp_path / "copy.json")
    assert old.read_text() == "dummy"


def test_from_session_binds_account_and_copies_scope(monkeypatch):
    client = Mock()
    client.api.get.return_value = {"User": {"ID": "one"}}
    load = Mock(return_value=client)
    monkeypatch.setattr(provider, "open_client", load)
    scope = {"user_id": "one", "folders": ["INBOX"], "services": [], "grants": []}
    account = provider.ProtonProvider.from_session("session", scope)
    load.assert_called_once_with("session", [])
    scope["grants"].append("send")
    assert account.policy["grants"] == []
    scope["user_id"] = "other"
    with pytest.raises(PermissionError):
        provider.ProtonProvider.from_session("session", scope)


def test_explicit_drive_root():
    client = Mock()
    policy = {"drive_root": "/", "services": ["drive"]}
    account = provider.ProtonProvider(client, policy)
    account.drive_entries()
    client.drive().list_folder.assert_called_once_with("")
    with pytest.raises(PermissionError):
        account.drive_folder("nested")
    policy["grants"] = ["tree", "file_edit", "download"]
    assert account.drive_folder("nested") == "nested"
    for path in ("", "/", "/file", "../file", "a//b", "a/../b"):
        with pytest.raises(ValueError):
            account.split_path(path)
    row = dict(name="file", type="file", link_id="link", revision_id="rev")
    client.drive().list_folder.return_value = [row]
    tag = account.file_handle(row, "")["file_id"]
    account.operations.transfer("file", "new", tag)
    client.drive().rename.assert_called_once_with(
        "file", "new", expected_link="link", expected_revision="rev"
    )
    policy["drive_root"] = "Team"
    assert account.drive_folder("nested") == "Team/nested"
    for bad in ("", "//", "/Team", ".."):
        policy["drive_root"] = bad
        with pytest.raises(ValueError):
            account.drive_folder("")
