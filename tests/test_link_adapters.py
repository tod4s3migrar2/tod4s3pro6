from __future__ import annotations

import tempfile
import unittest
import ast
from pathlib import Path

from link_site_adapters import (
    _download_url,
    _page_candidates,
    _terabox_share_code,
    _validate_public_url,
    is_mediafire_url,
    is_special_site_url,
    is_terabox_url,
)
from platform_downloads import (
    _format_selector,
    is_facebook_url,
    is_instagram_url,
    is_supported_platform_url,
    is_youtube_url,
)


class FakeResponse:
    def __init__(self, *, body=b"clip", content_type="video/mp4", filename="clip.mp4"):
        self.status_code = 200
        self.headers = {
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "Content-Disposition": f'attachment; filename="{filename}"',
        }
        self.body = body
        self.encoding = "utf-8"
        self.closed = False

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.body), min(chunk_size, 2)):
            yield self.body[offset:offset + min(chunk_size, 2)]

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.response


class LinkAdapterTests(unittest.TestCase):
    def test_domain_matching_does_not_accept_lookalike_domains(self):
        self.assertTrue(is_mediafire_url("https://www.mediafire.com/file/abc/name"))
        self.assertFalse(is_mediafire_url("https://mediafire.com.attacker.example/file/abc"))
        self.assertTrue(is_terabox_url("https://1024terabox.com/s/abc123"))
        self.assertFalse(is_terabox_url("https://terabox.com.attacker.example/s/abc123"))
        self.assertTrue(is_terabox_url("https://www.momerybox.com/s/abc123"))
        self.assertTrue(is_special_site_url("https://www.mediafire.com/file/abc/name"))

    def test_terabox_public_share_code_and_password_parameter(self):
        self.assertEqual(
            _terabox_share_code("https://www.terabox.com/s/1AbCdEf?pwd=Q7x9"),
            ("AbCdEf", "Q7x9"),
        )
        self.assertEqual(
            _terabox_share_code("https://www.terabox.com/share/link?surl=AbCdEf&pwd=Q7x9"),
            ("AbCdEf", "Q7x9"),
        )
        with self.assertRaises(ValueError):
            _terabox_share_code("https://www.terabox.com/s/../../etc")

    def test_html_page_parser_finds_open_graph_video_and_download_anchor(self):
        html = '''
        <meta property="og:video" content="https://cdn.example.org/public/video.mp4?token=sample">
        <a href="https://cdn.example.org/public/audio.mp3">Descargar audio</a>
        '''
        candidates, follows = _page_candidates(html, "https://example.org/post/1")
        self.assertIn("https://cdn.example.org/public/video.mp4?token=sample", candidates)
        self.assertIn("https://cdn.example.org/public/audio.mp3", candidates)
        self.assertEqual(follows, [])

    def test_private_and_local_addresses_are_rejected(self):
        for url in (
            "http://127.0.0.1/private.mp4",
            "http://10.0.0.1/private.mp4",
            "http://localhost/private.mp4",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _validate_public_url(url)

    def test_download_is_streamed_with_filename_and_progress(self):
        response = FakeResponse(body=b"abcd")
        session = FakeSession(response)
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            path, filename, size = _download_url(
                session,
                "https://8.8.8.8/video.mp4",
                Path(tmp),
                max_bytes=8,
                max_duration_seconds=0,
                progress_hook=lambda received, total: progress.append((received, total)),
            )
            self.assertEqual(path.read_bytes(), b"abcd")
            self.assertEqual(filename, "clip.mp4")
            self.assertEqual(size, 4)
            self.assertTrue(progress)
            self.assertTrue(response.closed)

    def test_download_rejects_html_and_cleans_partial_file(self):
        response = FakeResponse(body=b"<html>", content_type="text/html")
        session = FakeSession(response)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "página web"):
                _download_url(
                    session,
                    "https://8.8.8.8/video.mp4",
                    Path(tmp),
                    max_bytes=None,
                    max_duration_seconds=0,
                )
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertTrue(response.closed)

    def test_download_enforces_actual_byte_limit_and_removes_partial(self):
        response = FakeResponse(body=b"abcd")
        session = FakeSession(response)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "máximo permitido"):
                _download_url(
                    session,
                    "https://8.8.8.8/video.mp4",
                    Path(tmp),
                    max_bytes=3,
                    max_duration_seconds=0,
                )
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_download_cancellation_removes_partial(self):
        response = FakeResponse(body=b"abcd")
        session = FakeSession(response)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "cancelada"):
                _download_url(
                    session,
                    "https://8.8.8.8/video.mp4",
                    Path(tmp),
                    max_bytes=None,
                    max_duration_seconds=0,
                    is_cancelled=lambda: True,
                )
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_social_platform_detection_and_youtube_selector(self):
        facebook = "https://www.facebook.com/watch/?v=12345"
        instagram = "https://www.instagram.com/reel/abc123/"
        youtube = "https://www.youtube.com/watch?v=abcdefghijk"
        self.assertTrue(is_facebook_url(facebook))
        self.assertTrue(is_facebook_url("https://fb.com/watch/12345"))
        self.assertTrue(is_instagram_url(instagram))
        self.assertTrue(is_instagram_url("https://instagr.am/p/abc123/"))
        self.assertTrue(is_youtube_url(youtube))
        self.assertTrue(is_youtube_url("https://www.youtube-nocookie.com/embed/abcdefghijk"))
        self.assertTrue(is_supported_platform_url(facebook))
        self.assertTrue(is_supported_platform_url("https://fb.com/watch/12345"))
        self.assertTrue(is_supported_platform_url(instagram))
        self.assertTrue(is_supported_platform_url("https://instagr.am/p/abc123/"))
        self.assertTrue(is_supported_platform_url(youtube))
        self.assertIn("best", _format_selector("720"))


class ToDusPartFlowTests(unittest.TestCase):
    def test_part_splitting_is_lossless_and_respects_configured_size(self):
        bot_source = Path(__file__).resolve().parents[1] / "bot.py"
        tree = ast.parse(bot_source.read_text(encoding="utf-8"))
        selected = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in {"_part_filename", "split_into_parts"}
        ]
        namespace = {"Path": Path}
        isolated = ast.Module(body=selected, type_ignores=[])
        exec(compile(isolated, str(bot_source), "exec"), namespace)

        payload = b"video-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "clip.mp4"
            source.write_bytes(payload)
            parts = namespace["split_into_parts"](source, source.name, root / "parts", 4)
            self.assertEqual([part.stat().st_size for part in parts], [4, 4, 3])
            self.assertEqual(b"".join(part.read_bytes() for part in parts), payload)
            self.assertEqual([part.name for part in parts], [
                "clip.part001.mp4", "clip.part002.mp4", "clip.part003.mp4",
            ])

    def test_todus_put_uses_signed_url_and_does_not_add_bearer_header(self):
        bot_source = Path(__file__).resolve().parents[1] / "bot.py"
        tree = ast.parse(bot_source.read_text(encoding="utf-8"))
        node = next(
            item for item in tree.body
            if isinstance(item, ast.FunctionDef) and item.name == "deliver_part_via_todus"
        )
        source = ast.get_source_segment(bot_source.read_text(encoding="utf-8"), node)
        self.assertIn("client.session.put", source)
        self.assertIn('"User-Agent"', source)
        self.assertNotIn("Authorization", source)
        self.assertNotIn("Bearer", source)


if __name__ == "__main__":
    unittest.main()
