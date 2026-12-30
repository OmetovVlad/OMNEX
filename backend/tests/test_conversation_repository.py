import json

from app.repositories.conversations import ConversationRepository


def test_history_preserves_custom_fields_and_skips_unreadable_files(tmp_path):
    store = ConversationRepository(tmp_path)
    record = {
        "id": "valid",
        "items": [{"kind": "tool", "input": {"value": 2}}],
        "agents": {"claude": {"sid": "child", "cursor": 2}},
        "active": {"engine": "claude"},
        "unknown": [1, "данные"],
    }
    store.save(record)
    invalid = store.root / "invalid.json"
    invalid.write_bytes(b"{")
    mismatch = store.root / "other.json"
    mismatch.write_text(json.dumps(record))
    assert list(store.load()) == [record]
    assert invalid.read_bytes() == b"{"
    assert not list(store.root.glob("*.tmp"))
