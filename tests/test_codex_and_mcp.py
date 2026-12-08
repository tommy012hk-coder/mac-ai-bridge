"""Mocked unit tests for codex CLI target, MCP stdio server, and Mac setup helpers."""

from __future__ import annotations

import io
import json
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_ai_bridge.automation import BridgeError, ask
from mac_ai_bridge.codex_cli import ask_codex
from mac_ai_bridge.mcp_server import BridgeClient, McpServer
from mac_ai_bridge.setup_mac import (
    LAUNCHD_LABEL,
    build_launchd_plist,
    doctor_report,
    format_doctor_report,
    setup_codex,
    setup_launchd,
    upsert_agents_md,
    upsert_codex_config_toml,
)


class CodexCliTests(unittest.TestCase):
    def test_ask_codex_reads_output_last_message_file(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            out_idx = cmd.index("--output-last-message") + 1
            Path(cmd[out_idx]).write_text("PONG\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="noisy stdout", stderr="")

        reply = ask_codex(
            "Please reply with PONG",
            codex_bin=Path("/Users/tommy/.local/bin/codex"),
            runner=fake_run,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(captured["kwargs"]["input"], "Please reply with PONG")
        self.assertIn("--skip-git-repo-check", captured["cmd"])
        self.assertIn("--sandbox", captured["cmd"])
        self.assertIn("read-only", captured["cmd"])
        self.assertEqual(captured["cmd"][-1], "-")

    def test_ask_codex_falls_back_to_stdout_when_output_file_empty(self):
        def fake_run(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, stdout="Direct reply\n", stderr="")

        reply = ask_codex("Hello", codex_bin=Path("/usr/bin/codex"), runner=fake_run)
        self.assertEqual(reply, "Direct reply")

    def test_ask_codex_reports_nonzero_exit(self):
        def fake_run(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not logged in")

        with self.assertRaisesRegex(BridgeError, "not logged in"):
            ask_codex("Hello", codex_bin=Path("/usr/bin/codex"), runner=fake_run)

    def test_ask_codex_rejects_invalid_sandbox(self):
        with self.assertRaisesRegex(BridgeError, "Invalid Codex sandbox mode"):
            ask_codex(
                "Hello",
                codex_bin=Path("/usr/bin/codex"),
                sandbox="unsafe-mode",
                runner=lambda *a, **k: None,
            )

    def test_ask_routes_codex_without_swift_helper_and_rejects_chat(self):
        with patch("mac_ai_bridge.codex_cli.ask_codex", return_value="PONG") as mocked:
            with patch("mac_ai_bridge.automation.subprocess.run") as run:
                self.assertEqual(ask("codex", "Hello"), "PONG")
        run.assert_not_called()
        mocked.assert_called_once_with("Hello")

        with self.assertRaisesRegex(BridgeError, "only supported for the grokbot"):
            ask("codex", "Hello", chat="drill")


class _FakeHttpResponse:
    def __init__(self, body: str):
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class McpServerTests(unittest.TestCase):
    def test_stdio_initialize_list_and_tool_calls(self):
        client = BridgeClient(
            mode="direct",
            ask_fn=lambda app, prompt, chat=None: f"{app}:{chat}:{prompt}",
            list_chats_fn=lambda: ["Lulu", "Drill · ChatGPT"],
            list_raw_fn=lambda: ["Lulu, 主要 Bot", "Drill · ChatGPT"],
            read_reply_fn=lambda chat=None: f"last:{chat}",
            doctor_fn=lambda: {"ok": True, "warnings": []},
        )
        server = McpServer(client)

        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "grokbot_ask",
                    "arguments": {"prompt": "PONG", "chat": "drill"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "grokbot_list_chats", "arguments": {"raw": True}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "grokbot_read", "arguments": {"chat": "lulu"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "bridge_doctor", "arguments": {}},
            },
        ]
        stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        stdout = io.StringIO()
        server.serve_stdio(stdin=stdin, stdout=stdout)

        responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line]
        self.assertEqual([r["id"] for r in responses], [1, 2, 3, 4, 5, 6])
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")
        tool_names = [t["name"] for t in responses[1]["result"]["tools"]]
        self.assertIn("grokbot_ask", tool_names)
        self.assertIn("mac_ai_ask", tool_names)
        self.assertEqual(
            responses[2]["result"]["content"][0]["text"], "grokbot:drill:PONG"
        )
        self.assertFalse(responses[2]["result"]["isError"])
        chats_payload = json.loads(responses[3]["result"]["content"][0]["text"])
        self.assertEqual(chats_payload["chats"], ["Lulu", "Drill · ChatGPT"])
        self.assertIn("Lulu, 主要 Bot", chats_payload["raw_buttons"])
        self.assertEqual(responses[4]["result"]["content"][0]["text"], "last:lulu")
        doctor_payload = json.loads(responses[5]["result"]["content"][0]["text"])
        self.assertTrue(doctor_payload["ok"])

    def test_tool_bridge_error_returns_is_error_true(self):
        def failing_ask(app, prompt, chat=None):
            raise BridgeError("Accessibility permission required")

        server = McpServer(BridgeClient(mode="direct", ask_fn=failing_ask))
        resp = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "grokbot_ask", "arguments": {"prompt": "hi"}},
            }
        )
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("Accessibility permission required", resp["result"]["content"][0]["text"])

    def test_auto_mode_falls_back_to_direct_when_daemon_lacks_accessibility(self):
        called = {"direct": 0, "http_paths": []}

        def fake_http(req, timeout=None):
            called["http_paths"].append(req.full_url)
            if req.full_url.endswith("/doctor"):
                return _FakeHttpResponse(
                    json.dumps({"ok": False, "permissions": {"accessibility": False}})
                )
            raise AssertionError(f"Should not call HTTP ask when daemon lacks AX: {req.full_url}")

        def direct_ask(app, prompt, chat=None):
            called["direct"] += 1
            return "direct-pong"

        client = BridgeClient(
            mode="auto",
            bridge_url="http://127.0.0.1:8765",
            ask_fn=direct_ask,
            http_open=fake_http,
        )
        self.assertEqual(client.ask("grokbot", "ping", chat="lulu"), "direct-pong")
        self.assertEqual(called["direct"], 1)

    def test_auto_mode_uses_http_when_daemon_has_accessibility(self):
        def fake_http(req, timeout=None):
            if req.full_url.endswith("/doctor"):
                return _FakeHttpResponse(
                    json.dumps({"ok": True, "permissions": {"accessibility": True}})
                )
            if req.full_url.endswith("/ask"):
                return _FakeHttpResponse("http-pong")
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        client = BridgeClient(
            mode="auto",
            bridge_url="http://127.0.0.1:8765",
            ask_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should use http")),
            http_open=fake_http,
        )
        self.assertEqual(client.ask("grokbot", "ping", chat="drill"), "http-pong")


class SetupMacTests(unittest.TestCase):
    def test_upsert_codex_config_preserves_existing_sections_and_is_idempotent(self):
        existing = (
            'notify = ["SkyComputerUseClient", "turn-ended"]\n\n'
            '[plugins."openai-bundled.computer-use"]\n'
            "enabled = true\n\n"
            "[mcp_servers.node_repl]\n"
            'command = "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node_repl"\n'
            "args = []\n\n"
            "[desktop]\n"
            'theme = "system"\n'
        )
        first = upsert_codex_config_toml(
            existing, repo_root=Path("/Users/tommy/Projects/mac-ai-bridge")
        )
        self.assertIn("[mcp_servers.node_repl]", first)
        self.assertIn('[plugins."openai-bundled.computer-use"]', first)
        self.assertIn("[desktop]", first)
        self.assertIn("[mcp_servers.mac_ai_bridge]", first)
        self.assertIn("[mcp_servers.mac_ai_bridge.env]", first)
        self.assertIn("tool_timeout_sec = 210", first)

        second = upsert_codex_config_toml(
            first, repo_root=Path("/Users/tommy/Projects/mac-ai-bridge")
        )
        self.assertEqual(first, second)
        self.assertEqual(second.count("[mcp_servers.mac_ai_bridge]"), 1)

    def test_upsert_agents_md_preserves_user_notes_and_is_idempotent(self):
        existing = "# Personal rules\n\nKeep replies concise.\n"
        first = upsert_agents_md(existing, repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"))
        self.assertIn("# Personal rules", first)
        self.assertIn("Keep replies concise.", first)
        self.assertIn("grokbot_ask", first)
        second = upsert_agents_md(first, repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"))
        self.assertEqual(first, second)

    def test_setup_codex_writes_config_agents_and_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            codex_home = Path(tmp) / ".codex"
            codex_home.mkdir()
            (codex_home / "config.toml").write_text(
                "[mcp_servers.node_repl]\ncommand = \"node_repl\"\nargs = []\n",
                encoding="utf-8",
            )
            dry = setup_codex(
                codex_home=codex_home,
                repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"),
                dry_run=True,
            )
            self.assertTrue(dry["dry_run"])
            self.assertFalse((codex_home / "AGENTS.md").exists())

            result = setup_codex(
                codex_home=codex_home,
                repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"),
                dry_run=False,
            )
            self.assertTrue(Path(result["config_toml"]).is_file())
            self.assertTrue(Path(result["agents_md"]).is_file())
            self.assertTrue(Path(result["skill_md"]).is_file())
            self.assertIn(
                "[mcp_servers.node_repl]",
                Path(result["config_toml"]).read_text(encoding="utf-8"),
            )
            self.assertIn(
                "[mcp_servers.mac_ai_bridge]",
                Path(result["config_toml"]).read_text(encoding="utf-8"),
            )

    def test_build_and_install_launchd_plist(self):
        plist_bytes = build_launchd_plist(
            repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"),
            log_dir=Path("/Users/tommy/Library/Logs"),
        )
        parsed = plistlib.loads(plist_bytes)
        self.assertEqual(parsed["Label"], LAUNCHD_LABEL)
        self.assertTrue(parsed["RunAtLoad"])
        self.assertTrue(parsed["KeepAlive"])
        self.assertIn("serve", parsed["ProgramArguments"])
        self.assertEqual(parsed["EnvironmentVariables"]["PYTHONDONTWRITEBYTECODE"], "1")

        with self.assertRaisesRegex(ValueError, "loopback"):
            build_launchd_plist(
                repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"),
                host="0.0.0.0",
            )

        with tempfile.TemporaryDirectory() as tmp:
            la_dir = Path(tmp) / "LaunchAgents"
            log_dir = Path(tmp) / "Logs"
            calls = []

            def fake_launchctl(cmd, **kwargs):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            installed = setup_launchd(
                repo_root=Path("/Users/tommy/Projects/mac-ai-bridge"),
                launch_agents_dir=la_dir,
                log_dir=log_dir,
                runner=fake_launchctl,
            )
            self.assertTrue(installed["loaded"])
            self.assertTrue(Path(installed["plist_path"]).is_file())
            self.assertEqual([c[1] for c in calls], ["bootout", "bootstrap", "kickstart"])

            removed = setup_launchd(
                launch_agents_dir=la_dir,
                uninstall=True,
                runner=fake_launchctl,
            )
            self.assertEqual(removed["action"], "uninstall")
            self.assertFalse(Path(installed["plist_path"]).exists())

    def test_doctor_report_and_formatter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            report = doctor_report(
                repo_root=root,
                codex_home=Path(tmp) / ".codex",
                launch_agents_dir=Path(tmp) / "LaunchAgents",
                check_http=False,
            )
            self.assertIn("permissions", report)
            self.assertIn("codex_wiring", report)
            self.assertIn("launchd", report)
            self.assertIn("disk", report)
            rendered = format_doctor_report(report)
            self.assertIn("mac-ai-bridge doctor", rendered)

    def test_cli_dry_run_commands(self):
        from mac_ai_bridge.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                code = main(["setup-codex", "--codex-home", tmp, "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("[mcp_servers.mac_ai_bridge]", stdout.getvalue())

            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                code = main(["setup-launchd", "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn(LAUNCHD_LABEL, stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
