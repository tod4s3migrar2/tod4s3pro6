import asyncio
from types import SimpleNamespace

import bot


def _callback_markup(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


class FakeMessage:
    def __init__(self, text="Hola IA"):
        self.text = text
        self.replies = []

    async def reply_text(self, text, **kwargs):
        reply = FakeReply(text, kwargs.get("reply_markup"))
        self.replies.append(reply)
        return reply


class FakeReply:
    def __init__(self, text, reply_markup=None):
        self.text = text
        self.reply_markup = reply_markup
        self.edits = []

    async def edit_text(self, text, **kwargs):
        self.text = text
        self.reply_markup = kwargs.get("reply_markup")
        self.edits.append((text, kwargs))


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.answers = []
        self.message = SimpleNamespace()

    async def answer(self, *args, **kwargs):
        self.answers.append((args, kwargs))


def test_main_keyboard_has_ai_entry_button():
    assert "ai:open" in _callback_markup(bot.main_keyboard(9001))


def test_ai_reply_in_telegram_has_return_button_and_keeps_short_history(monkeypatch):
    calls = []

    def fake_dispatch(user_id, messages, *, on_delta=None):
        calls.append((user_id, messages, on_delta))
        if on_delta:
            on_delta("**Respuesta de prueba**")
        return {"ok": True, "reply": "**Respuesta de prueba**"}, 200

    monkeypatch.setattr(bot, "web_store", SimpleNamespace(dispatch_telegram_ai_chat=fake_dispatch))
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)

    async def membership_ok(*_args, **_kwargs):
        return True

    monkeypatch.setattr(bot, "ensure_membership", membership_ok)
    message = FakeMessage("Hola, ¿puedes ayudarme?")
    user = SimpleNamespace(id=7711)
    update = SimpleNamespace(
        effective_message=message,
        effective_user=user,
        effective_chat=SimpleNamespace(type="private"),
    )
    context = SimpleNamespace(user_data={"telegram_ai_mode": True})

    asyncio.run(bot.handle_text(update, context))

    assert calls[0][0] == user.id
    assert calls[0][1] == [{"role": "user", "content": "Hola, ¿puedes ayudarme?"}]
    assert calls[0][2] is not None
    assert len(message.replies) == 1
    reply = message.replies[0]
    assert reply.text == "Respuesta de prueba"
    assert "**" not in reply.text
    assert "ai:back" in _callback_markup(reply.reply_markup)
    assert context.user_data["telegram_ai_messages"] == [
        {"role": "user", "content": "Hola, ¿puedes ayudarme?"},
        {"role": "assistant", "content": "Respuesta de prueba"},
    ]


def test_ai_provider_error_still_shows_button_to_return(monkeypatch):
    monkeypatch.setattr(
        bot, "web_store",
        SimpleNamespace(dispatch_telegram_ai_chat=lambda *_args, **_kwargs: ({"ok": False, "error": "ai_unavailable"}, 503)),
    )
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)

    async def membership_ok(*_args, **_kwargs):
        return True

    monkeypatch.setattr(bot, "ensure_membership", membership_ok)
    message = FakeMessage("Una consulta")
    update = SimpleNamespace(
        effective_message=message,
        effective_user=SimpleNamespace(id=7712),
        effective_chat=SimpleNamespace(type="private"),
    )
    context = SimpleNamespace(user_data={"telegram_ai_mode": True})

    asyncio.run(bot.handle_text(update, context))

    reply = message.replies[0]
    assert "no está disponible" in reply.text.lower()
    assert "ai:back" in _callback_markup(reply.reply_markup)


def test_ai_stream_updates_message_before_provider_finishes(monkeypatch):
    import time

    def fake_dispatch(_user_id, _messages, *, on_delta=None):
        on_delta("**Respuesta parcial")
        time.sleep(1.5)
        on_delta(" completa**")
        return {"ok": True, "reply": "**Respuesta parcial completa**"}, 200

    monkeypatch.setattr(bot, "web_store", SimpleNamespace(dispatch_telegram_ai_chat=fake_dispatch))
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)

    async def membership_ok(*_args, **_kwargs):
        return True

    monkeypatch.setattr(bot, "ensure_membership", membership_ok)
    message = FakeMessage("Dime algo")
    update = SimpleNamespace(
        effective_message=message,
        effective_user=SimpleNamespace(id=7714),
        effective_chat=SimpleNamespace(type="private"),
    )
    context = SimpleNamespace(user_data={"telegram_ai_mode": True})

    asyncio.run(bot.handle_text(update, context))

    reply = message.replies[0]
    assert any(text == "Respuesta parcial" for text, _kwargs in reply.edits)
    assert all("**" not in text for text, _kwargs in reply.edits)
    assert "ai:back" in _callback_markup(reply.reply_markup)


def test_ai_response_removes_markdown_and_keeps_source_link_readable():
    display = bot._clean_telegram_ai_response(
        "## Resumen\n\n**Importante**\n* Primer paso\n"
        "Consulta [la guía](https://example.org/guia) para más información."
    )

    assert display == (
        "Resumen\n\nImportante\n• Primer paso\n"
        "Consulta la guía — https://example.org/guia para más información."
    )
    assert "**" not in display


def test_ai_response_removes_unclosed_markers_and_preserves_code_operators():
    display = bot._clean_telegram_ai_response(
        "**Texto sin cierre\n```python\nvalor = 2 ** 3\n```"
    )

    assert display.startswith("Texto sin cierre\n┌─ Python ")
    assert "valor = 2 ** 3" in display
    assert display.endswith("┘")


def test_ai_code_blocks_and_inline_code_have_visual_boxes():
    display = bot._clean_telegram_ai_response(
        "Usa `foo()` y revisa:\n```python\nprint('ok')\n```"
    )

    assert "┌─ foo() ─┐" in display
    assert "┌─ Python " in display
    assert "print('ok')" in display
    assert display.count("┐") == 2
    assert display.count("┘") == 1


def test_ai_open_and_back_callbacks_toggle_mode_and_restore_main_menu(monkeypatch):
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "is_user_blocked", lambda _user_id: False)
    monkeypatch.setattr(bot, "register_user", lambda _user: None)
    monkeypatch.setattr(bot, "is_admin", lambda _user_id: False)
    edited = []
    welcomed = []

    async def edit_message(_message, text, **kwargs):
        edited.append((text, kwargs))

    async def edit_welcome(*args):
        welcomed.append(args)

    monkeypatch.setattr(bot, "edit_query_message_text", edit_message)
    monkeypatch.setattr(bot, "edit_welcome_message", edit_welcome)
    user = SimpleNamespace(id=7713, full_name="Prueba", first_name="Prueba", username=None)
    context = SimpleNamespace(user_data={})

    async def run():
        open_query = FakeQuery("ai:open")
        await bot.button_callback(
            SimpleNamespace(callback_query=open_query, effective_user=user), context,
        )
        assert context.user_data["telegram_ai_mode"] is True
        assert context.user_data["telegram_ai_messages"] == []
        assert "ai:back" in _callback_markup(edited[-1][1]["reply_markup"])

        back_query = FakeQuery("ai:back")
        await bot.button_callback(
            SimpleNamespace(callback_query=back_query, effective_user=user), context,
        )
        assert "telegram_ai_mode" not in context.user_data
        assert "telegram_ai_messages" not in context.user_data
        assert welcomed
        assert "ai:open" in _callback_markup(welcomed[-1][-1])

    asyncio.run(run())
