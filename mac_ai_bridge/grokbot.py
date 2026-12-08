"""Drive Grok Bot.app through agent-desktop Accessibility, not gbot."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .automation import BridgeError, RESPONSE_TIMEOUT_SECONDS


DEFAULT_CHAT = "Lulu"
# Short aliases -> live Grok Bot sidebar titles, inspected 30 Nov 2026
# (Asia/Hong_Kong) on TommydeMac-mini-2. Lulu's heading is "Lulu"; its
# sidebar button is "Lulu, 主要 Bot". Drill's heading/button is
# "Drill · ChatGPT" (not "Drill, 主要 Bot").
CHAT_ALIASES = {
    "lulu": "Lulu",
    "drill": "Drill · ChatGPT",
    "joe": "Joe · ICE Chartership",
    "mary": "Mary · Engineering Work",
    "wes": "Wes · WhatsApp",
    "apps": "Apps · Form Filler",
    "john": "John · HKU Master",
    "clarity": "Clarity · Engineer Explainer",
    "ben": "Ben · Assignment",
    "peter": "Peter · Research",
    "mac-bridge": "Mac-Bridge",
    "macbridge": "Mac-Bridge",
    "cheese": "Cheese · Mac Opencode",
    "ken": "Ken · Github Coding",
    "routinizer": "Routinizer",
    "gem": "GEM · Gemini, Copilot, AI Agents",
    "vera": "Vera · Counter Checker",
    "cloud": "Cloud · Claude",
    "claude": "Cloud · Claude",
    "m365": "M365 Copilot · Mac Direct",
    "m365-copilot": "M365 Copilot · Mac Direct",
    "github-copilot": "GitHub Copilot · Mac Direct",
    "gh-copilot": "GitHub Copilot · Mac Direct",
    "coach": "Coach",
    "richard": "Richard · Expense Manager",
    "14d": "14D · Homekit",
    "homekit": "14D · Homekit",
    "civl6077": "CIVL6077 GI Assignment",
    "civl6004": "CIVL6004 Soil Assignment",
}
PRIMARY_BOT_SUFFIX = ", 主要 Bot"
# Sidebar buttons may append a status after the title, or after
# ", 主要 Bot", e.g. "Lulu, 主要 Bot, 工作中" or "Coach, 工作中".
STATUS_SUFFIXES = (
    ", 未讀動態",
    "，未讀動態",
    ", 工作中",
    "，工作中",
)
SIDEBAR_CHROME = frozenset(
    {
        "切換精簡側邊欄",
        "搜尋",
        "新 Bot",
        "Work (Eng)",
        "HKU",
        "AI and Code",
        "Counter Checker",
        "Other",
        "未分區",
        "連結應用程式",
        "查看對話詳細資訊",
        "開始語音輸入",
        "發起語音聊天",
        "Close",
        "Full Screen",
        "Minimize",
    }
)
# Group chats: replies are labelled with each member bot's name (for example
# "Lulu PONG" or "Ben · Assignment PONG"), never with the group title.
# Inspected live 30 Nov 2026 (Asia/Hong_Kong).
GROUP_CHATS = frozenset({"CIVL6077 GI Assignment", "CIVL6004 Soil Assignment"})
APP_DISPLAY_NAME = "Grok Bot"
APP_PATH = Path("/Applications/Grok Bot.app")
BUNDLE_ID = "com.anysphere.sand"
COMPOSER_NAME = "提示詞"
SEND_BUTTON_NAME = "傳送訊息"
DEFAULT_AGENT_DESKTOP = Path("/Users/tommy/.local/bin/agent-desktop")
TIME_NAME_RE = re.compile(
    r"^(上午|下午|AM|PM)?\s*\d{1,2}:\d{2}(:\d{2})?$",
    re.IGNORECASE,
)

Runner = Callable[[list[str]], dict[str, Any]]


def _default_agent_desktop() -> Path:
    found = shutil.which("agent-desktop")
    if found:
        return Path(found)
    return DEFAULT_AGENT_DESKTOP


def _default_runner(binary: Path) -> Runner:
    def run(args: list[str]) -> dict[str, Any]:
        command = [str(binary), *args]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired as exc:
            raise BridgeError("Timed out while talking to agent-desktop") from exc
        except OSError as exc:
            raise BridgeError(f"Could not run agent-desktop at {binary}") from exc
        stdout = (completed.stdout or "").strip()
        if not stdout:
            detail = (completed.stderr or "agent-desktop returned no JSON").strip()
            raise BridgeError(detail)
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise BridgeError("agent-desktop returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise BridgeError("agent-desktop returned invalid JSON")
        return payload

    return run


def _data(payload: dict[str, Any]) -> Any:
    return payload.get("data")


def _matches(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = _data(payload)
    if isinstance(data, dict):
        matches = data.get("matches") or []
        return matches if isinstance(matches, list) else []
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _require_ok(payload: dict[str, Any], action: str) -> None:
    if payload.get("ok") is True:
        return
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("code") or action
    else:
        message = error or action
    raise BridgeError(f"Grok Bot {action} failed: {message}")


def _window_id(payload: dict[str, Any]) -> str:
    data = _data(payload)
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("windows") or data.get("matches") or []
    else:
        items = []
    for item in items:
        if not isinstance(item, dict):
            continue
        window_id = item.get("id") or item.get("window_id")
        if isinstance(window_id, str) and window_id:
            return window_id
    raise BridgeError("Grok Bot window was not found")


def _first_ref(payload: dict[str, Any], what: str) -> str:
    for item in _matches(payload):
        ref = item.get("ref_id") or item.get("ref")
        if isinstance(ref, str) and ref:
            return ref
    raise BridgeError(f"Could not find {what} in Grok Bot")


def _values(payload: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for item in _matches(payload):
        for key in ("value", "name"):
            raw = item.get(key)
            if isinstance(raw, str):
                values.append(raw)
    return values


def _heading_is_chat(payload: dict[str, Any], chat: str) -> bool:
    return any(item.get("name") == chat for item in _matches(payload))


def _composer_matches(value: str, prompt: str) -> bool:
    return value.replace("\r\n", "\n").rstrip("\n") == prompt.rstrip("\n")


def _is_timestamp_name(chat: str, name: str) -> bool:
    prefix = f"{chat} "
    if not name.startswith(prefix):
        return False
    rest = name[len(prefix):].strip()
    return bool(TIME_NAME_RE.match(rest))


def _is_status_name(chat: str, name: str) -> bool:
    return name.startswith(f"{chat} 已回覆") or name.startswith("已傳訊息給")


def _member_authors() -> list[str]:
    names = {name for name in CHAT_ALIASES.values() if name not in GROUP_CHATS}
    return sorted(names, key=len, reverse=True)


def _author_reply(name: str, chat: str) -> str | None:
    """Return reply text if this article is a reply in ``chat``.

    One-on-one chats label replies with the chat title. Group chats label
    them with the member bot's name, so return "Member: text" there.
    """
    authors = _member_authors() if chat in GROUP_CHATS else [chat]
    for author in authors:
        prefix = f"{author} "
        if not name.startswith(prefix):
            continue
        if _is_timestamp_name(author, name) or _is_status_name(author, name):
            return None
        text = name[len(prefix):].strip()
        return f"{author}: {text}" if chat in GROUP_CHATS else text
    return None


def _reply_from_articles(articles: list[str], chat: str, prompt: str) -> str | None:
    user_index = -1
    for index, name in enumerate(articles):
        if name == f"你 {prompt}" or name == f"你{prompt}" or name.startswith(f"你 {prompt}"):
            user_index = index
    if user_index < 0:
        return None
    later = articles[user_index + 1:]
    if any(name.startswith("你 ") or name.startswith("你") for name in later):
        return None
    for name in later:
        reply = _author_reply(name, chat)
        if reply:
            return reply
    return None


def _open_app(path: Path) -> None:
    try:
        subprocess.run(
            ["open", "-a", str(path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired as exc:
        raise BridgeError(f"Timed out while opening {APP_DISPLAY_NAME}") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or f"Could not open {APP_DISPLAY_NAME}").strip()
        raise BridgeError(detail) from exc


def _canonical_chats() -> dict[str, str]:
    values = {DEFAULT_CHAT: DEFAULT_CHAT}
    for name in CHAT_ALIASES.values():
        values[name.casefold()] = name
    return values


def _strip_status(name: str) -> str:
    trimmed = name.strip()
    changed = True
    while changed:
        changed = False
        for suffix in STATUS_SUFFIXES:
            if trimmed.endswith(suffix):
                trimmed = trimmed[: -len(suffix)].rstrip()
                changed = True
    return trimmed


def canonical_chat(name: str) -> str:
    """Map an alias or sidebar title to the canonical chat heading."""
    key = name.strip()
    if not key:
        return DEFAULT_CHAT
    alias = CHAT_ALIASES.get(key.casefold())
    if alias:
        return alias
    return _canonical_chats().get(key.casefold(), key)


def resolve_chat(chat: str | None) -> str:
    if chat is None or not str(chat).strip():
        env = os.environ.get("MAC_AI_BRIDGE_GROKBOT_CHAT", "").strip()
        return canonical_chat(env) if env else DEFAULT_CHAT
    return canonical_chat(str(chat))


def _chat_from_button(name: str) -> str | None:
    if not isinstance(name, str):
        return None
    trimmed = _strip_status(name)
    if not trimmed or trimmed in SIDEBAR_CHROME:
        return None
    if trimmed.startswith(("開啟", "跳至")):
        return None
    if trimmed.endswith(PRIMARY_BOT_SUFFIX):
        title = trimmed[: -len(PRIMARY_BOT_SUFFIX)].strip()
        return title or None
    known = _canonical_chats()
    if trimmed.casefold() in known:
        return known[trimmed.casefold()]
    if " · " in trimmed:
        return trimmed
    return None


def _last_reply_from_articles(articles: list[str], chat: str) -> str | None:
    for name in reversed(articles):
        reply = _author_reply(name, chat)
        if reply:
            return reply
    return None


def _find_with_retry(
    run: Runner,
    window_id: str,
    *args: str,
    retries: int = 4,
    delay: float = 0.3,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run ``agent-desktop find`` and retry transient Accessibility errors."""
    attempts = max(1, retries)
    last_error: BridgeError | None = None
    for attempt in range(attempts):
        try:
            return _find_in_window(run, window_id, *args)
        except BridgeError as exc:
            last_error = exc
            if attempt + 1 < attempts:
                sleep(delay)
    assert last_error is not None
    raise last_error


def ask_grokbot(
    prompt: str,
    chat: str | None = None,
    *,
    runner: Runner | None = None,
    agent_desktop: Path | None = None,
    open_app: Callable[[Path], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    timeout_seconds: int = RESPONSE_TIMEOUT_SECONDS,
    settle_polls: int = 2,
) -> str:
    """Send a prompt in a Grok Bot chat and return the new reply text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise BridgeError("Prompt must be a non-empty string")
    target_chat = resolve_chat(chat)
    run, window_id = _open_and_focus(
        runner=runner, agent_desktop=agent_desktop, open_app=open_app
    )
    _ensure_chat(run, window_id, target_chat, sleep=sleep)

    def find(*args: str, retries: int = 4) -> dict[str, Any]:
        return _find_with_retry(
            run, window_id, *args, retries=retries, sleep=sleep
        )

    composer = find("--role", "textfield", "--name", COMPOSER_NAME, "--exact")
    composer_ref = _first_ref(composer, f"the {COMPOSER_NAME} field")
    run(["set-value", composer_ref, prompt])

    matched_composer = False
    for attempt in range(4):
        composer_after = find("--role", "textfield", "--name", COMPOSER_NAME, "--exact")
        current = ""
        for item in _matches(composer_after):
            if item.get("ref_id") == composer_ref or item.get("name") == COMPOSER_NAME:
                if isinstance(item.get("value"), str):
                    current = item["value"]
                    break
        if not current and _values(composer_after):
            current = _values(composer_after)[0]
        if _composer_matches(current, prompt):
            matched_composer = True
            break
        if attempt + 1 < 4:
            sleep(0.25)
    if not matched_composer:
        raise BridgeError("The Grok Bot composer did not accept the prompt")

    # The Send button (傳送訊息) is hidden in AX while the composer is empty and
    # may take a moment to appear after set-value populates 提示詞.
    send_ref: str | None = None
    for attempt in range(10):
        try:
            send = find(
                "--role", "button", "--name", SEND_BUTTON_NAME, "--exact", retries=2
            )
            send_ref = _first_ref(send, f"the {SEND_BUTTON_NAME} button")
            break
        except BridgeError:
            if attempt + 1 < 10:
                sleep(0.25)
    if not send_ref:
        raise BridgeError(f"Could not find the {SEND_BUTTON_NAME} button in Grok Bot")

    send_click = run(["click", send_ref])
    _require_ok(send_click, "send")

    deadline = time.monotonic() + timeout_seconds
    sent = False
    while time.monotonic() <= deadline:
        try:
            composer_state = _find_in_window(
                run, window_id, "--role", "textfield", "--name", COMPOSER_NAME, "--exact"
            )
        except BridgeError:
            sleep(0.5)
            continue
        value = ""
        for item in _matches(composer_state):
            if isinstance(item.get("value"), str):
                value = item["value"]
                break
        if value.strip() in {"", COMPOSER_NAME}:
            sent = True
            break
        sleep(0.5)
    if not sent:
        raise BridgeError("The Grok Bot prompt was not sent")

    required_stable = max(1, settle_polls)
    last_reply: str | None = None
    stable_polls = 0
    while time.monotonic() <= deadline:
        try:
            articles = _find_in_window(run, window_id, "--role", "article")
        except BridgeError:
            # agent-desktop can return "Locator traversal returned incomplete
            # evidence" while a reply is streaming in; keep polling.
            sleep(0.5)
            continue
        names = [
            item.get("name")
            for item in _matches(articles)
            if isinstance(item.get("name"), str)
        ]
        reply = _reply_from_articles(names, target_chat, prompt)
        if reply:
            if reply == last_reply:
                stable_polls += 1
            else:
                last_reply = reply
                stable_polls = 1
            if stable_polls >= required_stable:
                return reply
        sleep(0.5)
    if last_reply:
        return last_reply
    raise BridgeError(f"Timed out waiting for a {target_chat} reply in Grok Bot")


def _open_and_focus(
    *,
    runner: Runner | None = None,
    agent_desktop: Path | None = None,
    open_app: Callable[[Path], None] | None = None,
) -> tuple[Runner, str]:
    binary = agent_desktop or _default_agent_desktop()
    if runner is None and not binary.is_file():
        raise BridgeError(
            "agent-desktop was not found; install it or put it on PATH "
            f"(expected {DEFAULT_AGENT_DESKTOP})"
        )
    run = runner or _default_runner(binary)
    opener = open_app or _open_app
    if not APP_PATH.is_dir() and open_app is None:
        raise BridgeError(f"{APP_DISPLAY_NAME} was not found at {APP_PATH}")
    opener(APP_PATH)

    windows = run(["list-windows", "--app", APP_DISPLAY_NAME])
    _require_ok(windows, "list-windows")
    window_id = _window_id(windows)
    focus = run(
        [
            "focus-window",
            "--window-id",
            window_id,
            "--app",
            APP_DISPLAY_NAME,
        ]
    )
    _require_ok(focus, "focus-window")
    return run, window_id


def _find_in_window(run: Runner, window_id: str, *args: str) -> dict[str, Any]:
    payload = run(
        [
            "find",
            "--app",
            APP_DISPLAY_NAME,
            "--window-id",
            window_id,
            *args,
        ]
    )
    _require_ok(payload, "find")
    return payload


def _ensure_chat(
    run: Runner,
    window_id: str,
    target_chat: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    def find(*args: str, retries: int = 4) -> dict[str, Any]:
        return _find_with_retry(
            run, window_id, *args, retries=retries, sleep=sleep
        )

    heading = find("--role", "heading", "--name", target_chat, "--exact")
    if _heading_is_chat(heading, target_chat):
        return
    button_name = f"{target_chat}{PRIMARY_BOT_SUFFIX}"
    clicked = False
    try:
        switch = find("--role", "button", "--name", button_name, "--exact")
        click = run(["click", _first_ref(switch, f"the {button_name} button")])
        _require_ok(click, "click chat")
        clicked = True
    except BridgeError:
        buttons = find("--role", "button", "--text", target_chat)
        for item in _matches(buttons):
            name = item.get("name") or ""
            ref = item.get("ref_id") or item.get("ref")
            title = _chat_from_button(name) if name else None
            if isinstance(ref, str) and (
                title == target_chat or name.startswith(target_chat)
            ):
                click = run(["click", ref])
                _require_ok(click, "click chat")
                clicked = True
                break
    if not clicked:
        raise BridgeError(f"Could not open the {target_chat} chat in Grok Bot")
    for attempt in range(10):
        try:
            heading = _find_in_window(
                run, window_id, "--role", "heading", "--name", target_chat, "--exact"
            )
            if _heading_is_chat(heading, target_chat):
                return
        except BridgeError:
            pass
        if attempt + 1 < 10:
            sleep(0.3)
    raise BridgeError(
        f"Grok Bot is not showing the {target_chat} chat; will not send"
    )


def list_sidebar_buttons(
    *,
    runner: Runner | None = None,
    agent_desktop: Path | None = None,
    open_app: Callable[[Path], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[str]:
    """Return raw visible Grok Bot button labels (read-only diagnostic)."""
    run, window_id = _open_and_focus(
        runner=runner, agent_desktop=agent_desktop, open_app=open_app
    )
    buttons = _find_with_retry(run, window_id, "--role", "button", sleep=sleep)
    names: list[str] = []
    for item in _matches(buttons):
        raw = item.get("name")
        if isinstance(raw, str) and raw.strip():
            names.append(raw)
    return names


def list_chats(
    *,
    runner: Runner | None = None,
    agent_desktop: Path | None = None,
    open_app: Callable[[Path], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[str]:
    """Return visible Grok Bot sidebar chat titles, without sending."""
    raw_buttons = list_sidebar_buttons(
        runner=runner, agent_desktop=agent_desktop, open_app=open_app, sleep=sleep
    )
    chats: list[str] = []
    seen: set[str] = set()
    for raw in raw_buttons:
        title = _chat_from_button(raw)
        if not title or title in seen:
            continue
        seen.add(title)
        chats.append(title)
    return chats


def read_last_reply(
    chat: str | None = None,
    *,
    runner: Runner | None = None,
    agent_desktop: Path | None = None,
    open_app: Callable[[Path], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Return the latest reply already visible in a Grok Bot chat, without sending."""
    target_chat = resolve_chat(chat)
    run, window_id = _open_and_focus(
        runner=runner, agent_desktop=agent_desktop, open_app=open_app
    )
    _ensure_chat(run, window_id, target_chat, sleep=sleep)
    articles = _find_with_retry(run, window_id, "--role", "article", sleep=sleep)
    names = [
        item.get("name")
        for item in _matches(articles)
        if isinstance(item.get("name"), str)
    ]
    reply = _last_reply_from_articles(names, target_chat)
    if not reply:
        raise BridgeError(f"No existing {target_chat} reply was visible in Grok Bot")
    return reply
