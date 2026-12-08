# Agent notes for mac-ai-bridge

Lessons that should stay true for later work on this repo.

- This repository has been shipping by pushing to `main` (no open pull-request
  series). Do not force-push. Do not commit `tmp/` (it can be large and may
  contain local screenshots).
- The `grokbot` target drives `/Applications/Grok Bot.app` through the
  `agent-desktop` CLI and Accessibility only: `set-value` into `提示詞`, then
  click `傳送訊息`. Do not use gbot, ask_grok, provider APIs, or unreleased
  gbot PR #175.
- Chat aliases in `CHAT_ALIASES` must match live sidebar headings/buttons.
  Inspect the app before changing the table. Lulu's heading is `Lulu` (button
  `Lulu, 主要 Bot`). Drill's heading and button are `Drill · ChatGPT`. GEM's
  button may append `, 未讀動態` or `, 工作中` (sometimes after
  `, 主要 Bot`, e.g. `Lulu, 主要 Bot, 工作中`); strip those suffixes
  before comparing, or list-chats will drop Lulu and Coach.
- `type` is not the Grok Bot composer path; if `set-value` does not stick,
  fail clearly rather than falling back to `gbot`.
- Unit tests stay mocked. They must not open Grok Bot.app or send a live
  message.
- A live send trial should use an obviously marked test ping (for example
  `PONG`) and must not look like a user request to a teammate.
- When a mistake is found, encode the lesson here or in a test so that class
  of mistake cannot recur.

## Lessons (rule 14)

- 2026-11-30 full live trial: group chats (`CIVL6077 GI Assignment`, `CIVL6004 Soil Assignment`) label replies with each member bot's name (`Lulu PONG`, `Vera · Counter Checker PONG`), never the group title, so `ask`/`read` timed out. Groups are listed in `GROUP_CHATS`; replies there come back as `Member: text`. Add any new group chat to `GROUP_CHATS` after checking the live article names. Covered by `test_group_chat_reply_is_labelled_with_member_name`.
- agent-desktop can return `Locator traversal returned incomplete evidence` while a reply streams in; the reply poll retries instead of failing. Covered by `test_transient_find_failure_while_polling_is_retried`.
- Never live-ping your own chat (Cheese) from inside a running turn: the reply cannot arrive until that turn ends, so the ask just times out.
- 2026-12-08 Mac mini diagnostic: Grok Bot hides `傳送訊息` from Accessibility while the composer is empty and only exposes it after `set-value` populates `提示詞`; chat switching and streaming replies also need brief settle waits, and transient `find` failures can happen in `list-chats`/`read` as well. Covered by `test_waits_for_heading_after_chat_click`, `test_waits_for_send_button_after_set_value`, `test_waits_for_streaming_reply_to_stabilize`, and `test_transient_find_failure_in_list_and_read_is_retried`.
- 2026-12-08 Mac mini diagnostic: `/Applications/ChatGPT.app` is the Codex desktop build (`com.openai.codex`) sharing `~/.codex`. Use the `codex` target (`codex exec --sandbox read-only` by default) to ask ChatGPT/Codex headlessly without API keys, and register `python3 -m mac_ai_bridge mcp` via `setup-codex` so Codex/ChatGPT.app can call Grok Bot directly (auto-routing through the LaunchAgent HTTP daemon only when `/doctor` confirms it holds Accessibility permission, otherwise running directly under Codex's own TCC grant). Keep everything Python 3.9.6 stdlib-only.
