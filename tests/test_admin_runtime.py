import asyncio
import unittest
from types import SimpleNamespace

import admin_runtime
import bot
import pytest


class AdminRuntimeValidationTests(unittest.TestCase):
    def test_integer_fields_reject_fractions_booleans_and_decimal_strings(self):
        for value in (12, "12", 12.0):
            self.assertEqual(admin_runtime._int_arg({"value": value}, "value"), 12)
        for value in (12.5, "12.5", True, None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    admin_runtime._int_arg({"value": value}, "value")

    def test_plan_action_does_not_report_success_when_file_did_not_change(self):
        bot = SimpleNamespace(
            is_admin=lambda _user_id: True,
            is_owner=lambda _user_id: False,
            set_user_plan=lambda _user_id, plan, _days: {"plan": plan},
            PLAN_DATA_FILE="unused-test-path",
            _load_json=lambda _path: {},
            record_admin_audit=lambda *_args, **_kwargs: self.fail("audit must not record an unsaved plan"),
        )
        args = {"user_id": 98765, "plan": "premium", "days": 30, "confirm_text": "ACTIVAR"}
        with self.assertRaisesRegex(ValueError, "plan_persistence_failed"):
            asyncio.run(admin_runtime._execute_action(bot, SimpleNamespace(), 123, "set_user_plan", args))


def test_admin_orders_show_buyer_and_clear_only_closed_orders(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "STORE_DATA_FILE", str(tmp_path / "store.json"))
    monkeypatch.setattr(bot, "USERS_DATA_FILE", str(tmp_path / "users.json"))
    monkeypatch.setattr(bot, "TODUS_USERS_FILE", str(tmp_path / "todus_users.json"))
    monkeypatch.setattr(bot, "PLAN_DATA_FILE", str(tmp_path / "plans.json"))
    monkeypatch.setattr(bot, "ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.json"))
    monkeypatch.setattr(bot, "is_admin", lambda user_id: user_id == 999)
    product_id = bot.store_create_product("file-id", "guide.pdf", "Guía", 250, 0)
    completed = bot.store_create_cash_order(321, product_id, "Ana Compradora", "ana")
    pending = bot.store_create_cash_order(654, product_id, "Luis Comprador", "luis")
    completed = bot.store_update_order(completed["id"], status="delivered")

    section = admin_runtime._read_section_sync(bot, SimpleNamespace(bot_data={}), 999, "orders")
    assert any("Ana Compradora (@ana)" in item.get("detail", "") for item in section["items"])
    assert any(action["id"] == "orders_clear_recent" for action in section["actions"])

    with pytest.raises(ValueError, match="confirmation_required"):
        asyncio.run(admin_runtime._execute_action(
            bot, SimpleNamespace(), 999, "orders_clear_recent", {"confirm_text": "BORRAR"},
        ))

    result = asyncio.run(admin_runtime._execute_action(
        bot, SimpleNamespace(), 999, "orders_clear_recent", {"confirm_text": "VACIAR"},
    ))

    assert result["ok"] is True
    assert "Pedidos finalizados ocultos de la lista: 1" in result["message"]
    assert bot.store_order(completed["id"])["status"] == "delivered"
    assert [row["id"] for row in bot.store_admin_recent_orders(18)] == [pending["id"]]


if __name__ == "__main__":
    unittest.main()
