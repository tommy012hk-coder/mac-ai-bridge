# mac-ai-bridge

Send a prompt to an AI app already signed in on your Mac and read the reply
through its visible interface. The UI bridge uses native macOS keyboard events,
the clipboard, ScreenCaptureKit, and on-device Vision OCR. It does not use AI
provider APIs or require API keys. Gemini is GUI-only.

Supported targets:

| Target | CLI name | App |
| --- | --- | --- |
| Codex / ChatGPT | `codex` | `/Applications/ChatGPT.app` (`com.openai.codex` / `codex` CLI) |
| Microsoft Copilot | `copilot` | `/Applications/Copilot.app` |
| GitHub Copilot Chat | `vscode` | `/Applications/Visual Studio Code.app` |
| Gemini | `gemini` | `/Applications/Gemini.app` |
| Grok Bot | `grokbot` | `/Applications/Grok Bot.app` |

## Requirements and permissions

- macOS 14+ with Python 3.9+, Swift/Xcode Command Line Tools, and the target app
  installed and signed in.
- Enable **System Settings → Privacy & Security → Accessibility** and
  **Screen Recording** for the terminal or app running the bridge. The first
  run may request these permissions.
- In VS Code, have a workspace open and GitHub Copilot Chat available. The
  bridge opens Chat with VS Code's `Control+Command+I` shortcut.
- The `grokbot` target uses the `agent-desktop` CLI (1.1.0+, typically
  `~/.local/bin/agent-desktop`) and Accessibility to drive Grok Bot.app. It
  does not use gbot, ask_grok, or AI provider APIs. The default chat is Lulu;
  pass `--chat` or JSON `"chat"` (a sidebar name or short alias such as
  `lulu` or `drill`) to choose another bot chat.

Gemini and VS Code retain the original visible-window OCR path and do not
require AX text fields. VS Code Chat uses the shortcut above; Gemini uses the
original bottom-of-window click. Those paths cannot guarantee offscreen reply
completeness. Clipboard contents are restored after pasting. The bridge does not
bypass sign-in, subscriptions, or app access controls.

### M365 Copilot capture

A fresh-generation acceptance test passed on 24 November 2026 for one long-reply
case. That is not a universal reliability claim, and the Python wrapper does not
expose whether Copy or OCR produced the captured text.

Only bundle ID `com.microsoft.m365copilot` uses the new capture path. It requires
existing Accessibility access, exactly one app window, an empty semantically
identified message input, and the observed `You said:` / `Copilot said:` turn
boundaries (Traditional Chinese and English response-copy/input control labels).
Unexpected layouts/localizations fail explicitly rather than guessing coordinates.

- A new assistant turn must follow the exact submitted prompt. Loading-only
  output gets a 20-second grace period, then an error, never a successful answer.
- Real text must stabilize for eight seconds, expose a response Copy control,
  and not expose a recognized Stop-generating control. The overall reply deadline
  is 180 seconds; a changing or unverifiable reply is an error.
- Capture tries the response's Copy control (saving/restoring all clipboard
  types), then full AX text. Complete AX title and body text must agree; Copy
  must agree too if used. AX output retains paragraphs and list markers.
- The conservative OCR fallback scrolls semantically identified reply text,
  crops to the response body, requires high confidence and exact page overlap,
  and checks the entire stitched result against the AX boundary. It **never**
  claims OCR-only completeness when no authoritative boundary is available.
  Screen Recording is needed only for that fallback; no new permissions are
  requested by the Copilot path.

Read the current completed response without submitting a prompt (no app
activation; Copy is attempted only while Copilot is already foreground):

```sh
/usr/bin/swift mac_ai_bridge/macos_ui.swift --copilot-read-existing
```

This diagnostic emits response evidence and a clipboard-restoration check, not
an end-to-end test of a newly generated reply. Native regression fixtures run
without opening apps or contacting an AI service.

## CLI

From the project directory:

```sh
python3 -m mac_ai_bridge ask codex "Please reply with PONG"
python3 -m mac_ai_bridge ask copilot "Summarize the latest release notes"
python3 -m mac_ai_bridge ask vscode "Explain the current file"
python3 -m mac_ai_bridge ask gemini "Suggest three names for a project"
python3 -m mac_ai_bridge ask grokbot "Please reply with PONG"
python3 -m mac_ai_bridge ask grokbot --chat lulu "Please reply with PONG"
python3 -m mac_ai_bridge ask grokbot --chat drill "Please reply with PONG"
python3 -m mac_ai_bridge list-chats
python3 -m mac_ai_bridge list-chats --raw
python3 -m mac_ai_bridge read grokbot --chat drill
python3 -m mac_ai_bridge doctor
python3 -m mac_ai_bridge setup-codex
python3 -m mac_ai_bridge setup-launchd
python3 -m mac_ai_bridge mcp
```

### Grok Bot aliases

`--chat`, JSON `"chat"`, and `MAC_AI_BRIDGE_GROKBOT_CHAT` accept a short alias
or the exact sidebar title. Aliases are case-insensitive. Names were taken from
the live Grok Bot sidebar on 30 November 2026 (Asia/Hong_Kong).

| Alias | Sidebar chat |
| --- | --- |
| `lulu` | Lulu |
| `drill` | Drill · ChatGPT |
| `joe` | Joe · ICE Chartership |
| `mary` | Mary · Engineering Work |
| `wes` | Wes · WhatsApp |
| `apps` | Apps · Form Filler |
| `john` | John · HKU Master |
| `clarity` | Clarity · Engineer Explainer |
| `ben` | Ben · Assignment |
| `peter` | Peter · Research |
| `mac-bridge` / `macbridge` | Mac-Bridge |
| `cheese` | Cheese · Mac Opencode |
| `ken` | Ken · Github Coding |
| `routinizer` | Routinizer |
| `gem` | GEM · Gemini, Copilot, AI Agents |
| `vera` | Vera · Counter Checker |
| `cloud` / `claude` | Cloud · Claude |
| `m365` / `m365-copilot` | M365 Copilot · Mac Direct |
| `github-copilot` / `gh-copilot` | GitHub Copilot · Mac Direct |
| `coach` | Coach |
| `richard` | Richard · Expense Manager |
| `14d` / `homekit` | 14D · Homekit |
| `civl6077` | CIVL6077 GI Assignment |
| `civl6004` | CIVL6004 Soil Assignment |

The default chat is Lulu. The send path is `agent-desktop` `set-value` into
`提示詞`, then a click on `傳送訊息`. The bridge waits for the new
Accessibility article from that chat and returns the reply. `list-chats` and
`read` do not send a message. `copilot` is not an alias, because M365 Copilot
and GitHub Copilot are different chats.

### Codex / ChatGPT.app (Drill) integration

On the Mac mini, `/Applications/ChatGPT.app` is the OpenAI Codex desktop build
(`com.openai.codex`) and shares `~/.codex` with `/Users/tommy/.local/bin/codex`.

Run the one-time setup from `/Users/tommy/Projects/mac-ai-bridge`:

```sh
python3 -m mac_ai_bridge setup-codex
python3 -m mac_ai_bridge setup-launchd
python3 -m mac_ai_bridge doctor
```

- `setup-codex` idempotently registers `[mcp_servers.mac_ai_bridge]` in
  `~/.codex/config.toml` (preserving existing servers and plugins), writes a
  managed section in `~/.codex/AGENTS.md`, and installs
  `~/.codex/skills/mac-ai-bridge/SKILL.md`. Restart ChatGPT.app / Codex after
  running it to load the new MCP tools (`grokbot_ask`, `grokbot_read`,
  `grokbot_list_chats`, `mac_ai_ask`, `bridge_doctor`).
- `setup-launchd` installs and starts `~/Library/LaunchAgents/com.tommy.mac-ai-bridge.plist`
  running `mac-ai-bridge serve` on `127.0.0.1:8765`.
- In `mcp --mode auto` (the default), the MCP server routes through the
  loopback HTTP daemon only when `GET /doctor` confirms the daemon holds
  macOS Accessibility permission; otherwise it runs directly in-process so it
  inherits ChatGPT.app / Codex's own TCC grant.
- From Grok Bot or the shell, call ChatGPT/Codex headlessly with
  `python3 -m mac_ai_bridge ask codex "..."` (runs `codex exec --sandbox read-only`
  by default; override with `MAC_AI_BRIDGE_CODEX_SANDBOX`).

On the Mac mini, Codex (Drill's primary local route) should call the MCP tools,
CLI, or loopback HTTP bridge — not gbot or ask_grok. Run the commands from
`/Users/tommy/Projects/mac-ai-bridge`, with `agent-desktop` on `PATH` or at
`~/.local/bin/agent-desktop`. The process needs Accessibility access.

Message Lulu (the default chat):

```sh
python3 -m mac_ai_bridge ask grokbot "Please reply with PONG"
python3 -m mac_ai_bridge ask grokbot --chat lulu "Please reply with PONG"
```

Message Drill's chat (`--chat drill` or the full sidebar name
`Drill · ChatGPT`):

```sh
python3 -m mac_ai_bridge ask grokbot --chat drill "Please reply with PONG"
python3 -m mac_ai_bridge ask grokbot --chat "Drill · ChatGPT" "Please reply with PONG"
```

Equivalent HTTP, after `python3 -m mac_ai_bridge serve`:

```sh
curl -sS http://127.0.0.1:8765/ask \
  -H 'Content-Type: application/json' \
  -d '{"app":"grokbot","chat":"lulu","prompt":"Please reply with PONG"}'

curl -sS http://127.0.0.1:8765/ask \
  -H 'Content-Type: application/json' \
  -d '{"app":"grokbot","chat":"drill","prompt":"Please reply with PONG"}'

curl -sS http://127.0.0.1:8765/ask \
  -H 'Content-Type: application/json' \
  -d '{"app":"codex","prompt":"Please reply with PONG"}'

curl -sS http://127.0.0.1:8765/chats
curl -sS 'http://127.0.0.1:8765/chats?raw=1'
curl -sS 'http://127.0.0.1:8765/read?chat=drill'
curl -sS http://127.0.0.1:8765/doctor
```

## Local HTTP bridge

Start the server (it binds only to `127.0.0.1`):

```sh
python3 -m mac_ai_bridge serve
```

Ask and receive plain-text output:

```sh
curl -sS http://127.0.0.1:8765/ask \
  -H 'Content-Type: application/json' \
  -d '{"app":"copilot","prompt":"Explain what localhost means"}'
```

`app` is optional and defaults to `copilot`; allowed values are `codex`,
`copilot`, `vscode`, `gemini`, and `grokbot`. For `grokbot`, optional `"chat"`
selects the bot chat or alias (default Lulu). `GET /health` reports the
available targets. `GET /doctor` reports permissions, tools, Codex wiring,
LaunchAgent status, and disk free space. `GET /chats` lists visible Grok Bot
sidebar chats (`?raw=1` adds raw Accessibility button labels).
`GET /read?chat=drill` returns the last visible reply in that chat without
sending. GUI requests are serialized with a lock while `/health`, `/doctor`,
and `codex` remain responsive. Requests are limited to 8,000 prompt characters
and 16 KiB total body size.

The server accepts requests only over loopback and never logs prompt or reply
content. It has no authentication, so any process on this Mac can use it while
running. Do not expose it through a proxy, port forward, or non-loopback
interface. Stop it with `Ctrl+C`.

## Test

```sh
python3 -m unittest discover -s tests -v
```
