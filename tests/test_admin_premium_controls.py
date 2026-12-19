import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import bot


@pytest.mark.parametrize("step", ["premium_status_user", "awaiting_user_id"])
def test_admin_telegram_id_starting_with_53_is_not_saved_as_todus_phone(monkeypatch, step):
    owner_id = 9900
    target_id = 5312345678
    state = {"step": step}
    if step == "awaiting_user_id":
        state.update({"plan": "premium", "days": 5})
    user_data = {"admin_state": state}
    message = SimpleNamespace(
        text=str(target_id),
        from_user=SimpleNamespace(id=owner_id),
        reply_text=AsyncMock(),
    )
    update = SimpleNamespace(
        effective_message=message,
        effective_user=SimpleNamespace(id=owner_id),
        effective_chat=SimpleNamespace(type="private"),
    )
    context = SimpleNamespace(
        user_data=user_data,
        application=SimpleNamespace(bot_data={"allowed_users": set()}),
    )
    save_phone = Mock(return_value=True)
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "ensure_membership", AsyncMock(return_value=True))
    monkeypatch.setattr(bot, "is_admin", lambda user_id: int(user_id) == owner_id)
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)
    monkeypatch.setattr(bot, "store_open_order_for_user", lambda _user_id: None)
    monkeypatch.setattr(bot, "set_user_todus_number", save_phone)
    monkeypatch.setattr(bot, "get_user_plan_entry", lambda _user_id: {"plan": "free"})
    monkeypatch.setattr(bot, "get_plan_expiry_info", lambda _user_id: (None, None))

    asyncio.run(bot.handle_text(update, context))

    save_phone.assert_not_called()
    if step == "premium_status_user":
        assert str(target_id) in message.reply_text.await_args.args[0]
    else:
        assert user_data["admin_state"]["step"] == "awaiting_custom_name"
        assert user_data["admin_state"]["target_id"] == target_id


def test_remove_user_premium_downgrades_and_revokes_activation_token(monkeypatch, tmp_path):
    owner_id, delegated_admin, buyer_id = 9900, 9901, 5312345678
    monkeypatch.setattr(bot, "PLAN_DATA_FILE", str(tmp_path / "plans.json"))
    monkeypatch.setattr(bot, "ADMIN_AUDIT_FILE", str(tmp_path / "audit.json"))
    monkeypatch.setattr(bot.sync_api, "STATE_FILE", tmp_path / "sync.json")
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)

    bot.set_user_plan(buyer_id, "premium", 30, custom_name="Cliente")
    activation_code = bot.issue_app_premium_activation_code(buyer_id)
    assert activation_code
    assert bot.sync_api.premium_activation_token_matches(buyer_id, activation_code)

    assert bot.remove_user_premium(buyer_id, delegated_admin) is False
    assert bot.get_user_plan(buyer_id) == "premium"
    assert bot.sync_api.premium_activation_token_matches(buyer_id, activation_code)

    assert bot.remove_user_premium(buyer_id, owner_id) is True
    assert bot.get_user_plan(buyer_id) == "free"
    assert bot.sync_api.premium_activation_status(buyer_id) == "missing"
    assert bot._load_json(bot.ADMIN_AUDIT_FILE)["events"][0]["payment_method"] == (
        "Premium retirado por el propietario"
    )


def test_only_owner_sees_remove_premium_action(monkeypatch):
    owner_id, delegated_admin = 9900, 9901
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)

    owner_callbacks = [button.callback_data for row in bot.admin_premium_keyboard(owner_id).inline_keyboard for button in row]
    admin_callbacks = [button.callback_data for row in bot.admin_premium_keyboard(delegated_admin).inline_keyboard for button in row]

    assert "admin:premium:remove" in owner_callbacks
    assert "admin:premium:remove" not in admin_callbacks
