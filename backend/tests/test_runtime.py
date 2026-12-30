from unittest.mock import Mock

import pytest

from app.repositories.session_preferences import SessionPreferences
from app.runtime.events import Conn, SessionEvents


def test_events_cleanup_and_isolation():
    hub = SessionEvents()
    a, b = Conn(), Conn()
    hub.connect(a)
    hub.connect(b)
    hub.subscribe(a, "one")
    hub.subscribe(a, "one")
    hub.subscribe(a, "two")
    hub.subscribe(b, "two")
    hub.publish("one", {"seq": 1})
    assert b.queue.empty()
    hub.disconnect(a)
    hub.publish("two", {"seq": 2})
    hub.broadcast({"seq": 3})
    assert a.queue.get_nowait() == {"seq": 1}
    assert a.queue.empty()
    assert [b.queue.get_nowait(), b.queue.get_nowait()] == [{"seq": 2}, {"seq": 3}]
    hub.unsubscribe(b, "two")
    assert not hub.subscribers and not a.subs and not b.subs


def test_session_preferences_keep_last_good_snapshot(tmp_path, monkeypatch):
    cfg = Mock(data_dir=tmp_path, model="default", permission_mode="plan")
    prefs = SessionPreferences(cfg)
    prefs.set("s", model="first")
    monkeypatch.setattr("app.repositories.session_preferences.save_json", Mock(side_effect=OSError))
    with pytest.raises(OSError):
        prefs.set("s", model="second")
    assert prefs.get("s") == SessionPreferences(cfg).get("s")
