from datetime import datetime, timezone

import bot
import sync_api


class FakeToDusClient:
    def __init__(self):
        self.deleted = []

    def delete_message(self, target, message_id):
        self.deleted.append((target, message_id))


def _prepare_delivery(monkeypatch, tmp_path, task_id, parts, expires_at):
    monkeypatch.setattr(sync_api, "STATE_FILE", tmp_path / "sync_app.json")
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(tmp_path / "todus_sent_messages.json"))
    monkeypatch.setattr(bot, "HISTORY_DATA_FILE", str(tmp_path / "task_history.json"))
    urls = [f"https://media.todus.cu/file/{task_id}-{index}" for index in range(parts)]
    sync_api.record_delivery(
        42, task_id, "archivo.bin", 100, urls,
        storage_backend="todus_native", remote_delete_supported=True,
        expires_at=expires_at,
    )
    for index in range(parts):
        bot.record_todus_sent_message("5350911221", f"{task_id}-message-{index}", 42, task_id)
    bot._save_json(str(tmp_path / "task_history.json"), {
        "42": [{
            "task_id": task_id,
            "filename": "archivo.bin",
            "urls": urls,
            "storage_backend": "todus_native",
            "expires_at": datetime.fromtimestamp(expires_at, timezone.utc).isoformat(),
        }],
    })
    return urls


def test_native_delivery_is_kept_until_exact_expiry_then_removed_everywhere(monkeypatch, tmp_path):
    expiry = 2_000_000_000
    _prepare_delivery(monkeypatch, tmp_path, "exact-task", 1, expiry)
    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda **_kwargs: client)

    before = bot.cleanup_todus_sent_messages(datetime.fromtimestamp(expiry - 1, timezone.utc))
    assert before == (0, 0, 0)
    assert client.deleted == []
    assert sync_api.delivery_for_user(42, "exact-task") is not None

    at_expiry = bot.cleanup_todus_sent_messages(datetime.fromtimestamp(expiry, timezone.utc))
    assert at_expiry == (1, 1, 0)
    assert client.deleted == [("5350911221", "exact-task-message-0")]
    assert sync_api.delivery_for_user(42, "exact-task") is None
    assert bot.all_task_history() == {}
    assert bot._load_json(bot.TODUS_SENT_MESSAGES_FILE)["messages"] == []


def test_multipart_partial_remote_failure_keeps_rows_and_retries_only_failed_part(monkeypatch, tmp_path):
    expiry = 1
    _prepare_delivery(monkeypatch, tmp_path, "multipart-task", 2, expiry)
    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda **_kwargs: client)
    attempts = []
    fail_once = {"multipart-task-message-1": True}

    def delete_with_retry(current_client, target, message_id, _task_id):
        attempts.append(message_id)
        if fail_once.get(message_id):
            fail_once[message_id] = False
            return False, current_client
        current_client.delete_message(target, message_id)
        return True, current_client

    monkeypatch.setattr(bot, "_delete_todus_message_with_retry", delete_with_retry)
    now = datetime.fromtimestamp(expiry, timezone.utc)

    first = bot.cleanup_todus_sent_messages(now)
    assert first == (2, 1, 1)
    assert sync_api.delivery_for_user(42, "multipart-task") is not None
    assert len(bot.all_task_history()["42"]) == 1
    saved = bot._load_json(bot.TODUS_SENT_MESSAGES_FILE)["messages"]
    assert saved[0]["deleted_at"]
    assert not saved[1].get("deleted_at")

    second = bot.cleanup_todus_sent_messages(now)
    assert second == (2, 1, 0)
    assert attempts == ["multipart-task-message-0", "multipart-task-message-1", "multipart-task-message-1"]
    assert client.deleted == [
        ("5350911221", "multipart-task-message-0"),
        ("5350911221", "multipart-task-message-1"),
    ]
    assert sync_api.delivery_for_user(42, "multipart-task") is None
    assert bot.all_task_history() == {}
    assert bot._load_json(bot.TODUS_SENT_MESSAGES_FILE)["messages"] == []


def test_expired_delivery_with_incomplete_message_registry_is_preserved(monkeypatch, tmp_path):
    _prepare_delivery(monkeypatch, tmp_path, "incomplete-task", 2, 1)
    sent_path = bot.TODUS_SENT_MESSAGES_FILE
    rows = bot._load_json(sent_path)["messages"]
    bot._save_json(sent_path, {"messages": rows[:1]})
    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda **_kwargs: client)

    total, deleted, failed = bot.cleanup_todus_sent_messages(datetime.fromtimestamp(2, timezone.utc))

    assert (total, deleted) == (1, 0)
    assert failed >= 1
    assert client.deleted == []
    assert sync_api.delivery_for_user(42, "incomplete-task") is not None
    assert bot.all_task_history()["42"]
