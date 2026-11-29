import unittest
from pathlib import Path

from mac_ai_bridge.automation import BridgeError, ask
from mac_ai_bridge.grokbot import (
    DEFAULT_CHAT,
    _composer_matches,
    _reply_from_articles,
    ask_grokbot,
    resolve_chat,
)


def _ok(command, data):
    return {"ok": True, "command": command, "data": data}


def _match(**fields):
    return fields


class ReplyParsingTests(unittest.TestCase):
    def test_composer_accepts_dropped_trailing_newline(self):
        self.assertTrue(_composer_matches("Hello\n", "Hello"))
        self.assertTrue(_composer_matches("Hello", "Hello\n"))
        self.assertFalse(_composer_matches("Hell", "Hello"))

    def test_reply_is_the_article_after_the_sent_prompt(self):
        articles = [
            "你 older prompt",
            "Lulu older reply",
            "你 please reply with PONG",
            "Lulu 下午11:38:36",
            "Lulu PONG",
        ]
        self.assertEqual(
            _reply_from_articles(articles, "Lulu", "please reply with PONG"),
            "PONG",
        )

    def test_old_replies_are_not_returned(self):
        articles = [
            "你 please reply with PONG",
            "Lulu PONG",
            "你 a later prompt",
        ]
        self.assertIsNone(
            _reply_from_articles(articles, "Lulu", "please reply with PONG")
        )


class FakeDesktop:
    def __init__(self, heading="Lulu", composer="\n", articles=None, windows=None):
        self.heading = heading
        self.composer = composer
        self.articles = list(articles or [])
        self.windows = windows or [
            {"id": "w-120", "app_name": "Grok Bot", "title": "Grok Bot"}
        ]
        self.calls = []
        self._sent = False
        self._after_send_articles = None

    def primed_reply(self, prompt, reply, chat="Lulu"):
        self._after_send_articles = [
            f"你 {prompt}",
            f"{chat} 下午11:54:05",
            f"{chat} {reply}",
        ]

    def __call__(self, args):
        self.calls.append(list(args))
        command = args[0]
        if command == "list-windows":
            return _ok("list-windows", self.windows)
        if command == "focus-window":
            return _ok("focus-window", {"id": "w-120"})
        if command == "find":
            return self._find(args)
        if command == "set-value":
            self.composer = args[2]
            return _ok("set-value", {"value": self.composer})
        if command == "click":
            ref = args[1]
            if ref.startswith("@send") or "send" in ref:
                self.composer = "\n"
                self._sent = True
                if self._after_send_articles is not None:
                    self.articles = self._after_send_articles
            elif ref.startswith("@chat") or "lulu-btn" in ref:
                self.heading = "Lulu"
            return _ok("click", {})
        if command == "type":
            raise AssertionError("type must not be used for the Grok Bot composer")
        raise AssertionError(f"unexpected command: {args}")

    def _find(self, args):
        role = None
        name = None
        exact = "--exact" in args
        text = None
        for index, arg in enumerate(args):
            if arg == "--role":
                role = args[index + 1]
            elif arg == "--name":
                name = args[index + 1]
            elif arg == "--text":
                text = args[index + 1]
        if role == "heading":
            matches = []
            if self.heading == name or (text and text in self.heading):
                matches = [_match(name=self.heading, role="heading", ref_id="@heading")]
            return _ok("find", {"matches": matches})
        if role == "button" and name == "傳送訊息":
            return _ok(
                "find",
                {"matches": [_match(name="傳送訊息", role="button", ref_id="@send")]},
            )
        if role == "button":
            matches = []
            if name == "Lulu, 主要 Bot" or (text == "Lulu"):
                matches = [
                    _match(name="Lulu, 主要 Bot", role="button", ref_id="@chat-lulu-btn")
                ]
            return _ok("find", {"matches": matches})
        if role == "textfield":
            return _ok(
                "find",
                {
                    "matches": [
                        _match(
                            name="提示詞",
                            role="textfield",
                            ref_id="@composer",
                            value=self.composer,
                        )
                    ]
                },
            )
        if role == "article":
            matches = [_match(name=item, role="article") for item in self.articles]
            return _ok("find", {"matches": matches})
        return _ok("find", {"matches": []})


class AskGrokbotTests(unittest.TestCase):
    def test_sends_with_set_value_and_returns_reply(self):
        desktop = FakeDesktop(heading="Lulu", composer="\n")
        desktop.primed_reply("please reply with PONG", "PONG")
        opened = []
        reply = ask_grokbot(
            "please reply with PONG",
            runner=desktop,
            open_app=opened.append,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(opened, [Path("/Applications/Grok Bot.app")])
        commands = [call[0] for call in desktop.calls]
        self.assertIn("set-value", commands)
        self.assertNotIn("type", commands)
        set_value = next(call for call in desktop.calls if call[0] == "set-value")
        self.assertEqual(set_value[1:], ["@composer", "please reply with PONG"])

    def test_switches_from_another_chat_before_sending(self):
        desktop = FakeDesktop(heading="Mac-Bridge", composer="\n")
        desktop.primed_reply("hello Lulu", "ACK")
        reply = ask_grokbot(
            "hello Lulu",
            runner=desktop,
            open_app=lambda _path: None,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
        )
        self.assertEqual(reply, "ACK")
        self.assertEqual(desktop.heading, "Lulu")
        self.assertTrue(
            any(
                call[0] == "click" and "lulu-btn" in call[1]
                for call in desktop.calls
            )
        )

    def test_refuses_to_send_if_heading_is_not_the_requested_chat(self):
        desktop = FakeDesktop(heading="Mac-Bridge", composer="\n")

        def run(args):
            if args[0] == "find" and "--role" in args:
                role = args[args.index("--role") + 1]
                if role == "heading":
                    return _ok("find", {"matches": [_match(name="Mac-Bridge")]})
                if role == "button":
                    return _ok("find", {"matches": []})
            return desktop(args)

        with self.assertRaisesRegex(BridgeError, "Could not open the Lulu chat"):
            ask_grokbot(
                "hello",
                runner=run,
                open_app=lambda _path: None,
                sleep=lambda _seconds: None,
                timeout_seconds=1,
            )
        self.assertFalse(any(call[0] == "set-value" for call in desktop.calls if isinstance(call, list)))

    def test_accepts_composer_value_without_trailing_newline(self):
        desktop = FakeDesktop(heading="Lulu")

        def run(args):
            if args[0] == "set-value":
                desktop.composer = args[2].rstrip("\n")
                return _ok("set-value", {"ok": False})
            return desktop(args)

        desktop.primed_reply("Hello", "Hi")
        self.assertEqual(
            ask_grokbot(
                "Hello",
                runner=run,
                open_app=lambda _path: None,
                sleep=lambda _seconds: None,
                timeout_seconds=5,
            ),
            "Hi",
        )

    def test_resolve_chat_defaults_to_lulu(self):
        self.assertEqual(resolve_chat(None), DEFAULT_CHAT)
        self.assertEqual(resolve_chat(" Cheese "), "Cheese")

    def test_ask_routes_grokbot_without_the_swift_helper(self):
        from unittest.mock import patch

        with patch("mac_ai_bridge.grokbot.ask_grokbot", return_value="PONG") as mocked:
            with patch("mac_ai_bridge.automation.subprocess.run") as run:
                self.assertEqual(ask("grokbot", "Hello"), "PONG")
        run.assert_not_called()
        mocked.assert_called_once_with("Hello", chat=None)


if __name__ == "__main__":
    unittest.main()
