# mac-ai-bridge

Send a prompt to an AI app already signed in on your Mac and read the reply
through its visible interface. The UI bridge uses native macOS keyboard events,
the clipboard, ScreenCaptureKit, and on-device Vision OCR. It does not use AI
provider APIs or require API keys. Gemini is GUI-only.

Supported targets:

| Target | CLI name | App |
| --- | --- | --- |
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
  pass `--chat` or JSON `"chat"` to choose another bot chat.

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
python3 -m mac_ai_bridge ask copilot "Summarize the latest release notes"
python3 -m mac_ai_bridge ask vscode "Explain the current file"
python3 -m mac_ai_bridge ask gemini "Suggest three names for a project"
python3 -m mac_ai_bridge ask grokbot "Summarize the last reply"
python3 -m mac_ai_bridge ask grokbot --chat Lulu "Please reply with PONG"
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

`app` is optional and defaults to `copilot`; allowed values are `copilot`,
`vscode`, `gemini`, and `grokbot`. For `grokbot`, optional `"chat"` selects the
bot chat (default Lulu). `GET /health` reports the available targets. Requests
are limited to 8,000 prompt characters and 16 KiB total body size.

The server accepts requests only over loopback and never logs prompt or reply
content. It has no authentication, so any process on this Mac can use it while
running. Do not expose it through a proxy, port forward, or non-loopback
interface. Stop it with `Ctrl+C`.

## Test

```sh
python3 -m unittest discover -s tests -v
```
