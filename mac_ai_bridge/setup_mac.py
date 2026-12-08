"""Mac mini diagnostics, Codex MCP/AGENTS wiring, and launchd service helpers."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import plistlib
import re
import shutil
import socket
import subprocess
import sys
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Callable, Optional

from .automation import APPS
from .codex_cli import _default_codex_bin
from .grokbot import _default_agent_desktop


LAUNCHD_LABEL = "com.tommy.mac-ai-bridge"
MCP_SERVER_NAME = "mac_ai_bridge"
AGENTS_START_MARKER = "<!-- mac-ai-bridge:start -->"
AGENTS_END_MARKER = "<!-- mac-ai-bridge:end -->"
LOW_DISK_GIB = 10.0

_SECTION_RE = re.compile(r"^\s*\[{1,2}\s*([^\[\],]+?)\s*\]{1,2}\s*(?:#.*)?$")
_MANAGED_TOML_SECTIONS = frozenset(
    {
        f"mcp_servers.{MCP_SERVER_NAME}",
        f"mcp_servers.{MCP_SERVER_NAME}.env",
    }
)


def repo_root_path() -> Path:
    return Path(__file__).resolve().parent.parent


def check_macos_permissions() -> dict[str, Any]:
    """Check Accessibility and Screen Recording permissions without prompting."""
    if sys.platform != "darwin":
        return {
            "accessibility": None,
            "screen_recording": None,
            "note": f"not macOS ({sys.platform})",
        }
    accessibility: Optional[bool] = None
    screen_recording: Optional[bool] = None
    errors: list[str] = []

    try:
        app_services = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        accessibility = bool(app_services.AXIsProcessTrusted())
    except Exception as exc:
        errors.append(f"AXIsProcessTrusted: {exc}")

    try:
        core_graphics = ctypes.CDLL(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        core_graphics.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        screen_recording = bool(core_graphics.CGPreflightScreenCaptureAccess())
    except Exception as exc:
        errors.append(f"CGPreflightScreenCaptureAccess: {exc}")

    result: dict[str, Any] = {
        "accessibility": accessibility,
        "screen_recording": screen_recording,
    }
    if errors:
        result["errors"] = errors
    return result


def _is_loopback_port_open(host: str = "127.0.0.1", port: int = 8765) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _disk_status(path: Path) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(str(path))
        total_gib = round(usage.total / (1024 ** 3), 2)
        free_gib = round(usage.free / (1024 ** 3), 2)
        used_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total else 0.0
        return {
            "total_gib": total_gib,
            "free_gib": free_gib,
            "used_percent": used_pct,
            "low_space_warning": free_gib < LOW_DISK_GIB,
        }
    except OSError as exc:
        return {"error": str(exc), "low_space_warning": False}


def _toml_has_section(text: str, section_name: str) -> bool:
    for line in text.splitlines():
        match = _SECTION_RE.match(line)
        if match and match.group(1).strip() == section_name:
            return True
    return False


def doctor_report(
    *,
    repo_root: Optional[Path] = None,
    codex_home: Optional[Path] = None,
    launch_agents_dir: Optional[Path] = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    check_http: bool = True,
) -> dict[str, Any]:
    """Collect a read-only health and configuration report for mac-ai-bridge."""
    root = (repo_root or repo_root_path()).resolve()
    c_home = codex_home or (Path.home() / ".codex")
    la_dir = launch_agents_dir or (Path.home() / "Library" / "LaunchAgents")

    permissions = check_macos_permissions()
    agent_desktop_path = _default_agent_desktop()
    codex_path = _default_codex_bin()

    config_toml = c_home / "config.toml"
    config_text = ""
    if config_toml.is_file():
        try:
            config_text = config_toml.read_text(encoding="utf-8", errors="replace")
        except OSError:
            config_text = ""

    agents_md = c_home / "AGENTS.md"
    agents_text = ""
    if agents_md.is_file():
        try:
            agents_text = agents_md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            agents_text = ""

    skill_md = c_home / "skills" / "mac-ai-bridge" / "SKILL.md"
    plist_path = la_dir / f"{LAUNCHD_LABEL}.plist"
    http_listening = _is_loopback_port_open(host, port) if check_http else None
    disk = _disk_status(root)

    apps_info = {
        key: {
            "name": app.name,
            "path": str(app.path),
            "bundle_id": app.bundle_id,
            "installed": app.path.is_dir(),
        }
        for key, app in sorted(APPS.items())
    }

    mcp_registered = _toml_has_section(config_text, f"mcp_servers.{MCP_SERVER_NAME}")
    agents_has_bridge = AGENTS_START_MARKER in agents_text or "mac_ai_bridge" in agents_text

    warnings: list[str] = []
    if not agent_desktop_path.is_file():
        warnings.append(f"agent-desktop not found at {agent_desktop_path}")
    if not codex_path.is_file():
        warnings.append(f"codex CLI not found at {codex_path}")
    if permissions.get("accessibility") is False:
        warnings.append(
            "Accessibility permission is FALSE for this process; grant Accessibility "
            "in System Settings > Privacy & Security > Accessibility."
        )
    if not mcp_registered:
        warnings.append(
            f"Codex config {config_toml} does not register [mcp_servers.{MCP_SERVER_NAME}]. "
            "Run: python3 -m mac_ai_bridge setup-codex"
        )
    if not agents_has_bridge:
        warnings.append(
            f"Codex instructions {agents_md} do not mention mac-ai-bridge. "
            "Run: python3 -m mac_ai_bridge setup-codex"
        )
    if not plist_path.is_file():
        warnings.append(
            f"LaunchAgent plist not found at {plist_path}. "
            "Run: python3 -m mac_ai_bridge setup-launchd"
        )
    if http_listening is False:
        warnings.append(f"Loopback HTTP bridge is not listening on http://{host}:{port}")
    if disk.get("low_space_warning"):
        warnings.append(
            f"Low disk space ({disk.get('free_gib')} GiB free, {disk.get('used_percent')}% used); "
            "consider pruning old files in tmp/ to avoid No space left on device errors."
        )

    return {
        "ok": len(warnings) == 0,
        "platform": sys.platform,
        "python_executable": sys.executable,
        "python_version": platform.python_version(),
        "repo_root": str(root),
        "permissions": permissions,
        "tools": {
            "agent_desktop": {
                "path": str(agent_desktop_path),
                "exists": agent_desktop_path.is_file(),
            },
            "codex": {
                "path": str(codex_path),
                "exists": codex_path.is_file(),
            },
        },
        "apps": apps_info,
        "codex_wiring": {
            "config_toml_path": str(config_toml),
            "config_toml_exists": config_toml.is_file(),
            "mcp_server_registered": mcp_registered,
            "agents_md_path": str(agents_md),
            "agents_md_exists": agents_md.is_file(),
            "agents_md_has_bridge": agents_has_bridge,
            "skill_path": str(skill_md),
            "skill_exists": skill_md.is_file(),
        },
        "launchd": {
            "label": LAUNCHD_LABEL,
            "plist_path": str(plist_path),
            "plist_exists": plist_path.is_file(),
            "http_url": f"http://{host}:{port}",
            "http_listening": http_listening,
        },
        "disk": disk,
        "warnings": warnings,
    }


def format_doctor_report(report: dict[str, Any]) -> str:
    """Render a compact human-readable summary of ``doctor_report``."""
    lines = [
        f"mac-ai-bridge doctor ({report.get('platform')}, Python {report.get('python_version')})",
        f"  repo: {report.get('repo_root')}",
        f"  python: {report.get('python_executable')}",
    ]
    perms = report.get("permissions") or {}
    lines.append(
        "  permissions: "
        f"accessibility={perms.get('accessibility')}, "
        f"screen_recording={perms.get('screen_recording')}"
    )
    tools = report.get("tools") or {}
    for tool_name in ("agent_desktop", "codex"):
        info = tools.get(tool_name) or {}
        status = "OK" if info.get("exists") else "MISSING"
        lines.append(f"  {tool_name}: {status} ({info.get('path')})")
    cw = report.get("codex_wiring") or {}
    lines.append(
        "  codex wiring: "
        f"mcp={cw.get('mcp_server_registered')}, "
        f"agents_md={cw.get('agents_md_has_bridge')}, "
        f"skill={cw.get('skill_exists')}"
    )
    ld = report.get("launchd") or {}
    lines.append(
        "  launchd: "
        f"plist={ld.get('plist_exists')}, "
        f"http_listening={ld.get('http_listening')} ({ld.get('http_url')})"
    )
    disk = report.get("disk") or {}
    if "free_gib" in disk:
        lines.append(
            f"  disk: {disk['free_gib']} GiB free ({disk['used_percent']}% used)"
        )
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("Warnings:")
        for item in warnings:
            lines.append(f"  - {item}")
    else:
        lines.append("All checks passed.")
    return "\n".join(lines)


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _default_path_env(local_bin_dir: str) -> str:
    parts = [
        local_bin_dir,
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    seen: list[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return ":".join(seen)


def upsert_codex_config_toml(
    existing_text: str,
    *,
    repo_root: Path,
    python_bin: str = "/usr/bin/python3",
    local_bin_dir: str = "/Users/tommy/.local/bin",
    bridge_url: str = "http://127.0.0.1:8765",
) -> str:
    """Idempotently insert or update [mcp_servers.mac_ai_bridge] in config.toml."""
    kept_lines: list[str] = []
    skipping = False
    for line in existing_text.splitlines():
        match = _SECTION_RE.match(line)
        if match:
            section = match.group(1).strip()
            skipping = section in _MANAGED_TOML_SECTIONS
        if not skipping:
            kept_lines.append(line)

    while kept_lines and not kept_lines[-1].strip():
        kept_lines.pop()

    root_str = str(repo_root)
    env_path = _default_path_env(local_bin_dir)
    block = [
        f"[mcp_servers.{MCP_SERVER_NAME}]",
        f"command = {_toml_str(python_bin)}",
        'args = ["-u", "-m", "mac_ai_bridge", "mcp"]',
        f"cwd = {_toml_str(root_str)}",
        "startup_timeout_sec = 20",
        "tool_timeout_sec = 210",
        "",
        f"[mcp_servers.{MCP_SERVER_NAME}.env]",
        'PYTHONDONTWRITEBYTECODE = "1"',
        f"PYTHONPATH = {_toml_str(root_str)}",
        f"MAC_AI_BRIDGE_URL = {_toml_str(bridge_url)}",
        f"PATH = {_toml_str(env_path)}",
    ]

    if kept_lines:
        return "\n".join(kept_lines) + "\n\n" + "\n".join(block) + "\n"
    return "\n".join(block) + "\n"


def _agents_bridge_block(repo_root: Path) -> str:
    return "\n".join(
        [
            AGENTS_START_MARKER,
            "## Grok Bot & Mac AI Bridge",
            "",
            f"- Local bridge repository: `{repo_root}`.",
            "- To communicate with Grok Bot on this Mac, use the `mac_ai_bridge` MCP tools:",
            "  - `grokbot_list_chats` — list visible Grok Bot sidebar chats (read-only).",
            "  - `grokbot_read` — read the last visible reply in a chat without sending (default: `lulu`).",
            "  - `grokbot_ask` — send a prompt to a Grok Bot chat (`chat` alias such as `lulu`, `drill`, `vera`, `civl6004`, or exact sidebar title).",
            "  - `bridge_doctor` — check Accessibility permissions, LaunchAgent, and HTTP bridge status.",
            "- Equivalent CLI (if MCP is unavailable):",
            f"  - `cd {repo_root} && python3 -m mac_ai_bridge ask grokbot --chat lulu \"...\"`",
            f"  - `cd {repo_root} && python3 -m mac_ai_bridge read grokbot --chat drill`",
            "- Do NOT use `gbot`, `ask_grok`, or external provider APIs to reach Grok Bot.",
            "- Never send a live test ping to your own currently running chat turn (avoids self-deadlock).",
            "- Use clearly marked test pings (such as `PONG`) when verifying connectivity.",
            AGENTS_END_MARKER,
        ]
    )


def upsert_agents_md(existing_text: str, *, repo_root: Path) -> str:
    """Idempotently add or update the mac-ai-bridge section in ~/.codex/AGENTS.md."""
    block = _agents_bridge_block(repo_root)
    if AGENTS_START_MARKER in existing_text and AGENTS_END_MARKER in existing_text:
        before, rest = existing_text.split(AGENTS_START_MARKER, 1)
        _, after = rest.split(AGENTS_END_MARKER, 1)
        result = before.rstrip()
        if result:
            result += "\n\n"
        result += block
        tail = after.lstrip("\n")
        if tail:
            result += "\n\n" + tail
        return result.rstrip() + "\n"

    base = existing_text.rstrip()
    if not base:
        return block + "\n"
    return base + "\n\n" + block + "\n"


def build_codex_skill_md(*, repo_root: Path) -> str:
    """Generate ~/.codex/skills/mac-ai-bridge/SKILL.md for Codex / ChatGPT.app."""
    return "\n".join(
        [
            "---",
            "name: mac-ai-bridge",
            "description: Talk to Grok Bot.app (Lulu, Drill, team bots, group chats) and other signed-in Mac AI apps through mac-ai-bridge MCP tools, CLI, or loopback HTTP.",
            "---",
            "",
            "# mac-ai-bridge",
            "",
            "Use this skill whenever asked to message, check, or read replies from Grok Bot or another local Mac AI app.",
            "",
            "## Preferred path: MCP tools (`mac_ai_bridge`)",
            "",
            "- `grokbot_list_chats`: list visible Grok Bot sidebar chats (read-only).",
            "- `grokbot_read(chat=\"drill\")`: read the latest visible reply without sending.",
            "- `grokbot_ask(prompt=\"...\", chat=\"lulu\")`: send a prompt and wait for the reply.",
            "- `mac_ai_ask(app=\"copilot\"|\"gemini\"|\"vscode\"|\"grokbot\"|\"codex\", prompt=\"...\")`: ask another local Mac target.",
            "- `bridge_doctor`: inspect permissions, `agent-desktop`, LaunchAgent, and HTTP bridge status.",
            "",
            "## Common Grok Bot chat aliases",
            "",
            "- `lulu` -> `Lulu` (default)",
            "- `drill` -> `Drill · ChatGPT`",
            "- `cheese` -> `Cheese · Mac Opencode`",
            "- `mac-bridge` -> `Mac-Bridge`",
            "- `vera` -> `Vera · Counter Checker`",
            "- `civl6004` -> `CIVL6004 Soil Assignment`",
            "- `civl6077` -> `CIVL6077 GI Assignment`",
            "",
            "## CLI / HTTP fallback",
            "",
            "```sh",
            f"cd {repo_root}",
            'python3 -m mac_ai_bridge list-chats',
            'python3 -m mac_ai_bridge read grokbot --chat drill',
            'python3 -m mac_ai_bridge ask grokbot --chat lulu "Please reply with PONG"',
            'curl -sS http://127.0.0.1:8765/health',
            "```",
            "",
            "## Rules",
            "",
            "- Drive Grok Bot only through `mac-ai-bridge` (`agent-desktop` Accessibility); never use `gbot` or `ask_grok`.",
            "- Never live-ping your own active chat during a running turn.",
            "- Use obviously marked test pings (e.g., `PONG`) for connectivity tests.",
            "",
        ]
    )


def setup_codex(
    *,
    codex_home: Optional[Path] = None,
    repo_root: Optional[Path] = None,
    python_bin: Optional[str] = None,
    local_bin_dir: Optional[str] = None,
    bridge_url: str = "http://127.0.0.1:8765",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Configure Codex / ChatGPT.app (~/.codex) to connect to mac-ai-bridge."""
    c_home = codex_home or (Path.home() / ".codex")
    root = (repo_root or repo_root_path()).resolve()
    py = python_bin or ("/usr/bin/python3" if sys.platform == "darwin" else sys.executable)
    local_bin = local_bin_dir or str(Path.home() / ".local" / "bin")

    config_path = c_home / "config.toml"
    existing_config = (
        config_path.read_text(encoding="utf-8", errors="replace")
        if config_path.is_file()
        else ""
    )
    new_config = upsert_codex_config_toml(
        existing_config,
        repo_root=root,
        python_bin=py,
        local_bin_dir=local_bin,
        bridge_url=bridge_url,
    )

    agents_path = c_home / "AGENTS.md"
    existing_agents = (
        agents_path.read_text(encoding="utf-8", errors="replace")
        if agents_path.is_file()
        else ""
    )
    new_agents = upsert_agents_md(existing_agents, repo_root=root)

    skill_path = c_home / "skills" / "mac-ai-bridge" / "SKILL.md"
    new_skill = build_codex_skill_md(repo_root=root)

    if not dry_run:
        c_home.mkdir(parents=True, exist_ok=True)
        config_path.write_text(new_config, encoding="utf-8")
        agents_path.write_text(new_agents, encoding="utf-8")
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        skill_path.write_text(new_skill, encoding="utf-8")

    return {
        "dry_run": dry_run,
        "config_toml": str(config_path),
        "agents_md": str(agents_path),
        "skill_md": str(skill_path),
        "config_toml_content": new_config,
        "agents_md_content": new_agents,
        "skill_md_content": new_skill,
    }


def build_launchd_plist(
    *,
    repo_root: Path,
    python_bin: str = "/usr/bin/python3",
    local_bin_dir: str = "/Users/tommy/.local/bin",
    host: str = "127.0.0.1",
    port: int = 8765,
    log_dir: Optional[Path] = None,
    label: str = LAUNCHD_LABEL,
) -> bytes:
    """Build the macOS LaunchAgent XML plist for ``mac-ai-bridge serve``."""
    if not ip_address(host).is_loopback:
        raise ValueError("The bridge LaunchAgent may only bind to a loopback address")
    logs = log_dir or (Path.home() / "Library" / "Logs")
    root_str = str(repo_root)
    payload: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": [
            python_bin,
            "-u",
            "-m",
            "mac_ai_bridge",
            "serve",
            "--host",
            host,
            "--port",
            str(port),
        ],
        "WorkingDirectory": root_str,
        "EnvironmentVariables": {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": root_str,
            "PATH": _default_path_env(local_bin_dir),
        },
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(logs / "mac-ai-bridge.out.log"),
        "StandardErrorPath": str(logs / "mac-ai-bridge.err.log"),
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True)


def setup_launchd(
    *,
    repo_root: Optional[Path] = None,
    launch_agents_dir: Optional[Path] = None,
    log_dir: Optional[Path] = None,
    python_bin: Optional[str] = None,
    local_bin_dir: Optional[str] = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    dry_run: bool = False,
    load: bool = True,
    uninstall: bool = False,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> dict[str, Any]:
    """Install, load, or uninstall the macOS LaunchAgent for ``mac-ai-bridge serve``."""
    la_dir = launch_agents_dir or (Path.home() / "Library" / "LaunchAgents")
    plist_path = la_dir / f"{LAUNCHD_LABEL}.plist"
    run = runner or subprocess.run
    uid = os.getuid() if hasattr(os, "getuid") else None
    domain = f"gui/{uid}" if uid is not None else "gui/501"
    service = f"{domain}/{LAUNCHD_LABEL}"

    if uninstall:
        actions: list[list[str]] = [["launchctl", "bootout", service]]
        if not dry_run:
            if sys.platform == "darwin" or runner is not None:
                run(actions[0], capture_output=True, text=True)
            if plist_path.is_file():
                plist_path.unlink()
        return {
            "action": "uninstall",
            "dry_run": dry_run,
            "plist_path": str(plist_path),
            "commands": actions,
        }

    root = (repo_root or repo_root_path()).resolve()
    py = python_bin or ("/usr/bin/python3" if sys.platform == "darwin" else sys.executable)
    local_bin = local_bin_dir or str(Path.home() / ".local" / "bin")
    logs = log_dir or (Path.home() / "Library" / "Logs")
    plist_bytes = build_launchd_plist(
        repo_root=root,
        python_bin=py,
        local_bin_dir=local_bin,
        host=host,
        port=port,
        log_dir=logs,
    )

    commands: list[list[str]] = [
        ["launchctl", "bootout", service],
        ["launchctl", "bootstrap", domain, str(plist_path)],
        ["launchctl", "kickstart", "-k", service],
    ]
    loaded = False
    load_error: Optional[str] = None

    if not dry_run:
        la_dir.mkdir(parents=True, exist_ok=True)
        logs.mkdir(parents=True, exist_ok=True)
        plist_path.write_bytes(plist_bytes)
        if load and (sys.platform == "darwin" or runner is not None):
            run(commands[0], capture_output=True, text=True)
            boot = run(commands[1], capture_output=True, text=True)
            if boot.returncode != 0:
                load_error = (boot.stderr or boot.stdout or "launchctl bootstrap failed").strip()
            else:
                kick = run(commands[2], capture_output=True, text=True)
                if kick.returncode != 0:
                    load_error = (
                        kick.stderr or kick.stdout or "launchctl kickstart failed"
                    ).strip()
                else:
                    loaded = True

    return {
        "action": "install",
        "dry_run": dry_run,
        "label": LAUNCHD_LABEL,
        "plist_path": str(plist_path),
        "plist_xml": plist_bytes.decode("utf-8"),
        "loaded": loaded,
        "load_error": load_error,
        "commands": commands if load else [],
    }
