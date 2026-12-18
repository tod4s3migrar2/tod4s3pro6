import tempfile
import unittest
from pathlib import Path

import admin_api


class AdminApiAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_state_file = admin_api._STATE_FILE
        self.old_checker = admin_api._ADMIN_CHECKER
        self.old_owner = admin_api._OWNER_CHECKER
        self.old_sections = admin_api._SECTION_LIST
        self.old_reader = admin_api._SECTION_READER
        self.old_executor = admin_api._ACTION_EXECUTOR
        self.old_attempts = admin_api._PAIR_ATTEMPTS
        admin_api._STATE_FILE = Path(self.temp_dir.name) / "admin.json"
        admin_api._PAIR_ATTEMPTS = {}
        self.admins = {123, 456}
        self.owners = {123}
        self.executed = []
        admin_api.configure_runtime(
            admin_checker=lambda uid: uid in self.admins,
            owner_checker=lambda uid: uid in self.owners,
            section_list=lambda uid: ([{"id": "overview", "title": "Inicio"}]
                                      if uid in self.admins else []),
            section_reader=lambda uid, name: {"id": name, "title": "Inicio", "summary": "ok", "items": [], "actions": []},
            action_executor=self._execute,
        )

    def tearDown(self):
        admin_api._STATE_FILE = self.old_state_file
        admin_api.configure_runtime(
            admin_checker=self.old_checker or (lambda _uid: False),
            owner_checker=self.old_owner or (lambda _uid: False),
            section_list=self.old_sections or (lambda _uid: []),
            section_reader=self.old_reader or (lambda _uid, _name: {}),
            action_executor=self.old_executor or (lambda _uid, _action, _args: {}),
        )
        admin_api._PAIR_ATTEMPTS = self.old_attempts
        self.temp_dir.cleanup()

    def _execute(self, user_id, action, args):
        self.executed.append((user_id, action, args))
        return {"ok": True, "message": "done"}

    def _paired_token(self, user_id=123, client="127.0.0.1"):
        code = admin_api.issue_pairing_code(user_id)
        payload, status = admin_api.exchange_pairing_code(code, "android-installation-1234", client)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        return code, payload["token"]

    def test_pairing_code_is_single_use_and_sync_state_is_separate(self):
        code, token = self._paired_token()
        second, status = admin_api.exchange_pairing_code(code, "android-installation-5678", "127.0.0.2")
        self.assertEqual(status, 401)
        self.assertFalse(second["ok"])
        identity, error, status = admin_api.identity_for_token(token)
        self.assertEqual(status, 200)
        self.assertIsNone(error)
        self.assertEqual(identity["user_id"], 123)
        self.assertEqual(identity["role"], "owner")

    def test_non_admin_cannot_issue_pairing_code(self):
        with self.assertRaises(PermissionError):
            admin_api.issue_pairing_code(999)

    def test_session_is_revoked_when_telegram_role_is_removed(self):
        _code, token = self._paired_token()
        self.admins.remove(123)
        identity, error, status = admin_api.identity_for_token(token)
        self.assertIsNone(identity)
        self.assertEqual(status, 403)
        self.assertEqual(error, "admin_required")

    def test_action_requires_live_admin_role_and_uses_server_identity(self):
        _code, token = self._paired_token(456, "127.0.0.3")
        result, status = admin_api.execute_action(token, "safe_action", {"value": "x"})
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.assertEqual(self.executed[-1][0], 456)
        self.admins.remove(456)
        result, status = admin_api.execute_action(token, "safe_action", {})
        self.assertEqual(status, 403)
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.executed), 1)

    def test_sections_are_not_available_without_current_admin_role(self):
        _code, token = self._paired_token(456, "127.0.0.4")
        me, status = admin_api.me(token)
        self.assertEqual(status, 200)
        self.assertEqual(me["sections"][0]["id"], "overview")
        self.admins.remove(456)
        section, status = admin_api.get_section(token, "overview")
        self.assertEqual(status, 403)
        self.assertFalse(section["ok"])

    def test_logout_revokes_only_the_selected_admin_session(self):
        _code, first = self._paired_token(123, "127.0.0.5")
        _code, second = self._paired_token(456, "127.0.0.6")
        result, status = admin_api.logout(first)
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.assertEqual(admin_api.identity_for_token(first)[2], 401)
        self.assertEqual(admin_api.identity_for_token(second)[2], 200)


if __name__ == "__main__":
    unittest.main()
