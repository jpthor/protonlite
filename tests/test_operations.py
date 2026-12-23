from copy import deepcopy
from unittest.mock import Mock, patch
import pytest
from protonlite import ProtonMail, ProtonError, calendar, contacts
from protonlite.client import _snapshot


def test_scoped_removal():
    client = ProtonMail(Mock())
    row = {"ID": "a", "LabelIDs": ["3"]}
    client.api.get.return_value = {"Total": 1, "Messages": [row]}
    assert client.cleanup_rows("3")[0].id == "a"
    for label in ("0", "4"):
        with pytest.raises(ProtonError):
            client.cleanup_rows(label)
    client.api.get.return_value = {"Total": 2, "Messages": [row]}
    with pytest.raises(ProtonError):
        client.cleanup_rows("3")
    for label, ids in [("0", ["a"]), ("3", []), ("4", ["a", "a"])]:
        with pytest.raises(ProtonError):
            client.delete_reviewed(label, ids)
    client.api.put.assert_not_called()
    client.api.put.return_value = {
        "Code": 1001,
        "Responses": [{"Response": {"Code": 1000}}],
    }
    client.delete_reviewed("3", ["a"])
    client.api.put.assert_called_once_with(
        "/mail/v4/messages/delete",
        json_body={"IDs": ["a"], "CurrentLabelID": "3"},
        accept_multiple=True,
    )
    with pytest.raises(ProtonError):
        client.delete_reviewed("4", ["a", "b"])


@pytest.mark.parametrize(
    ("response", "status"), [("accepted", 3), ("declined", 2), ("tentative", 1)]
)
def test_rsvp_checks_and_readback(response, status):
    client = ProtonMail(Mock())
    client.addresses = Mock(return_value=[{"Email": "me@example.org", "Status": 1}])
    client._calendar_keyring = Mock(return_value=object())
    raw = {
        "ID": "e",
        "IsOrganizer": 0,
        "UID": "uid",
        "SharedKeyPacket": "AAAA",
        "SharedEvents": [
            {
                "Type": 2,
                "Data": calendar.vevent(
                    "uid",
                    [("ORGANIZER", "mailto:org@example.org"), ("RRULE", "FREQ=WEEKLY")],
                ),
            }
        ],
        "AttendeesEvents": [{"Type": 3, "Data": "AAAA"}],
        "AttendeesInfo": {
            "Attendees": [{"ID": "person", "Token": "token", "Status": 0}],
            "MoreAttendees": 0,
        },
    }
    card = calendar.vevent(
        "uid", [calendar.attendee_property("me@example.org", "token")]
    )
    client._raw_event = Mock(return_value=raw)
    with patch("protonlite.crypto.decrypt_attachment", return_value=card.encode()):
        for key, value in [
            ("RecurrenceID", 2),
            ("IsOrganizer", 1),
            ("UID", "different"),
        ]:
            changed = dict(raw, **{key: value})
            client._raw_event.return_value = changed
            with pytest.raises(ProtonError):
                client.rsvp_event(
                    "cal", "e", "me@example.org", response, _snapshot(changed)
                )
        client._raw_event.return_value = raw
        with pytest.raises(ProtonError):
            client.rsvp_event("cal", "e", "me@example.org", response, "stale")
        client.api.put.assert_not_called()
        updated = deepcopy(raw)
        updated["AttendeesInfo"]["Attendees"][0]["Status"] = status
        client._raw_event.side_effect = [raw, updated]
        assert (
            client.rsvp_event("cal", "e", "me@example.org", response, _snapshot(raw))
            == response.upper()
        )
        assert client.api.put.call_args.args == (
            "/calendar/v1/cal/events/e/attendees/person",
        )
        assert client.api.put.call_args.kwargs["json_body"]["Status"] == status
        client._raw_event.side_effect = [raw, raw]
        with pytest.raises(ProtonError):
            client.rsvp_event("cal", "e", "me@example.org", response, _snapshot(raw))


def test_busy_requires_access():
    client = ProtonMail(Mock())
    client.api.get.return_value = {
        "BusySchedule": {
            "IsDataAccessible": True,
            "BusyTimeSlots": [{"Start": 1, "End": 3}],
            "More": False,
        }
    }
    assert client.busy_slots("me@example.org", 2, 4) == [(2, 3)]
    assert client.api.get.call_count == 4
    client.api.get.return_value["BusySchedule"]["IsDataAccessible"] = False
    with pytest.raises(ProtonError):
        client.busy_slots("me@example.org", 2, 4)


def test_card_merge_preserves_labels_and_private_fields():
    client = ProtonMail(Mock())

    def contact(key):
        return {
            "ID": key,
            "Cards": [
                {
                    "Type": 2,
                    "Data": f"BEGIN:VCARD\r\nVERSION:4.0\r\nUID:{key}\r\nitem1.EMAIL;TYPE=work:{key}@example.org\r\nitem1.X-ABLabel:Work\r\nEND:VCARD\r\n",
                }
            ],
        }

    a, b = contact("a"), contact("b")
    client.api.get.side_effect = [{"Contact": b}, {"Contact": a}]
    with (
        patch.object(client, "_user_keys", return_value=[object()]),
        patch.object(contacts, "make_cards", return_value=[]) as make,
    ):
        assert client.merge_contacts("a", "b", _snapshot(a), _snapshot(b))
        card = make.call_args.args[0]
        assert (
            "UID:a" in card
            and "item2.EMAIL;TYPE=work:b@example.org" in card
            and "item2.X-ABLabel:Work" in card
        )
        assert client.api.put.call_count == 1 and client.api.put.call_args.args == (
            "/contacts/v4/contacts/a",
        )


def test_group_reconciles_reviewed_members():
    client = ProtonMail(Mock())
    old = {
        "g": {
            "id": "g",
            "name": "Team",
            "members": {"m": "old@test.org"},
            "snapshot": "tag",
        }
    }
    new = {"g": dict(old["g"], members={"n": "new@test.org"})}
    client.contact_groups = Mock(side_effect=[(old, {"n": "new@test.org"}), (new, {})])
    client.api.put.return_value = {"Code": 1000}
    assert client.save_contact_group("g", "Team", ["new@test.org"], "tag") == new["g"]
    assert [c.args[0].split("/")[-1] for c in client.api.put.call_args_list] == [
        "label",
        "unlabel",
    ]


def test_raw_contact_and_calendar_edits_round_trip():
    client = ProtonMail(Mock())
    client._user_keys = Mock(return_value=[object()])
    original = "BEGIN:VCARD\r\nVERSION:4.0\r\nUID:c\r\nFN:Test\r\nEMAIL:a@example.org\r\nEND:VCARD\r\n"
    client.api.get.return_value = {
        "Contact": {"ID": "c", "Cards": [{"Type": 2, "Data": original}]}
    }
    data, tag = client.read_vcard("c")
    with patch.object(contacts, "make_cards", return_value=[]) as make:
        client.save_vcard(
            data.replace("END:VCARD", "ADR:;;1 Example St;;;;\r\nEND:VCARD"), "c", tag
        )
        assert "ADR:" not in make.call_args.args[0]
        assert "ADR:" in make.call_args.args[1]
        with pytest.raises(ProtonError):
            client.save_vcard(data.replace("UID:c", "UID:wrong"), "c", tag)
    raw = {
        "ID": "e",
        "SharedKeyPacket": "AAAA",
        "SharedEvents": [
            {
                "Type": 2,
                "Data": calendar.vevent(
                    "id",
                    [
                        ("DTSTART", "20261010T110000Z"),
                        ("DTEND", "20261010T120000Z"),
                        ("RRULE", "FREQ=WEEKLY"),
                    ],
                ),
            },
            {"Type": 3, "Data": "AAAA"},
        ],
    }
    client._calendar_keyring = Mock()
    client._raw_event = Mock(return_value=raw)
    with (
        patch(
            "protonlite.crypto.decrypt_attachment",
            return_value=calendar.vevent("id", [("SUMMARY", "Original")]).encode(),
        ),
        patch.object(client, "update_event") as update,
    ):
        data, tag = client.read_ical("cal", "e")
        assert "RRULE:FREQ=WEEKLY" in data
        client.save_ical("cal", data.replace("Original", "Edited"), "e", tag)
        update.assert_called_once_with(
            "cal", "e", expected_snapshot=tag, summary="Edited"
        )
        with pytest.raises(ProtonError):
            client.save_ical("cal", data.replace("WEEKLY", "DAILY"), "e", tag)


def test_reviewed_directory_deletion_only_one_child():
    client = ProtonMail(Mock())
    drive = client.drive()
    drive._resolve_parent_child = Mock(
        return_value=("s", {"LinkID": "p"}, None, {"LinkID": "f", "Type": 1})
    )
    with pytest.raises(ProtonError):
        drive.delete_child(
            "root/dir", expected_link="stale", expected_revision="DIRECTORY"
        )
    client.api.post.assert_not_called()
    client.api.post.return_value = {"Code": 1000}
    drive.delete_child("root/dir", expected_link="f", expected_revision="DIRECTORY")
    client.api.post.assert_called_once_with(
        "/drive/shares/s/folders/p/delete_multiple",
        json_body={"LinkIDs": ["f"]},
        accept_multiple=True,
    )


def test_legacy_cards_read_without_permitting_rewrite():
    client = ProtonMail(Mock())
    client._user_keys = Mock(return_value=[object()])
    public = "BEGIN:VCARD\nVERSION:4.0\nEMAIL:x@example.org\nEND:VCARD"
    private = "BEGIN:VCARD\nVERSION:4.0\nTEL:123\nEND:VCARD"
    rows = [{"Type": 0, "Data": public}, {"Type": 1, "Data": "cipher"}]
    client.api.get.return_value = {"Contact": {"ID": "secret", "Name": "Test", "Cards": rows}}
    with patch.object(contacts.crypto, "decrypt_text", return_value=private):
        data, tag = client.read_vcard("secret")
        assert (data, tag) == client.read_vcard("secret")
        assert "secret" not in data and data.count("UID:") == 1
        assert "TEL:123" in data and "EMAIL:x@example.org" in data
        with pytest.raises(ProtonError):
            client.save_vcard(data, "secret", tag)
        client.api.put.assert_not_called()
    with patch.object(contacts.crypto, "decrypt_text", side_effect=ProtonError()):
        with pytest.raises(ProtonError):
            client.read_vcard("secret")


@pytest.mark.parametrize("day,weekday", [(23, "MO"), (25, "WE"), (27, "FR"), (29, "SU")])
@pytest.mark.parametrize("typed", [True, False])
def test_sydney_weekly_series(day, weekday, typed):
    import datetime as dt
    from zoneinfo import ZoneInfo
    from protonlite_provider.provider import event_times

    client = ProtonMail(Mock())
    member = {"ID": "member", "AddressID": "a", "Email": "test@example.org"}
    client.list_calendars = Mock(return_value=[{"ID": "cal", "Members": [member]}])
    client.addresses = Mock(return_value=[{"ID": "a"}])
    client._keys_for_address = Mock(return_value=[Mock()])
    client._calendar_keyring = Mock()
    client.api.put.return_value = {"Responses": [{"Response": {"Event": {"ID": "new"}}}]}
    zone = "Australia/Sydney"
    rule = "FREQ=WEEKLY;BYDAY=" + weekday
    first, last = f"202611{day}T180000", f"202611{day}T190000"
    start, end = event_times(dict(start=first, end=last, timezone=zone))
    with patch.object(calendar, "detached_signature"), patch.object(
        calendar, "encrypt_card", return_value=("data", "sig")
    ) as encrypt, patch.object(calendar, "wrap_session_key"):
        if typed:
            client.create_event("cal", summary="Aria Call", start=start, end=end, rrule=rule)
        else:
            client.save_ical("cal", f"""BEGIN:VCALENDAR
BEGIN:VTIMEZONE
TZID:{zone}
BEGIN:STANDARD
RRULE:FREQ=YEARLY
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:test
SUMMARY:Aria Call
DTSTART;TZID={zone}:{first}
DTEND;TZID={zone}:{last}
RRULE:{rule}
END:VEVENT
END:VCALENDAR""")
        assert "Aria Call" in encrypt.call_args.args[0]
    event = client.api.put.call_args.kwargs["json_body"]["Events"][0]["Event"]
    clear = event["SharedEventContent"][0]["Data"]
    assert "Aria Call" not in clear and "VTIMEZONE" not in clear
    assert f"DTSTART;TZID={zone}:{first}" in clear and f"DTEND;TZID={zone}:{last}" in clear
    assert "RRULE:" + rule in clear and clear.count("RRULE") == 1
    ev = calendar.CalendarEvent("e", int(start.timestamp()), int(end.timestamp()), zone, rrule=rule)
    times = calendar.occurrences(ev, ev.start, ev.start + 363 * 86400)
    assert len(times) == 52
    assert {dt.datetime.fromtimestamp(a, ZoneInfo(zone)).hour for a, b in times} == {18}
    assert {dt.datetime.fromtimestamp(a, ZoneInfo("Asia/Dubai")).hour for a, b in times} == {11, 12}
    assert all(b - a == 3600 for a, b in times)


def test_reject_unsafe_rule_and_invalid_time():
    from protonlite_provider.provider import event_times
    with pytest.raises(ValueError):
        event_times(dict(start="20261004T023000", end="20261004T040000", timezone="Australia/Sydney"))
    for rule in ("FREQ=WEEKLY\nATTENDEE:x", "FREQ=DAILY;INTERVAL=0", "FREQ=SECONDLY"):
        with pytest.raises(ProtonError):
            calendar.validate_rule(rule, None)


@pytest.mark.parametrize("email", ["", "item1.EMAIL;PREF=1:test@example.org\r\n"])
def test_create_imported_card_matches_native_format(email):
    client = ProtonMail(Mock())
    client._user_keys = Mock(return_value=[object()])
    client.api.post.return_value = {"Code": 1001, "Responses": [
        {"Response": {"Code": 1000, "Contact": {"ID": "new"}}}
    ]}
    card = ("BEGIN:VCARD\r\nVERSION:4.0\r\nUID:stable\r\nFN:Test\r\n"
            + email + "TEL:123\r\nEND:VCARD\r\n")
    with patch.object(contacts, "make_cards", return_value=["signed", "encrypted"]) as pack:
        assert client.save_vcard(card) == "new"
        assert pack.call_args.args[:2] == contacts.build_contact_cards(
            name="Test", emails=["test@example.org"] if email else [], phones=["123"], uid="stable"
        )
    client.api.post.assert_called_once_with(
        "/contacts/v4/contacts",
        json_body={"Contacts": [{"Cards": ["signed", "encrypted"]}], "Overwrite": 0, "Labels": 0},
        accept_multiple=True,
    )


@pytest.mark.parametrize("payload,code", [
    ({"Code": 1001, "Responses": [{"Response": {"Code": 2001, "Error": "private", "Contact": {"ID": "bad"}}}]}, 2001),
    ({"Code": 1001, "Responses": []}, None),
    ({"Responses": [{"Response": {"Code": 1000, "Contact": {}}}]}, None),
    ({"Responses": [{"Response": {"Code": "private"}}]}, None),
    ({"Responses": [{"Response": {"Contact": {"ID": "bad/id"}}}]}, None),
    ({"Responses": [{}, {}]}, None),
])
def test_contact_rejection_does_not_leak_or_repeat(payload, code):
    from protonlite.errors import ContactCreateError

    client = ProtonMail(Mock())
    client.api.post.return_value = payload
    with pytest.raises(ContactCreateError) as caught:
        client._post_contact([])
    assert caught.value.code == code
    assert "private" not in str(caught.value)
    client.api.post.assert_called_once()


def test_batch_create_sign_and_export_once_per_key():
    from protonlite import crypto
    from test_send import _make_key

    client = ProtonMail(Mock())
    key = _make_key("fixture@example.invalid")
    client._user_keys = Mock(return_value=[crypto.KeyBundle("k", str(key), b"")])
    vcards = [f"BEGIN:VCARD\nVERSION:4.0\nUID:{i}\nFN:Person\nTEL:{i}\nEND:VCARD" for i in range(5)]
    ids = [f"id{i}" for i in range(5)]
    client.api.post.return_value = {"Code": 1001, "Responses": [
        {"Response": {"Code": 1000, "Contact": {"ID": ident}}} for ident in ids
    ]}
    with patch.object(crypto, "unlocked", wraps=crypto.unlocked) as unlock:
        assert client.create_vcards(vcards) == ids
        assert unlock.call_count == 1
        client.api.post.assert_called_once()
        body = client.api.post.call_args.kwargs["json_body"]
        assert body["Overwrite"] == 0 and len(body["Contacts"]) == 5
        for item in body["Contacts"]:
            public, private = item["Cards"]
            assert "TEL:" not in public["Data"] and "TEL:" not in private["Data"]
            assert public["Signature"] and private["Signature"]
        saved = client.export_vcards(body["Contacts"])
        assert unlock.call_count == 2
        assert all(f"TEL:{i}\r\n" in data and f"UID:{i}\r\n" in data for i, data in enumerate(saved))


def test_batch_reject_invalid_input_and_partial_success():
    client = ProtonMail(Mock())
    card = "BEGIN:VCARD\nVERSION:4.0\nUID:x\nFN:X\nEND:VCARD"
    for items in ([], [card] * 101, [card, card], ["a" * 2097153], [card, "invalid"]):
        with pytest.raises((ValueError, ProtonError)):
            client.create_vcards(items)
    client.api.post.assert_not_called()
    ok = {"Response": {"Code": 1000, "Contact": {"ID": "one"}}}
    for results in ([ok], [ok, ok], [ok, {"Response": {"Code": 2001}}]):
        client.api.post.reset_mock()
        client.api.post.return_value = {"Code": 1001, "Responses": results}
        with pytest.raises(ProtonError):
            client._post_contacts([[], []], contact_import=True)
        client.api.post.assert_called_once()


@pytest.mark.parametrize("method,path", [
    ("GET", "/contacts/v4/contacts/export"),
    ("GET", "/contacts/v4/contacts"),
    ("POST", "/contacts/v4/contacts"),
    ("POST", "/mail/v4/messages"),
])
def test_throttle_delay_reaches_importer_without_replaying(method, path):
    from protonlite.api import ProtonAPI, retry_after_seconds
    from protonlite.errors import APIError

    api = ProtonAPI()
    api._http.request = Mock(return_value=Mock(status_code=429, headers={"Retry-After": "7"}))
    with patch("protonlite.api.time.sleep") as sleep, pytest.raises(APIError) as caught:
        api.request(method, path, json_body={"Overwrite": 0, "Contacts": [{}]},
                    contact_import=True, accept_multiple=True)
    api._http.request.assert_called_once()
    sleep.assert_not_called()
    assert caught.value.status == 429 and caught.value.retry_after == 7
    assert retry_after_seconds(None) == 5
    assert retry_after_seconds("-1") is None
    assert retry_after_seconds("3600") == 3600
    with patch("protonlite.api.time.time", return_value=5):
        assert retry_after_seconds("Thu, 01 Jan 1970 00:00:12 GMT") == 7


def test_parallel_contact_import_groups_are_bounded_and_joined():
    import threading
    from contextlib import nullcontext

    client = ProtonMail(Mock())
    client._user_keys = Mock(return_value=[object()])
    barrier = threading.Barrier(10, timeout=5)
    vcards = [f"BEGIN:VCARD\nVERSION:4.0\nUID:{i}\nFN:Person\nEND:VCARD" for i in range(100)]

    def post(path, json_body, **options):
        assert path == "/contacts/v4/contacts"
        assert json_body["Import"] == 1 and json_body["Overwrite"] == 0
        assert len(json_body["Contacts"]) == 10
        assert options == {"contact_import": True, "accept_multiple": True}
        barrier.wait()
        return {"Responses": [
            {"Response": {"Code": 1000, "Contact": {"ID": row["Cards"]}}}
            for row in json_body["Contacts"]
        ]}

    client.api.post.side_effect = post
    with patch.object(contacts.crypto, "unlocked", return_value=nullcontext(object())), \
         patch.object(contacts, "make_cards", side_effect=lambda public, *a, **kw: public.split("UID:")[1].splitlines()[0]):
        assert client.create_vcards(vcards) == [str(i) for i in range(100)]
    assert client.api.post.call_count == 10


def test_contact_import_timeout_stays_scoped():
    from protonlite.api import ProtonAPI
    from requests.exceptions import ReadTimeout

    api = ProtonAPI(timeout=10)
    api._http.request = Mock(side_effect=[ReadTimeout(), ReadTimeout()])
    with patch("protonlite.api.time.sleep"), pytest.raises(ReadTimeout):
        api.post("/contacts/v4/contacts", json_body={"Overwrite": 0, "Contacts": [{}]},
                 accept_multiple=True, contact_import=True)
    with pytest.raises(ReadTimeout):
        api.get("/contacts/v4/contacts")
    assert [c.kwargs["timeout"] for c in api._http.request.call_args_list] == [
        (10, 45), 10
    ]


def test_one_timed_out_post_preserves_other_acknowledgements():
    from contextlib import nullcontext
    from protonlite.errors import ContactBatchError
    from requests.exceptions import ReadTimeout
    from threading import Barrier

    client = ProtonMail(Mock())
    client._user_keys = Mock(return_value=[object()])
    barrier = Barrier(10, timeout=5)
    vcards = [f"BEGIN:VCARD\nVERSION:4.0\nUID:{i}\nFN:Person\nEND:VCARD" for i in range(100)]

    def post(chunk, **kwargs):
        barrier.wait()
        if chunk[0] == "0":
            raise ReadTimeout("private endpoint")
        return chunk

    client._post_contacts = Mock(side_effect=post)
    with patch.object(contacts.crypto, "unlocked", return_value=nullcontext(object())), \
         patch.object(contacts, "make_cards", side_effect=lambda public, *a, **kw: public.split("UID:")[1].splitlines()[0]), \
         pytest.raises(ContactBatchError) as caught:
        client.create_vcards(vcards)
    assert client._post_contacts.call_count == 10
    assert (caught.value.acknowledged, caught.value.total) == (9, 10)
    assert caught.value.unconfirmed == [1]
    assert caught.value.failure == "ReadTimeout" and "private" not in str(caught.value)


@pytest.mark.parametrize("permanent", [True, False])
def test_group_picks_longest_throttle_but_never_masks_permanent_failure(permanent):
    from contextlib import nullcontext
    from protonlite.errors import ContactBatchError, APIError
    from requests.exceptions import ReadTimeout

    client = ProtonMail(Mock())
    client._user_keys = Mock(return_value=[object()])
    vcards = [f"BEGIN:VCARD\nVERSION:4.0\nUID:{i}\nFN:Person\nEND:VCARD" for i in range(30)]
    client._post_contacts = Mock(side_effect=[
        APIError(429, None, "", retry_after=4), APIError(429, None, "", retry_after=42),
        APIError(403, None, "") if permanent else ReadTimeout(),
    ])
    with patch.object(contacts.crypto, "unlocked", return_value=nullcontext(object())), \
         patch.object(contacts, "make_cards", return_value=[]), pytest.raises(ContactBatchError) as caught:
        client.create_vcards(vcards)
    assert caught.value.status == (403 if permanent else 429)
    assert caught.value.retry_after == (None if permanent else 42)
