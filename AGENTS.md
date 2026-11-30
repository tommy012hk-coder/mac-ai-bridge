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
