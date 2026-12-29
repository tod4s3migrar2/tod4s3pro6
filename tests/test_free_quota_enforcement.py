from __future__ import annotations

import ast
import asyncio
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOT_SOURCE = (ROOT / "bot.py").read_text(encoding="utf-8")
BOT_TREE = ast.parse(BOT_SOURCE)


def top_level_function(name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    return next(
        node for node in BOT_TREE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def production_helpers() -> dict:
    selected = [
        top_level_function("_transfer_size_exceeds_limit"),
        top_level_function("_make_limited_progress_callback"),
    ]
    namespace = {"asyncio": asyncio}
    exec(compile(ast.Module(body=selected, type_ignores=[]), "bot.py", "exec"), namespace)
    return namespace


class FreeQuotaEnforcementTests(unittest.TestCase):
    def test_limit_allows_exact_balance_but_rejects_any_excess(self):
        exceeds = production_helpers()["_transfer_size_exceeds_limit"]
        self.assertFalse(exceeds(250 * 1024**2, 250 * 1024**2))
        self.assertTrue(exceeds(250 * 1024**2 + 1, 250 * 1024**2))
        self.assertFalse(exceeds(10**12, None))
        self.assertTrue(exceeds(1, 0))

    def test_telethon_progress_callback_aborts_over_limit_chunk(self):
        helpers = production_helpers()
        loop = asyncio.new_event_loop()
        reports = []

        async def progress(received, total):
            reports.append((received, total))

        try:
            callback = helpers["_make_limited_progress_callback"](progress, 100, loop)
            callback(100, 200)
            loop.run_until_complete(asyncio.sleep(0))
            self.assertEqual(reports, [(100, 200)])
            with self.assertRaisesRegex(ValueError, "límite disponible"):
                callback(101, 200)
            self.assertEqual(reports, [(100, 200)])
        finally:
            loop.close()

    def test_task_worker_passes_effective_limit_to_telegram_downloader(self):
        process_task = top_level_function("process_task")
        calls = [
            node for node in ast.walk(process_task)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "download_telegram_media"
        ]
        self.assertEqual(len(calls), 1)
        kwargs = {keyword.arg: keyword.value for keyword in calls[0].keywords}
        self.assertIsInstance(kwargs.get("max_bytes"), ast.Name)
        self.assertEqual(kwargs["max_bytes"].id, "max_bytes")


if __name__ == "__main__":
    unittest.main()
