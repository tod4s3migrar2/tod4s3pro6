import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bot


class DataPackageAndQuotaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.paths = {
            "USERS_DATA_FILE": bot.USERS_DATA_FILE,
            "PLAN_DATA_FILE": bot.PLAN_DATA_FILE,
            "USAGE_DATA_FILE": bot.USAGE_DATA_FILE,
            "STORE_DATA_FILE": bot.STORE_DATA_FILE,
        }
        bot.USERS_DATA_FILE = str(root / "users.json")
        bot.PLAN_DATA_FILE = str(root / "plans.json")
        bot.USAGE_DATA_FILE = str(root / "usage.json")
        bot.STORE_DATA_FILE = str(root / "store.json")
        bot._save_json(bot.PLAN_DATA_FILE, {})
        bot._save_json(bot.USAGE_DATA_FILE, {})
        bot._save_json(bot.STORE_DATA_FILE, {})

    def tearDown(self):
        for name, value in self.paths.items():
            setattr(bot, name, value)
        self.temp.cleanup()

    def save_account(self, user_id, account, plan="free"):
        users = bot._load_json(bot.USERS_DATA_FILE)
        users.setdefault("users", {})[str(user_id)] = {"user_id": user_id, **account}
        bot._save_json(bot.USERS_DATA_FILE, users)
        plans = bot._load_json(bot.PLAN_DATA_FILE)
        plans[str(user_id)] = {"plan": plan}
        bot._save_json(bot.PLAN_DATA_FILE, plans)

    def test_package_catalog_has_exact_sizes_and_referral_costs(self):
        self.assertEqual(
            {key: (value["bytes"], value["referrals"]) for key, value in bot.DATA_PACKAGES.items()},
            {
                "100mb": (100 * bot.MIB, 1),
                "200mb": (200 * bot.MIB, 2),
                "300mb": (300 * bot.MIB, 3),
                "400mb": (400 * bot.MIB, 4),
                "1gb": (1 * bot.GIB, 5),
                "2gb": (2 * bot.GIB, 6),
                "3gb": (3 * bot.GIB, 8),
                "5gb": (5 * bot.GIB, 10),
                "10gb": (10 * bot.GIB, 15),
            },
        )

    def test_historical_referrals_are_backfilled_once_and_new_invite_is_unique(self):
        inviter = 100
        self.save_account(inviter, {"balance": 20})
        users = bot._load_json(bot.USERS_DATA_FILE)
        users["users"].update({
            "201": {"user_id": 201, "referred_by": inviter},
            "202": {"user_id": 202, "referred_by": inviter},
            "bad": {"user_id": 203, "referred_by": "not-an-id"},
        })
        bot._save_json(bot.USERS_DATA_FILE, users)

        self.assertEqual(bot.referral_stats(inviter)["data_package_credits"], 2)
        persisted = bot._load_json(bot.USERS_DATA_FILE)
        self.assertEqual(persisted["users"][str(inviter)]["data_referral_credits_earned"], 2)

        # A later profile read does not repeat the historical migration.
        persisted["users"]["204"] = {"user_id": 204, "referred_by": inviter}
        bot._save_json(bot.USERS_DATA_FILE, persisted)
        self.assertEqual(bot.referral_stats(inviter)["data_package_credits"], 2)

        self.save_account(205, {"balance": 5})
        self.assertTrue(bot.apply_referral(205, inviter))
        self.assertFalse(bot.apply_referral(205, inviter))
        stats = bot.referral_stats(inviter)
        self.assertEqual(stats["valid"], 4)
        self.assertEqual(stats["data_package_credits"], 3)
        self.assertEqual(bot.get_user_balance(inviter), 25)

    def test_redemption_is_idempotent_and_does_not_spend_cash_or_purchase_points(self):
        self.save_account(300, {
            "balance": 77,
            "data_referral_credits_earned": 5,
            "data_referral_credits_spent": 0,
            "free_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_limit_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_reset_at": "2026-12-18T12:00:00+00:00",
            "data_bonus_remaining_bytes": 0,
            "data_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "data_quota_total_bytes": bot.FREE_JOIN_QUOTA_BYTES,
        })
        bot._save_json(bot.STORE_DATA_FILE, {"purchase_points_balances": {"300": 9}})

        first = bot.purchase_data_package(300, "1gb", "sync-request-abc")
        retry = bot.purchase_data_package(300, "1gb", "sync-request-abc")
        self.assertEqual(first, (True, "ok", 0, bot.FREE_JOIN_QUOTA_BYTES + bot.GIB))
        self.assertEqual(retry, (True, "duplicate", 0, bot.FREE_JOIN_QUOTA_BYTES + bot.GIB))
        self.assertEqual(bot.get_user_balance(300), 77)
        self.assertEqual(bot.purchase_points_stats(300)["balance"], 9)

        account = bot._load_json(bot.USERS_DATA_FILE)["users"]["300"]
        self.assertEqual(account["data_referral_credits_spent"], 5)
        self.assertEqual(account["data_bonus_remaining_bytes"], bot.GIB)
        self.assertEqual(len(bot._load_json(bot.USERS_DATA_FILE)["data_package_redemptions"]), 1)
        self.assertEqual(bot.purchase_data_package(300, "2gb", "sync-request-abc")[1], "request_conflict")

    def test_one_gib_is_rejected_with_only_600_mib_but_allowed_when_bonus_covers_it(self):
        user_id = 400
        self.save_account(user_id, {
            "free_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_limit_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_reset_at": "2026-12-18T12:00:00+00:00",
            "data_bonus_remaining_bytes": 0,
            "data_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "data_quota_total_bytes": bot.FREE_JOIN_QUOTA_BYTES,
        })
        application = SimpleNamespace(bot_data={})
        one_gib = bot.GIB
        limit = bot.available_transfer_size_limit(application, user_id, "before-bonus")
        self.assertEqual(limit, 600 * bot.MIB)
        self.assertGreater(one_gib, limit)
        accepted, _ = bot.reserve_data_quota(application, user_id, "too-large", one_gib)
        self.assertFalse(accepted)

        account = bot._load_json(bot.USERS_DATA_FILE)["users"][str(user_id)]
        account["data_referral_credits_earned"] = 5
        users = bot._load_json(bot.USERS_DATA_FILE)
        users["users"][str(user_id)] = account
        bot._save_json(bot.USERS_DATA_FILE, users)
        self.assertTrue(bot.purchase_data_package(user_id, "1gb", "bonus-request")[0])
        allowed_limit = bot.available_transfer_size_limit(application, user_id, "after-bonus")
        self.assertGreaterEqual(allowed_limit, one_gib)
        accepted, _ = bot.reserve_data_quota(application, user_id, "one-gib-transfer", one_gib)
        self.assertTrue(accepted)
        bot.add_daily_usage(user_id, one_gib)
        self.assertEqual(bot.get_remaining_quota(user_id), bot.FREE_JOIN_QUOTA_BYTES)
        self.assertEqual(
            bot._load_json(bot.USERS_DATA_FILE)["users"][str(user_id)]["data_bonus_remaining_bytes"],
            bot.FREE_JOIN_QUOTA_BYTES,
        )

    def test_parallel_reservations_cannot_exceed_remaining_quota(self):
        user_id = 500
        self.save_account(user_id, {
            "free_quota_remaining_bytes": 600 * bot.MIB,
            "free_quota_limit_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_reset_at": "2026-12-18T12:00:00+00:00",
            "data_bonus_remaining_bytes": 0,
            "data_quota_remaining_bytes": 600 * bot.MIB,
            "data_quota_total_bytes": bot.FREE_JOIN_QUOTA_BYTES,
        })
        application = SimpleNamespace(bot_data={})
        barrier = threading.Barrier(3)
        outcomes = []

        def reserve(task_id, amount):
            barrier.wait()
            outcomes.append(bot.reserve_data_quota(application, user_id, task_id, amount)[0])

        threads = [
            threading.Thread(target=reserve, args=("a", 400 * bot.MIB)),
            threading.Thread(target=reserve, args=("b", 300 * bot.MIB)),
        ]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=3)
        self.assertEqual(sum(outcomes), 1)
        self.assertLessEqual(
            sum(application.bot_data["data_quota_reservations"].values()), 600 * bot.MIB
        )

    def test_sync_bridge_returns_bonus_and_duplicate_status(self):
        user_id = 600
        self.save_account(user_id, {
            "data_referral_credits_earned": 5,
            "free_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_limit_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "free_quota_reset_at": "2026-12-18T12:00:00+00:00",
            "data_bonus_remaining_bytes": 0,
            "data_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
            "data_quota_total_bytes": bot.FREE_JOIN_QUOTA_BYTES,
        })
        application = SimpleNamespace(bot_data={})
        request = {"package_id": "1gb", "redemption_id": "sync-bridge-request"}
        with patch.object(bot, "schedule_data_backup") as schedule_backup:
            first, first_status = asyncio.run(bot.sync_app_task_request(
                application, "redeem_data_package", user_id, request,
            ))
            retry, retry_status = asyncio.run(bot.sync_app_task_request(
                application, "redeem_data_package", user_id, request,
            ))
        self.assertEqual(first_status, 200)
        self.assertEqual(retry_status, 200)
        self.assertEqual(first["data_bonus_remaining_bytes"], bot.GIB)
        self.assertFalse(first["duplicate"])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(first["data_package_credits"], 0)
        self.assertEqual(retry["data_package_credits"], 0)
        self.assertEqual(schedule_backup.call_count, 2)

    def test_backup_missing_destination_is_reported_only_once(self):
        application = SimpleNamespace(bot_data={"telegram_backup_layout": object()})
        with patch.object(bot, "configured_backup_chat_id", return_value=""), \
             patch.object(bot.log, "error") as error:
            bot.schedule_data_backup(application, "primer cambio")
            bot.schedule_data_backup(application, "segundo cambio")
        self.assertEqual(error.call_count, 1)
        self.assertIn("TELEGRAM_BACKUP_CHAT_ID", error.call_args.args[0])

    def test_backup_false_result_is_not_reported_as_success(self):
        application = SimpleNamespace(
            bot=SimpleNamespace(token="test-token"),
            bot_data={"telegram_backup_layout": object()},
        )

        async def no_confirmation(*args, **kwargs):
            return False

        async def run_attempts():
            for _ in range(2):
                bot.schedule_data_backup(application, "test")
                await application.bot_data["telegram_backup_pending_task"]

        with patch.object(bot, "configured_backup_chat_id", return_value="-100123"), \
             patch.object(bot, "backup_to_telegram", new=no_confirmation), \
             patch.object(bot.log, "warning") as warning, \
             patch.object(bot.log, "info") as info:
            asyncio.run(run_attempts())
        self.assertEqual(warning.call_count, 1)
        self.assertFalse(any("completado" in call.args[0] for call in info.call_args_list))


if __name__ == "__main__":
    unittest.main()
