import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import bot


def _allowed_membership(*_args, **_kwargs):
    async def result():
        return True
    return result()


def test_support_notification_has_reply_button(monkeypatch):
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "ensure_membership", _allowed_membership)
    monkeypatch.setattr(bot, "parse_owner_id", lambda: 900)
    monkeypatch.setattr(bot, "store_open_order_for_user", lambda _user_id: None)

    user = SimpleNamespace(id=123, username="cliente", full_name="Cliente")
    message = SimpleNamespace(text="Necesito ayuda", reply_text=AsyncMock())
    update = SimpleNamespace(
        effective_message=message,
        effective_user=user,
        effective_chat=SimpleNamespace(type="private"),
    )
    outgoing = SimpleNamespace(send_message=AsyncMock())
    context = SimpleNamespace(
        user_data={"awaiting_support": True},
        bot=outgoing,
        application=SimpleNamespace(bot_data={"allowed_users": set()}),
    )

    asyncio.run(bot.handle_text(update, context))

    sent = outgoing.send_message.await_args.kwargs
    buttons = [button for row in sent["reply_markup"].inline_keyboard for button in row]
    assert "Nuevo mensaje de soporte" in sent["text"]
    assert [(button.text, button.callback_data) for button in buttons] == [
        ("💬 Responder", "support:reply:123")
    ]


def test_admin_reply_button_sends_to_fixed_support_user_and_retries(monkeypatch):
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "is_user_blocked", lambda _user_id: False)
    monkeypatch.setattr(bot, "register_user", lambda _user: None)
    monkeypatch.setattr(bot, "is_admin", lambda user_id: user_id == 77)
    monkeypatch.setattr(bot, "ensure_membership", _allowed_membership)

    admin = SimpleNamespace(id=77, username="admin")
    callback_message = SimpleNamespace(reply_text=AsyncMock())
    query = SimpleNamespace(
        data="support:reply:123",
        answer=AsyncMock(),
        message=callback_message,
    )
    callback_update = SimpleNamespace(
        callback_query=query,
        effective_user=admin,
        effective_chat=SimpleNamespace(type="private"),
    )
    outgoing = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("temporary"), None]))
    context = SimpleNamespace(
        user_data={},
        bot=outgoing,
        application=SimpleNamespace(bot_data={"allowed_users": set()}),
    )

    asyncio.run(bot.button_callback(callback_update, context))
    assert context.user_data["support_reply_to"] == 123
    prompt_buttons = [button for row in callback_message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard for button in row]
    assert prompt_buttons[0].callback_data == "support:reply:cancel"

    def admin_text_update(text):
        message = SimpleNamespace(text=text, reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=message,
            effective_user=admin,
            effective_chat=SimpleNamespace(type="private"),
        )
        return update, message

    failed_update, failed_message = admin_text_update("Ya estoy revisando tu caso.")
    asyncio.run(bot.handle_text(failed_update, context))
    assert context.user_data["support_reply_to"] == 123
    assert "reintentar" in failed_message.reply_text.await_args.args[0].lower()

    retry_update, _retry_message = admin_text_update("Ya estoy revisando tu caso.")
    asyncio.run(bot.handle_text(retry_update, context))
    assert "support_reply_to" not in context.user_data
    assert outgoing.send_message.await_args.kwargs["chat_id"] == 123
    sent_text = outgoing.send_message.await_args.kwargs["text"]
    assert all(word in sent_text for word in "Ya estoy revisando tu caso.".split())


def test_non_admin_cannot_start_support_reply(monkeypatch):
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "is_user_blocked", lambda _user_id: False)
    monkeypatch.setattr(bot, "register_user", lambda _user: None)
    monkeypatch.setattr(bot, "is_admin", lambda _user_id: False)

    query = SimpleNamespace(data="support:reply:123", answer=AsyncMock(), message=SimpleNamespace(reply_text=AsyncMock()))
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=88),
        effective_chat=SimpleNamespace(type="private"),
    )
    context = SimpleNamespace(user_data={})

    asyncio.run(bot.button_callback(update, context))

    assert "support_reply_to" not in context.user_data
    assert query.answer.await_args.kwargs["show_alert"] is True
