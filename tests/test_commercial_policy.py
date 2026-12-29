from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = ROOT / "bot.py"
WEB_STORE_PATH = ROOT / "web_store.py"
APK_PATH = ROOT / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java"
ADMIN_APK_PATH = ROOT / "sync-app/admin-app/src/main/java/com/tod4s3/admin/MainActivity.java"
APP_GRADLE_PATH = ROOT / "sync-app/app/build.gradle.kts"

BOT_SOURCE = BOT_PATH.read_text(encoding="utf-8")
WEB_STORE_SOURCE = WEB_STORE_PATH.read_text(encoding="utf-8")
APK_SOURCE = APK_PATH.read_text(encoding="utf-8")
ADMIN_APK_SOURCE = ADMIN_APK_PATH.read_text(encoding="utf-8")
APP_GRADLE_SOURCE = APP_GRADLE_PATH.read_text(encoding="utf-8")
BOT_TREE = ast.parse(BOT_SOURCE)


def assignment_value(name: str):
    for node in BOT_TREE.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return node.value
    raise AssertionError(f"Assignment not found: {name}")


def function_node(name: str) -> ast.FunctionDef:
    for node in BOT_TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"Function not found: {name}")


class CommercialPolicyTests(unittest.TestCase):
    def test_free_quota_is_250_mib(self):
        expression = ast.Expression(assignment_value("FREE_JOIN_QUOTA_BYTES"))
        value = eval(compile(expression, "bot.py", "eval"), {"MIB": 1024 ** 2})
        self.assertEqual(value, 250 * 1024 ** 2)

    def test_premium_cup_prices_are_canonical(self):
        offers = ast.literal_eval(assignment_value("STORE_PREMIUM_OFFERS"))
        self.assertEqual(
            {days: offers[days]["price_cup"] for days in (5, 15, 20, 30)},
            {5: 350, 15: 500, 20: 1000, 30: 1500},
        )

    def test_only_hardcoded_owner_can_manage_commercial_actions(self):
        owner_id = ast.literal_eval(assignment_value("HIDDEN_OWNER_ID"))
        namespace = {"HIDDEN_OWNER_ID": owner_id}
        isolated = ast.Module(body=[function_node("is_sales_owner")], type_ignores=[])
        exec(compile(isolated, "bot.py", "exec"), namespace)
        checker = namespace["is_sales_owner"]
        self.assertTrue(checker(owner_id))
        self.assertFalse(checker(owner_id + 1))
        self.assertFalse(checker(None))
        self.assertIn('callback_data.startswith(("admin:store", "admin:premium", "admin:plan:", "admin:dur:"))', BOT_SOURCE)
        self.assertIn('callback_data == "admin:sales"', BOT_SOURCE)

    def test_reseller_api_is_closed_with_gone_status(self):
        self.assertIn('path == "/api/app/reseller" or path.startswith("/api/app/reseller/")', WEB_STORE_SOURCE)
        self.assertIn('parsed.path == "/api/app/reseller" or parsed.path.startswith("/api/app/reseller/")', WEB_STORE_SOURCE)
        self.assertEqual(WEB_STORE_SOURCE.count('"error": "reseller_feature_disabled"}, 410'), 2)

    def test_general_store_is_closed_without_affecting_premium(self):
        self.assertIn('callback_data.startswith(("store:", "admin:store"))', BOT_SOURCE)
        visible_menus = "\n".join(
            ast.get_source_segment(BOT_SOURCE, function_node(name)) or ""
            for name in ("main_keyboard", "all_menu_keyboard", "admin_keyboard")
        )
        self.assertNotIn("store:open", visible_menus)
        self.assertNotIn('callback_data="admin:store"', visible_menus)
        self.assertEqual(WEB_STORE_SOURCE.count('"error": "store_feature_disabled"}, 410'), 2)
        post_allowlist = WEB_STORE_SOURCE.split("if parsed.path not in {", 1)[1].split("}:" , 1)[0]
        self.assertNotIn('"/api/app/store/order"', post_allowlist)
        self.assertNotIn('"/api/app/store/redeem"', post_allowlist)
        self.assertIn('"/api/app/premium/order"', WEB_STORE_SOURCE)
        self.assertNotIn('addTextTab(tabs, "Tienda"', APK_SOURCE)
        self.assertNotIn('addDrawerRow(rows, null, "", "Tienda"', APK_SOURCE)
        self.assertIn("isGeneralStoreDisabled", APK_SOURCE)

    def test_original_apk_has_only_owner_contact_and_no_reseller_ui(self):
        lower = APK_SOURCE.lower()
        self.assertNotIn("reseller", lower)
        self.assertNotIn("revendedor", lower)
        self.assertNotIn("fefefelix", lower)
        self.assertIn('"Vendedor oficial: @Niku_Blade"', APK_SOURCE)

    def test_original_apk_displays_new_quota_and_prices(self):
        for expected in (
            "250 MB cada 24 horas",
            '"350 CUP"',
            '"500 CUP"',
            '"1,000 CUP"',
            '"1,500 CUP"',
        ):
            self.assertIn(expected, APK_SOURCE)
        self.assertNotIn("600 MB", APK_SOURCE)
        self.assertNotIn('"100 CUP"', APK_SOURCE)
        self.assertNotIn('"300 CUP"', APK_SOURCE)

    def test_android_apps_use_vps_api_and_update_endpoint(self):
        api = "https://server6.ltmdkz.space:9444"
        self.assertIn(f'API_BASE = "{api}"', APK_SOURCE)
        self.assertIn(f'UPDATE_MANIFEST_URL = "{api}/android-update.json"', APK_SOURCE)
        self.assertIn('host.equals("server6.ltmdkz.space")', APK_SOURCE)
        self.assertNotIn("tod4s3pro6-production-6bad28b2.up.railway.app", APK_SOURCE)
        self.assertIn(f'API_BASE = "{api}"', ADMIN_APK_SOURCE)
        self.assertNotIn("tod4s3pro6-production-6bad28b2.up.railway.app", ADMIN_APK_SOURCE)
        self.assertIn("versionCode = 185", APP_GRADLE_SOURCE)
        self.assertIn('versionName = "1.9.9"', APP_GRADLE_SOURCE)


if __name__ == "__main__":
    unittest.main()
