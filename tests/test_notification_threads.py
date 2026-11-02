"""Группировка уведомлений по entity_type + entity_id."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from backend.services import notification_service as ns


class _FakeScalars:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _FakeDb:
    def __init__(self, existing=None):
        self.existing = existing
        self.added = []
        self.flushed = 0

    def scalars(self, _q):
        return _FakeScalars(self.existing)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        self.flushed += 1

    def get(self, *_a, **_k):
        return None


def test_notify_creates_new_when_no_unread(monkeypatch) -> None:
    monkeypatch.setattr(ns, "_queue_email_copy", lambda *a, **k: None)
    db = _FakeDb(existing=None)
    uid = uuid4()
    n = ns.notify(db, user_id=uid, ntype="pr.message", title="PR-1: сообщение", body="hi", entity_type="pr", entity_id="abc")
    assert db.added
    assert n is db.added[0]
    assert n.event_count == 1
    assert "сообщение" in n.events


def test_notify_bumps_existing_unread(monkeypatch) -> None:
    monkeypatch.setattr(ns, "_queue_email_copy", lambda *a, **k: None)
    existing = SimpleNamespace(
        type="pr.created",
        title="PR-1 создан",
        body="",
        events='[{"at":"2026-01-01T00:00:00","type":"pr.created","title":"PR-1 создан","body":""}]',
        event_count=1,
        is_read=False,
        updated_at=None,
        entity_type="pr",
        entity_id="abc",
    )
    db = _FakeDb(existing=existing)
    uid = uuid4()
    n = ns.notify(
        db,
        user_id=uid,
        ntype="pr.message",
        title="PR-1: новое сообщение",
        body="ping",
        entity_type="pr",
        entity_id="abc",
    )
    assert n is existing
    assert not db.added
    assert existing.event_count == 2
    assert existing.title == "PR-1: новое сообщение"
    assert existing.is_read is False
    assert existing.updated_at is not None
    events = ns._parse_events(existing.events)
    assert len(events) == 2
    assert events[-1]["body"] == "ping"


def test_notification_to_dict_newest_first() -> None:
    row = SimpleNamespace(
        id=uuid4(),
        type="pr.message",
        title="latest",
        body="b2",
        entity_type="pr",
        entity_id="x",
        is_read=False,
        event_count=2,
        events='[{"at":"t1","type":"a","title":"first","body":"b1"},{"at":"t2","type":"b","title":"latest","body":"b2"}]',
        created_at=None,
        updated_at=None,
    )
    d = ns.notification_to_dict(row)
    assert d["event_count"] == 2
    assert d["events"][0]["title"] == "latest"
    assert d["events"][1]["title"] == "first"
