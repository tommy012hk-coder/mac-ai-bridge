import json
import subprocess
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import HTTPServer
from threading import Thread

from mac_ai_bridge.automation import BridgeError, ask
from mac_ai_bridge.server import BridgeHandler


class AutomationTests(unittest.TestCase):
    @patch("mac_ai_bridge.automation.Path.is_file", return_value=True)
    @patch("mac_ai_bridge.automation.Path.is_dir", return_value=True)
    @patch("mac_ai_bridge.automation.subprocess.run")
    def test_ask_uses_keyboard_helper_and_returns_reply(self, run, _is_dir, _is_file):
        run.side_effect = [
            None,
            type("Completed", (), {"stdout": "A reply\n", "stderr": ""})(),
        ]
        self.assertEqual(ask("gemini", "Hello"), "A reply")
        self.assertEqual(run.call_count, 2)
        command = run.call_args.args[0]
        self.assertIn("swift", command[0])
        self.assertIn("com.google.GeminiMacOS", command)
        self.assertIn("Hello", command)

    def test_rejects_unknown_app_before_launching(self):
        with self.assertRaisesRegex(BridgeError, "Unsupported app"):
            ask("browser", "Hello")

    def test_rejects_empty_prompt(self):
        with self.assertRaisesRegex(BridgeError, "non-empty"):
            ask("copilot", "  ")

    @patch("mac_ai_bridge.automation.Path.is_file", return_value=True)
    @patch("mac_ai_bridge.automation.Path.is_dir", return_value=True)
    @patch("mac_ai_bridge.automation.subprocess.run")
    def test_native_helper_errors_are_reported(self, run, _is_dir, _is_file):
        run.side_effect = [
            None,
            subprocess.CalledProcessError(
                1, ["swift"], stderr="macOS blocked keyboard/mouse control"
            ),
        ]
        with self.assertRaisesRegex(BridgeError, "macOS blocked keyboard/mouse control"):
            ask("vscode", "Hello")


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), BridgeHandler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    @patch("mac_ai_bridge.server.ask", return_value="sample response")
    def test_post_ask_returns_plain_text(self, ask_mock):
        body = json.dumps({"app": "gemini", "prompt": "Hello"}).encode()
        request = Request(
            f"{self.url}/ask",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            self.assertEqual(response.headers.get_content_type(), "text/plain")
            self.assertEqual(response.read().decode(), "sample response")
        ask_mock.assert_called_once_with("gemini", "Hello", chat=None)

    def test_post_ask_rejects_unknown_app(self):
        body = json.dumps({"app": "other", "prompt": "Hello"}).encode()
        request = Request(
            f"{self.url}/ask",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 400)

    def test_health_lists_available_apps(self):
        with urlopen(f"{self.url}/health") as response:
            data = json.loads(response.read())
        self.assertEqual(
            data["apps"], ["codex", "copilot", "gemini", "grokbot", "vscode"]
        )

    def test_doctor_endpoint_returns_report_with_http_listening(self):
        with patch(
            "mac_ai_bridge.setup_mac.doctor_report",
            return_value={
                "ok": True,
                "permissions": {"accessibility": True, "screen_recording": True},
                "launchd": {"http_listening": None},
                "warnings": [],
            },
        ):
            with urlopen(f"{self.url}/doctor") as response:
                data = json.loads(response.read())
        self.assertTrue(data["ok"])
        self.assertTrue(data["launchd"]["http_listening"])

    def test_get_chats_returns_sidebar_titles(self):
        with patch(
            "mac_ai_bridge.grokbot.list_chats", return_value=["Lulu", "Drill · ChatGPT"]
        ):
            with urlopen(f"{self.url}/chats") as response:
                data = json.loads(response.read())
        self.assertEqual(data["chats"], ["Lulu", "Drill · ChatGPT"])

    def test_get_chats_raw_includes_raw_buttons(self):
        with patch(
            "mac_ai_bridge.grokbot.list_chats", return_value=["Lulu"]
        ), patch(
            "mac_ai_bridge.grokbot.list_sidebar_buttons",
            return_value=["Lulu, 主要 Bot", "切換精簡側邊欄"],
        ):
            with urlopen(f"{self.url}/chats?raw=1") as response:
                data = json.loads(response.read())
        self.assertEqual(data["chats"], ["Lulu"])
        self.assertEqual(data["raw_buttons"], ["Lulu, 主要 Bot", "切換精簡側邊欄"])

    def test_get_read_returns_plain_text(self):
        with patch(
            "mac_ai_bridge.grokbot.read_last_reply", return_value="PONG"
        ) as read_mock:
            with urlopen(f"{self.url}/read?chat=drill") as response:
                self.assertEqual(response.headers.get_content_type(), "text/plain")
                self.assertEqual(response.read().decode(), "PONG")
        read_mock.assert_called_once_with(chat="drill")

    @patch("mac_ai_bridge.server.ask", side_effect=BridgeError("Screen Recording permission is required"))
    def test_post_ask_reports_ui_permission_errors(self, _ask_mock):
        body = json.dumps({"app": "vscode", "prompt": "Hello"}).encode()
        request = Request(
            f"{self.url}/ask",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 502)
        self.assertEqual(
            json.loads(raised.exception.read()),
            {"error": "Screen Recording permission is required"},
        )


if __name__ == "__main__":
    unittest.main()
