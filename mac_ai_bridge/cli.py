"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .automation import APPS, BridgeError, ask
from .grokbot import list_chats, list_sidebar_buttons, read_last_reply
from .mcp_server import serve_mcp
from .server import serve
from .setup_mac import (
    doctor_report,
    format_doctor_report,
    setup_codex,
    setup_launchd,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mac-ai-bridge",
        description="Use AI apps already signed in on this Mac.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    ask_parser = commands.add_parser("ask", help="send a prompt to a local app")
    ask_parser.add_argument("app", choices=sorted(APPS))
    ask_parser.add_argument("prompt")
    ask_parser.add_argument(
        "--chat",
        default=None,
        help=(
            "Grok Bot chat name or alias (default: Lulu). "
            "Examples: lulu, drill, 'Drill · ChatGPT'. Only valid with grokbot."
        ),
    )
    list_parser = commands.add_parser(
        "list-chats", help="list visible Grok Bot sidebar chats"
    )
    list_parser.add_argument(
        "--raw",
        action="store_true",
        help="print raw Accessibility button labels instead of filtered chat titles",
    )
    read_parser = commands.add_parser(
        "read", help="read the last Grok Bot reply without sending"
    )
    read_parser.add_argument("app", choices=["grokbot"])
    read_parser.add_argument(
        "--chat",
        default=None,
        help="Grok Bot chat name or alias (default: Lulu).",
    )
    serve_parser = commands.add_parser("serve", help="start the loopback HTTP bridge")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)

    mcp_parser = commands.add_parser(
        "mcp", help="run the stdio MCP server for Codex / ChatGPT.app"
    )
    mcp_parser.add_argument(
        "--mode",
        choices=["auto", "direct", "http"],
        default="auto",
        help="auto (use HTTP daemon when healthy + AX-trusted, else direct), direct, or http",
    )
    mcp_parser.add_argument(
        "--url",
        default=None,
        help="loopback HTTP bridge URL (default: $MAC_AI_BRIDGE_URL or http://127.0.0.1:8765)",
    )

    doctor_parser = commands.add_parser(
        "doctor", help="check permissions, tools, Codex wiring, LaunchAgent, and disk space"
    )
    doctor_parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="emit full JSON diagnostic report",
    )
    doctor_parser.add_argument("--host", default="127.0.0.1")
    doctor_parser.add_argument("--port", type=int, default=8765)

    codex_parser = commands.add_parser(
        "setup-codex",
        help="register mac-ai-bridge MCP server, AGENTS.md, and skill in ~/.codex",
    )
    codex_parser.add_argument("--codex-home", default=None)
    codex_parser.add_argument("--python", dest="python_bin", default=None)
    codex_parser.add_argument("--url", default="http://127.0.0.1:8765")
    codex_parser.add_argument("--dry-run", action="store_true")

    launchd_parser = commands.add_parser(
        "setup-launchd",
        help="install and load the macOS LaunchAgent for mac-ai-bridge serve",
    )
    launchd_parser.add_argument("--host", default="127.0.0.1")
    launchd_parser.add_argument("--port", type=int, default=8765)
    launchd_parser.add_argument("--python", dest="python_bin", default=None)
    launchd_parser.add_argument("--dry-run", action="store_true")
    launchd_parser.add_argument("--no-load", action="store_true")
    launchd_parser.add_argument("--uninstall", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "ask":
        try:
            print(ask(args.app, args.prompt, chat=args.chat))
        except BridgeError as exc:
            print(f"mac-ai-bridge: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.command == "list-chats":
        try:
            items = list_sidebar_buttons() if args.raw else list_chats()
            for name in items:
                print(name)
        except BridgeError as exc:
            print(f"mac-ai-bridge: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.command == "read":
        try:
            print(read_last_reply(chat=args.chat))
        except BridgeError as exc:
            print(f"mac-ai-bridge: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.command == "mcp":
        try:
            serve_mcp(mode=args.mode, bridge_url=args.url)
        except (OSError, ValueError) as exc:
            print(f"mac-ai-bridge: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.command == "doctor":
        report = doctor_report(host=args.host, port=args.port)
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_doctor_report(report))
        return 0 if report.get("ok") else 1

    if args.command == "setup-codex":
        try:
            result = setup_codex(
                codex_home=Path(args.codex_home) if args.codex_home else None,
                python_bin=args.python_bin,
                bridge_url=args.url,
                dry_run=args.dry_run,
            )
        except OSError as exc:
            print(f"mac-ai-bridge: {exc}", file=sys.stderr)
            return 1
        if args.dry_run:
            print(f"# Would write {result['config_toml']}\n{result['config_toml_content']}")
            print(f"# Would write {result['agents_md']}\n{result['agents_md_content']}")
            print(f"# Would write {result['skill_md']}\n{result['skill_md_content']}")
        else:
            print(f"Updated {result['config_toml']}")
            print(f"Updated {result['agents_md']}")
            print(f"Updated {result['skill_md']}")
        return 0

    if args.command == "setup-launchd":
        try:
            result = setup_launchd(
                host=args.host,
                port=args.port,
                python_bin=args.python_bin,
                dry_run=args.dry_run,
                load=not args.no_load,
                uninstall=args.uninstall,
            )
        except (OSError, ValueError) as exc:
            print(f"mac-ai-bridge: {exc}", file=sys.stderr)
            return 1
        if args.uninstall:
            verb = "Would uninstall" if args.dry_run else "Uninstalled"
            print(f"{verb} LaunchAgent {result['plist_path']}")
            return 0
        if args.dry_run:
            print(f"# Would write {result['plist_path']}\n{result['plist_xml']}")
            return 0
        print(f"Wrote LaunchAgent plist: {result['plist_path']}")
        if result.get("load_error"):
            print(f"mac-ai-bridge: {result['load_error']}", file=sys.stderr)
            return 1
        if result.get("loaded"):
            print(f"Loaded and started {result['label']}")
        return 0

    try:
        serve(args.host, args.port)
    except (OSError, ValueError) as exc:
        print(f"mac-ai-bridge: {exc}", file=sys.stderr)
        return 1
    return 0
