import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from http.server import ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.request import Request, urlopen

import bot
import sync_api
import web_store


BASE = "https://s3.todus.cu/stream"


def _run_async_test(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))
    return wrapper


def _owned_url(user_id, name):
    return f"{BASE}/users/df/{user_id}/{name}"


def _history(monkeypatch, tmp_path, rows):
    path = tmp_path / "task_history.json"
    monkeypatch.setattr(bot, "HISTORY_DATA_FILE", str(path))
    bot._save_json(str(path), rows)
    return path


def _deliveries(monkeypatch, tmp_path):
    path = tmp_path / "sync_app.json"
    monkeypatch.setattr(sync_api, "STATE_FILE", path)
    sync_api._write(sync_api._default_state())
    return path


def test_concurrent_todus_sent_message_registration_does_not_lose_ids(monkeypatch, tmp_path):
    path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(path))
    count = 120

    def record(index):
        bot.record_todus_sent_message("5350911221", f"message-{index}", 42, f"task-{index}")

    with ThreadPoolExecutor(max_workers=12) as executor:
        list(executor.map(record, range(count)))

    rows = bot._load_json(str(path))["messages"]
    assert len(rows) == count
    assert {row["message_id"] for row in rows} == {f"message-{index}" for index in range(count)}


@_run_async_test
async def test_personal_clear_deletes_task_history_and_delivery_parts_then_clears_both(monkeypatch, tmp_path):
    first, second = _owned_url(42, "part%20one.bin"), _owned_url(42, "part-two.bin")
    _history(monkeypatch, tmp_path, {"42": [{"task_id": "t1", "urls": [first], "filename": "f"}]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "t1", "f", 10, [first, second])
    deleted = []
    monkeypatch.setattr(bot, "delete_from_todus_s3", deleted.append)

    total, removed, ok = await bot.clear_personal_cloud_history(42)

    assert (total, removed, ok) == (2, 2, True)
    assert set(deleted) == {first, second}
    assert bot.all_task_history() == {}
    assert sync_api.deliveries_for_user(42) == []


@_run_async_test
async def test_personal_clear_includes_completed_jobs_still_in_memory(monkeypatch, tmp_path):
    url = _owned_url(42, "job-part.bin")
    _history(monkeypatch, tmp_path, {})
    _deliveries(monkeypatch, tmp_path)
    job = SimpleNamespace(task_id="job-task", user_id=42, state="done", part_urls={0: url})
    manager = SimpleNamespace(lock=asyncio.Lock(), jobs={"job-task": job})
    application = SimpleNamespace(bot_data={"task_queue": manager})
    deleted = []
    monkeypatch.setattr(bot, "delete_from_todus_s3", deleted.append)

    total, removed, ok = await bot.clear_personal_cloud_history(42, application)

    assert (total, removed, ok) == (1, 1, True)
    assert deleted == [url]
    assert job.part_urls == {}


@_run_async_test
async def test_personal_clear_rejects_foreign_delivery_url_without_remote_or_store_changes(monkeypatch, tmp_path):
    foreign = _owned_url(41, "foreign.bin")
    _history(monkeypatch, tmp_path, {"42": [{"task_id": "t1", "urls": [_owned_url(42, "mine.bin")]}]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "t1", "f", 10, [foreign])
    deleted = []
    monkeypatch.setattr(bot, "delete_from_todus_s3", deleted.append)

    _, _, ok = await bot.clear_personal_cloud_history(42)

    assert not ok
    assert deleted == []
    assert bot.all_task_history()["42"]
    assert sync_api.deliveries_for_user(42)


@_run_async_test
async def test_personal_clear_remote_failure_keeps_both_stores(monkeypatch, tmp_path):
    part = _owned_url(42, "part.bin")
    _history(monkeypatch, tmp_path, {"42": [{"task_id": "t1", "urls": [part]}]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "t1", "f", 10, [part])

    def fail(_url):
        raise RuntimeError("mock remote failure")

    monkeypatch.setattr(bot, "delete_from_todus_s3", fail)
    _, _, ok = await bot.clear_personal_cloud_history(42)

    assert not ok
    assert bot.all_task_history()["42"]
    assert sync_api.deliveries_for_user(42)


@_run_async_test
async def test_app_deletes_only_registered_todus_messages_for_owned_delivery(monkeypatch, tmp_path):
    _history(monkeypatch, tmp_path, {"42": [
        {"task_id": "native-task", "urls": ["https://media.todus.cu/file/a"], "state": "done"},
        {"task_id": "keep-task", "urls": ["https://media.todus.cu/file/b"], "state": "done"},
    ]})
    _deliveries(monkeypatch, tmp_path)
    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sync_api.record_delivery(
        42, "native-task", "a.bin", 10, ["https://media.todus.cu/file/a"],
        storage_backend="todus_native", remote_delete_supported=True,
    )
    bot._save_json(str(sent_path), {"messages": [
        {"target": "5350911221", "message_id": "msg-owned", "user_id": 42, "task_id": "native-task"},
        {"target": "5350911221", "message_id": "msg-other-task", "user_id": 42, "task_id": "keep-task"},
        {"target": "5350999999", "message_id": "msg-other-user", "user_id": 43, "task_id": "native-task"},
    ]})
    monkeypatch.setattr(bot, "get_user_todus_number", lambda user_id: "5350911221" if user_id == 42 else "")
    class FakeToDusClient:
        def __init__(self):
            self.deleted = []
        def delete_message(self, target, message_id):
            self.deleted.append((target, message_id))
    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda: client)
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args: None)
    application = SimpleNamespace(bot_data={"task_queue": None})

    payload, status = await bot.sync_app_task_request(
        application, "delete_delivery", 42, {"task_id": "native-task"},
    )

    assert status == 200
    assert payload["deleted_parts"] == 1
    assert client.deleted == [("5350911221", "msg-owned")]
    assert sync_api.deliveries_for_user(42) == []
    assert bot.all_task_history()["42"] == [{
        "task_id": "keep-task", "urls": ["https://media.todus.cu/file/b"], "state": "done",
    }]
    assert bot._load_json(str(sent_path))["messages"] == [
        {"target": "5350911221", "message_id": "msg-other-task", "user_id": 42, "task_id": "keep-task"},
        {"target": "5350999999", "message_id": "msg-other-user", "user_id": 43, "task_id": "native-task"},
    ]


@_run_async_test
async def test_app_deletes_delivery_from_its_recorded_todus_phone_after_user_changes_account(monkeypatch, tmp_path):
    old_target = "5350911221"
    _history(monkeypatch, tmp_path, {})
    _deliveries(monkeypatch, tmp_path)
    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sync_api.record_delivery(
        42, "old-phone-task", "old-phone.bin", 10, ["https://media.todus.cu/file/old-phone"],
        storage_backend="todus_native", remote_delete_supported=True,
    )
    bot.record_todus_sent_message(old_target, "old-phone-message", 42, "old-phone-task")
    monkeypatch.setattr(bot, "get_user_todus_number", lambda _user_id: "5350888777")

    class FakeToDusClient:
        def __init__(self):
            self.deleted = []
        def delete_message(self, target, message_id):
            self.deleted.append((target, message_id))

    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda: client)
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args: None)

    payload, status = await bot.sync_app_task_request(
        SimpleNamespace(bot_data={"task_queue": None}), "delete_delivery", 42,
        {"task_id": "old-phone-task"},
    )

    assert status == 200
    assert client.deleted == [(old_target, "old-phone-message")]
    assert sync_api.deliveries_for_user(42) == []


@_run_async_test
async def test_app_preserves_legacy_delivery_when_message_registry_is_incomplete(monkeypatch, tmp_path):
    _history(monkeypatch, tmp_path, {})
    _deliveries(monkeypatch, tmp_path)
    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sync_api.record_delivery(
        42, "partial-task", "partial.bin", 20,
        ["https://media.todus.cu/file/part-one", "https://media.todus.cu/file/part-two"],
        storage_backend="todus_native", remote_delete_supported=False,
    )
    bot.record_todus_sent_message("5350911221", "known-message", 42, "partial-task")
    monkeypatch.setattr(bot, "get_user_todus_number", lambda _user_id: "5350911221")

    class FakeToDusClient:
        def __init__(self):
            self.deleted = []
        def delete_message(self, target, message_id):
            self.deleted.append((target, message_id))

    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda: client)
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args: None)

    payload, status = await bot.sync_app_task_request(
        SimpleNamespace(bot_data={"task_queue": None}), "delete_delivery", 42,
        {"task_id": "partial-task"},
    )

    assert status == 409
    assert payload["error"] == "delivery_messages_incomplete"
    assert client.deleted == []
    assert len(sync_api.deliveries_for_user(42)) == 1


@_run_async_test
async def test_app_deletes_legacy_native_delivery_when_capability_flag_is_stale(monkeypatch, tmp_path):
    part = "https://media.todus.cu/file/native-part"
    _history(monkeypatch, tmp_path, {})
    _deliveries(monkeypatch, tmp_path)
    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sync_api.record_delivery(
        42, "native-task", "native.bin", 10, [part],
        storage_backend="todus_native", remote_delete_supported=False,
    )
    bot._save_json(str(sent_path), {"messages": [
        {"target": "5350911221", "message_id": "msg-native", "user_id": 42, "task_id": "native-task"},
    ]})
    monkeypatch.setattr(bot, "get_user_todus_number", lambda user_id: "5350911221" if user_id == 42 else "")
    class FakeToDusClient:
        def delete_message(self, target, message_id):
            return None
    monkeypatch.setattr(bot, "get_todus_client", lambda: FakeToDusClient())
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args: None)

    payload, status = await bot.sync_app_task_request(
        SimpleNamespace(bot_data={"task_queue": None}), "delete_delivery", 42, {"task_id": "native-task"},
    )

    assert status == 200
    assert payload["deleted_parts"] == 1
    assert sync_api.deliveries_for_user(42) == []


@_run_async_test
async def test_app_delete_delivery_relogs_and_retries_after_todus_session_error(monkeypatch, tmp_path):
    part = "https://media.todus.cu/file/native-part"
    _history(monkeypatch, tmp_path, {})
    _deliveries(monkeypatch, tmp_path)
    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sync_api.record_delivery(
        42, "native-task", "native.bin", 10, [part],
        storage_backend="todus_native", remote_delete_supported=True,
    )
    bot._save_json(str(sent_path), {"messages": [
        {"target": "5350911221", "message_id": "msg-native", "user_id": 42, "task_id": "native-task"},
    ]})
    monkeypatch.setattr(bot, "get_user_todus_number", lambda user_id: "5350911221" if user_id == 42 else "")
    calls = []

    class ExpiredSession:
        def delete_message(self, _target, _message_id):
            raise RuntimeError("expired ToDus session")

    class RefreshedSession:
        def __init__(self):
            self.deleted = []
        def delete_message(self, target, message_id):
            self.deleted.append((target, message_id))

    refreshed = RefreshedSession()
    def get_client(force_relogin=False):
        calls.append(force_relogin)
        return refreshed if force_relogin else ExpiredSession()

    monkeypatch.setattr(bot, "get_todus_client", get_client)
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args: None)
    application = SimpleNamespace(bot_data={"task_queue": None})

    payload, status = await bot.sync_app_task_request(
        application, "delete_delivery", 42, {"task_id": "native-task"},
    )

    assert status == 200
    assert payload["deleted_parts"] == 1
    assert calls == [False, True]
    assert refreshed.deleted == [("5350911221", "msg-native")]
    assert sync_api.deliveries_for_user(42) == []


@_run_async_test
async def test_app_clear_cloud_deletes_native_todus_messages_and_registry(monkeypatch, tmp_path):
    part = "https://media.todus.cu/file/native-part"
    _history(monkeypatch, tmp_path, {"42": [{
        "task_id": "native-task", "urls": [part], "state": "done",
    }]})
    _deliveries(monkeypatch, tmp_path)
    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sync_api.record_delivery(
        42, "native-task", "native.bin", 10, [part],
        storage_backend="todus_native", remote_delete_supported=True,
    )
    bot._save_json(str(sent_path), {"messages": [
        {"target": "5350911221", "message_id": "msg-native", "user_id": 42, "task_id": "native-task"},
        {"target": "5350999999", "message_id": "msg-foreign", "user_id": 43, "task_id": "native-task"},
    ]})
    monkeypatch.setattr(bot, "get_user_todus_number", lambda user_id: "5350911221" if user_id == 42 else "")
    class FakeToDusClient:
        def __init__(self):
            self.deleted = []
        def delete_message(self, target, message_id):
            self.deleted.append((target, message_id))
    client = FakeToDusClient()
    monkeypatch.setattr(bot, "get_todus_client", lambda: client)
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args: None)
    deleted_s3 = []
    monkeypatch.setattr(bot, "delete_from_todus_s3", deleted_s3.append)
    application = SimpleNamespace(bot_data={"task_queue": None})

    payload, status = await bot.sync_app_task_request(application, "clear_cloud", 42, {})

    assert status == 200
    assert payload["deleted_files"] == 1
    assert client.deleted == [("5350911221", "msg-native")]
    assert deleted_s3 == []
    assert bot.all_task_history() == {}
    assert sync_api.deliveries_for_user(42) == []
    assert bot._load_json(str(sent_path))["messages"] == [
        {"target": "5350999999", "message_id": "msg-foreign", "user_id": 43, "task_id": "native-task"},
    ]


@_run_async_test
async def test_global_clear_includes_history_deliveries_and_completed_job_parts(monkeypatch, tmp_path):
    history_url = _owned_url(42, "history.bin")
    delivery_url = _owned_url(42, "delivery.bin")
    job_url = _owned_url(43, "job.bin")
    _history(monkeypatch, tmp_path, {"42": [{"task_id": "t1", "urls": [history_url]}]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "t1", "f", 10, [delivery_url])
    job = SimpleNamespace(state="done", user_id=43, part_urls={0: job_url})
    app = SimpleNamespace(bot_data={"task_queue": SimpleNamespace(jobs={"t2": job})})
    deleted = []
    monkeypatch.setattr(bot, "delete_from_todus_s3", deleted.append)

    total, removed, failed, affected = await bot.clear_all_registered_cloud_files(app)

    assert (total, removed, failed, affected) == (3, 3, 0, 1)
    assert set(deleted) == {history_url, delivery_url, job_url}
    assert bot.all_task_history() == {}
    assert sync_api.all_deliveries_snapshot() == {}
    assert job.part_urls == {}


@_run_async_test
async def test_global_remote_failure_preserves_task_delivery_and_job_references(monkeypatch, tmp_path):
    history_url = _owned_url(42, "history.bin")
    delivery_url = _owned_url(42, "delivery.bin")
    job_url = _owned_url(43, "job.bin")
    _history(monkeypatch, tmp_path, {"42": [{"task_id": "t1", "urls": [history_url]}]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "t1", "f", 10, [delivery_url])
    delivery_rows = sync_api.all_deliveries_snapshot()
    job = SimpleNamespace(state="done", user_id=43, part_urls={0: job_url})
    app = SimpleNamespace(bot_data={"task_queue": SimpleNamespace(jobs={"t2": job})})

    def fail(url):
        if url == delivery_url:
            raise RuntimeError("mock remote failure")

    monkeypatch.setattr(bot, "delete_from_todus_s3", fail)
    total, deleted, failed, affected = await bot.clear_all_registered_cloud_files(app)

    assert total == 3 and deleted == 2 and failed == 1 and affected == 0
    assert bot.all_task_history()["42"]
    assert sync_api.all_deliveries_snapshot() == delivery_rows
    assert job.part_urls == {0: job_url}


def test_global_delivery_clear_uses_expected_snapshot_and_preserves_new_rows(monkeypatch, tmp_path):
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "old", "f", 1, [_owned_url(42, "old.bin")], storage_backend="s3")
    snapshot = sync_api.all_deliveries_snapshot()
    sync_api.record_delivery(43, "new", "f", 1, [_owned_url(43, "new.bin")], storage_backend="s3")

    assert sync_api.clear_all_deliveries(snapshot) is None
    assert set(sync_api.all_deliveries_snapshot()) == {"42", "43"}


def test_android_delivery_delete_post_endpoint_uses_bearer_token_and_never_real_s3(monkeypatch, tmp_path):
    _deliveries(monkeypatch, tmp_path)
    url = _owned_url(42, "part.bin")
    sync_api.record_delivery(42, "endpoint-task", "f", 10, [url], storage_backend="s3")
    monkeypatch.setattr(sync_api, "user_id_for_token", lambda token: 42 if token == "app-token" else None)
    deleted = []
    monkeypatch.setattr(web_store, "delete_from_todus_s3", deleted.append)
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_store.StoreHandler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    request = Request(
        f"http://127.0.0.1:{server.server_port}/api/app/deliveries/delete",
        data=json.dumps({"task_id": "endpoint-task"}).encode(),
        headers={"Authorization": "Bearer app-token", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=3) as response:
            payload = json.loads(response.read())
            assert response.status == 200
        assert payload == {"ok": True, "task_id": "endpoint-task", "deleted_parts": 1}
        assert deleted == [url]
        assert sync_api.deliveries_for_user(42) == []
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


@_run_async_test
async def test_job_cloud_delete_callback_keeps_references_when_remote_delete_fails(monkeypatch, tmp_path):
    url = _owned_url(42, "job-part.bin")
    _history(monkeypatch, tmp_path, {"42": [{"task_id": "job-task", "urls": [url]}]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(42, "job-task", "f", 10, [url], storage_backend="s3")
    job = SimpleNamespace(
        task_id="job-task", user_id=42, state="done", part_urls={0: url},
        chat_id=42, error=None,
        set_state=lambda state: setattr(job, "state", state),
    )
    manager = SimpleNamespace(jobs={"job-task": job})
    user = SimpleNamespace(id=42)
    query = SimpleNamespace(data="j:job-task:cloud_delete", message=object(), answer=AsyncMock())
    update = SimpleNamespace(callback_query=query, effective_user=user)
    context = SimpleNamespace(application=SimpleNamespace(bot_data={"task_queue": manager}),
                               user_data={}, bot=object())
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "is_user_blocked", lambda _user_id: False)
    monkeypatch.setattr(bot, "register_user", lambda _user: None)
    monkeypatch.setattr(bot, "user_has_required_memberships", AsyncMock(return_value=True))
    monkeypatch.setattr(bot, "delete_from_todus_s3", lambda _url: (_ for _ in ()).throw(RuntimeError("failed")))

    await bot.button_callback(update, context)

    assert job.part_urls == {0: url}
    assert job.state == "done"
    assert bot.all_task_history()["42"]
    assert sync_api.deliveries_for_user(42)
    query.answer.assert_awaited()



def _prepare_app_delivery(monkeypatch, tmp_path, *, age_hours=13, kind="app_download",
                          task_id="apk-task", message_count=1, duplicate_message=False):
    from datetime import datetime, timedelta, timezone

    user_id = 42
    now = time.time()
    history_url = _owned_url(user_id, "apk-part.bin")
    _history(monkeypatch, tmp_path, {str(user_id): [{
        "task_id": task_id, "urls": [history_url], "filename": "apk-part.bin",
    }]})
    _deliveries(monkeypatch, tmp_path)
    sync_api.record_delivery(
        user_id, task_id, "apk-part.bin", 10, [history_url],
        storage_backend="todus_native", remote_delete_supported=True, kind=kind,
    )
    state = sync_api._read()
    state["deliveries"][str(user_id)][0]["created_at"] = int(now - age_hours * 60 * 60)
    sync_api._write(state)

    sent_path = tmp_path / "todus_sent_messages.json"
    monkeypatch.setattr(bot, "TODUS_SENT_MESSAGES_FILE", str(sent_path))
    sent_at = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat()
    messages = [
        {"target": "5350911221", "message_id": f"apk-message-{index}",
         "user_id": user_id, "task_id": task_id, "sent_at": sent_at}
        for index in range(message_count)
    ]
    if duplicate_message and messages:
        messages.append(dict(messages[0]))
    bot._save_json(str(sent_path), {"messages": messages})
    return user_id, task_id, messages


@_run_async_test
async def test_auto_cleanup_deletes_only_old_exact_apk_todus_delivery(monkeypatch, tmp_path):
    user_id, task_id, messages = _prepare_app_delivery(monkeypatch, tmp_path)
    delete_calls = []
    monkeypatch.setattr(bot, "delete_todus_messages_for_delivery",
                        lambda owner, task, **kwargs: (delete_calls.append((owner, task, kwargs)) or
                                                       (len(messages), len(messages), True)))
    monkeypatch.setattr(bot, "schedule_data_backup", lambda *_args, **_kwargs: None)
    application = SimpleNamespace(bot_data={})

    checked, deleted, skipped, failed = await bot.cleanup_expired_app_todus_deliveries(application)

    assert (checked, deleted, skipped, failed) == (1, 1, 0, 0)
    assert delete_calls == [(user_id, task_id, {"forget_on_success": False})]
    assert sync_api.deliveries_for_user(user_id) == []
    assert bot.all_task_history() == {}
    assert bot._load_json(str(bot.TODUS_SENT_MESSAGES_FILE))["messages"] == []


@_run_async_test
async def test_auto_cleanup_skips_recent_and_non_apk_deliveries(monkeypatch, tmp_path):
    _prepare_app_delivery(monkeypatch, tmp_path, age_hours=11)
    result = await bot.cleanup_expired_app_todus_deliveries(SimpleNamespace(bot_data={}))
    assert result == (1, 0, 1, 0)
    assert sync_api.deliveries_for_user(42)

    _prepare_app_delivery(monkeypatch, tmp_path, age_hours=13, kind="bot_delivery")
    delete_calls = []
    monkeypatch.setattr(bot, "delete_todus_messages_for_delivery",
                        lambda *args, **kwargs: delete_calls.append((args, kwargs)))
    checked, deleted, skipped, failed = await bot.cleanup_expired_app_todus_deliveries(
        SimpleNamespace(bot_data={}),
    )
    assert (checked, deleted, skipped, failed) == (0, 0, 0, 0)
    assert delete_calls == []
    assert sync_api.deliveries_for_user(42)


@_run_async_test
async def test_auto_cleanup_skips_incomplete_or_ambiguous_message_association(monkeypatch, tmp_path):
    _prepare_app_delivery(monkeypatch, tmp_path, message_count=0)
    delete_calls = []
    monkeypatch.setattr(bot, "delete_todus_messages_for_delivery",
                        lambda *args, **kwargs: delete_calls.append((args, kwargs)))
    checked, deleted, skipped, failed = await bot.cleanup_expired_app_todus_deliveries(
        SimpleNamespace(bot_data={}),
    )
    assert (checked, deleted, skipped, failed) == (1, 0, 1, 0)
    assert delete_calls == []
    assert sync_api.deliveries_for_user(42)

    _prepare_app_delivery(monkeypatch, tmp_path, duplicate_message=True)
    checked, deleted, skipped, failed = await bot.cleanup_expired_app_todus_deliveries(
        SimpleNamespace(bot_data={}),
    )
    assert (checked, deleted, skipped, failed) == (1, 0, 1, 0)
    assert sync_api.deliveries_for_user(42)


@_run_async_test
async def test_auto_cleanup_remote_partial_failure_preserves_all_delivery_references(monkeypatch, tmp_path):
    user_id, task_id, messages = _prepare_app_delivery(monkeypatch, tmp_path, message_count=2)
    parts = ["https://s3.todus.cu/stream/users/df/42/part-1.bin",
             "https://s3.todus.cu/stream/users/df/42/part-2.bin"]
    state = sync_api._read()
    state["deliveries"][str(user_id)][0]["parts"] = parts
    sync_api._write(state)
    expected_delivery = sync_api.delivery_for_user(user_id, task_id)
    expected_history = bot.all_task_history()
    expected_messages = bot._load_json(str(bot.TODUS_SENT_MESSAGES_FILE))["messages"]
    monkeypatch.setattr(bot, "delete_todus_messages_for_delivery",
                        lambda *_args, **_kwargs: (2, 1, False))

    checked, deleted, skipped, failed = await bot.cleanup_expired_app_todus_deliveries(
        SimpleNamespace(bot_data={}),
    )

    assert (checked, deleted, skipped, failed) == (1, 0, 0, 1)
    assert sync_api.delivery_for_user(user_id, task_id) == expected_delivery
    assert bot.all_task_history() == expected_history
    assert bot._load_json(str(bot.TODUS_SENT_MESSAGES_FILE))["messages"] == expected_messages
