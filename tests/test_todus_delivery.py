import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bot


class ToDusDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.file_path = Path(self.temp_dir.name) / "prueba.bin"
        self.file_path.write_bytes(b"contenido de prueba")

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def http_error(status: int):
        response = SimpleNamespace(status_code=status)
        return __import__("requests").exceptions.HTTPError(
            "respuesta HTTP de prueba con URL firmada oculta",
            response=response,
        )

    def make_client(self, put_side_effect=None):
        client = Mock()
        client.reserve_upload_url.return_value = (
            "https://upload.example/put?X-Amz-Signature=NO_REGISTRAR",
            "https://download.example/file",
        )
        if put_side_effect is None:
            client.session.put.return_value.raise_for_status.return_value = None
        else:
            response = Mock()
            response.raise_for_status.side_effect = put_side_effect
            client.session.put.return_value = response
        client.send_file_message.return_value = "message-1"
        return client

    def test_put_http_error_reports_stage_and_status_without_signed_url(self):
        error = self.http_error(403)
        first = self.make_client(error)
        second = self.make_client(error)
        with patch.object(bot, "get_todus_client", side_effect=[first, second]), \
             patch.object(bot, "record_todus_sent_message"):
            with self.assertRaises(RuntimeError) as caught:
                bot.deliver_part_via_todus(self.file_path, "prueba.bin", 19, "test-target")

        message = str(caught.exception)
        self.assertIn("put_archivo", message)
        self.assertIn("HTTP 403", message)
        self.assertNotIn("X-Amz-Signature", message)
        self.assertNotIn("NO_REGISTRAR", message)
        first.send_file_message.assert_not_called()
        second.send_file_message.assert_not_called()

    def test_http_507_reports_storage_and_does_not_retry_or_relogin(self):
        client = self.make_client(self.http_error(507))
        with patch.object(bot, "get_todus_client", return_value=client) as get_client, \
             patch.object(bot, "record_todus_sent_message"):
            with self.assertRaises(RuntimeError) as caught:
                bot.deliver_part_via_todus(self.file_path, "prueba.bin", 19, "test-target")

        message = str(caught.exception).lower()
        self.assertIn("put_archivo", message)
        self.assertIn("http 507", message)
        self.assertIn("almacenamiento insuficiente", message)
        get_client.assert_called_once_with()
        client.session.put.assert_called_once()
        client.send_file_message.assert_not_called()

    def test_successful_upload_sends_message_and_records_delivery(self):
        client = self.make_client()
        with patch.object(bot, "get_todus_client", return_value=client), \
             patch.object(bot, "record_todus_sent_message") as record:
            result = bot.deliver_part_via_todus(
                self.file_path, "prueba.bin", 19, "test-target", 123, "task-1"
            )

        self.assertEqual(result, "https://download.example/file")
        client.send_file_message.assert_called_once()
        record.assert_called_once_with("test-target", "message-1", 123, "task-1")

    def test_reauthentication_error_is_reported_as_its_own_stage(self):
        client = self.make_client(self.http_error(502))
        relogin_error = self.http_error(503)
        with patch.object(
            bot, "get_todus_client", side_effect=[client, relogin_error]
        ), patch.object(bot, "record_todus_sent_message"):
            with self.assertRaises(RuntimeError) as caught:
                bot.deliver_part_via_todus(self.file_path, "prueba.bin", 19, "test-target")

        self.assertIn("reautenticacion", str(caught.exception))
        self.assertIn("HTTP 503", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
