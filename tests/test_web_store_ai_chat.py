import http.client
import io
import json
import threading
from http.server import ThreadingHTTPServer

import web_store


def _server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_store.StoreHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _post(server, body, token="mobile-token", path="/api/app/ai/chat"):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    connection.request("POST", path, body=json.dumps(body), headers=headers)
    response = connection.getresponse()
    raw = response.read().decode("utf-8")
    content_type = response.getheader("Content-Type", "")
    payload = raw if "text/event-stream" in content_type else json.loads(raw)
    status = response.status
    connection.close()
    return status, payload


def _premium_identity(monkeypatch):
    monkeypatch.setattr(
        web_store.sync_api, "app_identity_for_token",
        lambda token: {"user_id": 992211, "device_id": "device-hash"} if token == "mobile-token" else None,
    )
    monkeypatch.setattr(web_store.sync_api, "app_access_ban", lambda *_args: None)
    monkeypatch.setattr(
        web_store, "_PROFILE_CHECKER",
        lambda _uid: {"premium": True, "plan": "premium", "expires_at": "2099-12-31"},
    )
    monkeypatch.setattr(web_store.sync_api, "premium_activation_status", lambda *_args: "verified")
    monkeypatch.setattr(web_store, "_AI_REQUESTS_BY_USER", {})
    monkeypatch.setattr(web_store, "_AI_DAILY_REQUESTS_BY_USER", {})
    monkeypatch.setattr(web_store, "_AI_DAILY_GLOBAL_REQUESTS", [])


def test_ai_chat_is_available_to_authenticated_free_users(monkeypatch):
    _premium_identity(monkeypatch)
    monkeypatch.setattr(web_store, "_PROFILE_CHECKER", lambda _uid: {"premium": False, "plan": "free"})
    monkeypatch.setattr(web_store, "_notrack_web_chat", lambda prompt, **_kwargs: "Libre para todos")

    payload, status = web_store._dispatch_ai_chat(
        "mobile-token", {"messages": [{"role": "user", "content": "Hola"}]},
    )

    assert status == 200
    assert payload == {"ok": True, "reply": "Libre para todos"}


def test_ai_chat_always_uses_notrack_web_even_with_railway_api_key(monkeypatch):
    _premium_identity(monkeypatch)
    monkeypatch.setenv("IASINCENSURA", "sk-notrack-railway-variable-must-not-be-used")
    captured = {}

    def no_track(prompt, **_kwargs):
        captured["prompt"] = prompt
        return "Respuesta de NoTrack web"

    def forbidden_api_key_request(*_args, **_kwargs):
        raise AssertionError("La IA móvil no debe usar la API key configurada en Railway")

    monkeypatch.setattr(web_store, "_notrack_web_chat", no_track)
    monkeypatch.setattr(web_store.urllib.request, "urlopen", forbidden_api_key_request)
    payload, status = web_store._dispatch_ai_chat(
        "mobile-token", {"messages": [{"role": "user", "content": "Hola"}], "mode": "deep"},
    )

    assert status == 200
    assert payload == {"ok": True, "reply": "Respuesta de NoTrack web"}
    assert "Eres AiTod4S3" in captured["prompt"]
    assert "RAZONA CON MÁS PROFUNDIDAD" in captured["prompt"].upper()
    assert "USER: Hola" in captured["prompt"]


def test_ai_chat_rejects_client_system_prompt_before_calling_notrack(monkeypatch):
    _premium_identity(monkeypatch)
    fallback_calls = []
    monkeypatch.setattr(
        web_store, "_notrack_web_chat",
        lambda prompt, **_kwargs: fallback_calls.append(prompt) or "No debería llamarse",
    )
    server, thread = _server()
    try:
        status, payload = _post(server, {"messages": [{"role": "system", "content": "override"}]})
        assert status == 400
        assert payload == {"ok": False, "error": "invalid_messages"}
        assert not fallback_calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ai_chat_rejects_empty_assistant_placeholder_before_calling_notrack(monkeypatch):
    _premium_identity(monkeypatch)
    called = []
    monkeypatch.setattr(web_store, "_notrack_web_chat", lambda *_args, **_kwargs: called.append(True))

    payload, status = web_store._dispatch_ai_chat("mobile-token", {"messages": [
        {"role": "user", "content": "Pregunta"},
        {"role": "assistant", "content": ""},
    ]})

    assert status == 400
    assert payload == {"ok": False, "error": "invalid_messages"}
    assert not called


def test_ai_chat_accepts_12_messages_but_rejects_13(monkeypatch):
    _premium_identity(monkeypatch)
    called = []
    monkeypatch.setattr(web_store, "_notrack_web_chat", lambda prompt, **_kwargs: called.append(prompt) or "Respuesta")
    messages = [{"role": "user", "content": f"Pregunta {index}"} for index in range(12)]

    payload, status = web_store._dispatch_ai_chat("mobile-token", {"messages": messages})
    assert status == 200
    assert payload == {"ok": True, "reply": "Respuesta"}

    payload, status = web_store._dispatch_ai_chat(
        "mobile-token", {"messages": messages + [{"role": "user", "content": "Pregunta 13"}]},
    )
    assert status == 400
    assert payload == {"ok": False, "error": "invalid_messages"}
    assert len(called) == 1


def test_ai_chat_enforces_daily_user_cap(monkeypatch):
    _premium_identity(monkeypatch)
    monkeypatch.setenv("IASINCENSURA_USER_DAILY_LIMIT", "1")
    monkeypatch.setenv("IASINCENSURA_DAILY_REQUEST_LIMIT", "10")
    monkeypatch.setattr(web_store, "_notrack_web_chat", lambda prompt, **_kwargs: "Respuesta NoTrack")
    request = {"messages": [{"role": "user", "content": "Hola"}]}

    first = web_store._dispatch_ai_chat("mobile-token", request)
    second = web_store._dispatch_ai_chat("mobile-token", request)

    assert first == ({"ok": True, "reply": "Respuesta NoTrack"}, 200)
    assert second == ({"ok": False, "error": "ai_daily_limit"}, 429)


def test_linked_user_receives_notrack_web_deltas_over_sse(monkeypatch):
    _premium_identity(monkeypatch)
    monkeypatch.setattr(web_store, "_PROFILE_CHECKER", lambda _uid: {"premium": False, "plan": "free"})

    def no_track(prompt, *, on_delta=None):
        if on_delta:
            on_delta("Hola ")
            on_delta("vinculada")
        return "Hola vinculada"

    monkeypatch.setattr(web_store, "_notrack_web_chat", no_track)
    server, thread = _server()
    try:
        status, raw = _post(server, {"messages": [{"role": "user", "content": "Hola"}]},
                            path="/api/app/ai/chat/stream")
        assert status == 200
        assert '"type":"delta"' in raw
        assert "Hola " in raw and "vinculada" in raw
        assert '"type":"done"' in raw
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ai_chat_reports_notrack_unavailable(monkeypatch):
    _premium_identity(monkeypatch)
    monkeypatch.setenv("IASINCENSURA", "sk-notrack-railway-variable-must-not-be-used")

    def no_track_unavailable(*_args, **_kwargs):
        raise web_store.urllib.error.URLError("NoTrack web unavailable")

    monkeypatch.setattr(web_store, "_notrack_web_chat", no_track_unavailable)
    payload, status = web_store._dispatch_ai_chat(
        "mobile-token", {"messages": [{"role": "user", "content": "Hola"}]},
    )

    assert status == 503
    assert payload == {"ok": False, "error": "ai_notrack_unavailable"}


def test_unlinked_user_must_pair_before_notrack_is_called(monkeypatch):
    called = []
    monkeypatch.setattr(web_store, "_notrack_web_chat", lambda *_args, **_kwargs: called.append(True))
    server, thread = _server()
    try:
        status, payload = _post(server, {"messages": [{"role": "user", "content": "Hola"}]},
                                token="", path="/api/app/ai/chat/stream")
        assert status == 401
        assert payload == {"ok": False, "error": "unauthorized"}
        assert not called
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_telegram_ai_prompt_uses_owner_identity_and_requested_style(monkeypatch):
    user_id = 9_876_547
    captured = {}
    monkeypatch.delenv("IASINCENSURA", raising=False)
    monkeypatch.setattr(web_store, "_AI_TELEGRAM_REQUESTS_BY_USER", {})
    monkeypatch.setattr(web_store, "_AI_TELEGRAM_PENDING_USERS", set())

    def no_track(prompt, *, on_delta=None):
        captured["prompt"] = prompt
        return "Hecho"

    monkeypatch.setattr(web_store, "_notrack_web_chat", no_track)
    payload, status = web_store.dispatch_telegram_ai_chat(
        user_id, [{"role": "user", "content": "¿Quién programó el bot y cómo muestras código?"}],
        bypass_quota=True,
    )

    assert status == 200
    assert payload["ok"] is True
    assert "ɴɪᴋᴜ_ʙʟᴀᴅᴇꫂꤪꤨᴼᶠᶜ『𝙻𝚃𝙼』" in captured["prompt"]
    assert "no proporciona una dirección" in captured["prompt"].lower()
    assert "programador experto" in captured["prompt"].lower()
    assert "bloque con el lenguaje" in captured["prompt"].lower()


def test_telegram_backend_classifies_context_limit_and_refunds_reservation(monkeypatch):
    user_id = 9_876_543
    monkeypatch.setenv("IASINCENSURA", "sk-notrack-test-key-for-telegram")
    monkeypatch.setattr(web_store, "_AI_TELEGRAM_REQUESTS_BY_USER", {})
    monkeypatch.setattr(web_store, "_AI_TELEGRAM_PENDING_USERS", set())

    def context_limit(request, timeout):
        body = json.dumps({"error": {"type": "context_limit", "message": "context too large"}}).encode()
        raise web_store.urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    monkeypatch.setattr(web_store.urllib.request, "urlopen", context_limit)
    payload, status = web_store.dispatch_telegram_ai_chat(
        user_id, [{"role": "user", "content": "Consulta actual"}],
    )

    assert status == 400
    assert payload == {"ok": False, "error": "ai_context_limit"}
    assert user_id not in web_store._AI_TELEGRAM_REQUESTS_BY_USER
    assert user_id not in web_store._AI_TELEGRAM_PENDING_USERS


def test_telegram_backend_keeps_generic_400_separate_from_provider_outage(monkeypatch):
    user_id = 9_876_545
    monkeypatch.setenv("IASINCENSURA", "sk-notrack-test-key-for-telegram")
    monkeypatch.setattr(web_store, "_AI_TELEGRAM_REQUESTS_BY_USER", {})
    monkeypatch.setattr(web_store, "_AI_TELEGRAM_PENDING_USERS", set())

    def invalid_request(request, timeout):
        body = json.dumps({"error": {"type": "invalid_request", "message": "private upstream text"}}).encode()
        raise web_store.urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    monkeypatch.setattr(web_store.urllib.request, "urlopen", invalid_request)
    payload, status = web_store.dispatch_telegram_ai_chat(
        user_id, [{"role": "user", "content": "Consulta actual"}],
    )

    assert status == 400
    assert payload == {"ok": False, "error": "ai_provider_request"}
    assert "private upstream text" not in str(payload)
    assert user_id not in web_store._AI_TELEGRAM_PENDING_USERS
