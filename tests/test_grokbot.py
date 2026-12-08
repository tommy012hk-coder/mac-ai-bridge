import unittest
from pathlib import Path

from mac_ai_bridge.automation import BridgeError, ask
from mac_ai_bridge.grokbot import (
    DEFAULT_CHAT,
    _chat_from_button,
    _composer_matches,
    _last_reply_from_articles,
    _reply_from_articles,
    ask_grokbot,
    list_chats,
    list_sidebar_buttons,
    read_last_reply,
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


    def test_group_chat_reply_is_labelled_with_member_name(self):
        # Live 30 Nov 2026: group replies say "Lulu PONG", never the group title.
        prompt = "full trial for CIVL6004 Soil Assignment. Please reply with PONG only."
        articles = [
            "Lulu older group reply",
            "你 上午10:58:44",
            f"你 {prompt}",
            "Vera · Counter Checker 上午10:58:54",
            "Vera · Counter Checker PONG",
            "Peter · Research PONG",
        ]
        self.assertEqual(
            _reply_from_articles(articles, "CIVL6004 Soil Assignment", prompt),
            "Vera · Counter Checker: PONG",
        )
        self.assertEqual(
            _last_reply_from_articles(articles, "CIVL6077 GI Assignment"),
            "Peter · Research: PONG",
        )

    def test_one_to_one_chat_ignores_other_bot_names(self):
        articles = ["你 ping", "Lulu PONG"]
        self.assertIsNone(_reply_from_articles(articles, "Drill · ChatGPT", "ping"))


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
        self.sidebar_buttons = [
            "切換精簡側邊欄",
            "Lulu, 主要 Bot, 工作中",
            "Work (Eng)",
            "Mac-Bridge",
            "Drill · ChatGPT",
            "GEM · Gemini, Copilot, AI Agents, 未讀動態",
            "Coach, 工作中",
            "開始語音輸入",
        ]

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
                if "lulu-btn" in ref:
                    self.heading = "Lulu"
                else:
                    label = ref[len("@chat-"):] if ref.startswith("@chat-") else ""
                    title = _chat_from_button(label) or label
                    if title:
                        self.heading = title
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
            catalog = []
            for item in self.sidebar_buttons:
                title = _chat_from_button(item)
                ref = "@chat-lulu-btn" if title == "Lulu" else f"@chat-{item}"
                catalog.append(_match(name=item, role="button", ref_id=ref))
            if name or text:
                matches = []
                for item in catalog:
                    item_name = item.get("name") or ""
                    if name and item_name == name:
                        matches.append(item)
                    elif text and text in item_name:
                        matches.append(item)
                return _ok("find", {"matches": matches})
            return _ok("find", {"matches": catalog})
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

    def test_transient_find_failure_while_polling_is_retried(self):
        desktop = FakeDesktop(heading="Lulu", composer="\n")
        desktop.primed_reply("please reply with PONG", "PONG")
        failures = {"left": 1}

        def runner(args):
            if (
                desktop._sent
                and args[0] == "find"
                and "article" in args
                and failures["left"]
            ):
                failures["left"] -= 1
                return {
                    "ok": False,
                    "error": {"message": "Locator traversal returned incomplete evidence"},
                }
            return desktop(args)

        reply = ask_grokbot(
            "please reply with PONG",
            runner=runner,
            open_app=lambda _path: None,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(failures["left"], 0)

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
        self.assertEqual(resolve_chat(" Cheese "), "Cheese · Mac Opencode")
        self.assertEqual(resolve_chat(" Newbot "), "Newbot")

    def test_resolve_chat_maps_aliases_and_full_names(self):
        import os
        from unittest.mock import patch

        self.assertEqual(resolve_chat("lulu"), "Lulu")
        self.assertEqual(resolve_chat("DRILL"), "Drill · ChatGPT")
        self.assertEqual(resolve_chat("drill"), "Drill · ChatGPT")
        self.assertEqual(resolve_chat("Drill · ChatGPT"), "Drill · ChatGPT")
        self.assertEqual(resolve_chat("vera"), "Vera · Counter Checker")
        self.assertEqual(resolve_chat("gem"), "GEM · Gemini, Copilot, AI Agents")
        with patch.dict(os.environ, {"MAC_AI_BRIDGE_GROKBOT_CHAT": "drill"}):
            self.assertEqual(resolve_chat(None), "Drill · ChatGPT")

    def test_chat_button_names_strip_unread_and_skip_chrome(self):
        self.assertEqual(_chat_from_button("Lulu, 主要 Bot"), "Lulu")
        self.assertEqual(_chat_from_button("Lulu, 主要 Bot, 工作中"), "Lulu")
        self.assertEqual(_chat_from_button("Drill · ChatGPT"), "Drill · ChatGPT")
        self.assertEqual(
            _chat_from_button("GEM · Gemini, Copilot, AI Agents, 未讀動態"),
            "GEM · Gemini, Copilot, AI Agents",
        )
        self.assertEqual(
            _chat_from_button("Cheese · Mac Opencode, 工作中"),
            "Cheese · Mac Opencode",
        )
        self.assertEqual(_chat_from_button("Mac-Bridge"), "Mac-Bridge")
        self.assertEqual(_chat_from_button("Coach"), "Coach")
        self.assertEqual(_chat_from_button("Coach, 工作中"), "Coach")
        self.assertIsNone(_chat_from_button("Work (Eng)"))
        self.assertIsNone(_chat_from_button("切換精簡側邊欄"))
        self.assertIsNone(_chat_from_button("開啟與 Cheese · Mac Opencode 的交流"))

    def test_list_chats_returns_sidebar_titles(self):
        desktop = FakeDesktop(heading="Lulu")
        chats = list_chats(runner=desktop, open_app=lambda _path: None)
        self.assertEqual(
            chats,
            [
                "Lulu",
                "Mac-Bridge",
                "Drill · ChatGPT",
                "GEM · Gemini, Copilot, AI Agents",
                "Coach",
            ],
        )
        self.assertNotIn("set-value", [call[0] for call in desktop.calls])
        self.assertNotIn("click", [call[0] for call in desktop.calls])

    def test_read_last_reply_does_not_send(self):
        desktop = FakeDesktop(
            heading="Lulu",
            articles=[
                "你 older prompt",
                "Lulu older reply",
                "你 later prompt",
                "Lulu 下午11:54:05",
                "Lulu latest reply",
            ],
        )
        self.assertEqual(
            read_last_reply(runner=desktop, open_app=lambda _path: None),
            "latest reply",
        )
        commands = [call[0] for call in desktop.calls]
        self.assertNotIn("set-value", commands)
        self.assertNotIn("type", commands)
        self.assertEqual(
            _last_reply_from_articles(desktop.articles, "Lulu"),
            "latest reply",
        )

    def test_ask_resolves_drill_alias_and_switches(self):
        desktop = FakeDesktop(heading="Lulu", composer="\n")
        desktop.primed_reply("please reply with PONG", "PONG", chat="Drill · ChatGPT")
        reply = ask_grokbot(
            "please reply with PONG",
            chat="drill",
            runner=desktop,
            open_app=lambda _path: None,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(desktop.heading, "Drill · ChatGPT")
        self.assertTrue(
            any(
                call[0] == "click" and "Drill" in call[1]
                for call in desktop.calls
            )
        )

    def test_ask_routes_grokbot_without_the_swift_helper(self):
        from unittest.mock import patch

        with patch("mac_ai_bridge.grokbot.ask_grokbot", return_value="PONG") as mocked:
            with patch("mac_ai_bridge.automation.subprocess.run") as run:
                self.assertEqual(ask("grokbot", "Hello"), "PONG")
        run.assert_not_called()
        mocked.assert_called_once_with("Hello", chat=None)

    def test_waits_for_heading_after_chat_click(self):
        desktop = FakeDesktop(heading="Lulu", composer="\n")
        desktop.primed_reply("ping", "PONG", chat="Drill · ChatGPT")
        delayed_checks = {"left": 2}

        def runner(args):
            if args[0] == "click" and "Drill" in args[1]:
                # Delay updating heading until heading has been polled twice.
                desktop.calls.append(list(args))
                return _ok("click", {})
            if (
                args[0] == "find"
                and "--role" in args
                and args[args.index("--role") + 1] == "heading"
                and "--name" in args
                and args[args.index("--name") + 1] == "Drill · ChatGPT"
            ):
                if any(c[0] == "click" and "Drill" in c[1] for c in desktop.calls):
                    if delayed_checks["left"] > 0:
                        delayed_checks["left"] -= 1
                        return _ok("find", {"matches": []})
                    desktop.heading = "Drill · ChatGPT"
            return desktop(args)

        reply = ask_grokbot(
            "ping",
            chat="drill",
            runner=runner,
            open_app=lambda _path: None,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(delayed_checks["left"], 0)

    def test_waits_for_send_button_after_set_value(self):
        desktop = FakeDesktop(heading="Lulu", composer="\n")
        desktop.primed_reply("ping", "PONG")
        hidden_send = {"left": 2}

        def runner(args):
            if (
                args[0] == "find"
                and "--name" in args
                and args[args.index("--name") + 1] == "傳送訊息"
                and hidden_send["left"] > 0
            ):
                hidden_send["left"] -= 1
                return _ok("find", {"matches": []})
            return desktop(args)

        reply = ask_grokbot(
            "ping",
            runner=runner,
            open_app=lambda _path: None,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(hidden_send["left"], 0)

    def test_waits_for_streaming_reply_to_stabilize(self):
        desktop = FakeDesktop(heading="Lulu", composer="\n")
        snapshots = [
            ["你 tell me", "Lulu Part 1"],
            ["你 tell me", "Lulu Part 1 and Part 2"],
            ["你 tell me", "Lulu Part 1 and Part 2"],
        ]

        def runner(args):
            if desktop._sent and args[0] == "find" and "article" in args:
                current = snapshots.pop(0) if len(snapshots) > 1 else snapshots[0]
                return _ok(
                    "find",
                    {"matches": [_match(name=item, role="article") for item in current]},
                )
            return desktop(args)

        reply = ask_grokbot(
            "tell me",
            runner=runner,
            open_app=lambda _path: None,
            sleep=lambda _seconds: None,
            timeout_seconds=5,
            settle_polls=2,
        )
        self.assertEqual(reply, "Part 1 and Part 2")

    def test_transient_find_failure_in_list_and_read_is_retried(self):
        desktop = FakeDesktop(
            heading="Lulu",
            articles=["你 ping", "Lulu PONG"],
        )
        button_failures = {"left": 1}
        article_failures = {"left": 1}

        def runner(args):
            if args[0] == "find" and "button" in args and button_failures["left"]:
                button_failures["left"] -= 1
                return {
                    "ok": False,
                    "error": {"message": "Locator traversal returned incomplete evidence"},
                }
            if args[0] == "find" and "article" in args and article_failures["left"]:
                article_failures["left"] -= 1
                return {
                    "ok": False,
                    "error": {"message": "Locator traversal returned incomplete evidence"},
                }
            return desktop(args)

        raw = list_sidebar_buttons(
            runner=runner, open_app=lambda _path: None, sleep=lambda _s: None
        )
        self.assertIn("Lulu, 主要 Bot, 工作中", raw)
        self.assertEqual(button_failures["left"], 0)

        reply = read_last_reply(
            chat="lulu",
            runner=runner,
            open_app=lambda _path: None,
            sleep=lambda _s: None,
        )
        self.assertEqual(reply, "PONG")
        self.assertEqual(article_failures["left"], 0)


if __name__ == "__main__":
    unittest.main()
