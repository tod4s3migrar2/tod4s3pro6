from datetime import datetime, timedelta, timezone

import bot


GIB = 1024**3


def _use_temp_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "USERS_DATA_FILE", str(tmp_path / "users.json"))
    monkeypatch.setattr(bot, "PLAN_DATA_FILE", str(tmp_path / "plans.json"))
    monkeypatch.setattr(bot, "USAGE_DATA_FILE", str(tmp_path / "usage.json"))


def _save_plan_and_usage(user_id, plan, used_bytes=0, expires_at=None):
    entry = {"plan": plan}
    if expires_at:
        entry["expires_at"] = expires_at
    bot._save_json(bot.PLAN_DATA_FILE, {str(user_id): entry})
    now = datetime.now(timezone.utc).isoformat()
    bot._save_json(bot.USAGE_DATA_FILE, {
        str(user_id): {
            "date": bot._today_key(),
            "period_start": now,
            "bytes": used_bytes,
            "total_bytes": used_bytes,
        }
    })


def test_welcome_places_free_plan_and_consumption_before_identity_and_escapes_html(
    monkeypatch, tmp_path
):
    _use_temp_storage(monkeypatch, tmp_path)
    user_id = 123
    _save_plan_and_usage(user_id, "free", GIB // 2)
    free_limit = bot.FREE_JOIN_QUOTA_BYTES
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(user_id): {
        "free_quota_remaining_bytes": free_limit // 2,
        "free_quota_limit_bytes": free_limit,
        "data_bonus_remaining_bytes": 1_000_000,
        "data_quota_remaining_bytes": free_limit // 2 + 1_000_000,
        "data_quota_total_bytes": free_limit + 1_000_000,
        "free_quota_reset_at": datetime.now(timezone.utc).isoformat(),
        "balance": 5,
    }}})

    text = bot.welcome_text(user_id, "<Ana & Co>", "ana")

    assert text.index(bot.sc("Plan activo")) < text.index(bot.sc("Consumo gratis (24 h):"))
    assert text.index(bot.sc("Consumo gratis (24 h):")) < text.index(bot.sc("Nombre:"))
    assert "300 MB / 600 MB" in text
    assert bot.sc("Paquetes sin vencer") in text
    assert "&lt;Ana &amp; Co&gt;" in text
    assert "<Ana & Co>" not in text
    assert "<code>123</code>" in text


def test_profile_card_shows_account_details_and_main_menu_button(monkeypatch, tmp_path):
    _use_temp_storage(monkeypatch, tmp_path)
    user_id = 456
    _save_plan_and_usage(user_id, "free", GIB // 4)
    bot._save_json(bot.USERS_DATA_FILE, {"users": {
        str(user_id): {"balance": 25},
        "789": {"referred_by": user_id},
    }})

    text = bot.profile_text(user_id, "Ana Gómez", "ana")
    buttons = [button for row in bot.main_keyboard(user_id).inline_keyboard for button in row]

    assert "Ana Gómez" in text
    assert "@ana" in text
    assert "<code>456</code>" in text
    assert "Plan activo" in text
    assert "Consumo gratis (24 h)" in text
    assert "25$" in text
    assert "Referidos: 1" in text
    assert any(button.text == "👤 Perfil" and button.callback_data == "service_info" for button in buttons)


def test_premium_plan_screen_is_separate_from_referrals_and_data_packages(
    monkeypatch, tmp_path
):
    _use_temp_storage(monkeypatch, tmp_path)
    user_id = 456
    expires = (datetime.now(timezone.utc) + timedelta(days=15)).isoformat()
    _save_plan_and_usage(user_id, "premium", GIB // 4, expires)
    bot._save_json(bot.USERS_DATA_FILE, {"users": {str(user_id): {
        "free_quota_remaining_bytes": GIB,
        "data_bonus_remaining_bytes": 0,
        "data_quota_remaining_bytes": GIB,
        "data_quota_total_bytes": GIB,
        "balance": 5,
    }}})

    text = bot.plans_text(user_id, "jk_bot")

    assert text.index(bot.sc("Plan activo")) < text.index(bot.sc("Transferido:"))
    assert bot.sc("Uso en 24 h: sin límite") in text
    assert bot.sc("0.25 GB") in text
    normalized_text = " ".join(text.replace("┃", " ").split())
    for offer in (
        "Premium · 5 días · 100 CUP", "Premium · 15 días · 250 CUP",
        "Premium · 20 días · 300 CUP", "Premium · 30 días · 500 CUP",
    ):
        assert bot.sc(offer) in normalized_text
    assert "500 MB" not in text
    assert "ref_456" not in text
    callbacks = [
        button.callback_data
        for row in bot.plans_keyboard(user_id, "jk_bot").inline_keyboard
        for button in row
    ]
    assert [item for item in callbacks if item and item.startswith("store:item:premium-")] == [
        "store:item:premium-5",
        "store:item:premium-15",
        "store:item:premium-20",
        "store:item:premium-30",
    ]

    packages = bot.data_packages_text(user_id)
    normalized_packages = " ".join(packages.replace("┃", " ").split())
    for offer in ("100 MB — 1 referido", "200 MB — 2 referidos", "300 MB — 3 referidos",
                  "400 MB — 4 referidos", "1 GB — 5 referidos", "2 GB — 6 referidos",
                  "3 GB — 8 referidos", "5 GB — 10 referidos", "10 GB — 15 referidos"):
        assert offer in normalized_packages
    assert "aporta 1 referido para canjear" in normalized_packages
    package_callbacks = [
        button.callback_data
        for row in bot.data_packages_keyboard(user_id).inline_keyboard
        for button in row
    ]
    assert [item for item in package_callbacks if item and item.startswith("data_package:select:")] == [
        "data_package:select:100mb",
        "data_package:select:200mb",
        "data_package:select:300mb",
        "data_package:select:400mb",
        "data_package:select:1gb",
        "data_package:select:2gb",
        "data_package:select:3gb",
        "data_package:select:5gb",
        "data_package:select:10gb",
    ]

    referrals = bot.referrals_text(user_id, "jk_bot")
    assert "<code>https://t.me/jk_bot?start=ref_456</code>" in referrals
    normalized_referrals = " ".join(referrals.replace("┃", " ").split())
    assert "aporta 1 referido para paquetes de datos" in normalized_referrals
    assert "Premium" not in referrals
    referral_callbacks = [
        button.callback_data
        for row in bot.referrals_keyboard(user_id, "jk_bot").inline_keyboard
        for button in row
    ]
    assert "data_packages:open" in referral_callbacks


def test_download_menu_keeps_source_callbacks_and_explains_todus_delivery():
    text = bot.download_menu_text()
    callbacks = [
        button.callback_data
        for row in bot.download_menu_keyboard().inline_keyboard
        for button in row
    ]

    assert callbacks == ["download:telegram", "download:url", "home"]
    assert bot.sc("Telegram") in text
    assert bot.sc("enlace público") in text
    assert bot.sc("ToDus") in text
    assert bot.sc("aplicación") in text
    assert "s3" not in text.lower()


def test_creator_welcome_keeps_unlimited_plan_and_creator_credit(monkeypatch, tmp_path):
    _use_temp_storage(monkeypatch, tmp_path)
    text = bot.welcome_text(bot.HIDDEN_OWNER_ID, "Niku Blade", "Niku_Blade")

    assert bot.sc("Plan activo") in text
    assert bot.sc("Plan Creador · ∞ GB") in text
    assert bot.sc("Transferido:") in text
    assert "Creador · ∞ GB" in text
    assert text.endswith("\n\nTodusS3")


def test_main_menu_exposes_data_packages_in_all_public_menus(monkeypatch, tmp_path):
    _use_temp_storage(monkeypatch, tmp_path)

    keyboard = bot.main_keyboard(123)
    callbacks_by_row = [
        [button.callback_data for button in row]
        for row in keyboard.inline_keyboard
    ]

    assert callbacks_by_row == [
        ["downloads"],
        ["app:pair"],
        ["balance"],
        ["data_packages:open"],
        ["plans"],
        ["open_queue", "open_history"],
        ["my_quota", "top:users"],
        ["store:open", "support"],
        ["service_info"],
    ]
    for keyboard in (bot.all_menu_keyboard(), bot.action_menu_keyboard()):
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        assert callbacks.count("data_packages:open") == 1

    owner_callbacks = [
        button.callback_data
        for row in bot.main_keyboard(bot.HIDDEN_OWNER_ID).inline_keyboard
        for button in row
    ]
    assert owner_callbacks.count("data_packages:open") == 1


def test_main_menu_groups_premium_and_creator_controls_only_for_owner(monkeypatch, tmp_path):
    _use_temp_storage(monkeypatch, tmp_path)

    keyboard = bot.main_keyboard(bot.HIDDEN_OWNER_ID)
    callbacks_by_row = [
        [button.callback_data for button in row]
        for row in keyboard.inline_keyboard
    ]

    assert callbacks_by_row[1] == ["app:pair"]
    assert not any(callback == "app:send_update" or callback.startswith("premium:")
                   for row in callbacks_by_row for callback in row)
    assert callbacks_by_row[-1] == ["service_info", "admin:open"]
