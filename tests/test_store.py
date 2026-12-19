import asyncio
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
from web_store import _safe_app_catalog_order


def _use_store_files(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "STORE_DATA_FILE", str(tmp_path / "store.json"))
    monkeypatch.setattr(bot, "USERS_DATA_FILE", str(tmp_path / "users.json"))
    monkeypatch.setattr(bot, "PLAN_DATA_FILE", str(tmp_path / "plans.json"))
    monkeypatch.setattr(bot, "ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.json"))
    monkeypatch.setattr(bot.sync_api, "STATE_FILE", tmp_path / "sync_app.json")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "unit-test-telegram-secret")


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def test_catalog_contains_only_published_files_and_plans_keep_premium_offers(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product("telegram-file-id", "book.pdf", "Guía digital", 250, 40, description="Descripción de prueba")
    bot.store_set_premium_referral_price(15, 75)

    catalog = bot.store_catalog()
    premium = next(item for item in bot.store_premium_catalog() if item["id"] == "premium-15")
    product = next(item for item in catalog if item["id"] == product_id)
    text = bot.store_text()
    keyboard = bot.store_keyboard(123)
    labels = [button.text for button in _buttons(keyboard)]

    assert [item["id"] for item in catalog] == [product_id]
    assert premium["price_cup"] == 250
    assert premium["referral_price"] == 75
    assert product["price_cup"] == 250
    assert product["referral_price"] == 40
    assert "Premium · 15 días" not in text
    assert "Guía digital" not in text
    assert "Tienda" in text
    assert "Premium" not in text
    assert "Página" not in text
    assert any("Guía digital" in label and "250 CUP" in label and "40$" in label for label in labels)
    assert not any("Premium" in label for label in labels)
    assert bot.store_get_item("premium-15")["kind"] == "premium"


def test_manual_premium_plan_is_listed_in_bot_store_but_not_app_catalog(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    plan_id = bot.store_create_manual_premium_offer("Plan familiar", 45, 800, 50)
    product_id = bot.store_create_product("telegram-file-id", "book.pdf", "Guía digital", 250, 40)

    catalog = bot.store_catalog()
    store_callbacks = [button.callback_data for button in _buttons(bot.store_keyboard(123))]
    plan_callbacks = [button.callback_data for button in _buttons(bot.plans_keyboard(123))]

    assert [item["id"] for item in catalog] == [plan_id, product_id]
    assert bot.store_get_item(plan_id)["kind"] == "premium"
    assert bot.store_get_app_product(plan_id) is None
    assert [item["id"] for item in bot.store_app_catalog()] == [product_id]
    assert f"store:item:{plan_id}" in store_callbacks
    assert f"store:item:{plan_id}" in plan_callbacks
    assert any("Plan familiar" in button.text for button in _buttons(bot.store_keyboard(123)))
    assert "Plan familiar" in bot.plans_text(123)


def test_app_catalog_order_uses_server_identity_and_registered_todus_phone(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    monkeypatch.setattr(bot, "TODUS_USERS_FILE", str(tmp_path / "todus_users.json"))
    product_id = bot.store_create_product(
        "telegram-file-id", "book.pdf", "Guía", 250, 0, visible_en_app=True,
    )
    bot._save_json(bot.USERS_DATA_FILE, {"users": {"321": {
        "full_name": "Nombre del servidor", "username": "servidor",
    }}})
    bot._save_json(bot.TODUS_USERS_FILE, {"321": {"number": "5350911221"}})

    order = bot.store_create_catalog_cash_order(
        321, product_id, "Nombre falso del cliente", "spoofed", "a" * 32,
    )
    notice = bot.store_order_notice_text(order)

    assert order["buyer_name"] == "Nombre del servidor"
    assert order["username"] == "servidor"
    assert order["buyer_phone"] == "5350911221"
    assert "Teléfono ToDus registrado:" in notice
    assert "5350911221" in notice
    assert "spoofed" not in notice


def test_store_product_description_is_optional_and_new_products_show_in_app(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product(
        "telegram-file-id", "asset.zip", "Archivo", 99, 12,
    )

    product = bot.store_get_app_product(product_id)
    assert product is not None
    assert product["description"] == ""
    assert product["visible_en_app"] is True
    cleared = bot.store_update_product(product_id, description="   ")
    assert cleared["description"] == ""


def test_legacy_bot_publications_show_in_app_until_explicitly_hidden(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    legacy = {
        "id": "legacy-1", "kind": "file", "title": "Legacy", "file_id": "file-1",
        "filename": "legacy.zip", "active": True, "visible_en_bot": True,
        "visible_en_app": False,
    }
    bot._save_json(bot.STORE_DATA_FILE, {"products": [legacy]})

    assert bot.store_get_app_product("legacy-1")["visible_en_app"] is True
    hidden = bot.store_update_product("legacy-1", visible_en_app=False)
    assert hidden["app_visibility_configured"] is True
    assert bot.store_get_app_product("legacy-1") is None


def test_admin_order_histories_keep_catalog_and_premium_separate(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product("telegram-file-id", "book.pdf", "Guía digital", 250, 40, description="Descripción de prueba")
    bot.store_create_cash_order(123, "premium-15", "Ana", "ana")
    bot.store_create_cash_order(456, product_id, "Luis", "luis")

    catalog_orders = bot.store_admin_orders_text()
    premium_orders = bot.premium_admin_orders_text()
    premium_callbacks = [button.callback_data for button in _buttons(bot.admin_premium_keyboard())]
    catalog_copy = " ".join(catalog_orders.lower().replace("┃", " ").split())
    premium_copy = " ".join(premium_orders.lower().replace("┃", " ").split())

    assert "guía digital" in catalog_copy
    assert "premium · 15 días" not in catalog_copy
    assert "premium · 15 días" in premium_copy
    assert "guía digital" not in premium_copy
    assert "admin:premium:orders" in premium_callbacks


def test_app_order_adapters_reject_premium_ids_but_bot_plan_orders_still_work(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product(
        "telegram-file-id", "book.pdf", "Guía digital", 250, 40,
        description="Descripción de prueba", visible_en_app=True,
    )

    assert bot.store_get_catalog_product("premium-5") is None
    assert bot.store_create_catalog_cash_order(123, "premium-5", "Ana", "ana") is None
    ok, reason, order, _balance = bot.store_redeem_catalog_with_balance(
        123, "premium-5", "Ana", "ana",
    )
    assert (ok, reason, order) == (False, "missing", None)
    assert bot.store_create_catalog_cash_order(123, product_id, "Ana", "ana")["item"]["kind"] == "file"
    assert bot.store_create_cash_order(456, "premium-5", "Ana", "ana")["item"]["kind"] == "premium"


def test_mobile_catalog_order_serialization_excludes_premium_and_private_file_data():
    file_order = {
        "id": "order-1", "user_id": 123, "buyer_name": "Ana", "username": "ana",
        "item_id": "f123", "status": "delivered", "method": "saldo",
        "amount_referral": 10, "created_at": "2026-12-07T10:00:00Z",
        "item": {"id": "f123", "kind": "file", "title": "Archivo", "filename": "a.zip",
                 "file_id": "secret-telegram-file-id"},
    }

    safe = _safe_app_catalog_order(file_order)

    assert safe["item"] == {"id": "f123", "kind": "file", "title": "Archivo", "filename": "a.zip"}
    assert "user_id" not in safe and "buyer_name" not in safe and "username" not in safe
    assert "file_id" not in safe["item"]
    assert _safe_app_catalog_order({"item": {"id": "premium-15", "kind": "premium"}}) is None


def test_store_pagination_uses_buttons_without_page_counter(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    for number in range(8):
        bot.store_create_product(f"file-{number}", f"item-{number}.zip", f"Item {number}", 20, 0, description="Descripción de prueba")

    first_page = bot.store_keyboard(123, 0)
    last_page = bot.store_keyboard(123, 1)
    first_callbacks = [button.callback_data for button in _buttons(first_page)]
    last_callbacks = [button.callback_data for button in _buttons(last_page)]

    assert "store:page:1" in first_callbacks
    assert "store:page:0" in last_callbacks
    assert "Página" not in bot.store_text(0)
    assert "Página" not in bot.store_text(1)


def test_store_item_shows_both_payment_choices(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product("telegram-file-id", "asset.zip", "Pack", 99, 12, description="Descripción de prueba")
    item = bot.store_get_item(product_id)

    callbacks = [button.callback_data for button in _buttons(bot.store_item_keyboard(item))]
    text = bot.store_item_text(item, 456)

    assert f"store:cash:{product_id}" in callbacks
    assert f"store:redeem:{product_id}" in callbacks
    assert "Canje con referidos: 12$" in text

    no_referral_id = bot.store_create_product("telegram-file-id-2", "free.zip", "Archivo", 99, 0, description="Descripción de prueba")
    no_referral = bot.store_get_item(no_referral_id)
    no_referral_callbacks = [button.callback_data for button in _buttons(bot.store_item_keyboard(no_referral))]
    no_referral_text = bot.store_item_text(no_referral, 456)
    assert f"store:redeem:{no_referral_id}" not in no_referral_callbacks
    assert "Canje con referidos: no" in no_referral_text
    assert "disponible" in no_referral_text


def test_referral_redemption_debits_balance_records_order_and_delivers_file(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    user_id = 987654
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(user_id): {"balance": 80}}})
    product_id = bot.store_create_product("telegram-file-id", "guide.pdf", "Guía", 200, 30, description="Descripción de prueba")

    ok, reason, order, balance = bot.store_redeem_with_balance(user_id, product_id, "Ana", "ana")

    assert (ok, reason, balance) == (True, "ok", 50)
    assert bot.get_user_balance(user_id) == 50
    assert order["amount_referral"] == 30
    assert order["status"] == "processing"
    assert order["buyer_name"] == "Ana"

    mock_bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
    success, message = asyncio.run(bot.deliver_store_order(mock_bot, order))

    assert success
    assert "entregado" in message
    mock_bot.send_document.assert_awaited_once()
    delivered = bot.store_order(order["id"])
    assert delivered["status"] == "delivered"
    assert delivered["method"] == "saldo de referidos"
    assert mock_bot.send_message.await_count >= 1


def test_app_product_hidden_in_bot_can_be_redeemed_only_from_app(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    user_id = 222
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(user_id): {"balance": 70}}})
    product_id = bot.store_create_product(
        "private-file-id", "app.zip", "Solo APK", 150, 35,
        description="Visible únicamente en la app", visible_en_bot=False, visible_en_app=True,
    )

    assert bot.store_get_catalog_product(product_id) is None
    assert bot.store_get_app_product(product_id)["id"] == product_id
    ok, reason, order, balance = bot.store_redeem_catalog_with_balance(
        user_id, product_id, "Ana", "ana", "a" * 32,
    )

    assert (ok, reason, balance) == (True, "ok", 35)
    assert order["item"]["id"] == product_id
    assert bot.get_user_balance(user_id) == 35


def test_mobile_redemption_request_id_is_idempotent_and_other_pending_order_is_blocked(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    user_id = 333
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(user_id): {"balance": 90}}})
    product_id = bot.store_create_product(
        "file-id", "item.zip", "Idempotente", 100, 30, description="Descripción",
        visible_en_app=True,
    )
    request_id = "b" * 32

    first = bot.store_redeem_catalog_with_balance(user_id, product_id, "Luis", "luis", request_id)
    retry = bot.store_redeem_catalog_with_balance(user_id, product_id, "Luis", "luis", request_id)
    another = bot.store_redeem_catalog_with_balance(user_id, product_id, "Luis", "luis", "c" * 32)

    assert (first[0], first[1], first[3]) == (True, "ok", 60)
    assert (retry[0], retry[1], retry[2]["id"], retry[3]) == (True, "duplicate", first[2]["id"], 60)
    assert (another[0], another[1], another[3]) == (False, "pending", 60)
    assert len(bot.store_orders_for_user(user_id)) == 1
    assert len(bot._load_json(bot.USERS_DATA_FILE)["balance_movements"]) == 1


def test_delivery_claim_prevents_two_concurrent_telegram_sends(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    bot._save_json(bot.USERS_DATA_FILE, {"users": {"987": {"balance": 100}}})
    product_id = bot.store_create_product(
        "telegram-file-id", "guide.pdf", "Guía", 200, 30, description="Descripción",
    )
    _ok, _reason, order, _balance = bot.store_redeem_with_balance(987, product_id, "Ana", "ana")
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_send_document(**_kwargs):
        started.set()
        await release.wait()

    mock_bot = SimpleNamespace(send_document=AsyncMock(side_effect=slow_send_document), send_message=AsyncMock())
    monkeypatch.setattr(bot, "notify_store_admins", AsyncMock())

    async def run_deliveries():
        first = asyncio.create_task(bot.deliver_store_order(mock_bot, order))
        await started.wait()
        second = await bot.deliver_store_order(mock_bot, order)
        release.set()
        return await first, second

    first, second = asyncio.run(run_deliveries())

    assert first[0] is True
    assert second[0] is False
    mock_bot.send_document.assert_awaited_once()
    assert bot.store_order(order["id"])["status"] == "delivered"


def test_cash_order_records_buyer_item_method_amount_and_status(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product("telegram-file-id", "movie.mp4", "Vídeo", 300, 50, description="Descripción de prueba")

    order = bot.store_create_cash_order(321, product_id, "Luis", "luis")
    order = bot.store_update_order(order["id"], method="Transfermóvil", status="receipt_received")
    notice = bot.store_order_notice_text(order)

    assert order["user_id"] == 321
    assert order["item"]["title"] == "Vídeo"
    assert order["amount_cup"] == 300
    assert order["amount_referral"] == 0
    assert order["method"] == "Transfermóvil"
    assert order["status"] == "receipt_received"
    assert "300 CUP" in notice
    assert "Transfermóvil" in notice
    assert "<code>321</code>" in notice


def test_purchase_points_are_separate_optional_and_awarded_once_per_completed_order(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    user_id = 654321
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(user_id): {"balance": 77}}})
    bot._save_json(bot.STORE_DATA_FILE, {"purchase_points_balances": {str(user_id): 3}})
    product_id = bot.store_create_product(
        "telegram-file-id", "guide.pdf", "Guía", 250, 30, visible_en_app=True,
    )

    full_price = bot.store_create_cash_order(user_id, product_id, "Ana", "ana")
    assert full_price["amount_cup"] == 250
    assert full_price["purchase_points_used"] == 0
    assert bot.purchase_points_stats(user_id)["balance"] == 3
    bot.store_update_order(full_price["id"], status="cancelled")

    discounted = bot.store_create_cash_order(
        user_id, product_id, "Ana", "ana", use_purchase_points=True,
    )
    assert discounted["original_price_cup"] == 250
    assert discounted["discount_cup"] == 15
    assert discounted["amount_cup"] == 235
    assert discounted["purchase_points_used"] == 3
    notice = bot.store_order_notice_text(discounted)
    assert "Precio original: 250 CUP" in notice
    assert "Puntos usados: 3" in notice
    assert "descuento: 15 CUP" in notice
    assert "Importe final: 235 CUP" in notice
    assert bot.purchase_points_stats(user_id)["balance"] == 0
    assert bot.get_user_balance(user_id) == 77

    bot.store_update_order(discounted["id"], status="cancelled")
    bot.store_update_order(discounted["id"], status="cancelled")
    assert bot.purchase_points_stats(user_id)["balance"] == 3
    assert bot.purchase_points_stats(user_id)["spent"] == 0

    completed = bot.store_create_cash_order(user_id, product_id, "Ana", "ana")
    bot.store_update_order(completed["id"], status="delivered")
    bot.store_update_order(completed["id"], status="delivered")
    assert bot.purchase_points_stats(user_id) == {"balance": 4, "earned": 1, "spent": 0}
    assert bot.get_user_balance(user_id) == 77


def test_purchase_points_can_cover_full_price_and_only_award_after_delivery(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    user_id = 654322
    bot._save_json(bot.STORE_DATA_FILE, {"purchase_points_balances": {str(user_id): 50}})
    product_id = bot.store_create_product(
        "telegram-file-id", "guide.pdf", "Guía", 100, 0, visible_en_app=True,
    )

    order = bot.store_create_catalog_cash_order(
        user_id, product_id, "Ana", "ana", "f" * 32, use_purchase_points=True,
    )
    assert order["discount_cup"] == 100
    assert order["amount_cup"] == 0
    assert order["status"] == "processing"
    assert bot.purchase_points_stats(user_id)["balance"] == 0
    assert bot.purchase_points_stats(user_id)["earned"] == 0

    bot.store_update_order(order["id"], status="delivered")
    assert bot.purchase_points_stats(user_id) == {"balance": 1, "earned": 1, "spent": 50}


def test_premium_receipt_notification_uses_premium_review_callbacks(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    monkeypatch.setattr(bot, "store_admin_ids", lambda: [999])
    order = bot.store_create_cash_order(321, "premium-15", "Luis", "luis")
    order = bot.store_update_order(order["id"], method="Transfermóvil", status="receipt_received")
    mock_bot = SimpleNamespace(send_message=AsyncMock(), copy_message=AsyncMock())

    asyncio.run(bot.notify_store_admins(mock_bot, order))

    call = mock_bot.send_message.await_args
    assert "solicitud de plan premium" in call.kwargs["text"].lower()
    callbacks = [button.callback_data for button in _buttons(call.kwargs["reply_markup"])]
    assert callbacks == [f"admin:premium:approve:{order['id']}", f"admin:premium:reject:{order['id']}"]


def test_store_initial_admin_notification_has_open_order_button(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    monkeypatch.setattr(bot, "store_admin_ids", lambda: [999])
    product_id = bot.store_create_product("telegram-file-id", "book.pdf", "Guía", 250, 0)
    order = bot.store_create_cash_order(321, product_id, "Luis Cliente", "luis")
    mock_bot = SimpleNamespace(send_message=AsyncMock(), copy_message=AsyncMock())

    asyncio.run(bot.notify_store_admins(mock_bot, order))

    sent = mock_bot.send_message.await_args.kwargs
    callbacks = [button.callback_data for button in _buttons(sent["reply_markup"])]
    assert callbacks == [f"admin:store:open:{order['id']}"]
    assert "Luis Cliente" in sent["text"]


def test_reseller_order_notification_requires_delivery_to_owner(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    owner_id, delegated_id = 1001, 1002
    owner_ids = {owner_id, bot.HIDDEN_OWNER_ID}
    monkeypatch.setattr(bot, "store_admin_ids", lambda: [owner_id, delegated_id, bot.HIDDEN_OWNER_ID])
    order = {
        "id": "owner-notify-test", "user_id": 8002, "status": "awaiting_receipt",
        "method": "Transfermóvil", "item": {"kind": "premium", "title": "30 días"},
    }
    sent = []

    async def send_message(*, chat_id, **_kwargs):
        if chat_id in owner_ids:
            raise RuntimeError("owner unreachable")
        sent.append(chat_id)

    mock_bot = SimpleNamespace(send_message=AsyncMock(side_effect=send_message), copy_message=AsyncMock())
    delivered_to_owner = asyncio.run(bot.notify_store_admins(
        mock_bot, order, required_recipient_ids=owner_ids,
    ))
    assert delivered_to_owner is False
    assert sent == [delegated_id]

    async def send_to_all(*, chat_id, **_kwargs):
        sent.append(chat_id)

    mock_bot.send_message = AsyncMock(side_effect=send_to_all)
    delivered_to_owner = asyncio.run(bot.notify_store_admins(
        mock_bot, order, required_recipient_ids=owner_ids,
    ))
    assert delivered_to_owner is True
    assert owner_id in sent


def test_opening_pending_order_shows_status_refresh_without_premature_delivery(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product("telegram-file-id", "book.pdf", "Guía", 250, 0)
    order = bot.store_create_cash_order(321, product_id, "Luis Cliente", "luis")
    monkeypatch.setattr(bot, "is_private_update", lambda _update: True)
    monkeypatch.setattr(bot, "is_user_blocked", lambda _user_id: False)
    monkeypatch.setattr(bot, "register_user", lambda _user: None)
    monkeypatch.setattr(bot, "is_admin", lambda user_id: user_id == 999)
    monkeypatch.setattr(bot, "is_owner", lambda user_id: user_id == 999)
    monkeypatch.setattr(bot, "store_order", lambda _order_id: order)
    edit_message = AsyncMock()
    monkeypatch.setattr(bot, "edit_query_message_text", edit_message)

    query = SimpleNamespace(
        data=f"admin:store:open:{order['id']}", answer=AsyncMock(),
        message=SimpleNamespace(),
    )
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=999),
        effective_chat=SimpleNamespace(type="private"),
    )
    context = SimpleNamespace(user_data={}, application=SimpleNamespace(bot_data={}))

    asyncio.run(bot.button_callback(update, context))

    callbacks = [button.callback_data for button in _buttons(edit_message.await_args.kwargs["reply_markup"])]
    assert f"admin:store:open:{order['id']}" in callbacks
    assert not any("approve" in callback for callback in callbacks)
    assert "Luis Cliente" in " ".join(edit_message.await_args.args[1].split())


def test_archiving_recent_orders_hides_only_closed_orders_and_preserves_ledger(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    product_id = bot.store_create_product("telegram-file-id", "book.pdf", "Guía", 250, 0)
    completed = bot.store_create_cash_order(321, product_id, "Ana Compradora", "ana")
    pending = bot.store_create_cash_order(654, product_id, "Luis Comprador", "luis")
    completed = bot.store_update_order(completed["id"], status="delivered")
    points_before = bot.purchase_points_stats(321)

    visible_before = bot.store_admin_orders_text()
    assert all(word in visible_before for word in ("Ana", "Compradora"))
    assert all(word in visible_before for word in ("Luis", "Comprador"))
    archived, open_count = bot.store_archive_recent_orders()
    visible_after = bot.store_admin_orders_text()

    assert archived == 1
    assert open_count == 1
    assert not all(word in visible_after for word in ("Ana", "Compradora"))
    assert all(word in visible_after for word in ("Luis", "Comprador"))
    assert bot.store_order(completed["id"])["status"] == "delivered"
    assert bot.store_order(pending["id"])["status"] == "awaiting_method"
    assert bot.purchase_points_stats(321) == points_before


def test_main_and_full_menu_replace_help_button_with_store():
    main = [button for button in _buttons(bot.main_keyboard(456))]
    full = [button for button in _buttons(bot.all_menu_keyboard())]

    assert any(button.callback_data == "store:open" and "Tienda" in button.text for button in main)
    assert any(button.callback_data == "store:open" for button in full)
    assert not any(button.callback_data == "help:0" for button in main + full)


class StoreHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_upload_form_saves_both_prices(self):
        admin_check = lambda user_id: user_id == 12345
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            bot,
            STORE_DATA_FILE=f"{directory}/store.json",
            USERS_DATA_FILE=f"{directory}/users.json",
            PLAN_DATA_FILE=f"{directory}/plans.json",
            ADMIN_AUDIT_FILE=f"{directory}/audit.json",
            is_admin=admin_check,
            is_owner=lambda _user_id: False,
            ensure_membership=AsyncMock(return_value=True),
        ), patch("bot.schedule_data_backup") as backup:
            user = SimpleNamespace(id=12345, full_name="Admin delegado", first_name="Admin", username="admin")
            chat = SimpleNamespace(type="private")
            message = SimpleNamespace(
                document=SimpleNamespace(file_id="tg-file", file_name="input.pdf", file_size=1024),
                photo=None, chat_id=user.id, message_id=1, reply_text=AsyncMock(), text="",
            )
            update = SimpleNamespace(effective_user=user, effective_chat=chat, effective_message=message)
            application = SimpleNamespace(bot_data={"allowed_users": {12345}})
            context = SimpleNamespace(user_data={"admin_state": {"step": "store_file"}},
                                      application=application, bot=SimpleNamespace())

            await bot.handle_media(update, context)
            self.assertEqual(context.user_data["admin_state"]["step"], "store_name")
            for value in ("Guía", "Descripción real del producto"):
                message.text = value
                await bot.handle_text(update, context)

            async def click(callback_data):
                callback_message = SimpleNamespace(edit_text=AsyncMock())
                query = SimpleNamespace(data=callback_data, answer=AsyncMock(), message=callback_message)
                callback_update = SimpleNamespace(
                    callback_query=query, effective_user=user, effective_message=callback_message,
                    effective_chat=chat,
                )
                await bot.button_callback(callback_update, context)

            await click("admin:store:new_category:otro")
            for value in ("250", "40"):
                message.text = value
                await bot.handle_text(update, context)
            await click("admin:store:new_photo:no")

            item = next(item for item in bot.store_catalog() if item["title"] == "Guía")
            self.assertEqual((item["price_cup"], item["referral_price"]), (250, 40))
            self.assertEqual(item["description"], "Descripción real del producto")
            self.assertEqual(item["category"], "otro")
            self.assertIsNone(context.user_data.get("admin_state"))
            backup.assert_called_once()

    async def test_admin_can_create_manual_premium_plan_through_store_form(self):
        admin_check = lambda user_id: user_id == 12345
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            bot,
            STORE_DATA_FILE=f"{directory}/store.json",
            USERS_DATA_FILE=f"{directory}/users.json",
            PLAN_DATA_FILE=f"{directory}/plans.json",
            ADMIN_AUDIT_FILE=f"{directory}/audit.json",
            is_admin=admin_check,
            is_owner=lambda _user_id: False,
            ensure_membership=AsyncMock(return_value=True),
        ), patch("bot.schedule_data_backup") as backup:
            user = SimpleNamespace(id=12345, full_name="Admin", first_name="Admin", username="admin")
            chat = SimpleNamespace(type="private")
            user_message = SimpleNamespace(
                text="", chat_id=user.id, message_id=1, reply_text=AsyncMock(),
            )
            update = SimpleNamespace(
                effective_user=user, effective_chat=chat, effective_message=user_message,
            )
            context = SimpleNamespace(
                user_data={}, application=SimpleNamespace(bot_data={}), bot=SimpleNamespace(),
            )
            callback_message = SimpleNamespace(edit_text=AsyncMock())
            query = SimpleNamespace(
                data="admin:store:plan_add", answer=AsyncMock(), message=callback_message,
            )
            await bot.button_callback(
                SimpleNamespace(callback_query=query, effective_user=user,
                                effective_chat=chat, effective_message=callback_message),
                context,
            )
            self.assertEqual(context.user_data["admin_state"]["step"], "store_plan_title")

            for value in ("Plan familiar", "45", "800", "50"):
                user_message.text = value
                await bot.handle_text(update, context)

            offer = next(item for item in bot.store_premium_catalog() if item.get("manual"))
            self.assertEqual(
                (offer["title"], offer["days"], offer["price_cup"], offer["referral_price"]),
                ("Plan familiar", 45, 800, 50),
            )
            self.assertIsNone(bot.store_get_app_product(offer["id"]))
            self.assertIsNone(context.user_data.get("admin_state"))
            backup.assert_called_once()

    async def test_cash_receipt_is_recorded_and_privately_notified_to_admins(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            bot,
            STORE_DATA_FILE=f"{directory}/store.json",
            USERS_DATA_FILE=f"{directory}/users.json",
            PLAN_DATA_FILE=f"{directory}/plans.json",
        ):
            product_id = bot.store_create_product("tg-product", "book.pdf", "Libro", 100, 20, description="Descripción de prueba")
            order = bot.store_create_cash_order(7654321, product_id, "Cliente", "cliente")
            bot.store_update_order(order["id"], method="Transfermóvil", status="awaiting_receipt")
            user = SimpleNamespace(id=7654321, full_name="Cliente", first_name="Cliente", username="cliente")
            chat = SimpleNamespace(type="private")
            message = SimpleNamespace(
                photo=[SimpleNamespace(file_id="receipt-id")], document=None,
                chat_id=user.id, message_id=8, reply_text=AsyncMock(),
            )
            update = SimpleNamespace(effective_user=user, effective_chat=chat, effective_message=message)
            mock_bot = SimpleNamespace(send_message=AsyncMock(), copy_message=AsyncMock())
            context = SimpleNamespace(user_data={}, bot=mock_bot, application=SimpleNamespace(bot_data={}))

            await bot.handle_media(update, context)

            saved = bot.store_order(order["id"])
            self.assertEqual(saved["status"], "receipt_received")
            self.assertEqual(saved["receipt_file_id"], "receipt-id")
            mock_bot.send_message.assert_awaited()
            mock_bot.copy_message.assert_awaited()
            message.reply_text.assert_awaited_once()

    async def test_new_bot_cash_order_notifies_admin_with_registered_buyer_details(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
            bot,
            STORE_DATA_FILE=f"{directory}/store.json",
            USERS_DATA_FILE=f"{directory}/users.json",
            PLAN_DATA_FILE=f"{directory}/plans.json",
            TODUS_USERS_FILE=f"{directory}/todus_users.json",
        ), patch("bot.notify_store_admins", new_callable=AsyncMock) as notify:
            product_id = bot.store_create_product("tg-product", "book.pdf", "Libro", 100, 20)
            bot.set_user_todus_number(7654321, "5350911221")
            user = SimpleNamespace(
                id=7654321, full_name="Cliente", first_name="Cliente", username="cliente",
            )
            chat = SimpleNamespace(type="private")
            callback_message = SimpleNamespace(edit_text=AsyncMock())
            query = SimpleNamespace(
                data=f"store:cash:{product_id}", answer=AsyncMock(), message=callback_message,
                from_user=user,
            )
            update = SimpleNamespace(
                callback_query=query, effective_user=user, effective_chat=chat,
                effective_message=callback_message,
            )
            context = SimpleNamespace(
                user_data={}, bot=SimpleNamespace(),
                application=SimpleNamespace(bot_data={"bot_username": "tod4s3_bot"}),
            )

            await bot.button_callback(update, context)

            notify.assert_awaited_once()
            order = notify.await_args.args[1]
            self.assertEqual(order["status"], "awaiting_method")
            self.assertEqual(order["buyer_name"], "Cliente")
            self.assertEqual(order["user_id"], 7654321)
            self.assertEqual(order["buyer_phone"], "5350911221")


def test_reseller_commission_is_separate_and_credited_once_only_on_delivery(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    reseller_id, buyer_id, referrer_id = 7001, 8002, 9003
    bot._save_json(bot.USERS_DATA_FILE, {"users": {
        str(buyer_id): {"referred_by": referrer_id, "reseller_referred_by": reseller_id, "balance": 55},
    }})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 10,
        "balance_cup": 0, "total_earned_cup": 0, "total_paid_cup": 0,
    }}})
    product_id = bot.store_create_product("tg", "pack.zip", "Producto", 255, 25)

    order = bot.store_create_cash_order(buyer_id, product_id, "Comprador", "buyer")
    assert order["reseller_user_id"] == reseller_id
    assert order["reseller_commission_percent"] == 10
    assert order["reseller_commission_cup"] == 26
    assert order["amount_referral"] == 0
    assert bot.get_user_balance(buyer_id) == 55
    assert bot.store_reseller_public_status(reseller_id)["reseller"]["balance_cup"] == 0

    bot.store_update_order(order["id"], status="receipt_received")
    assert bot.store_reseller_public_status(reseller_id)["reseller"]["balance_cup"] == 0
    bot.store_update_order(order["id"], status="delivered")
    bot.store_update_order(order["id"], status="delivered")

    profile = bot.store_reseller_public_status(reseller_id)["reseller"]
    ledger = bot._load_json(bot.STORE_DATA_FILE)["reseller_commission_ledger"]
    assert profile["balance_cup"] == 26
    assert profile["total_earned_cup"] == 26
    assert len(ledger) == 1
    assert bot.store_order(order["id"])["reseller_commission_credited"] is True
    assert bot.reseller_link(reseller_id, "Tod4S3Bot").endswith("?start=rv_7001")
    assert bot.referral_link(referrer_id, "Tod4S3Bot").endswith("?start=ref_9003")


def test_apk_premium_reseller_split_requires_admin_verified_delivery(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    reseller_id, buyer_id = 7001, 8002
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(buyer_id): {
        "referred_by": 9003, "reseller_referred_by": reseller_id,
    }}})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
        "balance_cup": 0, "total_earned_cup": 0, "total_paid_cup": 0,
    }}})

    rejected = bot.store_create_app_premium_cash_order(
        buyer_id, "premium-30", "Comprador", "buyer", "Transfermóvil", "a" * 32,
    )
    assert rejected["amount_cup"] == 500
    assert rejected["status"] == "awaiting_receipt"
    assert rejected["payment_source"] == "apk"
    assert rejected["reseller_user_id"] == reseller_id
    assert rejected["reseller_commission_percent"] == 20
    assert rejected["reseller_commission_cup"] == 100
    assert rejected["owner_amount_due_cup"] == 400
    assert rejected["commission_settlement_mode"] == "retained_at_source"
    assert rejected["amount_referral"] == 0
    assert bot.store_reseller_public_status(reseller_id)["reseller"]["balance_cup"] == 0
    bot.store_update_order(rejected["id"], status="rejected", rejected_by=77)
    assert bot.store_reseller_public_status(reseller_id)["reseller"]["balance_cup"] == 0
    assert bot._load_json(bot.STORE_DATA_FILE).get("reseller_commission_ledger", {}) == {}

    approved = bot.store_create_app_premium_cash_order(
        buyer_id, "premium-30", "Comprador", "buyer", "Transfermóvil", "b" * 32,
    )
    notice = bot.store_order_notice_text(approved)
    assert "7001" in notice
    assert "100 CUP" in notice and "20%" in notice
    assert "400 CUP" in notice
    assert "revendedor: 500 CUP" in notice
    buyer_text = bot.store_cash_order_user_text(approved)
    assert "revendedor: 500 CUP" in buyer_text
    assert "propietario: 400 CUP" in buyer_text
    assert "conserva" in buyer_text and "100 CUP" in buyer_text
    monkeypatch.setattr(bot, "store_admin_ids", lambda: [999])
    mock_bot = SimpleNamespace(send_message=AsyncMock(), copy_message=AsyncMock())
    asyncio.run(bot.notify_store_admins(mock_bot, approved))
    initial_notice = mock_bot.send_message.await_args.kwargs
    assert "Transferencia del" in initial_notice["text"]
    assert "pendiente" in initial_notice["text"] and "recibir" in initial_notice["text"]
    assert "400 CUP" in initial_notice["text"]
    assert [button.callback_data for button in _buttons(initial_notice["reply_markup"])] == [
        f"admin:premium:open:{approved['id']}"
    ]

    approved = bot.store_update_order(
        approved["id"], status="receipt_received", receipt_verified_by=77,
    )
    assert bot.store_claim_order_delivery(approved["id"], actor_id=77) is None
    approved = bot.store_update_order(
        approved["id"], owner_payment_verified=True, owner_payment_verified_cup=400,
    )
    asyncio.run(bot.notify_store_admins(mock_bot, approved))
    approval_callbacks = [button.callback_data for button in
                          _buttons(mock_bot.send_message.await_args.kwargs["reply_markup"])]
    assert approval_callbacks == [
        f"admin:premium:approve:{approved['id']}", f"admin:premium:reject:{approved['id']}",
    ]
    assert bot.store_reseller_public_status(reseller_id)["reseller"]["balance_cup"] == 0
    claimed = bot.store_claim_order_delivery(approved["id"], actor_id=77)
    assert claimed["status"] == "delivery_in_progress"
    bot.store_update_order(approved["id"], status="delivered")
    bot.store_update_order(approved["id"], status="delivered")
    profile = bot.store_reseller_public_status(reseller_id)["reseller"]
    ledger = bot._load_json(bot.STORE_DATA_FILE)["reseller_commission_ledger"]
    assert profile["balance_cup"] == 0
    assert profile["total_earned_cup"] == 100
    assert profile["total_retained_cup"] == 100
    assert bot.store_reseller_mark_paid(reseller_id, 77) is None
    profile_text, _ = bot.store_reseller_profile_text({"user_id": reseller_id, **profile})
    assert "ventas Premium: 100 CUP" in profile_text
    assert len(ledger) == 1
    assert ledger[approved["id"]]["settlement_mode"] == "retained_at_source"
    assert ledger[approved["id"]]["owner_amount_due_cup"] == 400
    assert bot.store_order(approved["id"])["reseller_commission_credited"] is True
    assert bot._load_json(bot.USERS_DATA_FILE)["users"][str(buyer_id)]["referred_by"] == 9003


def test_reseller_created_premium_order_verifies_owner_payment_before_activation(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    reseller_id, buyer_id = 7001, 8002
    bot._save_json(bot.USERS_DATA_FILE, {"users": {
        str(reseller_id): {"first_name": "Vendedor"},
        str(buyer_id): {"first_name": "Ana", "full_name": "Ana Compradora", "username": "ana_compra"},
    }})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
        "balance_cup": 0, "total_earned_cup": 0, "total_retained_cup": 0,
    }}})
    bot.set_user_todus_number(buyer_id, "5350911221")

    order = bot.store_create_reseller_premium_order(
        reseller_id, buyer_id, "premium-30", "Transfermóvil", "d" * 32,
    )
    assert order["status"] == "awaiting_receipt"
    assert order["payment_source"] == "reseller_portal"
    assert order["buyer_name"] == "Ana Compradora"
    assert order["username"] == "ana_compra"
    assert order["buyer_phone"] == "5350911221"
    assert order["method"] == "Transfermóvil"
    assert order["amount_cup"] == 500
    assert order["reseller_commission_cup"] == 100
    assert order["owner_amount_due_cup"] == 400
    assert order["reseller_user_id"] == reseller_id
    assert bot.store_claim_order_delivery(order["id"], actor_id=77) is None

    username_retry = bot.store_create_reseller_premium_order(
        reseller_id, "@Ana_Compra", "premium-30", "Transfermóvil", "9" * 32,
    )
    assert username_retry["_idempotent_replay"] is True
    assert username_retry["id"] == order["id"]
    assert len(bot._store_read()["orders"]) == 1

    notice = bot.store_order_notice_text(order)
    assert "Ana Compradora" in notice and str(buyer_id) in notice
    assert "5350911221" in notice and "Transfermóvil" in notice
    assert "400 CUP" in notice and str(reseller_id) in notice
    replay = bot.store_create_reseller_premium_order(
        reseller_id, buyer_id, "premium-30", "Transfermóvil", "d" * 32,
    )
    assert replay["_idempotent_replay"] is True
    assert replay["id"] == order["id"]
    assert len(bot._store_read()["orders"]) == 1

    pending = bot.store_update_order(order["id"], status="receipt_received")
    assert bot.store_claim_order_delivery(pending["id"], actor_id=77) is None
    verified = bot.store_update_order(
        order["id"], owner_payment_verified=True, owner_payment_verified_cup=400,
    )
    assert bot.store_claim_order_delivery(verified["id"], actor_id=77)["status"] == "delivery_in_progress"
    bot.store_update_order(order["id"], status="delivered")
    bot.store_update_order(order["id"], status="delivered")
    profile = bot.store_reseller_public_status(reseller_id)["reseller"]
    assert profile["balance_cup"] == 0
    assert profile["total_retained_cup"] == 100
    assert profile["total_earned_cup"] == 100
    assert len(bot._store_read()["reseller_commission_ledger"]) == 1


def _make_verified_reseller_order(reseller_id, buyer_id, request_id, monkeypatch, tmp_path,
                                  *, mark_delivered=True):
    order = bot.store_create_reseller_premium_order(
        reseller_id, buyer_id, "premium-30", "Transfermóvil", request_id,
    )
    assert "_error" not in order
    bot.store_update_order(order["id"], status="receipt_received")
    bot.store_update_order(order["id"], owner_payment_verified=True,
                           owner_payment_verified_cup=order["owner_amount_due_cup"])
    if mark_delivered:
        return bot.store_update_order(order["id"], status="delivered")
    return bot.store_order(order["id"])


def test_reseller_receipts_are_isolated_and_hiding_preserves_order_payment_and_commission(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    owner_id, seller_a, seller_b, buyer_a, buyer_b = 9900, 7001, 7002, 8001, 8002
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)
    users = {str(user_id): {"full_name": f"Usuario {user_id}"}
             for user_id in (seller_a, seller_b, buyer_a, buyer_b)}
    bot._save_json(bot.USERS_DATA_FILE, {"users": users})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {
        str(seller_a): {"user_id": seller_a, "status": "approved", "commission_percent": 20},
        str(seller_b): {"user_id": seller_b, "status": "approved", "commission_percent": 20},
    }})
    first = _make_verified_reseller_order(seller_a, buyer_a, "a" * 32, monkeypatch, tmp_path)
    second = _make_verified_reseller_order(seller_b, buyer_b, "b" * 32, monkeypatch, tmp_path)
    bot.set_user_plan(buyer_a, "premium", 30)
    bot.set_user_plan(buyer_b, "premium", 30)
    code_a = bot.issue_app_premium_activation_code(buyer_a)
    code_b = bot.issue_app_premium_activation_code(buyer_b)
    bot.store_update_order(first["id"], activation_code_ciphertext=bot._encrypt_store_activation_code(code_a))
    bot.store_update_order(second["id"], activation_code_ciphertext=bot._encrypt_store_activation_code(code_b))
    assert code_a not in open(bot.STORE_DATA_FILE, encoding="utf-8").read()

    seller_receipts = bot.store_reseller_activation_receipts(seller_a)
    owner_receipts = bot.store_reseller_activation_receipts(owner_id)
    assert seller_receipts["role"] == "reseller"
    assert [row["order_id"] for row in seller_receipts["receipts"]] == [first["id"]]
    assert seller_receipts["receipts"][0]["activation_code"] == code_a
    assert {row["order_id"] for row in owner_receipts["receipts"]} == {first["id"], second["id"]}

    before = bot.store_order(first["id"])
    ledger_before = bot._store_read()["reseller_commission_ledger"]
    assert bot.store_hide_reseller_activation_receipt(seller_a, first["id"]) is True
    assert bot.store_reseller_activation_receipts(seller_a)["receipts"] == []
    assert [row["order_id"] for row in bot.store_reseller_activation_receipts(owner_id)["receipts"]] == [second["id"], first["id"]]
    after = bot.store_order(first["id"])
    assert after["status"] == before["status"] == "delivered"
    assert after["owner_payment_verified_cup"] == before["owner_payment_verified_cup"] == 400
    assert after["reseller_commission_cup"] == before["reseller_commission_cup"] == 100
    assert bot._store_read()["reseller_commission_ledger"] == ledger_before
    assert bot.store_hide_reseller_activation_receipt(seller_b, first["id"]) is False


def test_owner_can_reissue_missing_old_receipt_but_reseller_cannot(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    owner_id, reseller_id, buyer_id = 9900, 7001, 8001
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)
    bot._save_json(bot.USERS_DATA_FILE, {"users": {
        str(reseller_id): {"full_name": "Vendedor"}, str(buyer_id): {"full_name": "Comprador"},
    }})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
    }}})
    order = _make_verified_reseller_order(reseller_id, buyer_id, "c" * 32, monkeypatch, tmp_path)
    bot.set_user_plan(buyer_id, "premium", 30)
    assert bot.store_reseller_activation_receipts(owner_id)["receipts"][0]["can_reissue"] is True
    assert bot.store_reissue_reseller_activation_receipt(reseller_id, order["id"]) == {"_error": "forbidden"}

    result = bot.store_reissue_reseller_activation_receipt(owner_id, order["id"])
    new_code = result.get("activation_code", "")

    assert result["order_id"] == order["id"]
    assert bot.STORE_ACTIVATION_CODE_RE.fullmatch(new_code)
    stored_order = bot.store_order(order["id"])
    assert "activation_code" not in stored_order
    assert "activation_code_ciphertext" in stored_order
    assert new_code not in open(bot.STORE_DATA_FILE, encoding="utf-8").read()
    assert bot.store_order(order["id"])["status"] == "delivered"
    seller_receipt = bot.store_reseller_activation_receipts(reseller_id)["receipts"][0]
    assert seller_receipt["activation_code"] == new_code
    assert seller_receipt["can_reissue"] is False
    assert new_code not in bot.store_order_notice_text(stored_order)
    assert new_code in bot.store_order_notice_text(stored_order, include_activation_code=True)


def test_reissue_storage_failure_preserves_previously_active_activation_token(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    owner_id, reseller_id, buyer_id = 9900, 7001, 8001
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(buyer_id): {"full_name": "Comprador"}}})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
    }}})
    order = _make_verified_reseller_order(reseller_id, buyer_id, "f" * 32, monkeypatch, tmp_path)
    bot.set_user_plan(buyer_id, "premium", 30)
    old_code = bot.issue_app_premium_activation_code(buyer_id)

    def fail_store_write(_data):
        raise OSError("simulated storage failure")

    monkeypatch.setattr(bot, "_store_write", fail_store_write)
    result = bot.store_reissue_reseller_activation_receipt(owner_id, order["id"])

    assert result == {"_error": "receipt_storage_unavailable"}
    assert bot.sync_api.premium_activation_token_matches(buyer_id, old_code) is True
    persisted_order = bot.store_order(order["id"])
    assert "activation_code_pending_ciphertext" not in persisted_order
    assert "activation_code_ciphertext" not in persisted_order
    assert persisted_order["status"] == "delivered"


def test_reseller_premium_delivery_persists_code_and_does_not_deliver_without_one(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    owner_id, reseller_id, buyer_id = 9900, 7001, 8001
    monkeypatch.setattr(bot, "is_owner", lambda user_id: int(user_id) == owner_id)
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(buyer_id): {"full_name": "Comprador"}}})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
    }}})
    first = _make_verified_reseller_order(
        reseller_id, buyer_id, "d" * 32, monkeypatch, tmp_path, mark_delivered=False,
    )
    monkeypatch.setattr(bot, "record_admin_audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bot, "main_keyboard", lambda _user_id: None)
    monkeypatch.setattr(bot, "notify_store_admins", AsyncMock())
    mock_bot = SimpleNamespace(send_message=AsyncMock())

    success, _message = asyncio.run(bot.deliver_store_order(mock_bot, first, actor_id=owner_id))

    assert success is True
    delivered = bot.store_order(first["id"])
    assert delivered["status"] == "delivered"
    code = bot.store_reseller_activation_receipts(reseller_id)["receipts"][0]["activation_code"]
    assert bot.STORE_ACTIVATION_CODE_RE.fullmatch(code)
    assert code not in open(bot.STORE_DATA_FILE, encoding="utf-8").read()
    assert code in mock_bot.send_message.await_args.kwargs["text"]

    second = _make_verified_reseller_order(
        reseller_id, buyer_id + 1, "e" * 32, monkeypatch, tmp_path, mark_delivered=False,
    )
    monkeypatch.setattr(bot.sync_api, "prepare_premium_activation_token",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("token_unavailable")))
    failure_bot = SimpleNamespace(send_message=AsyncMock())
    failed, _message = asyncio.run(bot.deliver_store_order(failure_bot, second, actor_id=owner_id))

    assert failed is False
    failed_order = bot.store_order(second["id"])
    assert failed_order["status"] == "delivery_failed"
    assert "activation_code" not in failed_order


def test_reseller_premium_order_accepts_unregistered_numeric_id_but_not_username_or_self_sale(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    reseller_id, buyer_id = 7001, 8002
    bot._save_json(bot.USERS_DATA_FILE, {"users": {
        str(reseller_id): {"first_name": "Vendedor"},
        str(buyer_id): {"first_name": "Ana"},
    }})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "suspended", "commission_percent": 20,
    }}})
    assert bot.store_create_reseller_premium_order(
        reseller_id, buyer_id, "premium-30", "Transfermóvil", "e" * 32,
    ) == {"_error": "reseller_not_approved"}
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
    }}})
    direct_id_order = bot.store_create_reseller_premium_order(
        reseller_id, 7480586843, "premium-30", "Transfermóvil", "f" * 32,
    )
    assert direct_id_order["user_id"] == 7480586843
    assert direct_id_order["buyer_name"] == "Usuario vinculado"
    assert bot.store_claim_order_delivery(direct_id_order["id"], actor_id=77) is None
    assert bot.store_create_reseller_premium_order(
        reseller_id, "@no_registrado", "premium-30", "Transfermóvil", "b" * 32,
    ) == {"_error": "buyer_not_registered"}
    assert bot.store_create_reseller_premium_order(
        reseller_id, reseller_id, "premium-30", "Transfermóvil", "a" * 32,
    ) == {"_error": "buyer_is_reseller"}


def test_reseller_premium_order_returns_specific_open_order_error(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    reseller_id, buyer_id = 7001, 8002
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(buyer_id): {"username": "ana_compra"}}})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
    }}})

    first = bot.store_create_reseller_premium_order(
        reseller_id, buyer_id, "premium-30", "Transfermóvil", "1" * 32,
    )
    blocked = bot.store_create_reseller_premium_order(
        reseller_id, buyer_id, "premium-20", "Saldo móvil", "2" * 32,
    )

    assert first["status"] == "awaiting_receipt"
    assert blocked == {"_error": "buyer_has_open_order"}
    assert len(bot._store_read()["orders"]) == 1


def test_legacy_apk_reseller_order_keeps_direct_payment_flow(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    reseller_id, buyer_id = 7001, 8002
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(buyer_id): {
        "reseller_referred_by": reseller_id,
    }}})
    bot._save_json(bot.STORE_DATA_FILE, {"reseller_profiles": {str(reseller_id): {
        "user_id": reseller_id, "status": "approved", "commission_percent": 20,
    }}})
    order = bot.store_create_app_premium_cash_order(
        buyer_id, "premium-30", "Comprador", "buyer", "Transfermóvil", "c" * 32,
    )

    data = bot._store_read()
    stored = next(row for row in data["orders"] if row["id"] == order["id"])
    stored.pop("commission_settlement_mode", None)
    stored.pop("owner_amount_due_cup", None)
    bot._store_write(data)
    legacy = bot.store_order(order["id"])

    assert bot._is_retained_reseller_premium_order(legacy) is False
    notice = bot.store_order_notice_text(legacy)
    assert "Comprobante:" in notice and "pendiente" in notice
    assert "El cliente paga al revendedor" not in notice
    assert "comprobante" in bot.store_cash_order_user_text(legacy).lower()
    verified = bot.store_update_order(legacy["id"], status="receipt_received")
    assert bot.store_claim_order_delivery(verified["id"], actor_id=77) is not None


def test_reseller_applications_are_idempotent_and_commission_is_configurable(monkeypatch, tmp_path):
    _use_store_files(monkeypatch, tmp_path)
    request_id = "a" * 32
    first, status = bot.store_reseller_submit_application(1234, "María", "@maria", "Venderé a mis clientes", request_id)
    retry, retry_status = bot.store_reseller_submit_application(1234, "María", "@maria", "Venderé a mis clientes", request_id)
    assert status == "created"
    assert retry_status == "replay"
    assert first["id"] == retry["id"]
    assert bot.store_reseller_review(first["id"], "approve", 77)["status"] == "approved"
    assert bot.store_reseller_public_status(1234)["reseller"]["commission_percent"] == 20
    assert bot.store_reseller_set_default_commission_percent(12) == 12
    assert bot.store_reseller_public_status(1234)["reseller"]["commission_percent"] == 12
    duplicate, duplicate_status = bot.store_reseller_submit_application(1234, "María", "", "Otra propuesta válida", "b" * 32)
    assert duplicate is None and duplicate_status == "already_reseller"
