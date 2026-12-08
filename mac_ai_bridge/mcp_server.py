"""Zero-dependency MCP stdio server for Codex / ChatGPT.app integration."""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable, Optional, TextIO
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .automation import APPS, BridgeError, RESPONSE_TIMEOUT_SECONDS, ask


SERVER_NAME = "mac-ai-bridge"
SERVER_VERSION = "0.2.0"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_BRIDGE_URL = "http://127.0.0.1:8765"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "grokbot_list_chats",
        "description": (
            "List visible sidebar chat titles in Grok Bot.app on this Mac "
            "(read-only; never sends a message)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw": {
                    "type": "boolean",
                    "description": (
                        "When true, also include raw Accessibility button labels "
                        "for sidebar troubleshooting."
                    ),
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "grokbot_read",
        "description": (
            "Read the latest visible reply in a Grok Bot.app chat without sending "
            "a message. Accepts short aliases (lulu, drill, vera, civl6004) or exact "
            "sidebar titles."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "chat": {
                    "type": "string",
                    "description": (
                        "Grok Bot chat alias or sidebar title (default: Lulu). "
                        "Examples: lulu, drill, 'Drill · ChatGPT', vera."
                    ),
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "grokbot_ask",
        "description": (
            "Send a prompt to a Grok Bot.app chat through Accessibility "
            "(agent-desktop) and return the new reply. Never uses gbot or ask_grok."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Non-empty prompt text to send to the Grok Bot chat.",
                },
                "chat": {
                    "type": "string",
                    "description": (
                        "Grok Bot chat alias or sidebar title (default: Lulu). "
                        "Examples: lulu, drill, 'Drill · ChatGPT', civl6004."
                    ),
                },
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mac_ai_ask",
        "description": (
            "Send a prompt to any supported local Mac AI bridge target "
            "(grokbot, codex, copilot, vscode, gemini) and return the reply."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {
                    "type": "string",
                    "enum": sorted(APPS),
                    "description": "Target app name.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Non-empty prompt text to send.",
                },
                "chat": {
                    "type": "string",
                    "description": "Optional Grok Bot chat alias or title (only for app='grokbot').",
                },
            },
            "required": ["app", "prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "bridge_doctor",
        "description": (
            "Run a read-only mac-ai-bridge diagnostic covering Accessibility "
            "permissions, agent-desktop, Codex config, LaunchAgent, HTTP server, "
            "and disk space."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


class BridgeClient:
    """Dispatches MCP tool calls either over loopback HTTP or directly in-process."""

    def __init__(
        self,
        *,
        mode: str = "auto",
        bridge_url: Optional[str] = None,
        ask_fn: Optional[Callable[..., str]] = None,
        list_chats_fn: Optional[Callable[..., list[str]]] = None,
        list_raw_fn: Optional[Callable[..., list[str]]] = None,
        read_reply_fn: Optional[Callable[..., str]] = None,
        doctor_fn: Optional[Callable[..., dict[str, Any]]] = None,
        http_open: Callable[..., Any] = urlopen,
    ) -> None:
        if mode not in {"auto", "direct", "http"}:
            raise ValueError(f"Unsupported MCP bridge mode: {mode}")
        self.mode = mode
        self.bridge_url = (
            bridge_url
            or os.environ.get("MAC_AI_BRIDGE_URL", "").strip()
            or DEFAULT_BRIDGE_URL
        ).rstrip("/")
        self._ask_fn = ask_fn
        self._list_chats_fn = list_chats_fn
        self._list_raw_fn = list_raw_fn
        self._read_reply_fn = read_reply_fn
        self._doctor_fn = doctor_fn
        self._http_open = http_open

    def _http_json(self, path: str, *, timeout: float = 15.0) -> dict[str, Any]:
        req = Request(f"{self.bridge_url}{path}", method="GET")
        try:
            with self._http_open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else {"data": data}
        except HTTPError as exc:
            detail = _extract_http_error(exc)
            raise BridgeError(detail) from exc
        except (URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            raise BridgeError(f"Loopback HTTP bridge request failed: {exc}") from exc

    def _http_text(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: Optional[dict[str, Any]] = None,
        timeout: float = RESPONSE_TIMEOUT_SECONDS + 30,
    ) -> str:
        body: Optional[bytes] = None
        headers: dict[str, str] = {}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request(
            f"{self.bridge_url}{path}", data=body, headers=headers, method=method
        )
        try:
            with self._http_open(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8")
        except HTTPError as exc:
            detail = _extract_http_error(exc)
            raise BridgeError(detail) from exc
        except (URLError, OSError, TimeoutError) as exc:
            raise BridgeError(f"Loopback HTTP bridge request failed: {exc}") from exc

    def _should_use_http(self, *, needs_accessibility: bool) -> bool:
        if self.mode == "http":
            return True
        if self.mode == "direct":
            return False
        # Auto mode: use loopback HTTP daemon only when it is reachable AND
        # (for GUI operations) actually holds Accessibility permission.
        try:
            report = self._http_json("/doctor", timeout=1.5)
        except BridgeError:
            return False
        if not needs_accessibility:
            return True
        perms = report.get("permissions")
        if isinstance(perms, dict) and perms.get("accessibility") is True:
            return True
        return False

    def list_chats(self, *, raw: bool = False) -> dict[str, Any]:
        if self._should_use_http(needs_accessibility=True):
            query = "?raw=1" if raw else ""
            return self._http_json(f"/chats{query}", timeout=30.0)
        from .grokbot import list_chats as direct_list_chats
        from .grokbot import list_sidebar_buttons as direct_list_raw

        chats_fn = self._list_chats_fn or direct_list_chats
        result: dict[str, Any] = {"chats": chats_fn()}
        if raw:
            raw_fn = self._list_raw_fn or direct_list_raw
            result["raw_buttons"] = raw_fn()
        return result

    def read_grokbot(self, *, chat: Optional[str] = None) -> str:
        if self._should_use_http(needs_accessibility=True):
            params: dict[str, str] = {"app": "grokbot"}
            if chat:
                params["chat"] = chat
            return self._http_text(f"/read?{urlencode(params)}", timeout=30.0)
        from .grokbot import read_last_reply as direct_read

        read_fn = self._read_reply_fn or direct_read
        return read_fn(chat=chat)

    def ask(self, app: str, prompt: str, *, chat: Optional[str] = None) -> str:
        needs_ax = app != "codex"
        if self._should_use_http(needs_accessibility=needs_ax):
            payload: dict[str, Any] = {"app": app, "prompt": prompt}
            if chat is not None:
                payload["chat"] = chat
            return self._http_text("/ask", method="POST", payload=payload)
        ask_fn = self._ask_fn or ask
        return ask_fn(app, prompt, chat=chat)

    def doctor(self) -> dict[str, Any]:
        from .setup_mac import doctor_report

        local_fn = self._doctor_fn or doctor_report
        report = dict(local_fn())
        report["mcp_mode"] = self.mode
        report["mcp_bridge_url"] = self.bridge_url
        if self.mode != "direct":
            try:
                daemon = self._http_json("/doctor", timeout=1.5)
                report["http_daemon_doctor"] = daemon
            except BridgeError as exc:
                report["http_daemon_doctor"] = {"reachable": False, "error": str(exc)}
        return report


def _extract_http_error(exc: HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace").strip()
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
                return parsed["error"]
            return raw
    except Exception:
        pass
    return f"HTTP {exc.code}: {exc.reason}"


class McpServer:
    """Line-delimited JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self, client: Optional[BridgeClient] = None) -> None:
        self.client = client or BridgeClient()

    def handle_message(self, message: Any) -> Optional[dict[str, Any]]:
        if not isinstance(message, dict):
            return _error_response(None, -32600, "Invalid Request: expected JSON object")
        msg_id = message.get("id")
        is_notification = "id" not in message
        method = message.get("method")
        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return _error_response(msg_id, -32600, "Invalid Request: missing method")

        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            if is_notification:
                return None
            return _error_response(msg_id, -32602, "Invalid params: expected object")

        if method == "notifications/initialized":
            return None
        if method == "initialize":
            version = params.get("protocolVersion")
            if not isinstance(version, str) or not version.strip():
                version = DEFAULT_PROTOCOL_VERSION
            return _ok_response(
                msg_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                },
            )
        if method == "ping":
            return None if is_notification else _ok_response(msg_id, {})
        if method == "tools/list":
            return None if is_notification else _ok_response(msg_id, {"tools": TOOLS})
        if method == "resources/list":
            return None if is_notification else _ok_response(msg_id, {"resources": []})
        if method == "prompts/list":
            return None if is_notification else _ok_response(msg_id, {"prompts": []})
        if method == "tools/call":
            if is_notification:
                return None
            return self._handle_tool_call(msg_id, params)
        if is_notification:
            return None
        return _error_response(msg_id, -32601, f"Method not found: {method}")

    def _handle_tool_call(
        self, msg_id: Any, params: dict[str, Any]
    ) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not name:
            return _error_response(msg_id, -32602, "Invalid params: missing tool name")
        if not isinstance(arguments, dict):
            return _error_response(
                msg_id, -32602, "Invalid params: arguments must be an object"
            )
        try:
            text = self._dispatch_tool(name, arguments)
            return _ok_response(
                msg_id,
                {"content": [{"type": "text", "text": text}], "isError": False},
            )
        except (BridgeError, ValueError) as exc:
            return _ok_response(
                msg_id,
                {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            )
        except Exception as exc:
            return _ok_response(
                msg_id,
                {
                    "content": [{"type": "text", "text": f"Unexpected bridge error: {exc}"}],
                    "isError": True,
                },
            )

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> str:
        if name == "grokbot_list_chats":
            raw = bool(args.get("raw", False))
            result = self.client.list_chats(raw=raw)
            return json.dumps(result, ensure_ascii=False, indent=2)
        if name == "grokbot_read":
            chat = args.get("chat")
            if chat is not None and not isinstance(chat, str):
                raise ValueError("chat must be a string")
            return self.client.read_grokbot(chat=chat)
        if name == "grokbot_ask":
            prompt = args.get("prompt")
            chat = args.get("chat")
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("prompt must be a non-empty string")
            if chat is not None and not isinstance(chat, str):
                raise ValueError("chat must be a string")
            return self.client.ask("grokbot", prompt, chat=chat)
        if name == "mac_ai_ask":
            app = args.get("app")
            prompt = args.get("prompt")
            chat = args.get("chat")
            if not isinstance(app, str) or app not in APPS:
                raise ValueError(f"app must be one of: {', '.join(sorted(APPS))}")
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("prompt must be a non-empty string")
            if chat is not None and not isinstance(chat, str):
                raise ValueError("chat must be a string")
            return self.client.ask(app, prompt, chat=chat)
        if name == "bridge_doctor":
            return json.dumps(self.client.doctor(), ensure_ascii=False, indent=2)
        raise ValueError(f"Unknown tool: {name}")

    def serve_stdio(
        self,
        stdin: Optional[TextIO] = None,
        stdout: Optional[TextIO] = None,
    ) -> None:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                response: Optional[dict[str, Any]] = _error_response(
                    None, -32700, f"Parse error: {exc}"
                )
            else:
                response = self.handle_message(message)
            if response is not None:
                out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
                out_stream.flush()


def _ok_response(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error_response(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": code, "message": message},
    }


def serve_mcp(*, mode: str = "auto", bridge_url: Optional[str] = None) -> None:
    server = McpServer(BridgeClient(mode=mode, bridge_url=bridge_url))
    server.serve_stdio()
