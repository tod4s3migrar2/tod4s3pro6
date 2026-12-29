from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOT_SOURCE = (ROOT / "bot.py").read_text(encoding="utf-8")
BOT_TREE = ast.parse(BOT_SOURCE)


def load_order_creator(pending_order):
    function = next(
        node for node in BOT_TREE.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "store_create_app_premium_cash_order"
    )
    namespace = {
        "store_premium_catalog": lambda: [{"id": "premium-5"}],
        "store_registered_buyer_identity": lambda user_id, name, username: (name, username),
        "store_create_cash_order": lambda *args, **kwargs: None,
        "store_open_order_for_user": lambda user_id: pending_order,
    }
    isolated = ast.Module(body=[function], type_ignores=[])
    exec(compile(isolated, "bot.py", "exec"), namespace)
    return namespace["store_create_app_premium_cash_order"]


class PremiumOrderRetryTests(unittest.TestCase):
    def test_reuses_same_pending_plan_and_payment_method(self):
        pending = {
            "id": "order-123",
            "item_id": "premium-5",
            "method": "Transfermóvil",
            "status": "awaiting_receipt",
        }
        result = load_order_creator(pending)(
            5721542653, "premium-5", "Test User", "test_user",
            "Transfermóvil", "a" * 32,
        )
        self.assertEqual(result["id"], "order-123")
        self.assertTrue(result["_idempotent_replay"])

    def test_does_not_reuse_pending_order_for_different_method(self):
        pending = {
            "id": "order-123",
            "item_id": "premium-5",
            "method": "Transfermóvil",
            "status": "awaiting_receipt",
        }
        result = load_order_creator(pending)(
            5721542653, "premium-5", "Test User", "test_user",
            "Saldo móvil", "b" * 32,
        )
        self.assertIsNone(result)

    def test_returns_none_when_no_pending_order_exists(self):
        result = load_order_creator(None)(
            5721542653, "premium-5", "Test User", "test_user",
            "Transfermóvil", "c" * 32,
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
