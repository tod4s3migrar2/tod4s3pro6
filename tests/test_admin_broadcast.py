import asyncio
import logging
from types import SimpleNamespace

import bot
import admin_runtime


class FakeChat:
    def __init__(self, chat_id, *, title=None, username=None, chat_type="channel"):
        self.id = chat_id
        self.type = chat_type
        self.title = title or f"Canal {abs(chat_id)}"
        self.username = username


class FakeTelegramBot:
    id = 999

    def __init__(self, chats, *, member=None, verify_error=None, fail_send=None):
        self.chats = {chat.id: chat for chat in chats}
        self.member = member or SimpleNamespace(status="administrator", can_post_messages=True)
        self.verify_error = verify_error
        self.fail_send = fail_send
        self.calls = []

    async def get_chat(self, chat_id):
        if self.verify_error:
            raise self.verify_error
        if isinstance(chat_id, str):
            chat_id = int(chat_id)
        return self.chats[chat_id]

    async def get_me(self):
        return SimpleNamespace(id=self.id)

    async def get_chat_member(self, chat_id, user_id):
        if self.verify_error:
            raise self.verify_error
        return self.member

    def _record(self, kind, kwargs):
        if self.fail_send:
            raise self.fail_send
        self.calls.append((kind, kwargs))

    async def send_message(self, **kwargs):
        self._record("message", kwargs)

    async def send_photo(self, **kwargs):
        self._record("photo", kwargs)

    async def send_document(self, **kwargs):
        self._record("document", kwargs)

    async def send_video(self, **kwargs):
        self._record("video", kwargs)


def set_channels(monkeypatch, tmp_path, *chats):
    monkeypatch.setattr(bot, "BROADCAST_CHANNELS_FILE", tmp_path / "broadcast_channels.json")
    for chat in chats:
        assert bot._save_broadcast_channel(chat.id, chat.title, chat.username, active=True)


def test_broadcast_posts_to_every_verified_channel_and_never_queries_users(monkeypatch, tmp_path):
    channels = [FakeChat(-10001, title="Noticias", username="noticias"),
                FakeChat(-10002, title="Avisos", username="avisos")]
    set_channels(monkeypatch, tmp_path, *channels)
    monkeypatch.setattr(bot, "registered_user_ids", lambda: (_ for _ in ()).throw(
        AssertionError("broadcast must never query registered users")))
    telegram = FakeTelegramBot(channels)

    total, sent, failed, results = asyncio.run(bot.broadcast_admin_message(
        telegram,
        "Anuncio <seguro> & texto",
        button_label="Abrir enlace",
        button_url="https://example.org/app",
    ))

    assert (total, sent, failed) == (2, 2, 0)
    assert [row["status"] for row in results] == ["publicado", "publicado"]
    assert {kwargs["chat_id"] for _, kwargs in telegram.calls} == {-10001, -10002}
    assert all(kind == "message" for kind, _ in telegram.calls)
    for _, kwargs in telegram.calls:
        assert kwargs["parse_mode"] is None
        assert kwargs["text"] == "Anuncio <seguro> & texto"
        assert kwargs["reply_markup"].inline_keyboard[0][0].url == "https://example.org/app"


def test_broadcast_supports_media_and_buttons_for_all_channels(monkeypatch, tmp_path):
    channels = [FakeChat(-10011), FakeChat(-10012)]
    set_channels(monkeypatch, tmp_path, *channels)
    telegram = FakeTelegramBot(channels)
    buttons = [
        {"label": "Web", "url": "https://example.org"},
        {"label": "Ayuda", "url": "https://example.org/help"},
        {"label": "Canal", "url": "https://t.me/example"},
        {"label": "Ignorar", "url": "https://example.org/extra"},
    ]

    result = asyncio.run(bot.broadcast_admin_message(
        telegram, "Anuncio con vídeo", media_type="video",
        media_file_id="video-file-id", buttons=buttons,
    ))

    assert result[:3] == (2, 2, 0)
    assert len(telegram.calls) == 2
    for kind, kwargs in telegram.calls:
        assert kind == "video"
        assert kwargs["video"] == "video-file-id"
        assert "Anuncio con vídeo" in kwargs["caption"]
        assert len(kwargs["reply_markup"].inline_keyboard) == 3


def test_no_channels_means_no_broadcast(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "BROADCAST_CHANNELS_FILE", tmp_path / "broadcast_channels.json")
    monkeypatch.setattr(bot, "registered_user_ids", lambda: (_ for _ in ()).throw(
        AssertionError("broadcast must not inspect user IDs")))
    telegram = FakeTelegramBot([])

    assert asyncio.run(bot.broadcast_admin_message(telegram, "No hay destinos")) == (0, 0, 0, [])
    assert telegram.calls == []


def test_channel_without_post_permission_is_deactivated(monkeypatch, tmp_path):
    channel = FakeChat(-10021)
    set_channels(monkeypatch, tmp_path, channel)
    telegram = FakeTelegramBot(
        [channel], member=SimpleNamespace(status="administrator", can_post_messages=False)
    )

    total, sent, failed, results = asyncio.run(bot.broadcast_admin_message(telegram, "Prueba"))

    assert (total, sent, failed) == (1, 0, 1)
    assert "sin permiso" in results[0]["status"]
    assert bot.broadcast_channels() == []
    assert bot.broadcast_channels(include_inactive=True)[0]["active"] is False
    assert telegram.calls == []


def test_transient_channel_verification_error_keeps_channel_active(monkeypatch, tmp_path):
    channel = FakeChat(-10031)
    set_channels(monkeypatch, tmp_path, channel)
    telegram = FakeTelegramBot([channel], verify_error=RuntimeError("temporary network failure"))

    total, sent, failed, results = asyncio.run(bot.broadcast_admin_message(telegram, "Prueba"))

    assert (total, sent, failed) == (1, 0, 1)
    assert "se conserva activo" in results[0]["status"]
    assert bot.broadcast_channels()[0]["active"] is True


def test_permanent_telegram_rejection_deactivates_channel(monkeypatch, tmp_path):
    channel = FakeChat(-10041)
    set_channels(monkeypatch, tmp_path, channel)
    telegram = FakeTelegramBot([channel], verify_error=bot.Forbidden("bot removed"))

    total, sent, failed, _ = asyncio.run(bot.broadcast_admin_message(telegram, "Prueba"))

    assert (total, sent, failed) == (1, 0, 1)
    assert bot.broadcast_channels() == []
    assert bot.broadcast_channels(include_inactive=True)[0]["active"] is False


def test_my_chat_member_registers_and_deactivates_channel(monkeypatch, tmp_path):
    channel = FakeChat(-10051, title="Nuevo", username="nuevo")
    monkeypatch.setattr(bot, "BROADCAST_CHANNELS_FILE", tmp_path / "broadcast_channels.json")
    context = SimpleNamespace(bot=SimpleNamespace(id=999))

    async def send_member(status, can_post):
        update = SimpleNamespace(my_chat_member=SimpleNamespace(
            chat=channel,
            new_chat_member=SimpleNamespace(
                status=status,
                can_post_messages=can_post,
                user=SimpleNamespace(id=999),
            ),
        ))
        await bot.on_my_chat_member(update, context)

    asyncio.run(send_member("administrator", True))
    assert bot.broadcast_channel_ids() == [-10051]
    assert bot.broadcast_channels()[0]["username"] == "nuevo"

    asyncio.run(send_member("administrator", False))
    assert bot.broadcast_channels() == []
    assert bot.broadcast_channels(include_inactive=True)[0]["active"] is False


def test_admin_api_broadcast_is_channel_only_and_uses_no_user_lookup(monkeypatch):
    class FakeAdminBot:
        log = logging.getLogger("broadcast-test")

        def is_admin(self, user_id):
            return user_id == 7

        def is_owner(self, user_id):
            return False

        def broadcast_channel_ids(self):
            return [-10061]

        def registered_user_ids(self):
            raise AssertionError("API broadcast must not query user recipients")

        async def broadcast_admin_message(self, bot_obj, message):
            self.called = (bot_obj, message)
            return 1, 1, 0, [{"channel": "Canal", "status": "publicado"}]

    fake_bot = FakeAdminBot()
    application = SimpleNamespace(bot_data={}, bot=object())

    async def run_api_broadcast():
        result = await admin_runtime._execute_action(
            fake_bot, application, 7, "telegram_broadcast",
            {"message": "Solo canales", "confirm_text": "ENVIAR"},
        )
        await application.bot_data["admin_broadcast_task"]
        return result, dict(application.bot_data["admin_broadcast_status"])

    result, status = asyncio.run(run_api_broadcast())
    assert result["ok"] is True
    assert "1 canal" in result["message"]
    assert fake_bot.called == (application.bot, "Solo canales")
    assert status["sent"] == 1


def test_delegated_admin_sees_channel_only_broadcast_panel(monkeypatch):
    class FakeQuery:
        def __init__(self, data):
            self.data = data
            self.answers = []
            self.edits = []
            self.message = SimpleNamespace(edit_text=self._edit_text)

        async def answer(self, *args, **kwargs):
            self.answers.append((args, kwargs))

        async def _edit_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

    async def run_action(callback_data):
        query = FakeQuery(callback_data)
        context = SimpleNamespace(user_data={})
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=12345),
            effective_chat=SimpleNamespace(type="private"),
        )
        await bot.button_callback(update, context)
        return query, context

    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "is_user_blocked", lambda _user_id: False)
    monkeypatch.setattr(bot, "register_user", lambda _user: None)
    monkeypatch.setattr(bot, "is_admin", lambda _user_id: True)
    monkeypatch.setattr(bot, "is_owner", lambda _user_id: False)
    monkeypatch.setattr(bot, "broadcast_channels", lambda **_kwargs: [{"chat_id": -10071}])

    old_users_query, old_users_context = asyncio.run(run_action("admin:broadcast:users"))
    assert not old_users_context.user_data
    assert "desactivadas" in str(old_users_query.answers).lower()

    channel_query, channel_context = asyncio.run(run_action("admin:broadcast:channel"))
    assert channel_context.user_data["admin_state"] == {
        "step": "broadcast_text", "destination": "channels"
    }
    assert "todos los canales" in str(channel_query.edits).lower()
    assert "activos" in str(channel_query.edits).lower()

    apk_query, apk_context = asyncio.run(run_action("admin:apk_announcement:start"))
    assert apk_context.user_data["admin_state"] == {"step": "apk_title"}
    assert "solo para el administrador" not in str(apk_query.answers).lower()


def test_broadcast_button_url_validation():
    assert bot.valid_broadcast_button_url("https://example.org/download?source=bot")
    assert bot.valid_broadcast_button_url("http://t.me/example")
    assert not bot.valid_broadcast_button_url("javascript:alert(1)")
    assert not bot.valid_broadcast_button_url("https://user:secret@example.org")
    assert not bot.valid_broadcast_button_url("https://example.org:99999")
    assert not bot.valid_broadcast_button_url("https://example.org/a b")


def test_owner_can_add_list_and_remove_verified_channel(monkeypatch, tmp_path):
    channel = FakeChat(-10081, title="Anuncios", username="anuncios")
    telegram = FakeTelegramBot([channel])
    replies = []

    async def reply_text(text):
        replies.append(text)

    message = SimpleNamespace(reply_text=reply_text)
    update = SimpleNamespace(
        effective_message=message,
        effective_user=SimpleNamespace(id=5721542653),
        effective_chat=SimpleNamespace(type="private"),
    )
    monkeypatch.setattr(bot, "BROADCAST_CHANNELS_FILE", tmp_path / "broadcast_channels.json")
    monkeypatch.setattr(bot, "is_owner", lambda user_id: user_id == 5721542653)

    add_context = SimpleNamespace(args=[str(channel.id)], bot=telegram)
    asyncio.run(bot.add_broadcast_channel_command(update, add_context))
    assert "Canal agregado y verificado" in replies[-1]
    assert bot.broadcast_channel_ids() == [channel.id]

    list_context = SimpleNamespace(args=[])
    asyncio.run(bot.list_broadcast_channels_command(update, list_context))
    assert "Canales activos: 1/1" in replies[-1]
    assert "@anuncios" in replies[-1]

    remove_context = SimpleNamespace(args=[str(channel.id)])
    asyncio.run(bot.remove_broadcast_channel_command(update, remove_context))
    assert "Canal desactivado" in replies[-1]
    assert bot.broadcast_channels() == []
    assert bot.broadcast_channels(include_inactive=True)[0]["active"] is False
