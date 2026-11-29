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
    prefix = f"{chat} "
    for name in later:
        if not name.startswith(prefix):
            continue
        if _is_timestamp_name(chat, name) or _is_status_name(chat, name):
            continue
        return name[len(prefix):].strip()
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


def resolve_chat(chat: str | None) -> str:
    if chat is None or not str(chat).strip():
        env = os.environ.get("MAC_AI_BRIDGE_GROKBOT_CHAT", "").strip()
        return env or DEFAULT_CHAT
    return str(chat).strip()


def ask_grokbot(
    prompt: str,
    chat: str | None = None,
    *,
    runner: Runner | None = None,
    agent_desktop: Path | None = None,
    open_app: Callable[[Path], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    timeout_seconds: int = RESPONSE_TIMEOUT_SECONDS,
) -> str:
    """Send a prompt in a Grok Bot chat and return the new reply text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise BridgeError("Prompt must be a non-empty string")
    target_chat = resolve_chat(chat)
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

    def ad(*args: str) -> dict[str, Any]:
        return run(list(args))

    windows = ad("list-windows", "--app", APP_DISPLAY_NAME)
    _require_ok(windows, "list-windows")
    window_id = _window_id(windows)
    focus = ad(
        "focus-window",
        "--window-id",
        window_id,
        "--app",
        APP_DISPLAY_NAME,
    )
    _require_ok(focus, "focus-window")

    def find(*args: str) -> dict[str, Any]:
        payload = ad(
            "find",
            "--app",
            APP_DISPLAY_NAME,
            "--window-id",
            window_id,
            *args,
        )
        _require_ok(payload, "find")
        return payload

    heading = find("--role", "heading", "--name", target_chat, "--exact")
    if not _heading_is_chat(heading, target_chat):
        button_name = f"{target_chat}, 主要 Bot"
        clicked = False
        try:
            switch = find("--role", "button", "--name", button_name, "--exact")
            click = ad("click", _first_ref(switch, f"the {button_name} button"))
            _require_ok(click, "click chat")
            clicked = True
        except BridgeError:
            buttons = find("--role", "button", "--text", target_chat)
            for item in _matches(buttons):
                name = item.get("name") or ""
                ref = item.get("ref_id") or item.get("ref")
                if name.startswith(target_chat) and isinstance(ref, str):
                    click = ad("click", ref)
                    _require_ok(click, "click chat")
                    clicked = True
                    break
        if not clicked:
            raise BridgeError(f"Could not open the {target_chat} chat in Grok Bot")
        heading = find("--role", "heading", "--name", target_chat, "--exact")
        if not _heading_is_chat(heading, target_chat):
            raise BridgeError(
                f"Grok Bot is not showing the {target_chat} chat; will not send"
            )

    composer = find("--role", "textfield", "--name", COMPOSER_NAME, "--exact")
    composer_ref = _first_ref(composer, f"the {COMPOSER_NAME} field")
    ad("set-value", composer_ref, prompt)
    composer_after = find("--role", "textfield", "--name", COMPOSER_NAME, "--exact")
    current = ""
    for item in _matches(composer_after):
        if item.get("ref_id") == composer_ref or item.get("name") == COMPOSER_NAME:
            if isinstance(item.get("value"), str):
                current = item["value"]
                break
    if not current and _values(composer_after):
        current = _values(composer_after)[0]
    if not _composer_matches(current, prompt):
        raise BridgeError("The Grok Bot composer did not accept the prompt")

    send = find("--role", "button", "--name", SEND_BUTTON_NAME, "--exact")
    send_click = ad("click", _first_ref(send, f"the {SEND_BUTTON_NAME} button"))
    _require_ok(send_click, "send")

    deadline = time.monotonic() + timeout_seconds
    sent = False
    while time.monotonic() <= deadline:
        composer_state = find("--role", "textfield", "--name", COMPOSER_NAME, "--exact")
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

    while time.monotonic() <= deadline:
        articles = find("--role", "article")
        names = [
            item.get("name")
            for item in _matches(articles)
            if isinstance(item.get("name"), str)
        ]
        reply = _reply_from_articles(names, target_chat, prompt)
        if reply:
            return reply
        sleep(0.5)
    raise BridgeError(f"Timed out waiting for a {target_chat} reply in Grok Bot")
